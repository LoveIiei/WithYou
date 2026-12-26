"""
Discord bot interface for the AI assistant.
Runs inside the main asyncio loop alongside FastAPI + schedulers.
Provides text chat via messages and voice input/output via py-cord sinks.
"""

import os
import re
import asyncio
import logging
import tempfile
import time
from pathlib import Path

import discord
from discord.ext import commands

import config

logger = logging.getLogger(__name__)

# Load opus library for voice receive (py-cord doesn't auto-detect on all systems)
if not discord.opus.is_loaded():
    try:
        discord.opus.load_opus("libopus.so.0")
        logger.info("Loaded opus library for voice support")
    except Exception as e:
        logger.warning(f"Failed to load opus: {e} — voice receive may not work")

COMMAND_PREFIX = config.DISCORD_PREFIX


def is_allowed(user_id: int) -> bool:
    """Only explicitly allow-listed Discord users may use the assistant (and its desktop tools)."""
    return user_id in config.DISCORD_ALLOWED_USER_IDS

# Wake phrase patterns (reused from voice_handler.py)
WAKE_PATTERNS = [
    r"\bluna\b",
    r"\bloona\b",
    r"\bhey\s+luna\b",
    r"\bhey\s+loona\b",
    r"\bhay\s+luna\b",
    r"\bhi\s+luna\b",
]
_WAKE_RE = re.compile("|".join(WAKE_PATTERNS), re.IGNORECASE)

# Rate limit: minimum seconds between voice responses
VOICE_COOLDOWN_SECONDS = float(os.getenv("DISCORD_VOICE_COOLDOWN", "10"))

# How long to record before processing (seconds)
RECORD_DURATION = float(os.getenv("DISCORD_RECORD_DURATION", "5"))

# Default persona for Discord interactions
DISCORD_PERSONA = os.getenv("DISCORD_PERSONA", "")

# Default user ID prefix for Discord users
DISCORD_USER_PREFIX = "discord"


def _check_wake_phrase(text: str) -> tuple[bool, str]:
    """Check if text contains the wake phrase. Returns (found, remaining_text)."""
    match = _WAKE_RE.search(text)
    if not match:
        return False, text
    # Strip the wake phrase and any leading punctuation/whitespace after it
    remaining = text[match.end():].lstrip(" ,.")
    return True, remaining


def _make_bot() -> commands.Bot:
    intents = discord.Intents.default()
    intents.message_content = True
    intents.voice_states = True

    bot = commands.Bot(command_prefix=COMMAND_PREFIX, intents=intents)

    @bot.check
    async def _only_allowed(ctx: commands.Context) -> bool:
        return is_allowed(ctx.author.id)

    # Track active voice listen loops and cooldowns per guild
    bot._voice_listen_tasks: dict[int, asyncio.Task] = {}
    bot._last_voice_response: dict[int, float] = {}

    @bot.event
    async def on_ready():
        logger.info(f"Discord bot connected as {bot.user} (id={bot.user.id})")
        if not config.DISCORD_ALLOWED_USER_IDS:
            logger.warning("DISCORD_ALLOWED_USER_IDS is empty — the bot will ignore everyone")

    @bot.event
    async def on_command_error(ctx: commands.Context, error: Exception):
        if isinstance(error, (commands.CheckFailure, commands.CommandNotFound)):
            return  # silently ignore non-allowed users / unknown commands
        logger.error(f"Discord command error: {error}")

    # ------ Text Chat ------

    @bot.event
    async def on_message(message: discord.Message):
        if message.author == bot.user or message.author.bot or not is_allowed(message.author.id):
            return

        # Check if bot is mentioned or if it's a DM
        is_mentioned = bot.user.mentioned_in(message)
        is_dm = isinstance(message.channel, discord.DMChannel)

        if is_mentioned or is_dm:
            await _handle_text_chat(message, is_dm)

        # Always process commands (e.g. !join, !leave)
        await bot.process_commands(message)

    # ------ Voice Commands ------

    @bot.command()
    async def join(ctx: commands.Context):
        """Join the caller's current voice channel and start listening."""
        if ctx.author.voice is None or ctx.author.voice.channel is None:
            await ctx.send("You need to be in a voice channel first.")
            return

        channel = ctx.author.voice.channel
        guild_id = ctx.guild.id

        if ctx.voice_client is not None:
            await ctx.voice_client.move_to(channel)
        else:
            await channel.connect()

        await ctx.send(f"Joined **{channel.name}**. Say my name to talk to me!")

        # Start the voice listen loop
        _start_voice_listen(bot, ctx.guild, ctx.channel)

    @bot.command()
    async def leave(ctx: commands.Context):
        """Disconnect from voice and stop listening."""
        if ctx.voice_client is None:
            await ctx.send("I'm not in a voice channel.")
            return

        guild_id = ctx.guild.id

        # Stop listen loop
        _stop_voice_listen(bot, guild_id)

        await ctx.voice_client.disconnect()
        await ctx.send("Disconnected.")

    return bot


