"""
Desktop automation tools for the AI Voice Assistant.
Provides music playback (mpv + yt-dlp) and application launching on the local host.
"""

import os
import json
import time
import asyncio
import logging
import subprocess
import threading
from pathlib import Path

from langchain_core.tools import tool

import config

logger = logging.getLogger(__name__)

# User-private runtime dir (0700) instead of world-writable /tmp
_RUNTIME_DIR = Path(os.getenv("XDG_RUNTIME_DIR") or f"/tmp/luna-{os.getuid()}")
_RUNTIME_DIR.mkdir(mode=0o700, exist_ok=True)
MPV_SOCKET = str(_RUNTIME_DIR / "luna_mpv.sock")


# ─── Virtual keyboard (evdev UInput) ────────────────────────────────────────

_KEY_NAMES = ["right", "left", "up", "down", "space", "enter", "escape", "page_up", "page_down"]
_uinput = None
_uinput_lock = threading.Lock()


def _send_key_blocking(key_name: str) -> None:
    global _uinput
    try:
        from evdev import UInput, ecodes
    except ImportError:
        logger.error("evdev not installed — cannot send key")
        return

    key_map = {
        "right": ecodes.KEY_RIGHT, "left": ecodes.KEY_LEFT, "up": ecodes.KEY_UP,
        "down": ecodes.KEY_DOWN, "space": ecodes.KEY_SPACE, "enter": ecodes.KEY_ENTER,
        "escape": ecodes.KEY_ESC, "page_up": ecodes.KEY_PAGEUP, "page_down": ecodes.KEY_PAGEDOWN,
    }
    code = key_map.get(key_name.lower())
    if code is None:
        logger.warning(f"send_key: unknown key '{key_name}'")
        return
    with _uinput_lock:
        try:
            if _uinput is None:
                # Creating a UInput device is slow; keep one for the process lifetime.
                _uinput = UInput({ecodes.EV_KEY: list(key_map.values())}, name="luna-virtual-keyboard")
                time.sleep(0.1)  # give the compositor a moment to register the device
            _uinput.write(ecodes.EV_KEY, code, 1)
            _uinput.write(ecodes.EV_KEY, code, 0)
            _uinput.syn()
        except Exception as e:
            logger.error(f"send_key error: {e}")
            _uinput = None


async def send_key_to_os(key_name: str) -> None:
    """Emit a single key press+release globally (not window-specific)."""
    await asyncio.to_thread(_send_key_blocking, key_name)


LOCAL_MUSIC_EXTENSIONS = {".mp3", ".flac", ".opus", ".ogg", ".wav", ".m4a", ".aac", ".wma"}


