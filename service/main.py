"""
Python service entry point.
Runs:
  1. HTTP + WebSocket server (chat, voice, settings)
  2. Discord bot (if DISCORD_BOT_TOKEN is set)
  3. Background tasks: reminders, content-folder watcher, startup greeting, session cleanup
"""

import os
import sys

# --- CUDA 12 library path fix for faster-whisper (must run before anything loads CUDA) ---
# The dynamic linker only reads LD_LIBRARY_PATH at process start, so set it and re-exec once.
if "NVIDIA_FIX_APPLIED" not in os.environ:
    try:
        import nvidia.cublas.lib
        import nvidia.cudnn.lib

        def _lib_dir(module) -> str:
            return os.path.dirname(module.__file__) if module.__file__ else module.__path__[0]

        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = ":".join(
            filter(None, [_lib_dir(nvidia.cublas.lib), _lib_dir(nvidia.cudnn.lib), env.get("LD_LIBRARY_PATH")])
        )
        env["NVIDIA_FIX_APPLIED"] = "1"
        os.execve(sys.executable, [sys.executable] + sys.argv, env)
    except (ImportError, IndexError, AttributeError) as e:
        print(f"Note: CUDA library fix not applied ({e}); fine if WHISPER_DEVICE=cpu.")

import asyncio  # noqa: E402
import logging  # noqa: E402

import config  # noqa: E402  (loads .env)

config.validate()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

from security import RedactSecretsFilter  # noqa: E402

for _name in ("uvicorn.access", "uvicorn.error", "httpx"):
    logging.getLogger(_name).addFilter(RedactSecretsFilter())
# httpx logs full request URLs at INFO, which would include API keys in query strings
logging.getLogger("httpx").setLevel(logging.WARNING)

from chat_handler import cleanup_stale_sessions  # noqa: E402
from content_watcher import content_watcher_loop  # noqa: E402
from database import SchemaMismatchError, close_pool, ensure_schema  # noqa: E402
from schedulers import check_reminders, send_startup_greeting  # noqa: E402
from tools.voice_tools import warmup as warmup_voice  # noqa: E402

logger = logging.getLogger(__name__)


async def session_cleanup_loop():
    while True:
        removed = cleanup_stale_sessions()
        if removed:
            logger.info(f"Cleaned up {removed} stale sessions")
        await asyncio.sleep(60)


def _log_task_exit(task: asyncio.Task) -> None:
    if not task.cancelled() and task.exception() is not None:
        logger.error(f"Background task '{task.get_name()}' crashed", exc_info=task.exception())


async def serve_http():
    import uvicorn
    server = uvicorn.Server(uvicorn.Config(
        "http_endpoints:app",
        host=config.HOST,
        port=config.HTTP_PORT,
        log_level="info",
        ws_max_size=16 * 1024 * 1024,  # base64 audio from the voice client
        timeout_keep_alive=120,
    ))
    await server.serve()


async def main():
    logger.info(f"Starting AI Assistant Service on {config.HOST}:{config.HTTP_PORT}")
    try:
        await ensure_schema()
    except SchemaMismatchError as e:
        logger.error(str(e))
        return
    except (OSError, ConnectionError) as e:
        logger.error(f"Cannot reach the database ({e}). Is it running? (docker compose up -d)")
        return

    tasks = [
        asyncio.create_task(serve_http(), name="http"),
        asyncio.create_task(check_reminders(), name="reminders"),
        asyncio.create_task(session_cleanup_loop(), name="session-cleanup"),
        asyncio.create_task(content_watcher_loop(), name="content-watcher"),
        asyncio.create_task(send_startup_greeting(), name="startup-greeting"),
        asyncio.create_task(warmup_voice(), name="voice-warmup"),
    ]

    if config.DISCORD_BOT_TOKEN:
        try:
            from social.discord_bot import start_discord_bot
            tasks.append(await start_discord_bot(config.DISCORD_BOT_TOKEN))
            logger.info("Discord bot: enabled")
        except Exception as e:
            logger.error(f"Failed to start Discord bot: {e}")
    else:
        logger.info("Discord bot: disabled (no DISCORD_BOT_TOKEN)")

    for t in tasks[1:]:
        t.add_done_callback(_log_task_exit)

    try:
        # The HTTP server returning (e.g. Ctrl+C) ends the service; background loops are cancelled.
        await tasks[0]
    finally:
        for t in tasks[1:]:
            t.cancel()
        await asyncio.gather(*tasks[1:], return_exceptions=True)
        await close_pool()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
