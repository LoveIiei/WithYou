#!/usr/bin/env python3
"""
Migration 002: re-embed user_memories from vector(3072) to vector(768) and add an HNSW index.

    python migrations/002_embeddings_768.py              # migrate
    python migrations/002_embeddings_768.py --dry-run    # just report what would happen
    python migrations/002_embeddings_768.py --drop-legacy-tables
        # also drop tables of removed features: user_insights, push_tokens, user_credentials

Safety:
  * All embeddings are computed BEFORE touching the table; an API failure changes nothing.
  * The column swap runs in a single transaction.
  * The old rows are copied to user_memories_backup_3072 first. Drop it once you're happy:
        DROP TABLE user_memories_backup_3072;
"""

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "service"))

import asyncpg  # noqa: E402
from pgvector.asyncpg import register_vector  # noqa: E402

import config  # noqa: E402  (loads .env)
from llm import embed_documents  # noqa: E402

BATCH = 100
LEGACY_TABLES = ("user_insights", "push_tokens", "user_credentials")


async def main(dry_run: bool, drop_legacy: bool) -> None:
    conn = await asyncpg.connect(config.DATABASE_URL)
    await register_vector(conn)
    try:
        dim = await conn.fetchval("""
            SELECT a.atttypmod FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid
            WHERE c.relname = 'user_memories' AND a.attname = 'embedding' AND NOT a.attisdropped
        """)
        if dim is None:
            print("user_memories does not exist — nothing to migrate (service will create it).")
            return
        rows = await conn.fetch("SELECT id, memory_text FROM user_memories ORDER BY id")
        print(f"user_memories: {len(rows)} rows, current dimension {dim}, target {config.EMBEDDING_DIM}")

        if dim == config.EMBEDDING_DIM:
            print("Already migrated.")
        elif dry_run:
            print("[dry-run] would re-embed rows, swap the column and build an HNSW index.")
        else:
            vectors: list = []
            for i in range(0, len(rows), BATCH):
                batch = rows[i:i + BATCH]
                vectors.extend(await embed_documents([r["memory_text"] for r in batch]))
                print(f"  embedded {min(i + BATCH, len(rows))}/{len(rows)}")

            async with conn.transaction():
                await conn.execute("DROP TABLE IF EXISTS user_memories_backup_3072")
                await conn.execute("CREATE TABLE user_memories_backup_3072 AS TABLE user_memories")
                await conn.execute("DROP INDEX IF EXISTS user_memories_embedding_idx")
                await conn.execute(
                    f"ALTER TABLE user_memories ADD COLUMN embedding_new vector({config.EMBEDDING_DIM})"
                )
                await conn.executemany(
                    "UPDATE user_memories SET embedding_new = $2 WHERE id = $1",
                    [(r["id"], v) for r, v in zip(rows, vectors)],
                )
                await conn.execute("ALTER TABLE user_memories DROP COLUMN embedding")
                await conn.execute("ALTER TABLE user_memories RENAME COLUMN embedding_new TO embedding")
                await conn.execute(
                    "CREATE INDEX IF NOT EXISTS user_memories_embedding_hnsw_idx "
                    "ON user_memories USING hnsw (embedding vector_cosine_ops)"
                )
            print("Migrated. Backup kept in user_memories_backup_3072.")

        if drop_legacy:
            for table in LEGACY_TABLES:
                if dry_run:
                    print(f"[dry-run] would DROP TABLE IF EXISTS {table}")
                else:
                    await conn.execute(f"DROP TABLE IF EXISTS {table}")
                    print(f"Dropped {table}")
    finally:
        await conn.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--drop-legacy-tables", action="store_true")
    args = parser.parse_args()
    asyncio.run(main(args.dry_run, args.drop_legacy_tables))
