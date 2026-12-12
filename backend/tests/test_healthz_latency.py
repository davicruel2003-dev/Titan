"""/healthz stays quick while the scanner work runs off the event loop."""

import base64
import os
import threading
import time
import urllib.request

import uvicorn

from app.service import Hub
from app.store import Store

PASSWORD = "titan-test-secret"


def _get(port, path, headers=None):
    request = urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {})
    with urllib.request.urlopen(request, timeout=2) as response:
        return response.status, response.read()


def test_healthz_under_200ms_while_scanner_runs(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setattr(Hub, "scan_cadence_s", lambda self, now_ms=None: 0.05)
    running = {"on": False}

    def busy(self):
        running["on"] = True
        try:
            time.sleep(1.0)
        finally:
            running["on"] = False

    monkeypatch.setattr(Hub, "_scan_once", busy)
    from app.main import build_app

    app = build_app(Store(tmp_path / "health.db"))
    port = 18766
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    auth = {"Authorization": f"Basic {token}"}
    try:
        deadline = time.time() + 5
        while time.time() < deadline:
            try:
                status, _body = _get(port, "/healthz")
                if status == 200:
                    break
            except Exception:
                time.sleep(0.05)
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}/api/auto",
            data=b'{"enabled": true}',
            headers={**auth, "Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(request, timeout=2) as response:
            assert response.status == 200
        assert _get(port, "/api/heartbeat", auth)[0] == 200
        deadline = time.time() + 3
        while not running["on"] and time.time() < deadline:
            time.sleep(0.02)
        assert running["on"]
        samples = []
        for _ in range(5):
            started = time.perf_counter()
            status, body = _get(port, "/healthz")
            samples.append(time.perf_counter() - started)
            assert status == 200
            assert body == b'{"ok":true}' or b'"ok"' in body
        assert max(samples) < 0.2
    finally:
        server.should_exit = True
        thread.join(timeout=3)


def test_closed_page_scans_slower_and_operar_can_resume(tmp_path, monkeypatch):
    monkeypatch.delenv("TITAN_OPERAR", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    hub = Hub(Store(tmp_path / "pace.db"))
    hub.auto.set_enabled(True)
    hub.last_heartbeat_ms = 0
    assert hub.scan_cadence_s() == 12
    hub.note_heartbeat()
    assert hub.scan_cadence_s() == 3
    assert hub.auto.store.auto_enabled() is True
    fresh = Store(tmp_path / "fresh.db")
    monkeypatch.setenv("TITAN_OPERAR", "1")
    from app.auto_paper import AutoPaper
    assert AutoPaper(fresh).state()["enabled"] is True
    AutoPaper(fresh).set_enabled(False)
    assert (tmp_path / "operar.on").read_text(encoding="utf-8").strip() == "0"
    again = Store(tmp_path / "again.db")
    assert AutoPaper(again).state()["enabled"] is False

    import asyncio
    asyncio.run(hub.keep_alive())


def test_idle_scanner_does_not_score(tmp_path):
    os.environ["TITAN_CONNECT"] = "0"
    hub = Hub(Store(tmp_path / "idle.db"))
    started = time.perf_counter()
    cpu = time.process_time()
    hub._scan_once()
    elapsed = time.perf_counter() - started
    used = time.process_time() - cpu
    assert elapsed < 0.05
    assert used < 0.05
    assert hub.scanner.view()["ranked"] == []
