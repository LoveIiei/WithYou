#!/usr/bin/env python3
"""
Download Piper TTS voice models into ./models (or PIPER_MODELS_DIR).
"""

import argparse
import os
import sys
import urllib.request
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent
VOICES_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/v1.0.0"
DEFAULT_VOICE = "en_US-amy-medium"

AVAILABLE_VOICES = {
    "en_US-lessac-medium": "en/en_US/lessac/medium",
    "en_US-lessac-high": "en/en_US/lessac/high",
    "en_US-amy-medium": "en/en_US/amy/medium",
    "en_US-ryan-medium": "en/en_US/ryan/medium",
    "en_US-libritts-high": "en/en_US/libritts/high",
    "en_GB-alba-medium": "en/en_GB/alba/medium",
    "en_GB-northern_english_male-medium": "en/en_GB/northern_english_male/medium",
}


def _load_dotenv(env_path: Path) -> None:
    """Load key=value pairs from .env without requiring third-party packages."""
    try:
        from dotenv import load_dotenv
        load_dotenv(env_path)
        return
    except ImportError:
        pass

    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


def download_voice(voice_name: str, models_dir: Path) -> bool:
    """Download a Piper voice model (.onnx and .onnx.json)."""
    if voice_name not in AVAILABLE_VOICES:
        print(f"Unknown voice: {voice_name}", file=sys.stderr)
        print(f"Available: {', '.join(AVAILABLE_VOICES.keys())}", file=sys.stderr)
        return False

    voice_path = AVAILABLE_VOICES[voice_name]
    models_dir.mkdir(parents=True, exist_ok=True)

    for ext in (".onnx", ".onnx.json"):
        filename = f"{voice_name}{ext}"
        url = f"{VOICES_BASE_URL}/{voice_path}/{filename}"
        output_path = models_dir / filename

        if output_path.exists():
            print(f"Already exists: {output_path}")
            continue

        print(f"Downloading: {url}")
        print(f"  -> {output_path}")

        try:
            urllib.request.urlretrieve(url, output_path)
            print(f"Downloaded: {filename}")
        except Exception as e:
            print(f"Failed to download {filename}: {e}", file=sys.stderr)
            return False

    print(f"\nVoice '{voice_name}' is ready in {models_dir}")
    return True


def main() -> None:
    _load_dotenv(PROJECT_ROOT / ".env")

    default_voice = os.getenv("PIPER_VOICE", DEFAULT_VOICE)
    default_models_dir = Path(os.getenv("PIPER_MODELS_DIR", str(PROJECT_ROOT / "models"))).expanduser()

    parser = argparse.ArgumentParser(
        description="Download Piper TTS voice models for the AI Desktop Companion."
    )
    parser.add_argument(
        "voice",
        nargs="?",
        default=default_voice,
        help=f"Voice name to download (default: {default_voice}, or PIPER_VOICE from .env)",
    )
    parser.add_argument(
        "--models-dir",
        type=Path,
        default=default_models_dir,
        help=f"Directory to store voice files (default: {default_models_dir})",
    )
    parser.add_argument(
        "-l",
        "--list",
        action="store_true",
        help="List available voices and exit",
    )
    args = parser.parse_args()

    if args.list:
        print("Available voices:")
        for voice in AVAILABLE_VOICES:
            marker = " (default)" if voice == default_voice else ""
            print(f"  - {voice}{marker}")
        print(f"\nTarget directory: {args.models_dir}")
        sys.exit(0)

    success = download_voice(args.voice, args.models_dir)
    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()
