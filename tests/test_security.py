import logging

import pytest
from fastapi.testclient import TestClient

import config
import security
from security import RedactSecretsFilter, UnsafeURLError, is_valid_api_key


def test_api_key_valid_and_invalid():
    assert is_valid_api_key(config.API_SECRET_KEY)
    assert not is_valid_api_key("wrong")
    assert not is_valid_api_key(None)
    assert not is_valid_api_key("")


def test_api_key_never_valid_when_server_key_unset(monkeypatch):
    # Regression: old code compared `api_key != None`, so a missing key passed when unset
    monkeypatch.setattr(config, "API_SECRET_KEY", "")
    assert not is_valid_api_key(None)
    assert not is_valid_api_key("")


@pytest.mark.parametrize("url", [
    "http://127.0.0.1:5000/health",
    "http://localhost:8123/api/states",
    "http://192.168.1.10/",
    "http://10.0.0.1/",
    "http://169.254.169.254/latest/meta-data",
    "http://[::1]/",
    "file:///etc/passwd",
    "ftp://example.com/",
])
async def test_ssrf_guard_blocks_local_and_non_http(url):
    with pytest.raises(UnsafeURLError):
        await security._assert_public_url(url)


async def test_ssrf_guard_allows_public_ip():
    await security._assert_public_url("https://1.1.1.1/")


def test_log_redaction():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0,
                               '%s - "%s %s"', ("127.0.0.1", "GET", "/ws/chat?api_key=SECRET123&x=1"), None)
    RedactSecretsFilter().filter(record)
    assert "SECRET123" not in record.getMessage()
    assert "api_key=***" in record.getMessage()


def test_http_routes_require_api_key():
    from http_endpoints import app
    client = TestClient(app)
    assert client.get("/health").status_code == 200
    assert client.get("/api/settings", params={"user_id": "u"}).status_code == 401
    assert client.get("/briefing/config", params={"user_id": "u"}).status_code == 401
    assert client.post("/api/action", json={"action": "next_page"}).status_code == 401
    assert client.post("/api/action", json={"action": "next_page"},
                       headers={"X-API-Key": "wrong"}).status_code == 401


def test_action_endpoint_rejects_unknown_action():
    from http_endpoints import app
    client = TestClient(app)
    resp = client.post("/api/action", json={"action": "screenshot"},
                       headers={"X-API-Key": config.API_SECRET_KEY})
    assert resp.status_code == 422


def test_websocket_rejects_bad_key():
    from starlette.websockets import WebSocketDisconnect
    from http_endpoints import app
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc:
        with client.websocket_connect("/ws/chat?api_key=wrong") as ws:
            ws.receive_text()
    assert exc.value.code == 4001


async def test_discord_allowlist():
    # the bot object is built at import and needs a running loop (as in production)
    from social.discord_bot import is_allowed
    assert is_allowed(111) and is_allowed(222)
    assert not is_allowed(333)
