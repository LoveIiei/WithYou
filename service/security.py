"""
Security helpers: API-key verification, log redaction, and an SSRF-safe HTTP fetch.
"""

import asyncio
import ipaddress
import logging
import re
import secrets
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import HTTPException, Request, WebSocket

import config

logger = logging.getLogger(__name__)


# --- API key ---

def is_valid_api_key(candidate: str | None) -> bool:
    """Constant-time comparison; never true when the server key is unset."""
    if not candidate or not config.API_SECRET_KEY:
        return False
    return secrets.compare_digest(candidate.encode(), config.API_SECRET_KEY.encode())


def _extract_key(headers, query_params) -> str | None:
    # Header preferred (doesn't end up in URLs/logs); query param kept for existing clients.
    return headers.get("x-api-key") or query_params.get("api_key")


async def require_api_key(request: Request) -> None:
    """FastAPI dependency for HTTP routes."""
    if not is_valid_api_key(_extract_key(request.headers, request.query_params)):
        raise HTTPException(status_code=401, detail="Invalid API key")


def websocket_authorized(websocket: WebSocket) -> bool:
    return is_valid_api_key(_extract_key(websocket.headers, websocket.query_params))


class RedactSecretsFilter(logging.Filter):
    """Strip api_key=... from log records (uvicorn access logs include the query string)."""

    _pattern = re.compile(r"(api_key=)[^&\s\"']+")

    def filter(self, record: logging.LogRecord) -> bool:
        if record.args:
            record.args = tuple(
                self._pattern.sub(r"\1***", a) if isinstance(a, str) else a for a in record.args
            )
        if isinstance(record.msg, str):
            record.msg = self._pattern.sub(r"\1***", record.msg)
        return True


# --- SSRF-safe fetching (for URLs chosen by the LLM) ---

MAX_FETCH_BYTES = 2 * 1024 * 1024
MAX_REDIRECTS = 5


class UnsafeURLError(ValueError):
    pass


async def _assert_public_url(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise UnsafeURLError("Only http(s) URLs are allowed")
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(
            parsed.hostname, parsed.port or (443 if parsed.scheme == "https" else 80),
            type=socket.SOCK_STREAM,
        )
    except socket.gaierror as e:
        raise UnsafeURLError(f"Cannot resolve host {parsed.hostname}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if not ip.is_global:
            # Blocks localhost, LAN (incl. Home Assistant), link-local, metadata IPs, etc.
            raise UnsafeURLError("URL points to a private or local address")


@dataclass
class FetchResult:
    url: str
    status_code: int
    content_type: str
    text: str


async def safe_fetch(url: str, timeout: float = 15.0) -> FetchResult:
    """GET a public URL, validating every redirect hop and capping the body size.
    Raises UnsafeURLError or httpx.HTTPStatusError.

    Note: there is a small DNS-rebinding window between the check and the request;
    acceptable for a single-user desktop app.
    """
    headers = {"User-Agent": "Mozilla/5.0 (compatible; LunaAssistant/1.0)"}
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            await _assert_public_url(url)
            async with client.stream("GET", url, headers=headers) as resp:
                if resp.is_redirect:
                    url = urljoin(url, resp.headers.get("location", ""))
                    continue
                resp.raise_for_status()
                body = bytearray()
                async for chunk in resp.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_FETCH_BYTES:
                        break
                encoding = resp.charset_encoding or "utf-8"
                return FetchResult(
                    url=url,
                    status_code=resp.status_code,
                    content_type=resp.headers.get("content-type", ""),
                    text=bytes(body).decode(encoding, errors="replace"),
                )
    raise UnsafeURLError("Too many redirects")
