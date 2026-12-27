"""Frente AC — keep-alive opcional e proteção da cota gratuita do Render.

Provas:
1. Desabilitado por padrão.
2. Ausência da variável mantém desligado.
3. False e variantes não agendam tarefa.
4. Configuração inválida falha de forma segura e permanece desligada.
5. True só ativa o comportamento existente quando explicitamente solicitado.
6. Nenhum ping periódico quando desabilitado.
7. Encerramento ASGI limpa a tarefa criada.
8. Endpoints normais e WebSocket /ws permanecem intactos.
9. Sem tarefas ou threads órfãs após startup+shutdown.
10. Não altera DECISION = AGUARDAR nem as 12 travas.
"""

from __future__ import annotations

import asyncio
import base64
import threading
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.front_aa_evidence_governance import FRONT_AA_LOCK_STATE
from app.main import build_app
from app.prospective_observation import HOLDOUT_STATUS, LIVE_COLLECTION_ENABLED
from app.research_reopening_gate import LIVE_BROKER_CONNECTION_ENABLED
from app.safety import LIVE_EXECUTION, MARTINGALE, REAL_ORDERS, SYNTHETIC_DATA
from app.service import (
    KEEPALIVE_S,
    Hub,
    is_keepalive_enabled,
    keepalive_status,
)
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth() -> dict[str, str]:
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _keepalive_tasks() -> list[asyncio.Task]:
    return [task for task in asyncio.all_tasks() if task.get_name() == "titan-keepalive" and not task.done()]


def _thread_names() -> set[str]:
    return {thread.name for thread in threading.enumerate()}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.delenv("TITAN_KEEPALIVE_ENABLED", raising=False)
    monkeypatch.delenv("RENDER_EXTERNAL_URL", raising=False)
    store = Store(tmp_path / "ac.db")
    item = Hub(store)
    try:
        yield item
    finally:
        store.close()


def test_01_keepalive_disabled_by_default(monkeypatch):
    monkeypatch.delenv("TITAN_KEEPALIVE_ENABLED", raising=False)
    assert is_keepalive_enabled() is False
    status = keepalive_status()
    assert status["enabled"] is False
    assert status["default_enabled"] is False
    assert status["schedules_periodic_task"] is False
    assert KEEPALIVE_S == 600


def test_02_absent_variable_keeps_disabled():
    assert is_keepalive_enabled({}) is False
    assert is_keepalive_enabled({"OTHER": "true"}) is False
    assert keepalive_status({})["enabled"] is False


@pytest.mark.parametrize("value", ["", "   ", "false", "False", "FALSE", "0", "no", "NO", "off", "Off"])
def test_03_false_and_empty_do_not_enable(value):
    assert is_keepalive_enabled({"TITAN_KEEPALIVE_ENABLED": value}) is False


@pytest.mark.parametrize("value", ["maybe", "2", "enabled", "tru", "truee", "on!", "yes please", "null", "-1"])
def test_04_invalid_config_fails_safe_disabled(value, caplog):
    with caplog.at_level("WARNING", logger="titan.keepalive"):
        assert is_keepalive_enabled({"TITAN_KEEPALIVE_ENABLED": value}) is False
    assert any("inválido" in record.message for record in caplog.records)


@pytest.mark.parametrize("value", ["true", "True", "TRUE", "1", "yes", "YES", "on", "ON", " true "])
def test_05_true_enables_only_when_explicit(value):
    assert is_keepalive_enabled({"TITAN_KEEPALIVE_ENABLED": value}) is True
    assert keepalive_status({"TITAN_KEEPALIVE_ENABLED": value})["schedules_periodic_task"] is True


def test_05b_true_still_respects_security_locks(monkeypatch):
    monkeypatch.setattr("app.safety.REAL_ORDERS", 1)
    assert is_keepalive_enabled({"TITAN_KEEPALIVE_ENABLED": "true"}) is False


async def _test_03b_false_schedules_no_keepalive_task(hub, monkeypatch):
    monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", "false")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "http://127.0.0.1:9")
    task = asyncio.create_task(hub.boot())
    await asyncio.sleep(0.05)
    assert _keepalive_tasks() == []
    assert getattr(hub, "_keepalive_task", None) is None
    hub._stop_scan = True
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert _keepalive_tasks() == []
    assert getattr(hub, "_keepalive_task", "missing") is None


