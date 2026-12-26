-- Database schema for the AI Assistant backend.
-- Idempotent: applied automatically on service startup (service/database.py:ensure_schema).
-- Existing databases with 3072-dim embeddings must run migrations/002_embeddings_768.py first.

CREATE EXTENSION IF NOT EXISTS vector;

-- RAG memory: chat-extracted facts (source='conversation') and content-folder chunks (source='file')
CREATE TABLE IF NOT EXISTS user_memories (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    memory_text TEXT NOT NULL,
    embedding vector(768),  -- gemini-embedding-001 with output_dimensionality=768
    source TEXT DEFAULT 'conversation',
    source_path TEXT,
    stored_mtime DOUBLE PRECISION,
    created_at TIMESTAMP DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS user_memories_user_id_idx ON user_memories (user_id);
CREATE INDEX IF NOT EXISTS user_memories_source_path_idx
    ON user_memories (source_path) WHERE source_path IS NOT NULL;
CREATE INDEX IF NOT EXISTS user_memories_embedding_hnsw_idx
    ON user_memories USING hnsw (embedding vector_cosine_ops);

CREATE TABLE IF NOT EXISTS usage_tracking (
    user_id TEXT NOT NULL,
    request_date DATE NOT NULL,
    request_count INT NOT NULL DEFAULT 0,
    PRIMARY KEY (user_id, request_date)
);

CREATE TABLE IF NOT EXISTS reminders (
    id SERIAL PRIMARY KEY,
    user_id TEXT NOT NULL,
    message TEXT NOT NULL,
    fire_at TIMESTAMP NOT NULL,
    fired BOOLEAN DEFAULT FALSE,
    created_at TIMESTAMP DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS reminders_pending_idx ON reminders (fire_at) WHERE NOT fired;

CREATE TABLE IF NOT EXISTS briefing_config (
    user_id TEXT PRIMARY KEY,
    config JSONB NOT NULL DEFAULT '{}',
    updated_at TIMESTAMP DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT PRIMARY KEY,
    settings JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);
