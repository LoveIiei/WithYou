"""
Voice interaction handler - WebSocket endpoint for voice chat.
Handles: Audio input → STT → LLM → TTS → Audio output
"""

import base64
import binascii
import json
import logging
import re

from tools.voice_tools import transcribe_audio, synthesize_speech
from chat_handler import process_chat

logger = logging.getLogger(__name__)

# Wake word patterns (case-insensitive, allows common misheard variants)
WAKE_PATTERNS = [
    r"\bluna\b",
    r"\bloona\b",
    r"\blunah\b",
]
_WAKE_RE = re.compile("|".join(WAKE_PATTERNS), re.IGNORECASE)


def _check_wake_phrase(text: str) -> tuple[bool, str]:
    """Check if text contains the wake phrase. Returns (found, remaining_text)."""
    match = _WAKE_RE.search(text)
    if not match:
        return False, text
    # Strip the wake phrase and any leading punctuation/whitespace after it
    remaining = text[match.end():].lstrip(" ,.")
    return True, remaining


async def handle_voice_websocket(websocket, session_id: str):
    """
    Handle voice WebSocket connection.

    Protocol:
    Client → Server: {"type": "audio", "data": "<base64_audio>", "user_id": "...", "language": "en"}
    Server → Client: {"type": "transcription", "text": "..."}
    Server → Client: {"type": "emotion", "value": "happy"}
    Server → Client: {"type": "reply", "text": "..."}
    Server → Client: {"type": "audio", "data": "<base64_audio>"}
    Server → Client: {"type": "error", "message": "..."}
    """
    logger.info(f"Voice session started: {session_id}")

    try:
        while True:
            # Receive message from client
            raw = await websocket.receive_text()

            try:
                msg = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "error", "message": "Invalid JSON"})
                continue

            if not isinstance(msg, dict):
                await websocket.send_json({"type": "error", "message": "Invalid JSON"})
                continue
            msg_type = msg.get("type")

            if msg_type == "audio":
                await handle_audio_input(websocket, msg, session_id)
            elif msg_type == "text":
                # Allow text-only interaction (fallback if mic unavailable)
                await handle_text_input(websocket, msg, session_id)
            else:
                await websocket.send_json({"type": "error", "message": f"Unknown message type: {msg_type}"})

    except Exception as e:
        logger.error(f"Voice WebSocket error: {e}")
    finally:
        logger.info(f"Voice session ended: {session_id}")