async def _test_02b_absent_boot_schedules_no_keepalive_task(hub, monkeypatch):
    monkeypatch.delenv("TITAN_KEEPALIVE_ENABLED", raising=False)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "http://127.0.0.1:9")
    task = asyncio.create_task(hub.boot())
    await asyncio.sleep(0.05)
    assert _keepalive_tasks() == []
    assert hub._keepalive_task is None
    hub._stop_scan = True
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


async def _test_05c_true_creates_existing_keepalive_task_only_when_requested(hub, monkeypatch):
    monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", "true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "http://127.0.0.1:9")
    task = asyncio.create_task(hub.boot())
    await asyncio.sleep(0.05)
    named = _keepalive_tasks()
    assert len(named) == 1
    assert hub._keepalive_task is named[0]
    hub._stop_scan = True
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    assert _keepalive_tasks() == []
    assert hub._keepalive_task is None


async def _test_06_no_periodic_ping_when_disabled(hub, monkeypatch):
    monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", "false")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://example.invalid")
    monkeypatch.setattr("app.service.KEEPALIVE_S", 0.01)
    calls: list[str] = []

    class BoomClient:
        def __init__(self, *args, **kwargs):
            calls.append("client")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            calls.append(url)
            raise AssertionError("ping periódico não deveria ocorrer")

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", BoomClient)
    await asyncio.wait_for(hub.keep_alive(), timeout=1)
    boot = asyncio.create_task(hub.boot())
    await asyncio.sleep(0.08)
    hub._stop_scan = True
    boot.cancel()
    await asyncio.gather(boot, return_exceptions=True)
    assert calls == []


async def _test_06b_enabled_preserves_existing_healthz_ping(hub, monkeypatch):
    monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", "true")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "https://titan.example")
    monkeypatch.setattr("app.service.KEEPALIVE_S", 0.01)
    calls: list[str] = []

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url):
            calls.append(url)
            hub._stop_scan = True
            return None

    import httpx

    monkeypatch.setattr(httpx, "AsyncClient", FakeClient)
    await asyncio.wait_for(hub.keep_alive(), timeout=2)
    assert calls == ["https://titan.example/healthz"]


async def _test_07_asgi_shutdown_cleans_keepalive_task(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "http://127.0.0.1:9")

    monkeypatch.delenv("TITAN_KEEPALIVE_ENABLED", raising=False)
    app = build_app(Store(tmp_path / "off.db"))
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.05)
        assert _keepalive_tasks() == []
        assert app.state.hub._keepalive_task is None
    assert _keepalive_tasks() == []
    assert app.state.hub._keepalive_task is None

    monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", "true")
    app_on = build_app(Store(tmp_path / "on.db"))
    async with app_on.router.lifespan_context(app_on):
        await asyncio.sleep(0.05)
        assert len(_keepalive_tasks()) == 1
    assert _keepalive_tasks() == []
    assert app_on.state.hub._keepalive_task is None


