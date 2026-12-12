"""A PWA instalada precisa ver o commit novo sem reinstalar."""

import base64

from fastapi.testclient import TestClient

from app.main import build_app
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def test_version_is_public_and_shell_is_not_cached(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("RENDER_GIT_COMMIT", "abc123def")
    app = build_app(Store(tmp_path / "version.db"))
    with TestClient(app) as client:
        open_version = client.get("/api/version")
        assert open_version.status_code == 200
        assert open_version.json() == {"commit": "abc123def"}
        authed = client.get("/api/version", headers=_auth())
        assert authed.json()["commit"] == "abc123def"
        page = client.get("/", headers=_auth())
        assert page.headers["cache-control"] == "no-cache"
        assert 'content="abc123def"' in page.text
        assert "/static/app.js?v=abc123def" in page.text
        assert "/static/app.css?v=abc123def" in page.text
        script = client.get("/static/app.js", headers=_auth())
        assert script.status_code == 200
        assert script.headers["cache-control"] == "no-cache"
        assert "controllerchange" in script.text
        assert "visibilitychange" in script.text
        assert "Atualizado" in script.text
        css = client.get("/static/app.css", headers=_auth())
        assert css.headers["cache-control"] == "no-cache"
        worker = client.get("/sw.js")
        assert worker.status_code == 401
        worker = client.get("/sw.js", headers=_auth())
        assert worker.headers["cache-control"] == "no-cache"
        assert "skipWaiting" in worker.text and "clients.claim" in worker.text
        assert "titan-shell-" in worker.text
