"""Password gate: every route except GET /healthz."""

import asyncio
import base64
import sys

from fastapi.testclient import TestClient

from app.http_auth import reset_lockouts
from app.main import build_app
from app.safety import (
    EXTERNAL_FALLBACKS_DISABLED,
    KELLY,
    LIVE_EXECUTION,
    MARTINGALE,
    PAPER_ONLY,
    REAL_ORDERS,
    SHADOW_ONLY,
    SYNTHETIC_DATA,
)
from app.store import Store

PASSWORD = "titan-test-secret"


def _app(tmp_path):
    return build_app(Store(tmp_path / "auth.db"))


def _basic(username: str, password: str) -> dict[str, str]:
    token = base64.b64encode(f"{username}:{password}".encode()).decode("ascii")
    return {"Authorization": f"Basic {token}"}


def test_runtime_import_does_not_load_torch():
    assert "torch" not in sys.modules
    assert "app.mlcore" not in sys.modules


def test_no_auth_is_401(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    paths = (
        "/",
        "/static/app.css",
        "/sw.js",
        "/manifest.webmanifest",
        "/favicon.ico",
        "/api/safety",
        "/api/auto",
    )
    with TestClient(app) as client:
        for _ in range(3):
            for path in paths:
                denied = client.get(path)
                assert denied.status_code == 401
                assert denied.headers["www-authenticate"] == 'Basic realm="TITAN"'
                assert denied.json()["detail"] == "authentication required"
        posted = client.post("/api/select", json={"symbol": "BTCUSDT.OTC"})
        assert posted.status_code == 401
        assert posted.headers["www-authenticate"] == 'Basic realm="TITAN"'
        assert client.get("/", headers=_basic("owner", PASSWORD)).status_code == 200


def test_wrong_password_is_401(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app) as client:
        response = client.get("/", headers=_basic("titan", "wrong-password"))
        assert response.status_code == 401
        assert response.headers["www-authenticate"] == 'Basic realm="TITAN"'
        assert "wrong-password" not in response.text
        assert PASSWORD not in response.text


def test_right_password_is_200(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app) as client:
        page = client.get("/", headers=_basic("owner", PASSWORD))
        assert page.status_code == 200
        assert "TITAN VISION AI" in page.text
        script = client.get("/static/app.js", headers=_basic("titan", PASSWORD))
        assert script.status_code == 200
        assert 'href="/api/backup/sqlite"' in script.text
        assert "Baixar backup SQLite" in script.text
        safety = client.get("/api/safety", headers=_basic("titan", PASSWORD))
        assert safety.status_code == 200
        body = safety.json()
        assert body["PAPER_ONLY"] == PAPER_ONLY == "ACTIVE"
        assert body["SHADOW_ONLY"] is SHADOW_ONLY is True
        assert body["REAL_ORDERS"] == REAL_ORDERS == 0
        assert body["LIVE_EXECUTION"] == LIVE_EXECUTION == "DISABLED"
        assert body["EXTERNAL_FALLBACKS_DISABLED"] is EXTERNAL_FALLBACKS_DISABLED is True
        assert body["SYNTHETIC_DATA"] == SYNTHETIC_DATA == "PROHIBITED"
        assert body["MARTINGALE"] == MARTINGALE == "1.0x_HARD_BLOCKED"
        assert body["KELLY"] == KELLY == "LOCKED_PENDING_80PCT_CERTIFICATION"
        assert body["payout_autenticado"] == "NÃO AUTENTICADO"
        assert client.get("/static/app.js", headers=_basic("titan", PASSWORD)).status_code == 200
        assert client.get("/sw.js", headers=_basic("a", PASSWORD)).status_code == 200
        assert client.get("/manifest.webmanifest", headers=_basic("a", PASSWORD)).status_code == 200


def test_unset_and_empty_password_fail_closed(tmp_path, monkeypatch):
    app = _app(tmp_path)
    with TestClient(app) as client:
        monkeypatch.delenv("APP_PASSWORD", raising=False)
        missing = client.get("/", headers=_basic("titan", PASSWORD))
        assert missing.status_code == 503
        assert client.get("/api/safety").status_code == 503
        monkeypatch.setenv("APP_PASSWORD", "")
        empty = client.get("/api/safety", headers=_basic("titan", PASSWORD))
        assert empty.status_code == 503
        assert PASSWORD not in empty.text


def test_healthz_is_open(tmp_path, monkeypatch):
    app = _app(tmp_path)
    with TestClient(app) as client:
        monkeypatch.delenv("APP_PASSWORD", raising=False)
        open_response = client.get("/healthz")
        assert open_response.status_code == 200
        assert open_response.json() == {"ok": True}
        assert "PAPER_ONLY" not in open_response.text
        monkeypatch.setenv("APP_PASSWORD", PASSWORD)
        still_open = client.get("/healthz")
        assert still_open.status_code == 200
        assert still_open.json() == {"ok": True}
        wrong = client.get("/healthz", headers=_basic("titan", "nope"))
        assert wrong.status_code == 200
        assert wrong.json() == {"ok": True}
        posted = client.post("/healthz")
        assert posted.status_code == 401


def test_failures_lock_the_ip_for_fifteen_minutes(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app) as client:
        for _ in range(9):
            response = client.get("/", headers=_basic("titan", "nope"))
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == 'Basic realm="TITAN"'
        blocked = client.get("/", headers=_basic("titan", "nope"))
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "Muitas tentativas erradas. Aguarde 15 minutos."
        assert blocked.headers["retry-after"] == "900"
        assert "www-authenticate" not in blocked.headers
        still = client.get("/", headers=_basic("titan", PASSWORD))
        assert still.status_code == 429
        assert still.headers["retry-after"]
        reset_lockouts()
        assert client.get("/", headers=_basic("titan", PASSWORD)).status_code == 200


def test_successful_login_clears_the_failure_counter(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app) as client:
        for _ in range(9):
            assert client.get("/api/safety", headers=_basic("titan", "nope")).status_code == 401
        assert client.get("/api/safety", headers=_basic("titan", PASSWORD)).status_code == 200
        for _ in range(9):
            assert client.get("/api/safety", headers=_basic("titan", "nope")).status_code == 401
        blocked = client.get("/api/safety", headers=_basic("titan", "nope"))
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "Muitas tentativas erradas. Aguarde 15 minutos."


def test_missing_or_unusable_authorization_does_not_count(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app) as client:
        for _ in range(9):
            assert client.get("/", headers=_basic("titan", "nope")).status_code == 401
        for _ in range(8):
            missing = client.get("/favicon.ico")
            assert missing.status_code == 401
            assert missing.headers["www-authenticate"] == 'Basic realm="TITAN"'
            garbage = client.get("/sw.js", headers={"Authorization": "Bearer nope"})
            assert garbage.status_code == 401
            broken = client.get("/manifest.webmanifest", headers={"Authorization": "Basic !!!"})
            assert broken.status_code == 401
        blocked = client.get("/", headers=_basic("titan", "nope"))
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "Muitas tentativas erradas. Aguarde 15 minutos."
        assert blocked.headers["retry-after"] == "900"


def test_forwarded_for_separates_clients_behind_the_proxy(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    locked = {"X-Forwarded-For": "203.0.113.10, 10.0.0.1"}
    same_client = {"X-Forwarded-For": "203.0.113.10"}
    other = {"X-Forwarded-For": "203.0.113.11, 10.0.0.1"}
    with TestClient(app) as client:
        for _ in range(9):
            denied = client.get("/", headers={**_basic("titan", "nope"), **locked})
            assert denied.status_code == 401
        for _ in range(6):
            bare = client.get("/sw.js", headers=locked)
            assert bare.status_code == 401
            assert bare.headers["www-authenticate"] == 'Basic realm="TITAN"'
        blocked = client.get("/", headers={**_basic("titan", "nope"), **same_client})
        assert blocked.status_code == 429
        assert blocked.json()["detail"] == "Muitas tentativas erradas. Aguarde 15 minutos."
        assert blocked.headers["retry-after"] == "900"
        assert client.get("/", headers={**_basic("owner", PASSWORD), **other}).status_code == 200
        assert client.get("/", headers=_basic("owner", PASSWORD)).status_code == 200
        again = client.get("/", headers={**_basic("owner", PASSWORD), **locked})
        assert again.status_code == 429
        assert again.json()["detail"] == "Muitas tentativas erradas. Aguarde 15 minutos."


def test_lockout_falls_back_to_the_connection_ip(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app, client=("198.51.100.8", 4000)) as attacker:
        for _ in range(9):
            assert attacker.get("/api/safety", headers=_basic("titan", "nope")).status_code == 401
        blocked = attacker.get("/api/safety", headers=_basic("titan", "nope"))
        assert blocked.status_code == 429
        assert blocked.headers["retry-after"] == "900"
        blank = attacker.get("/api/safety", headers={**_basic("titan", PASSWORD), "X-Forwarded-For": "   "})
        assert blank.status_code == 429
    with TestClient(app, client=("198.51.100.9", 4000)) as other:
        assert other.get("/api/safety", headers=_basic("titan", PASSWORD)).status_code == 200
        challenge = other.get("/favicon.ico")
        assert challenge.status_code == 401
        assert challenge.headers["www-authenticate"] == 'Basic realm="TITAN"'


def _ws_scope(headers: list[tuple[bytes, bytes]]) -> dict:
    return {
        "type": "websocket",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "ws",
        "path": "/ws",
        "raw_path": b"/ws",
        "query_string": b"",
        "headers": headers,
        "client": ("198.51.100.20", 4242),
        "server": ("test", 80),
        "subprotocols": [],
    }


def test_websocket_without_auth_is_rejected(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    messages: list[dict] = []

    async def receive():
        return {"type": "websocket.connect"}

    async def send(message):
        messages.append(message)

    for _ in range(12):
        messages.clear()
        asyncio.run(app(_ws_scope([]), receive, send))
        assert messages[0]["type"] == "websocket.http.response.start"
        assert messages[0]["status"] == 401
        headers = {key.lower(): value for key, value in messages[0]["headers"]}
        assert headers[b"www-authenticate"] == b'Basic realm="TITAN"'
    with TestClient(app, client=("198.51.100.20", 4242)) as client:
        assert client.get("/", headers=_basic("titan", PASSWORD)).status_code == 200


def test_websocket_uses_same_site_session_cookie_from_http_login(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app, base_url="https://testserver") as client:
        page = client.get("/", headers=_basic("titan", PASSWORD))
        assert page.status_code == 200
        cookie = page.headers["set-cookie"]
        assert "titan_session=" in cookie
        assert "HttpOnly" in cookie
        assert "SameSite=Strict" in cookie
        assert "Secure" in cookie
        # TestClient mantém o escopo WS como ws mesmo quando a página usa HTTPS;
        # enviar o cookie explicitamente simula o navegador em wss://.
        cookie_pair = cookie.split(";", 1)[0]
        with client.websocket_connect("/ws", headers={"cookie": cookie_pair}) as socket:
            payload = socket.receive_json()
            assert payload["selected"] == "BTCUSDT.OTC"


def test_websocket_with_auth_connects(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    app = _app(tmp_path)
    with TestClient(app) as client:
        with client.websocket_connect("/ws", headers=_basic("titan", PASSWORD)) as socket:
            payload = socket.receive_json()
            assert payload["selected"] == "BTCUSDT.OTC"
