import os

# Deterministic config for tests (config.py reads env at import; real .env values are not needed)
os.environ.setdefault("GOOGLE_API_KEY", "test-google-key")
os.environ["API_SECRET_KEY"] = "test-secret-key-0123456789"
os.environ.setdefault("DATABASE_URL", "postgresql://test:test@localhost:5432/test")
os.environ["DISCORD_ALLOWED_USER_IDS"] = "111,222"