# ── Text Chat Handler ────────────────────────────────────────────────────────


async def _handle_text_chat(message: discord.Message, is_dm: bool):
    """Process a text message (mention or DM) through the LLM pipeline."""
    from chat_handler import process_chat

    # Strip the @mention from the message content
    text = message.content
    if not is_dm and bot.user:
        text = text.replace(f"<@{bot.user.id}>", "").strip()

    if not text:
        return

    session_id = f"discord_{message.channel.id}"
    user_id = f"{DISCORD_USER_PREFIX}_{message.author.id}"

    async with message.channel.typing():
        reply_text = ""
        async for response in process_chat(
            session_id=session_id,
            user_id=user_id,
            user_input=text,
            persona=DISCORD_PERSONA,
        ):
            if response.get("reply"):
                reply_text = response["reply"]

    if reply_text:
        # Discord has a 2000 char limit
        if len(reply_text) > 2000:
            # Split into chunks
            for i in range(0, len(reply_text), 2000):
                await message.reply(reply_text[i : i + 2000])
        else:
            await message.reply(reply_text)


# ── Voice Listen Loop ────────────────────────────────────────────────────────


def _start_voice_listen(bot_instance: commands.Bot, guild: discord.Guild, text_channel: discord.TextChannel):
    """Start the continuous voice listen loop for a guild."""
    guild_id = guild.id

    # Cancel existing loop if any
    _stop_voice_listen(bot_instance, guild_id)

    task = asyncio.create_task(
        _voice_listen_loop(bot_instance, guild, text_channel),
        name=f"voice-listen-{guild_id}",
    )
    bot_instance._voice_listen_tasks[guild_id] = task
    logger.info(f"Started voice listen loop for guild {guild_id}")


def _stop_voice_listen(bot_instance: commands.Bot, guild_id: int):
    """Stop the voice listen loop for a guild."""
    task = bot_instance._voice_listen_tasks.pop(guild_id, None)
    if task and not task.done():
        task.cancel()
        logger.info(f"Stopped voice listen loop for guild {guild_id}")


async def _voice_listen_loop(bot_instance: commands.Bot, guild: discord.Guild, text_channel: discord.TextChannel):
    """Continuous listen loop: record → STT → wake word check → LLM → TTS → play."""
    guild_id = guild.id
    logger.info(f"Voice listen loop started for guild {guild_id}")

    try:
        while True:
            vc = guild.voice_client
            if vc is None or not vc.is_connected():
                logger.info(f"Voice client disconnected, stopping listen loop for guild {guild_id}")
                break

            # Don't record while we're playing audio back
            if vc.is_playing():
                await asyncio.sleep(0.5)
                continue

            # Record audio from all users in the channel
            try:
                sink = discord.sinks.WaveSink()
                vc.start_recording(sink, _on_recording_done, text_channel, bot_instance)
            except Exception as e:
                logger.error(f"Failed to start recording: {e}")
                await asyncio.sleep(2)
                continue

            # Let it record for RECORD_DURATION seconds
            await asyncio.sleep(RECORD_DURATION)

            # Stop recording (triggers the callback)
            try:
                if vc.is_connected() and vc.recording:
                    vc.stop_recording()
            except Exception as e:
                logger.debug(f"Error stopping recording: {e}")

            # Brief pause to avoid overlap
            await asyncio.sleep(0.5)

    except asyncio.CancelledError:
        logger.info(f"Voice listen loop cancelled for guild {guild_id}")
    except Exception as e:
        logger.error(f"Voice listen loop error for guild {guild_id}: {e}")
    finally:
        bot_instance._voice_listen_tasks.pop(guild_id, None)
        logger.info(f"Voice listen loop ended for guild {guild_id}")


