# AI Desktop Companion

A local AI companion ("Luna") with a Live2D Godot frontend, voice interaction, persistent memory and desktop automation. Built with FastAPI, Google Gemini and PostgreSQL + pgvector.

## Demo
[![Watch the demo](https://img.youtube.com/vi/SMygOGuIyXI/maxresdefault.jpg)](https://www.youtube.com/watch?v=SMygOGuIyXI)

## Features

- **Chat over WebSocket** with multi-step tool calling and emotion tags for the avatar
- **Persistent memory (RAG)** — facts are extracted from conversation, de-duplicated and retrieved via pgvector (768-dim Gemini embeddings, HNSW index)
- **Content folder** — drop `.txt/.md/.pdf/.json/.png/.jpg` files into `~/luna_data` and they become searchable memory
- **Voice** — Faster-Whisper speech-to-text, Piper text-to-speech, wake word "Luna"
- **Desktop control** — music via mpv/yt-dlp, app launcher, open websites, page-turn hotkeys
- **Tools** — weather, time, web/news search, stocks, calculator, Wikipedia, unit & currency conversion, URL summaries, reminders, daily briefing
- **Discord bot** (optional) — text and voice, restricted to an allow-list of user IDs

## Architecture

```
Godot frontend ──ws──▶ Python service (127.0.0.1:5000) ──▶ PostgreSQL + pgvector (Docker, 127.0.0.1:5432)
                          ├── Gemini (chat, embeddings)
                          ├── Faster-Whisper / Piper (voice)
                          ├── Desktop tools (mpv, subprocess, evdev)
                          └── Background: reminders, content watcher, startup greeting
```

The service runs on bare metal (not in Docker) so it can reach the display, audio and local processes.

## Quick start

Requires Python 3.13, [uv](https://docs.astral.sh/uv/), Docker, `mpv` and `yt-dlp`.

```bash
cp .env_template .env        # fill in GOOGLE_API_KEY, API_SECRET_KEY, DB credentials
docker compose up -d         # PostgreSQL + pgvector
uv sync                      # install dependencies into .venv
python download_voice.py     # Piper voice model (first run only)
cd service && ../.venv/bin/python main.py
```

The schema in `init_db.sql` is applied automatically at startup.

**Upgrading an existing database** from 3072-dim embeddings:

```bash
.venv/bin/python migrations/002_embeddings_768.py --dry-run
.venv/bin/python migrations/002_embeddings_768.py            # add --drop-legacy-tables to remove old feature tables
```

## Security model

- The server binds to `127.0.0.1` by default. Set `HOST=0.0.0.0` only if you need LAN access.
- Every endpoint except `/health` and the static `/settings` page requires `API_SECRET_KEY`, sent as the `X-API-Key` header (or `?api_key=` for older clients; it is redacted from logs). The service refuses to start without a key of at least 16 characters.
- URLs fetched on the LLM's behalf (`summarize_url`) must resolve to public addresses, so the assistant cannot be steered into your LAN.
- The Discord bot ignores everyone not listed in `DISCORD_ALLOWED_USER_IDS`.
- Secrets live only in `.env`, which is git-ignored. Never put real values in `.env_template` or test files.

## WebSocket protocol

`ws://127.0.0.1:5000/ws/chat` (auth header `X-API-Key: <API_SECRET_KEY>`)

Request:
```json
{"user_id": "godot_user", "user_input": "What's the weather like?", "persona": "GIRLFRIEND", "system_prompt": ""}
```

Responses, in order:
```json
{"status": "processing_tool", "tool": "get_weather"}
{"type": "emotion", "value": "happy"}
{"reply": "It's sunny and 22°C, babe.", "memories_used": 2}
```
or `{"error": "..."}`. Unsolicited messages (reminders, greetings) arrive as `{"type": "proactive", "text": "...", "audio": "<base64 wav>"}`.

`/ws/voice` accepts `{"type": "audio", "data": "<base64 wav>", "user_id": "...", "wake_word_mode": false}` and replies with `transcription`, `emotion`, `reply` and `audio` frames.

## REST endpoints

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Health check (no auth) |
| GET | `/settings` | Web settings UI (no auth; pass `?api_key=`) |
| GET/PUT | `/api/settings` | All user settings |
| GET | `/api/settings/{category}` | One settings category |
| PUT | `/api/settings/category` | Update one category |
| POST | `/api/settings/reset` | Reset to defaults |
| GET/POST | `/briefing/config` | Daily briefing preferences |
| POST | `/api/action` | Hotkey actions: `next_page`, `previous_page` |

## Project structure

```
service/
├── main.py              # entry point: server + background tasks
├── config.py            # all environment variables, validated at startup
├── http_endpoints.py    # FastAPI routes and WebSockets
├── security.py          # API-key auth, log redaction, SSRF-safe fetch
├── chat_handler.py      # LLM + tool loop, sessions, rate limiting
├── llm.py               # shared Gemini chat/embedding clients
├── memory.py            # pgvector memory: extract, dedupe, retrieve
├── database.py          # asyncpg pool + schema bootstrap
├── content_watcher.py   # ~/luna_data → memory
├── schedulers.py        # reminders, usage tracking, startup greeting
├── voice_handler.py     # /ws/voice protocol
├── settings.py          # settings models + storage
├── social/discord_bot.py
└── tools/               # general.py, desktop_control.py, voice_tools.py
migrations/              # one-off DB migrations
tests/                   # pytest suite (uv sync --group dev && .venv/bin/pytest)
virtual-partner-ui/      # Godot 4 frontend
```

## Adding a tool

Define it with `@tool` in `service/tools/general.py` (or `desktop_control.py`) and add it to that file's tool list. If it needs the caller's identity, add a parameter `user_id: Annotated[str, InjectedToolArg]`. It is hidden from the LLM and filled in by the server.