def test_08_endpoints_and_websocket_remain_intact(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.delenv("TITAN_KEEPALIVE_ENABLED", raising=False)
    app = build_app(Store(tmp_path / "http.db"))
    with TestClient(app) as client:
        assert client.get("/healthz").status_code == 200
        assert client.get("/healthz").json() == {"ok": True}
        assert client.get("/").status_code == 401
        home = client.get("/", headers=_auth())
        assert home.status_code == 200
        assert "TITAN" in home.text
        assert client.get("/api/evidence-center").status_code == 401
        evidence = client.get("/api/evidence-center", headers=_auth())
        assert evidence.status_code == 200
        payload = evidence.json()
        assert payload.get("decision") == "AGUARDAR" or payload.get("DECISION") == "AGUARDAR" or "AGUARDAR" in str(payload)
        assert client.get("/api/safety", headers=_auth()).status_code == 200
        safety = client.get("/api/safety", headers=_auth()).json()
        assert safety["REAL_ORDERS"] == 0
        assert safety["LIVE_EXECUTION"] == "DISABLED"
        assert client.get("/api/domain-contract", headers=_auth()).status_code == 200
        assert client.get("/api/visual-layer", headers=_auth()).status_code == 200
        persistence = client.get("/api/diagnostics/persistence", headers=_auth())
        assert persistence.status_code == 200
        with client.websocket_connect("/ws", headers=_auth()) as socket:
            hello = socket.receive_json()
            assert hello["type"] == "hello"


async def _test_09_no_orphan_tasks_or_threads_after_shutdown(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    before_threads = _thread_names()
    before_tasks = {task for task in asyncio.all_tasks() if not task.done()}

    monkeypatch.delenv("TITAN_KEEPALIVE_ENABLED", raising=False)
    app = build_app(Store(tmp_path / "orphan-off.db"))
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.05)
        assert _keepalive_tasks() == []
    await asyncio.sleep(0.05)
    leftover = [
        task
        for task in asyncio.all_tasks()
        if not task.done() and task not in before_tasks and task is not asyncio.current_task()
    ]
    assert leftover == [], [task.get_name() for task in leftover]
    assert _keepalive_tasks() == []

    monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", "1")
    monkeypatch.setenv("RENDER_EXTERNAL_URL", "http://127.0.0.1:9")
    app_on = build_app(Store(tmp_path / "orphan-on.db"))
    async with app_on.router.lifespan_context(app_on):
        await asyncio.sleep(0.05)
        assert len(_keepalive_tasks()) == 1
    await asyncio.sleep(0.05)
    leftover_on = [
        task
        for task in asyncio.all_tasks()
        if not task.done() and task not in before_tasks and task is not asyncio.current_task()
    ]
    assert leftover_on == [], [task.get_name() for task in leftover_on]
    assert _keepalive_tasks() == []
    after_threads = _thread_names()
    extra = {name for name in after_threads - before_threads if "keepalive" in name.lower()}
    assert extra == set()


def test_10_mechanism_does_not_change_operational_decision(tmp_path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    for value in (None, "false", "true", "maybe"):
        if value is None:
            monkeypatch.delenv("TITAN_KEEPALIVE_ENABLED", raising=False)
        else:
            monkeypatch.setenv("TITAN_KEEPALIVE_ENABLED", value)
        status = keepalive_status()
        assert status["decision"] == "AGUARDAR"
        assert status["real_orders"] == 0

    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert FRONT_AA_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_AA_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_AA_LOCK_STATE["can_change_decision_from_aguardar"] is False
    assert FRONT_AA_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_AA_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_AA_LOCK_STATE["DECISION"] == "AGUARDAR"

    app = build_app(Store(tmp_path / "decision.db"))
    with TestClient(app) as client:
        evidence = client.get("/api/evidence-center", headers=_auth()).json()
        blob = str(evidence)
        assert "AGUARDAR" in blob
        safety = client.get("/api/safety", headers=_auth()).json()
        assert safety["REAL_ORDERS"] == 0
        assert safety["LIVE_EXECUTION"] == "DISABLED"
        assert safety["MARTINGALE"] == "1.0x_HARD_BLOCKED"
        assert safety["SYNTHETIC_DATA"] == "PROHIBITED"


def test_03b_false_schedules_no_keepalive_task(hub, monkeypatch):
    asyncio.run(_test_03b_false_schedules_no_keepalive_task(hub, monkeypatch))


def test_02b_absent_boot_schedules_no_keepalive_task(hub, monkeypatch):
    asyncio.run(_test_02b_absent_boot_schedules_no_keepalive_task(hub, monkeypatch))


def test_05c_true_creates_existing_keepalive_task_only_when_requested(hub, monkeypatch):
    asyncio.run(_test_05c_true_creates_existing_keepalive_task_only_when_requested(hub, monkeypatch))


def test_06_no_periodic_ping_when_disabled(hub, monkeypatch):
    asyncio.run(_test_06_no_periodic_ping_when_disabled(hub, monkeypatch))


def test_06b_enabled_preserves_existing_healthz_ping(hub, monkeypatch):
    asyncio.run(_test_06b_enabled_preserves_existing_healthz_ping(hub, monkeypatch))


def test_07_asgi_shutdown_cleans_keepalive_task(tmp_path, monkeypatch):
    asyncio.run(_test_07_asgi_shutdown_cleans_keepalive_task(tmp_path, monkeypatch))


def test_09_no_orphan_tasks_or_threads_after_shutdown(tmp_path, monkeypatch):
    asyncio.run(_test_09_no_orphan_tasks_or_threads_after_shutdown(tmp_path, monkeypatch))