async def _on_recording_done(sink: discord.sinks.WaveSink, channel: discord.TextChannel, bot_instance: commands.Bot, *args):
    """Called when recording stops. Process each user's audio for wake word."""
    from tools.voice_tools import transcribe_audio, synthesize_speech
    from chat_handler import process_chat

    guild_id = channel.guild.id
    vc = channel.guild.voice_client

    if vc is None or not vc.is_connected():
        return

    for user_id, audio in sink.audio_data.items():
        if not is_allowed(int(user_id)):
            continue  # never transcribe or act on non-allow-listed speakers
        try:
            audio.file.seek(0)
            audio_bytes = audio.file.read()

            # Skip very short audio (likely silence/noise)
            if len(audio_bytes) < 5000:
                continue

            # Rate limit check
            now = time.time()
            last = bot_instance._last_voice_response.get(guild_id, 0)
            if now - last < VOICE_COOLDOWN_SECONDS:
                continue

            # STT
            transcription = await transcribe_audio(audio_bytes)
            if not transcription or len(transcription.strip()) < 2:
                continue

            logger.info(f"Discord voice STT (user {user_id}): {transcription}")

            # Wake word check
            found, command_text = _check_wake_phrase(transcription)
            if not found:
                continue

            logger.info(f"Wake word detected from user {user_id}. Command: '{command_text}'")

            # If only the wake phrase with no command, greet
            if not command_text.strip():
                command_text = "The user just called your name. Greet them briefly and ask how you can help."

            # Don't respond while playing
            if vc.is_playing():
                continue

            # Update cooldown
            bot_instance._last_voice_response[guild_id] = time.time()

            # Process through LLM
            session_id = f"discord_voice_{guild_id}"
            discord_user_id = f"{DISCORD_USER_PREFIX}_{user_id}"

            reply_text = ""
            async for response in process_chat(
                session_id=session_id,
                user_id=discord_user_id,
                user_input=command_text,
                persona=DISCORD_PERSONA,
            ):
                if response.get("reply"):
                    reply_text = response["reply"]

            if not reply_text:
                continue

            logger.info(f"Discord voice reply: {reply_text[:100]}")

            # TTS → play in voice channel
            audio_output = await synthesize_speech(reply_text)
            if audio_output and vc.is_connected():
                await _play_wav_in_vc(vc, audio_output)

        except Exception as e:
            logger.error(f"Error processing voice for user {user_id}: {e}")


async def _play_wav_in_vc(voice_client: discord.VoiceClient, wav_bytes: bytes):
    """Write WAV bytes to a temp file and play via FFmpeg in the voice channel."""
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as f:
        f.write(wav_bytes)
        tmp_path = f.name

    def _after(error):
        try:
            os.unlink(tmp_path)
        except OSError:
            pass
        if error:
            logger.error(f"Error playing TTS audio: {error}")

    play_tts(voice_client, tmp_path, after=_after)


# ── TTS audio helper ─────────────────────────────────────────────────────────

def play_tts(voice_client: discord.VoiceClient, source: str | Path, *, after=None):
    """
    Play a TTS audio file (or named pipe / fifo) through the voice client.

    ``source`` can be:
      - A path to a wav/opus/mp3 file produced by your TTS engine.
      - A path to a FIFO / named pipe that your TTS streams PCM into.
      - ``"pipe:0"`` to read raw PCM from stdin (useful with subprocess pipes).

    The audio is decoded by FFmpeg so any format FFmpeg supports will work.

    Example usage from chat handler:
        vc = bot.voice_clients[0]          # or look up by guild
        play_tts(vc, "/tmp/tts_output.wav")
    """
    if voice_client is None or not voice_client.is_connected():
        logger.warning("play_tts called but voice client is not connected")
        return

    if voice_client.is_playing():
        voice_client.stop()

    audio = discord.FFmpegPCMAudio(
        str(source),
        # If source is raw PCM (s16le, 48kHz, mono) from a pipe, uncomment:
        # before_options="-f s16le -ar 48000 -ac 1",
    )
    voice_client.play(audio, after=after)


def play_tts_stream(voice_client: discord.VoiceClient, pipe_fd, *, sample_rate: int = 24000, channels: int = 1, after=None):
    """
    Play raw PCM audio piped from a TTS subprocess.

    ``pipe_fd`` is a file-like object or file descriptor (e.g. proc.stdout).
    Assumes signed 16-bit little-endian PCM at the given sample_rate.

    Example:
        proc = await asyncio.create_subprocess_exec(
            "tts-engine", "--text", text,
            stdout=asyncio.subprocess.PIPE,
        )
        play_tts_stream(vc, proc.stdout, sample_rate=24000)
    """
    if voice_client is None or not voice_client.is_connected():
        logger.warning("play_tts_stream called but voice client is not connected")
        return

    if voice_client.is_playing():
        voice_client.stop()

    audio = discord.FFmpegPCMAudio(
        pipe_fd,
        pipe=True,
        before_options=f"-f s16le -ar {sample_rate} -ac {channels}",
    )
    voice_client.play(audio, after=after)


# ── Lifecycle ─────────────────────────────────────────────────────────────────

# Singleton so other modules can import it (e.g. chat_handler for voice)
bot: commands.Bot = _make_bot()


async def start_discord_bot(token: str) -> asyncio.Task:
    """
    Start the Discord bot as a background Task in the running event loop.
    Returns the Task so the caller can cancel / await it.
    """
    task = asyncio.create_task(bot.start(token), name="discord-bot")
    logger.info("Discord bot task created")
    return task