class MusicController:
    """Controls an mpv instance via IPC socket for music playback."""

    INDEX_TTL_SECONDS = 600

    def __init__(self, socket_path: str = MPV_SOCKET):
        self.socket_path = socket_path
        self._process: asyncio.subprocess.Process | None = None
        self._index: list[Path] = []
        self._index_built_at = 0.0

    async def _send_command(self, *args) -> str | None:
        """Send a JSON IPC command to the running mpv instance."""
        cmd = json.dumps({"command": list(args)}) + "\n"
        try:
            reader, writer = await asyncio.open_unix_connection(self.socket_path)
            writer.write(cmd.encode())
            await writer.drain()
            data = await asyncio.wait_for(reader.readline(), timeout=5.0)
            writer.close()
            await writer.wait_closed()
            return data.decode().strip() if data else None
        except (ConnectionRefusedError, FileNotFoundError):
            return None
        except Exception as e:
            logger.error(f"mpv IPC error: {e}")
            return None

    async def _ensure_mpv(self):
        """Spawn mpv in idle mode if it isn't already running."""
        if await self._send_command("get_property", "pid") is not None:
            return

        # Clean up stale socket
        try:
            os.unlink(self.socket_path)
        except FileNotFoundError:
            pass

        self._process = await asyncio.create_subprocess_exec(
            "mpv",
            "--idle=yes",
            "--no-video",
            "--no-terminal",
            f"--input-ipc-server={self.socket_path}",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )

        # Wait for socket to appear
        for _ in range(20):
            await asyncio.sleep(0.25)
            if os.path.exists(self.socket_path):
                break

    @staticmethod
    def _scan_music_dirs() -> list[Path]:
        files = []
        for music_dir in config.MUSIC_DIRS:
            if music_dir.is_dir():
                files.extend(
                    f for f in music_dir.rglob("*") if f.suffix.lower() in LOCAL_MUSIC_EXTENSIONS
                )
        return sorted(files)

    async def _find_local_files(self, query: str) -> list[str]:
        """Search the (cached) local music index for files matching the query."""
        if time.monotonic() - self._index_built_at > self.INDEX_TTL_SECONDS:
            self._index = await asyncio.to_thread(self._scan_music_dirs)
            self._index_built_at = time.monotonic()
        query_lower = query.lower()
        return [str(f) for f in self._index if query_lower in f.stem.lower()]

    async def play(self, query: str, local_only: bool = False) -> str:
        """Play music by query. Searches local files first, falls back to yt-dlp unless local_only."""
        await self._ensure_mpv()

        # Try local files first
        local_matches = await self._find_local_files(query)
        if local_matches:
            path = local_matches[0]
            await self._send_command("loadfile", path, "replace")
            return f"Playing local file: {Path(path).name}"

        if local_only:
            return f"No local music found matching '{query}'."

        # Fetch stream URL via yt-dlp
        try:
            proc = await asyncio.create_subprocess_exec(
                "yt-dlp",
                "--no-playlist",
                "-f", "bestaudio",
                "--get-url",
                "--",
                f"ytsearch1:{query}",
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout=30.0)

            if proc.returncode != 0:
                err = stderr.decode().strip()
                logger.error(f"yt-dlp error: {err}")
                return f"Could not find a stream for '{query}'."

            stream_url = stdout.decode().strip().split("\n")[0]
            if not stream_url:
                return f"No stream URL returned for '{query}'."

            await self._send_command("loadfile", stream_url, "replace")
            return f"Playing from YouTube: {query}"

        except asyncio.TimeoutError:
            return "yt-dlp search timed out. Try a more specific query."
        except Exception as e:
            logger.error(f"yt-dlp error: {e}")
            return f"Failed to play '{query}'."

    async def pause(self) -> str:
        resp = await self._send_command("set_property", "pause", True)
        return "Paused." if resp is not None else "No mpv instance running."

    async def resume(self) -> str:
        resp = await self._send_command("set_property", "pause", False)
        return "Resumed." if resp is not None else "No mpv instance running."

    async def toggle_pause(self) -> str:
        resp = await self._send_command("cycle", "pause")
        return "Toggled pause." if resp is not None else "No mpv instance running."

    async def next_track(self) -> str:
        resp = await self._send_command("playlist-next")
        return "Skipped to next track." if resp is not None else "No mpv instance running or no next track."

    async def stop(self) -> str:
        resp = await self._send_command("stop")
        return "Stopped playback." if resp is not None else "No mpv instance running."

    async def set_volume(self, volume: int) -> str:
        vol = max(0, min(150, volume))
        resp = await self._send_command("set_property", "volume", vol)
        return f"Volume set to {vol}." if resp is not None else "No mpv instance running."

    async def shuffle(self) -> str:
        resp = await self._send_command("playlist-shuffle")
        return "Playlist shuffled." if resp is not None else "No mpv instance running."


# Singleton instance
music = MusicController()


# ─── App Launcher ────────────────────────────────────────────────────────────

APP_MAP: dict[str, list[str]] = {
    "terminal":   ["kitty"],
    "browser":    ["firefox"],
    "discord":    ["vesktop"],
    "files":      ["dolphin"],
    "editor":     ["code"],       # VS Code
    "spotify":    ["spotify"],
}


class AppLauncher:
    """Launch desktop applications by friendly name."""

    def __init__(self, app_map: dict[str, list[str]] | None = None):
        self.app_map = app_map or APP_MAP

    async def launch(self, name: str) -> str:
        key = name.lower().strip()
        cmd = self.app_map.get(key)

        if cmd is None:
            available = ", ".join(sorted(self.app_map))
            return f"Unknown app '{name}'. Available: {available}"

        try:
            _spawn_detached(cmd)
            return f"Launched {key} ({cmd[0]})."
        except FileNotFoundError:
            return f"Command '{cmd[0]}' not found. Is it installed?"
        except Exception as e:
            logger.error(f"AppLauncher error: {e}")
            return f"Failed to launch {key}."


