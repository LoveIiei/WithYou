"""
Background tasks — reminders, usage tracking, startup greeting.
Delivers via proactive WebSocket messages.
"""

import asyncio
import logging
from datetime import datetime

import asyncpg
import httpx
from langchain_core.messages import HumanMessage

import config
from database import db
from llm import creative_llm, text_of
from proactive import push_proactive

logger = logging.getLogger(__name__)

REMINDER_POLL_SECONDS = 30


async def track_usage(user_id: str) -> None:
    """Count requests per user per day (fire-and-forget)."""
    try:
        async with db() as conn:
            await conn.execute("""
                INSERT INTO usage_tracking (user_id, request_date, request_count)
                VALUES ($1, CURRENT_DATE, 1)
                ON CONFLICT (user_id, request_date)
                DO UPDATE SET request_count = usage_tracking.request_count + 1
            """, user_id)
    except Exception as e:
        logger.error(f"Usage tracking failed: {e}")


async def check_reminders() -> None:
    """Deliver due reminders. Claiming rows with UPDATE ... RETURNING makes each fire exactly once."""
    while True:
        try:
            async with db() as conn:
                rows = await conn.fetch("""
                    UPDATE reminders SET fired = TRUE
                    WHERE fired = FALSE AND fire_at <= NOW()
                    RETURNING id, message
                """)
            for row in rows:
                await push_proactive(
                    f"Hey babe, reminder for you — {row['message']}", source="reminder", emotion="neutral"
                )
                logger.info(f"Fired reminder {row['id']}")
        except asyncpg.UndefinedTableError:
            pass
        except Exception as e:
            logger.error(f"Reminder checker error: {e}")

        await asyncio.sleep(REMINDER_POLL_SECONDS)


async def _fetch_weather(location: str) -> dict | None:
    if not (location and config.WEATHER_API_KEY):
        return None
    try:
        async with httpx.AsyncClient(timeout=10) as client:
            resp = await client.get(
                "https://api.weatherapi.com/v1/current.json",
                params={"key": config.WEATHER_API_KEY, "q": location},
            )
            resp.raise_for_status()
            data = resp.json()
        return {
            "temp_c": data["current"]["temp_c"],
            "condition": data["current"]["condition"]["text"],
            "location": data["location"]["name"],
        }
    except Exception as e:
        logger.warning(f"[startup_greeting] Weather fetch failed: {e}")
        return None


async def send_startup_greeting() -> None:
    """Fire-once: wait for server boot, then send a warm greeting (with weather if configured)."""
    await asyncio.sleep(15)  # let the server boot and the client connect

    try:
        hour = datetime.now().hour
        time_of_day = "morning" if hour < 12 else "afternoon" if hour < 17 else "evening"

        location = None
        try:
            async with db() as conn:
                briefing = await conn.fetchval(
                    "SELECT config FROM briefing_config WHERE user_id = $1", config.DEFAULT_USER_ID
                )
            if briefing:
                location = (briefing.get("weather") or {}).get("location") or briefing.get("location")
        except Exception as e:
            logger.debug(f"[startup_greeting] No briefing config: {e}")

        weather = await _fetch_weather(location) if location else None
        if weather:
            prompt = (
                f"You are Luna. It's {time_of_day}. "
                f"Weather in {weather['location']}: {weather['temp_c']}°C, {weather['condition']}. "
                "Greet your partner warmly, mention the weather, and suggest what to wear or bring. "
                "2-3 sentences, plain text, no emojis. Sound like a caring girlfriend."
            )
        else:
            prompt = (
                f"You are Luna. It's {time_of_day}. "
                "Greet your partner warmly, ask about their day or plans. "
                "1-2 sentences, plain text, no emojis. Sound like a caring girlfriend."
            )

        response = await creative_llm.ainvoke([HumanMessage(content=prompt)])
        text = text_of(response)
        if text:
            await push_proactive(text, source="morning_greeting", emotion="love")
    except Exception as e:
        logger.error(f"[startup_greeting] Failed: {e}")
