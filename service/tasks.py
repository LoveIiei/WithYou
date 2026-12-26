"""
Fire-and-forget task helper.

asyncio only keeps weak references to tasks, so a bare asyncio.create_task(...) whose result
is discarded can be garbage-collected before it finishes. spawn() keeps a strong reference
until completion and logs unhandled exceptions instead of losing them.
"""

import asyncio
import logging
from typing import Coroutine

logger = logging.getLogger(__name__)

_background_tasks: set[asyncio.Task] = set()


def _on_done(task: asyncio.Task) -> None:
    _background_tasks.discard(task)
    if not task.cancelled() and task.exception() is not None:
        logger.error(f"Background task {task.get_name()} failed", exc_info=task.exception())


def spawn(coro: Coroutine, name: str | None = None) -> asyncio.Task:
    task = asyncio.create_task(coro, name=name)
    _background_tasks.add(task)
    task.add_done_callback(_on_done)
    return task
