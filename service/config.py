"""
Central configuration — every environment variable the service reads lives here.

Import this module (instead of calling os.getenv elsewhere) so that:
  * .env is loaded exactly once, before anything reads it
  * required secrets are validated at startup (fail fast, never run unauthenticated)
"""

import os
import sys
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "on"}


def _list(name: str, default: str = "") -> list[str]:
    return [item.strip() for item in os.getenv(name, default).split(",") if item.strip()]


# --- Secrets / required ---
GOOGLE_API_KEY = os.getenv("GOOGLE_API_KEY", "")
DATABASE_URL = os.getenv("DATABASE_URL", "")
API_SECRET_KEY = os.getenv("API_SECRET_KEY", "")
WEATHER_API_KEY = os.getenv("WEATHER_API_KEY", "")

# --- Server ---
# Bind to loopback by default: the Godot client and settings page run on this machine.
# Set HOST=0.0.0.0 only if you deliberately need LAN access.
HOST = os.getenv("HOST", "127.0.0.1")
HTTP_PORT = int(os.getenv("HTTP_PORT", "5000"))
CORS_ORIGINS = _list("CORS_ORIGINS", f"http://localhost:{HTTP_PORT},http://127.0.0.1:{HTTP_PORT}")

# --- Identity ---
# Single-user app: background jobs (content watcher, startup greeting) act on behalf of this user.
DEFAULT_USER_ID = os.getenv("DEFAULT_USER_ID", "godot_user")

# --- Models ---
CHAT_MODEL = os.getenv("CHAT_MODEL", "gemini-3.5-flash-lite")
# Cheap model for background work (memory extraction, summaries, greetings)
FAST_MODEL = os.getenv("FAST_MODEL", "gemini-3.5-flash-lite")
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "models/gemini-embedding-001")
# Must match the vector(N) column in user_memories (see migrations/002_embeddings_768.py)
EMBEDDING_DIM = int(os.getenv("EMBEDDING_DIM", "768"))

# --- Memory ---
MEMORY_TOP_K = int(os.getenv("MEMORY_TOP_K", "3"))
# Cosine distance under which a new fact is treated as a duplicate of an existing one
MEMORY_DEDUP_DISTANCE = float(os.getenv("MEMORY_DEDUP_DISTANCE", "0.08"))

# --- Voice ---
WHISPER_MODEL_SIZE = os.getenv("WHISPER_MODEL_SIZE", "medium")
WHISPER_DEVICE = os.getenv("WHISPER_DEVICE", "cpu")
WHISPER_COMPUTE_TYPE = os.getenv("WHISPER_COMPUTE_TYPE", "int8")
PIPER_VOICE = os.getenv("PIPER_VOICE", "en_US-amy-medium")
PIPER_MODELS_DIR = Path(os.getenv("PIPER_MODELS_DIR", str(PROJECT_ROOT / "models")))

# --- Desktop ---
MUSIC_DIRS = [Path(p).expanduser() for p in _list("MUSIC_DIRS", "~/Music")]
CONTENT_DIR = Path(os.getenv("CONTENT_DIR", "~/luna_data")).expanduser()

# --- Discord ---
DISCORD_BOT_TOKEN = os.getenv("DISCORD_BOT_TOKEN", "")
DISCORD_PREFIX = os.getenv("DISCORD_PREFIX", "!")
# Only these Discord user IDs may talk to the bot (text or voice). Empty = nobody.
DISCORD_ALLOWED_USER_IDS = {int(x) for x in _list("DISCORD_ALLOWED_USER_IDS") if x.isdigit()}


def validate() -> None:
    """Abort startup if required configuration is missing or unsafe."""
    errors = []
    if not GOOGLE_API_KEY:
        errors.append("GOOGLE_API_KEY is not set")
    if not DATABASE_URL:
        errors.append("DATABASE_URL is not set")
    if len(API_SECRET_KEY) < 16:
        errors.append(
            "API_SECRET_KEY must be set and at least 16 characters "
            "(generate one: python -c \"import secrets; print(secrets.token_urlsafe(32))\")"
        )
    if errors:
        for e in errors:
            print(f"CONFIG ERROR: {e}", file=sys.stderr)
        sys.exit(1)