launcher = AppLauncher()


# ─── Website Launcher ───────────────────────────────────────────────────────

# Common site shortcuts so the user can say "open YouTube" without a full URL
SITE_SHORTCUTS: dict[str, str] = {
    "youtube":    "https://www.youtube.com",
    "bilibili":   "https://www.bilibili.com",
    "github":     "https://github.com",
    "reddit":     "https://www.reddit.com",
    "twitter":    "https://x.com",
    "x":          "https://x.com",
    "gmail":      "https://mail.google.com",
    "google":     "https://www.google.com",
    "chatgpt":    "https://chatgpt.com",
    "netflix":    "https://www.netflix.com",
    "twitch":     "https://www.twitch.tv",
    "wikipedia":  "https://www.wikipedia.org",
}


def _spawn_detached(cmd: list[str]) -> None:
    subprocess.Popen(
        cmd, start_new_session=True, stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


async def open_url_in_browser(url: str) -> str:
    """Open an http(s) URL in Firefox."""
    if not url.startswith(("http://", "https://")) or any(c.isspace() for c in url):
        return "Only http(s) URLs can be opened."
    try:
        _spawn_detached(["firefox", url])
        return f"Opened {url} in Firefox."
    except FileNotFoundError:
        return "Firefox not found. Is it installed?"
    except Exception as e:
        logger.error(f"open_url_in_browser error: {e}")
        return "Failed to open URL."


# ─── LangChain Tool Wrappers ────────────────────────────────────────────────

@tool
async def play_music(query: str, local_only: bool = False) -> str:
    """Play music by search query. Searches local files first, then YouTube.
    Set local_only=True to only search local music files.
    Use this when the user asks to play a song, artist, or album."""
    return await music.play(query, local_only=local_only)


@tool
async def music_control(action: str, volume: int = -1) -> str:
    """Control music playback. Actions: 'pause', 'resume', 'toggle', 'next', 'stop', 'shuffle'.
    For 'volume', also pass a volume level (0-150).
    Use this when the user asks to pause, skip, stop, or adjust music."""
    action = action.lower().strip()
    if action == "pause":
        return await music.pause()
    elif action == "resume":
        return await music.resume()
    elif action == "toggle":
        return await music.toggle_pause()
    elif action == "next":
        return await music.next_track()
    elif action == "stop":
        return await music.stop()
    elif action == "shuffle":
        return await music.shuffle()
    elif action == "volume":
        if volume < 0:
            return "Please specify a volume level (0-150)."
        return await music.set_volume(volume)
    else:
        return f"Unknown action '{action}'. Use: pause, resume, toggle, next, stop, shuffle, volume."


@tool
async def launch_app(name: str) -> str:
    """Launch a desktop application by name. Available apps: terminal (kitty),
    browser (firefox), discord (vesktop), files (dolphin), editor (VS Code), spotify.
    Use this when the user asks to open an application."""
    return await launcher.launch(name)


@tool
async def open_website(site: str) -> str:
    """Open a website in Firefox. Accepts a site name (youtube, bilibili, github,
    reddit, twitter, gmail, google, chatgpt, netflix, twitch, wikipedia) or a full URL.
    Use this when the user wants to visit a website, watch videos, or browse a specific site."""
    key = site.lower().strip().rstrip("/")
    # Check shortcuts first
    url = SITE_SHORTCUTS.get(key)
    if url:
        return await open_url_in_browser(url)
    # If it looks like a URL, use it directly
    if key.startswith("http://") or key.startswith("https://"):
        return await open_url_in_browser(site.strip())
    # Try adding https:// if it looks like a domain
    if "." in key:
        return await open_url_in_browser(f"https://{site.strip()}")
    # Unknown site name
    available = ", ".join(sorted(SITE_SHORTCUTS))
    return f"Unknown site '{site}'. Known shortcuts: {available}. You can also pass a full URL."


DESKTOP_TOOLS = [play_music, music_control, launch_app, open_website]
