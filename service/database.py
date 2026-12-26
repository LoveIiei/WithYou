"""
Shared asyncpg connection pool with pgvector + JSON codecs.

Usage:
    async with db() as conn:
        await conn.fetch(...)

JSON/JSONB columns are decoded to Python objects and encoded from Python objects
automatically — pass dicts, not json.dumps() strings.
"""

import asyncio
import json
from contextlib import asynccontextmanager

import asyncpg
from pgvector.asyncpg import register_vector

import config

_pool: asyncpg.Pool | None = None
_pool_lock = asyncio.Lock()


async def _init_connection(conn: asyncpg.Connection) -> None:
    await register_vector(conn)
    for typename in ("json", "jsonb"):
        await conn.set_type_codec(
            typename, encoder=json.dumps, decoder=json.loads, schema="pg_catalog"
        )


async def get_pool() -> asyncpg.Pool:
    global _pool
    if _pool is None:
        async with _pool_lock:
            if _pool is None:
                _pool = await asyncpg.create_pool(
                    config.DATABASE_URL, min_size=1, max_size=10, init=_init_connection
                )
    return _pool


@asynccontextmanager
async def db():
    """Acquire a pooled connection."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        yield conn


SCHEMA_FILE = config.PROJECT_ROOT / "init_db.sql"


class SchemaMismatchError(RuntimeError):
    pass


async def ensure_schema() -> None:
    """Apply init_db.sql (idempotent), refusing to run against un-migrated embeddings."""
    # The pool's init hook registers the vector type, so the extension must exist first.
    bootstrap = await asyncpg.connect(config.DATABASE_URL)
    try:
        await bootstrap.execute("CREATE EXTENSION IF NOT EXISTS vector")
    finally:
        await bootstrap.close()

    async with db() as conn:
        # vector columns store their dimension in atttypmod
        current_dim = await conn.fetchval("""
            SELECT a.atttypmod FROM pg_attribute a
            JOIN pg_class c ON c.oid = a.attrelid
            WHERE c.relname = 'user_memories' AND a.attname = 'embedding' AND NOT a.attisdropped
        """)
        if current_dim is not None and current_dim != config.EMBEDDING_DIM:
            raise SchemaMismatchError(
                f"user_memories.embedding is vector({current_dim}) but EMBEDDING_DIM={config.EMBEDDING_DIM}. "
                "Run: python migrations/002_embeddings_768.py"
            )
        await conn.execute(SCHEMA_FILE.read_text())


async def close_pool() -> None:
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None
