-- Migration: Add user_settings table for comprehensive app configuration
-- This table stores all user preferences, feature toggles, and privacy settings

CREATE TABLE IF NOT EXISTS user_settings (
    user_id TEXT PRIMARY KEY,
    settings JSONB NOT NULL DEFAULT '{}',
    created_at TIMESTAMP DEFAULT NOW(),
    updated_at TIMESTAMP DEFAULT NOW()
);

-- Index for faster JSONB queries
CREATE INDEX IF NOT EXISTS idx_user_settings_settings ON user_settings USING gin(settings);

-- Add default settings for existing users (if any)
-- This ensures backward compatibility
INSERT INTO user_settings (user_id, settings, created_at, updated_at)
SELECT DISTINCT user_id, '{}'::jsonb, NOW(), NOW()
FROM user_memories
ON CONFLICT (user_id) DO NOTHING;

COMMENT ON TABLE user_settings IS 'Stores comprehensive user settings including feature toggles, privacy controls, and preferences';
COMMENT ON COLUMN user_settings.settings IS 'JSONB structure with categories: general, features, llm, personas, privacy, notifications, desktop';
