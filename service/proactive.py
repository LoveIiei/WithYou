"""
Proactive messaging module — shared queue for delivering unsolicited messages
to connected WebSocket clients (insights, screen comments, reminders, etc.).
"""

import asyncio
import logging

logger = logging.getLogger(__name__)

# Global queue for proactive messages to connected clients
proactive_queue: asyncio.Queue = asyncio.Queue(maxsize=50)


async def push_proactive(text: str, source: str = "insight", emotion: str = "neutral"):
    """Push a proactive message to the connected client via WebSocket."""
    msg = {
        "type": "proactive",
        "text": text,
        "source": source,
        "emotion": emotion,
    }
    try:
        proactive_queue.put_nowait(msg)
        logger.info(f"Proactive message queued (source={source}): {text[:80]}...")
    except asyncio.QueueFull:
        logger.warning("Proactive queue full, dropping message")
