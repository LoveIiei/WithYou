"""
HTTP + WebSocket endpoints — chat, voice, settings, briefing config, health.

Auth: every route except /health and the static settings page requires the API key,
sent as the X-API-Key header (preferred) or ?api_key= query param (legacy clients).
"""

import asyncio
import base64
import json
import logging
import uuid
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

import config
from chat_handler import process_chat
from database import db
from proactive import proactive_queue
from security import require_api_key, websocket_authorized
from settings import (
    DesktopSettings,
    FeatureToggles,
    GeneralSettings,
    KeybindingSettings,
    LLMSettings,
    NotificationSettings,
    PersonasSettings,
    PrivacySettings,
    UserSettings,
    get_user_settings,
    reset_user_settings,
    update_settings_category,
    update_user_settings,
)
from tools.voice_tools import synthesize_speech
from voice_handler import handle_voice_websocket

logger = logging.getLogger(__name__)

app = FastAPI(title="AI Assistant", docs_url=None, redoc_url=None, openapi_url=None)

app.add_middleware(
    CORSMiddleware,
    allow_origins=config.CORS_ORIGINS,
    allow_methods=["GET", "POST", "PUT"],
    allow_headers=["X-API-Key", "Content-Type"],
)

api = APIRouter(dependencies=[Depends(require_api_key)])

UserId = Query(..., min_length=1, max_length=100)

CATEGORY_MODELS = {
    "general": GeneralSettings,
    "features": FeatureToggles,
    "llm": LLMSettings,
    "personas": PersonasSettings,
    "privacy": PrivacySettings,
    "notifications": NotificationSettings,
    "desktop": DesktopSettings,
    "keybindings": KeybindingSettings,
}


# --- PUBLIC ---

@app.get("/health")
async def health():
    return {"status": "ok"}


_STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/settings")
async def settings_page():
    """Web settings UI (static; it calls the authenticated API with the key from its URL)."""
    return FileResponse(_STATIC_DIR / "settings.html", media_type="text/html")


# --- WEBSOCKET CHAT ---

@app.websocket("/ws/chat")
async def ws_chat(websocket: WebSocket):
    if not websocket_authorized(websocket):
        await websocket.close(code=4001, reason="Unauthorized")
        return

    await websocket.accept()
    session_id = str(uuid.uuid4())
    logger.info(f"Client connected (session: {session_id})")

    async def drain_proactive():
        """Forward proactive messages (reminders, greetings) with TTS audio attached."""
        while True:
            msg = await proactive_queue.get()
            text = msg.get("text", "")
            if text:
                audio_bytes = await synthesize_speech(text)
                if audio_bytes:
                    msg["audio"] = base64.b64encode(audio_bytes).decode()
            try:
                await websocket.send_json(msg)
            except Exception:
                # Client went away: put the message back for the next client
                proactive_queue.put_nowait(msg)
                break

    proactive_task = asyncio.create_task(drain_proactive())

    try:
        while True:
            raw = await websocket.receive_text()
            try:
                msg = json.loads(raw)
                if not isinstance(msg, dict):
                    raise ValueError
            except ValueError:
                await websocket.send_json({"error": "Invalid JSON message"})
                continue

            async for response in process_chat(
                session_id=session_id,
                user_id=str(msg.get("user_id", "")),
                user_input=str(msg.get("user_input", "")),
                system_prompt=str(msg.get("system_prompt", "")),
                persona=str(msg.get("persona", "")),
            ):
                await websocket.send_json(response)

    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error(f"WebSocket error: {e}")
    finally:
        proactive_task.cancel()
        logger.info(f"Client disconnected (session: {session_id})")


# --- VOICE WEBSOCKET ---

@app.websocket("/ws/voice")
async def ws_voice(websocket: WebSocket):
    if not websocket_authorized(websocket):
        await websocket.close(code=4001, reason="Unauthorized")
        return

    await websocket.accept()
    session_id = str(uuid.uuid4())
    logger.info(f"Voice client connected (session: {session_id})")
    try:
        await handle_voice_websocket(websocket, session_id)
    except WebSocketDisconnect:
        pass
    except Exception as e:
        logger.error(f"Voice WebSocket error: {e}")
    finally:
        logger.info(f"Voice client disconnected (session: {session_id})")


# --- BRIEFING CONFIG ---

class BriefingConfigRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    config: dict


@api.post("/briefing/config")
async def save_briefing_config(req: BriefingConfigRequest):
    async with db() as conn:
        await conn.execute("""
            INSERT INTO briefing_config (user_id, config, updated_at)
            VALUES ($1, $2, NOW())
            ON CONFLICT (user_id) DO UPDATE SET config = $2, updated_at = NOW()
        """, req.user_id, req.config)
    return {"status": "saved"}


@api.get("/briefing/config")
async def get_briefing_config(user_id: str = UserId):
    async with db() as conn:
        stored = await conn.fetchval("SELECT config FROM briefing_config WHERE user_id = $1", user_id)
    return {"config": stored or {}}


# --- USER SETTINGS ---

@api.get("/api/settings")
async def get_settings(user_id: str = UserId):
    settings = await get_user_settings(user_id)
    return {"settings": settings.model_dump()}


class UpdateCategoryRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    category: Literal[tuple(CATEGORY_MODELS)]  # type: ignore[valid-type]
    settings: dict


# Declared before /api/settings/{category} so "category" isn't captured as a path param
@api.put("/api/settings/category")
async def update_category(req: UpdateCategoryRequest):
    try:
        validated = CATEGORY_MODELS[req.category](**req.settings)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid settings data: {e}")
    if not await update_settings_category(req.user_id, req.category, validated):
        raise HTTPException(status_code=500, detail="Failed to update category")
    return {"status": "ok", "message": f"Category '{req.category}' updated successfully"}


@api.get("/api/settings/{category}")
async def get_settings_category(category: str, user_id: str = UserId):
    if category not in CATEGORY_MODELS:
        raise HTTPException(status_code=400, detail=f"Invalid category. Must be one of: {list(CATEGORY_MODELS)}")
    settings = await get_user_settings(user_id)
    return {"category": category, "settings": getattr(settings, category).model_dump()}


class UpdateSettingsRequest(BaseModel):
    user_id: str = Field(min_length=1, max_length=100)
    settings: UserSettings


@api.put("/api/settings")
async def update_settings(req: UpdateSettingsRequest):
    if not await update_user_settings(req.user_id, req.settings):
        raise HTTPException(status_code=500, detail="Failed to update settings")
    return {"status": "ok", "message": "Settings updated successfully"}


@api.post("/api/settings/reset")
async def reset_settings(user_id: str = UserId):
    if not await reset_user_settings(user_id):
        raise HTTPException(status_code=500, detail="Failed to reset settings")
    return {"status": "ok", "message": "Settings reset to defaults"}


# --- ACTION DISPATCH (keybindings) ---

class ActionRequest(BaseModel):
    action: Literal["next_page", "previous_page"]


@api.post("/api/action")
async def execute_action(req: ActionRequest):
    from tools.desktop_control import send_key_to_os
    await send_key_to_os("right" if req.action == "next_page" else "left")
    return {"status": "ok", "action": req.action}


app.include_router(api)