async def handle_audio_input(websocket, msg: dict, session_id: str):
    """Process audio input: STT → LLM → TTS"""
    user_id = msg.get("user_id", "")
    audio_b64 = msg.get("data", "")
    language = msg.get("language", "en")
    wake_word_mode = msg.get("wake_word_mode", False)

    if not user_id:
        await websocket.send_json({"type": "error", "message": "Missing user_id"})
        return

    if not audio_b64:
        await websocket.send_json({"type": "error", "message": "Missing audio data"})
        return

    try:
        # Decode base64 audio
        try:
            audio_bytes = base64.b64decode(audio_b64, validate=True)
        except (binascii.Error, ValueError):
            await websocket.send_json({"type": "error", "message": "Invalid base64 audio"})
            return
        logger.info(f"Received {len(audio_bytes)} bytes of audio (wake_word_mode={wake_word_mode})")

        # Step 1: Transcribe audio (STT)
        await websocket.send_json({"type": "status", "message": "Transcribing..."})
        transcription = await transcribe_audio(audio_bytes, language=language)

        if not transcription:
            if wake_word_mode:
                await websocket.send_json({"type": "wake_word_rejected"})
            else:
                await websocket.send_json({"type": "error", "message": "Transcription failed"})
            return

        # Wake word check: if wake_word_mode, require the wake phrase
        if wake_word_mode:
            found, command_text = _check_wake_phrase(transcription)
            if not found:
                logger.debug(f"Wake word not found in: {transcription}")
                await websocket.send_json({"type": "wake_word_rejected"})
                return
            logger.info(f"Wake word detected. Command: '{command_text}'")
            # If only the wake phrase was spoken with no command, greet the user
            if not command_text.strip():
                transcription = "The user just called your name. Greet them briefly and ask how you can help."
            else:
                transcription = command_text

        # Send transcription to client
        await websocket.send_json({"type": "transcription", "text": transcription})
        logger.debug(f"Transcribed: {transcription}")

        # Step 2: Process with LLM
        await websocket.send_json({"type": "status", "message": "Thinking..."})

        reply_text = ""
        emotion = "neutral"

        async for response in process_chat(
            session_id=session_id,
            user_id=user_id,
            user_input=transcription,
            system_prompt=msg.get("system_prompt", ""),
            persona=msg.get("persona", ""),
        ):
            if response.get("type") == "emotion":
                emotion = response.get("value", "neutral")
                await websocket.send_json({"type": "emotion", "value": emotion})
            elif response.get("reply"):
                reply_text = response["reply"]
                await websocket.send_json({"type": "reply", "text": reply_text})
            elif response.get("status") == "processing_tool":
                await websocket.send_json({"type": "status", "message": f"Using tool: {response.get('tool')}"})
            elif response.get("error"):
                await websocket.send_json({"type": "error", "message": response["error"]})
                return

        if not reply_text:
            await websocket.send_json({"type": "error", "message": "No reply generated"})
            return

        # Step 3: Synthesize speech (TTS)
        await websocket.send_json({"type": "status", "message": "Generating speech..."})
        audio_output = await synthesize_speech(reply_text)

        if not audio_output:
            await websocket.send_json({"type": "error", "message": "Speech synthesis failed"})
            return

        # Send audio back to client (base64 encoded)
        audio_output_b64 = base64.b64encode(audio_output).decode("utf-8")
        await websocket.send_json({
            "type": "audio",
            "data": audio_output_b64,
            "format": "wav"
        })
        logger.info(f"Sent {len(audio_output)} bytes of synthesized audio")

    except Exception as e:
        logger.exception(f"Error processing audio: {e}")
        await websocket.send_json({"type": "error", "message": "Failed to process audio"})


async def handle_text_input(websocket, msg: dict, session_id: str):
    """Process text input (fallback mode without audio)"""
    user_id = msg.get("user_id", "")
    user_input = msg.get("text", "")

    if not user_id or not user_input:
        await websocket.send_json({"type": "error", "message": "Missing user_id or text"})
        return

    try:
        reply_text = ""

        async for response in process_chat(
            session_id=session_id,
            user_id=user_id,
            user_input=user_input,
            system_prompt=msg.get("system_prompt", ""),
            persona=msg.get("persona", ""),
        ):
            if response.get("type") == "emotion":
                await websocket.send_json({"type": "emotion", "value": response.get("value", "neutral")})
            elif response.get("reply"):
                reply_text = response["reply"]
                await websocket.send_json({"type": "reply", "text": reply_text})
            elif response.get("status") == "processing_tool":
                await websocket.send_json({"type": "status", "message": f"Using tool: {response.get('tool')}"})
            elif response.get("error"):
                await websocket.send_json({"type": "error", "message": response["error"]})
                return

        if not reply_text:
            await websocket.send_json({"type": "error", "message": "No reply generated"})
            return

        # Synthesize speech for text input too
        await websocket.send_json({"type": "status", "message": "Generating speech..."})
        audio_output = await synthesize_speech(reply_text)

        if audio_output:
            audio_output_b64 = base64.b64encode(audio_output).decode("utf-8")
            await websocket.send_json({
                "type": "audio",
                "data": audio_output_b64,
                "format": "wav"
            })

    except Exception as e:
        logger.exception(f"Error processing text: {e}")
        await websocket.send_json({"type": "error", "message": "Failed to process message"})
