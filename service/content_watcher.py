"""
Content folder watcher — monitors CONTENT_DIR (default ~/luna_data/) for user-provided files,
chunks + embeds them, and stores them in user_memories for RAG retrieval.

Supports: .txt, .md, .pdf, .jpg, .jpeg, .png, .json
"""

import asyncio
import base64
import json
import logging
from pathlib import Path

from langchain_core.messages import HumanMessage
from watchfiles import Change, awatch

import config
from database import db
from llm import embed_documents, fast_llm, text_of

logger = logging.getLogger(__name__)

WATCH_DIR = config.CONTENT_DIR
CHUNK_SIZE = 1500
CHUNK_OVERLAP = 200
MAX_FILE_BYTES = 20 * 1024 * 1024
IMAGE_MIME = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg"}


def _chunk_text(text: str) -> list[str]:
    """Split text into overlapping chunks."""
    chunks = []
    start = 0
    while start < len(text):
        chunks.append(text[start:start + CHUNK_SIZE])
        if start + CHUNK_SIZE >= len(text):
            break
        start += CHUNK_SIZE - CHUNK_OVERLAP
    return [c.strip() for c in chunks if c.strip()]


def _read_text(path: Path) -> list[str]:
    return _chunk_text(path.read_text(encoding="utf-8", errors="replace"))


def _read_json(path: Path) -> list[str]:
    text = path.read_text(encoding="utf-8", errors="replace")
    try:
        text = json.dumps(json.loads(text), indent=2, ensure_ascii=False)
    except json.JSONDecodeError:
        pass
    return _chunk_text(text)


def _read_pdf(path: Path) -> list[str]:
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        pages = [page.extract_text() or "" for page in pdf.pages]
    return _chunk_text("\n\n".join(p for p in pages if p))


async def _describe_image(path: Path) -> list[str]:
    image_data = base64.b64encode(await asyncio.to_thread(path.read_bytes)).decode()
    msg = HumanMessage(content=[
        {"type": "text", "text": "Describe this image in detail. What does it show? Include any text, people, objects, scenes, or relevant context. 3-5 sentences."},
        {"type": "image_url", "image_url": {"url": f"data:{IMAGE_MIME[path.suffix.lower()]};base64,{image_data}"}},
    ])
    response = await fast_llm.ainvoke([msg])
    return [f"[Image: {path.name}] {text_of(response)}"]


_SYNC_READERS = {".txt": _read_text, ".md": _read_text, ".json": _read_json, ".pdf": _read_pdf}
SUPPORTED_EXTENSIONS = set(_SYNC_READERS) | set(IMAGE_MIME)


async def _extract_chunks(path: Path) -> list[str]:
    ext = path.suffix.lower()
    if ext in IMAGE_MIME:
        return await _describe_image(path)
    return await asyncio.to_thread(_SYNC_READERS[ext], path)


async def store_file_content(user_id: str, file_path: Path, chunks: list[str]) -> None:
    """Replace all rows for this file with freshly embedded chunks (atomically)."""
    vectors = await embed_documents(chunks)  # network call before touching the DB
    file_mtime = file_path.stat().st_mtime
    async with db() as conn, conn.transaction():
        await conn.execute(
            "DELETE FROM user_memories WHERE user_id = $1 AND source_path = $2",
            user_id, str(file_path),
        )
        await conn.executemany(
            "INSERT INTO user_memories (user_id, memory_text, embedding, source, source_path, stored_mtime) "
            "VALUES ($1, $2, $3, 'file', $4, $5)",
            [(user_id, chunk, vec, str(file_path), file_mtime) for chunk, vec in zip(chunks, vectors)],
        )
    logger.info(f"Stored {len(chunks)} chunks from {file_path.name}")


async def remove_file_content(user_id: str, file_path: Path) -> None:
    async with db() as conn:
        result = await conn.execute(
            "DELETE FROM user_memories WHERE user_id = $1 AND source_path = $2",
            user_id, str(file_path),
        )
    logger.info(f"Removed memories for deleted file {file_path.name}: {result}")


async def process_file(file_path: Path) -> None:
    if file_path.suffix.lower() not in SUPPORTED_EXTENSIONS:
        return
    try:
        if file_path.stat().st_size > MAX_FILE_BYTES:
            logger.warning(f"Skipping {file_path.name}: larger than {MAX_FILE_BYTES // 2**20} MB")
            return
        logger.info(f"Processing file: {file_path.name}")
        chunks = await _extract_chunks(file_path)
        if chunks:
            await store_file_content(config.DEFAULT_USER_ID, file_path, chunks)
        else:
            logger.warning(f"No content extracted from {file_path.name}")
    except Exception as e:
        logger.error(f"Failed to process {file_path}: {e}")


async def _initial_scan() -> None:
    """Process files that are new or changed since they were last stored."""
    files = [f for f in WATCH_DIR.rglob("*") if f.is_file() and f.suffix.lower() in SUPPORTED_EXTENSIONS]
    if not files:
        logger.info(f"No supported files found in {WATCH_DIR}")
        return

    async with db() as conn:
        rows = await conn.fetch(
            "SELECT DISTINCT source_path, stored_mtime FROM user_memories "
            "WHERE source = 'file' AND source_path IS NOT NULL AND stored_mtime IS NOT NULL"
        )
    stored_mtimes = {r["source_path"]: r["stored_mtime"] for r in rows}

    changed = [f for f in files if f.stat().st_mtime > stored_mtimes.get(str(f), -1)]
    for f in changed:
        await process_file(f)
    logger.info(f"Initial scan: {len(files)} files in {WATCH_DIR} ({len(files) - len(changed)} unchanged)")


async def content_watcher_loop() -> None:
    WATCH_DIR.mkdir(parents=True, exist_ok=True)
    logger.info(f"Content watcher started, monitoring: {WATCH_DIR}")

    try:
        await _initial_scan()
    except Exception as e:
        logger.error(f"Initial content scan failed: {e}")

    async for changes in awatch(WATCH_DIR):
        for change_type, path_str in changes:
            path = Path(path_str)
            if path.suffix.lower() not in SUPPORTED_EXTENSIONS:
                continue
            if change_type in (Change.added, Change.modified) and path.is_file():
                await process_file(path)
            elif change_type == Change.deleted:
                await remove_file_content(config.DEFAULT_USER_ID, path)
