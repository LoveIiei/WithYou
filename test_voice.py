#!/usr/bin/env python3
"""
Quick test script for voice functionality (STT + TTS).
"""

import asyncio
import sys
from pathlib import Path

# Add service directory to path
sys.path.insert(0, str(Path(__file__).parent / "service"))

from tools.voice_tools import synthesize_speech, get_available_voices


async def test_tts():
    """Test Text-to-Speech"""
    print("=" * 60)
    print("Testing Piper TTS")
    print("=" * 60)

    # Check available voices
    voices = get_available_voices()
    print(f"\nAvailable voices: {voices}")

    if not voices:
        print("\n❌ No voices found!")
        print("Download a voice model first (see VOICE_SETUP_GUIDE.md)")
        return False

    # Test synthesis
    print("\n📢 Synthesizing: 'Hello! I am your AI assistant.'")
    audio = await synthesize_speech("Hello! I am your AI assistant. How can I help you today?")

    if audio:
        output_file = Path("test_output.wav")
        with open(output_file, "wb") as f:
            f.write(audio)

        print(f"\n✅ Success! Audio saved to: {output_file}")
        print(f"   Size: {len(audio)} bytes")
        print("\nPlay with:")
        print(f"  aplay {output_file}  (Linux)")
        print(f"  afplay {output_file}  (macOS)")
        print(f"  start {output_file}  (Windows)")
        return True
    else:
        print("\n❌ Synthesis failed!")
        print("Check if Piper is installed: piper --version")
        print("See VOICE_SETUP_GUIDE.md for installation instructions")
        return False


async def test_stt():
    """Test Speech-to-Text (requires audio file)"""
    print("\n" + "=" * 60)
    print("Testing Faster Whisper STT")
    print("=" * 60)

    test_file = Path("test_output.wav")

    if not test_file.exists():
        print(f"\n⏭️  Skipping STT test (no audio file found)")
        print(f"   Run TTS test first to generate test_output.wav")
        return None

    print(f"\n🎤 Transcribing: {test_file}")

    try:
        from tools.voice_tools import transcribe_audio

        with open(test_file, "rb") as f:
            audio_data = f.read()

        text = await transcribe_audio(audio_data, language="en")

        if text:
            print(f"\n✅ Transcription: '{text}'")
            return True
        else:
            print("\n❌ Transcription failed!")
            return False

    except Exception as e:
        print(f"\n❌ Error: {e}")
        print("\nNote: First run will download Whisper model (~140MB for 'base')")
        return False


async def main():
    print("\n🎙️  Voice System Test\n")

    # Test TTS
    tts_ok = await test_tts()

    # Test STT (if TTS created audio file)
    stt_ok = await test_stt()

    # Summary
    print("\n" + "=" * 60)
    print("Summary")
    print("=" * 60)
    print(f"TTS (Piper):          {'✅ Working' if tts_ok else '❌ Failed'}")
    print(f"STT (Faster Whisper): {'✅ Working' if stt_ok else '❌ Failed' if stt_ok is False else '⏭️  Skipped'}")
    print()

    if tts_ok and stt_ok:
        print("🎉 All tests passed! Voice system ready.")
    elif tts_ok:
        print("⚠️  TTS working, but STT needs testing with real audio.")
    else:
        print("❌ Voice system not ready. Check VOICE_SETUP_GUIDE.md")


if __name__ == "__main__":
    asyncio.run(main())
