"""
Voice: Speech-to-Text (Faster Whisper) and Text-to-Speech (Piper).

Both engines are CPU/GPU-bound and synchronous, so every call runs in a worker thread
(asyncio.to_thread) — otherwise a single voice turn would freeze the whole server.
"""

import asyncio
import io
import logging
import threading
import wave
from typing import Optional

import config

logger = logging.getLogger(__name__)

_whisper_model = None
_piper_voice = None
# One inference at a time per engine (models are not safe for concurrent use and share the GPU)
_whisper_lock = threading.Lock()
_piper_lock = threading.Lock()


def _get_whisper_model():
    global _whisper_model
    if _whisper_model is None:
        from faster_whisper import WhisperModel
        logger.info(f"Loading Faster Whisper model: {config.WHISPER_MODEL_SIZE} on {config.WHISPER_DEVICE}")
        _whisper_model = WhisperModel(
            config.WHISPER_MODEL_SIZE,
            device=config.WHISPER_DEVICE,
            compute_type=config.WHISPER_COMPUTE_TYPE,
        )
        logger.info("Faster Whisper model loaded")
    return _whisper_model


def _get_piper_voice():
    global _piper_voice
    if _piper_voice is None:
        from piper import PiperVoice
        model_path = config.PIPER_MODELS_DIR / f"{config.PIPER_VOICE}.onnx"
        config_path = config.PIPER_MODELS_DIR / f"{config.PIPER_VOICE}.onnx.json"
        for path in (model_path, config_path):
            if not path.exists():
                raise FileNotFoundError(
                    f"Voice file not found: {path}\n"
                    f"Download with: python download_voice.py {config.PIPER_VOICE}"
                )
        logger.info(f"Loading Piper TTS voice from: {model_path}")
        _piper_voice = PiperVoice.load(str(model_path), str(config_path))
        logger.info("Piper TTS loaded")
    return _piper_voice


def _transcribe_blocking(audio_data: bytes, language: str) -> str:
    with _whisper_lock:
        model = _get_whisper_model()
        segments, info = model.transcribe(
            io.BytesIO(audio_data),
            language=language,
            vad_filter=False,  # kept off as before; True skips silence (faster) but may clip short clips
            beam_size=5,
        )
        # segments is a lazy generator — consume it while holding the lock / inside the thread
        text = " ".join(segment.text.strip() for segment in segments).strip()
    logger.info(f"Transcribed {info.duration:.2f}s of audio ({info.language})")
    return text


def _synthesize_blocking(text: str) -> bytes:
    with _piper_lock:
        voice = _get_piper_voice()
        wav_io = io.BytesIO()
        with wave.open(wav_io, "wb") as wav_file:
            voice.synthesize_wav(text, wav_file)
    return wav_io.getvalue()


async def transcribe_audio(audio_data: bytes, language: str = "en") -> Optional[str]:
    """Transcribe audio (WAV or any format ffmpeg/PyAV can decode). Returns None on failure."""
    try:
        return await asyncio.to_thread(_transcribe_blocking, audio_data, language)
    except Exception as e:
        logger.error(f"Transcription failed: {e}")
        return None


async def synthesize_speech(text: str) -> Optional[bytes]:
    """Synthesize speech to WAV bytes. Returns None on failure."""
    try:
        wav = await asyncio.to_thread(_synthesize_blocking, text)
        logger.debug(f"Synthesized {len(wav)} bytes of audio")
        return wav
    except Exception as e:
        logger.exception(f"Speech synthesis failed: {e}")
        return None


async def warmup() -> None:
    """Load both models in the background at startup so the first voice turn isn't slow."""
    for loader, name in ((_get_whisper_model, "Whisper"), (_get_piper_voice, "Piper")):
        try:
            await asyncio.to_thread(loader)
        except Exception as e:
            logger.warning(f"{name} warmup failed (voice will retry on first use): {e}")


def get_available_voices() -> list[str]:
    """Common Piper voice names (download with download_voice.py)."""
    return [
        "en_US-lessac-medium",
        "en_US-lessac-high",
        "en_US-amy-medium",
        "en_US-ryan-medium",
        "en_US-libritts-high",
        "en_GB-alba-medium",
        "en_GB-northern_english_male-medium",
    ]
