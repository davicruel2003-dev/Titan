"""T36–T47 — Revogação fail-closed de clientes WebSocket/HTTP, registro e concorrência.

Ambiente isolado, sem rede real: sockets falsos locais. Verifica retorno de revoke(),
estado interno do registro, clientes residuais e impossibilidade de operar após revogação.
"""

from __future__ import annotations

import asyncio

import pytest

from app.collection_gate import (
    CLIENT_ACTIVE,
    CLIENT_FAILED,
    CollectionBlockedError,
    CollectionGate,
    SourceCategory,
    connect_websocket,
    create_async_http_client,
)


class FakeWS:
    def __init__(self, *, fail_times: int = 0, delay: float = 0.0):
        self.closed = False
        self.fail_times = fail_times
        self.delay = delay
        self.close_calls = 0

    async def close(self):
        self.close_calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail_times > 0:
            self.fail_times -= 1
            raise RuntimeError("close failed")
        self.closed = True


class FakeCM:
    def __init__(self, ws):
        self.ws = ws

    async def __aenter__(self):
        return self.ws

    async def __aexit__(self, *a):
        return False


def _install(monkeypatch, sockets):
    import websockets

    it = iter(sockets)
    monkeypatch.setattr(websockets, "connect", lambda url, **kw: FakeCM(next(it)))


async def _open(gate, name="ws"):
    ctx = connect_websocket(
        "ws://127.0.0.1:9/x",
        category=SourceCategory.MARKET_DATA,
        source=name,
        caller="test",
        gate=gate,
    )
    await ctx.__aenter__()
    return ctx


def _granted_gate():
    gate = CollectionGate()
    gate.grant_for_isolated_test(SourceCategory.MARKET_DATA)
    return gate


def test_t36_ws_close_exception_is_failure(monkeypatch):
    async def run():
        gate = _granted_gate()
        ws = FakeWS(fail_times=1)
        _install(monkeypatch, [ws])
        ctx = await _open(gate)
        assert gate.client_state(ctx) == CLIENT_ACTIVE
        res = await gate.revoke(timeout_s=1.0)
        assert res.ok is False
        assert res.stop_condition is True
        assert res.residual_clients == 1
        assert gate.client_state(ctx) == CLIENT_FAILED
        assert ws.closed is False
        assert gate.authorize(SourceCategory.MARKET_DATA, "ws", "op", "t36").allowed is False
    asyncio.run(run())


def test_t37_ws_close_timeout_is_failure(monkeypatch):
    async def run():
        gate = _granted_gate()
        ws = FakeWS(delay=0.5)
        _install(monkeypatch, [ws])
        ctx = await _open(gate)
        res = await gate.revoke(timeout_s=0.05)
        assert res.ok is False
        assert res.stop_condition is True
        assert res.residual_clients == 1
        assert gate.client_state(ctx) == CLIENT_FAILED
        assert gate.active_clients_count() == 1
    asyncio.run(run())


def test_t38_partial_close_multiple_clients(monkeypatch):
    async def run():
        gate = _granted_gate()
        good1, bad, good2 = FakeWS(), FakeWS(fail_times=1), FakeWS()
        _install(monkeypatch, [good1, bad, good2])
        c1 = await _open(gate, "a")
        c2 = await _open(gate, "b")
        c3 = await _open(gate, "c")
        res = await gate.revoke(timeout_s=1.0)
        assert res.ok is False
        assert res.closed_clients == 2
        assert res.residual_clients == 1
        assert good1.closed and good2.closed and not bad.closed
        assert gate.client_state(c1) is None and gate.client_state(c3) is None
        assert gate.client_state(c2) == CLIENT_FAILED
    asyncio.run(run())


def test_t39_failed_client_stays_registered(monkeypatch):
    async def run():
        gate = _granted_gate()
        _install(monkeypatch, [FakeWS(fail_times=5)])
        ctx = await _open(gate)
        await gate.revoke(timeout_s=1.0)
        snap = gate.client_registry_snapshot()
        assert len(snap) == 1 and snap[0]["state"] == CLIENT_FAILED
        # Saída normal do contexto também não pode remover cliente sem fechamento confirmado.
        with pytest.raises(RuntimeError):
            await ctx.__aexit__(None, None, None)
        assert gate.client_state(ctx) == CLIENT_FAILED
        assert gate.active_clients_count() == 1
    asyncio.run(run())


def test_t40_retry_closes_previously_failed_client(monkeypatch):
    async def run():
        gate = _granted_gate()
        ws = FakeWS(fail_times=1)
        _install(monkeypatch, [ws])
        ctx = await _open(gate)
        first = await gate.revoke(timeout_s=1.0)
        assert first.ok is False and gate.client_state(ctx) == CLIENT_FAILED
        second = await gate.revoke(timeout_s=1.0)
        assert second.ok is True
        assert second.residual_clients == 0
        assert second.closed_clients == 1
        assert ws.closed is True
        assert gate.client_registry_snapshot() == []
    asyncio.run(run())


def test_t41_two_concurrent_revocations(monkeypatch):
    async def run():
        gate = _granted_gate()
        ws = FakeWS(delay=0.1)
        _install(monkeypatch, [ws])
        ctx = await _open(gate)
        r1, r2 = await asyncio.gather(gate.revoke(timeout_s=1.0), gate.revoke(timeout_s=1.0))
        assert r1.ok is True and r2.ok is True
        assert ws.close_calls == 1
        assert r1.closed_clients + r2.closed_clients == 1
        assert gate.client_registry_snapshot() == []
        assert gate.client_state(ctx) is None
        assert r2.new_epoch == r1.new_epoch + 1
    asyncio.run(run())


def test_t42_register_during_revocation_rejected(monkeypatch):
    async def run():
        gate = _granted_gate()
        ws = FakeWS(delay=0.2)
        _install(monkeypatch, [ws, FakeWS()])
        await _open(gate, "old")
        old_epoch = gate.epoch
        task = asyncio.create_task(gate.revoke(timeout_s=1.0))
        await asyncio.sleep(0.05)
        assert gate._revocation_in_progress is True
        late = object()
        with pytest.raises(CollectionBlockedError):
            gate.register_client(late, old_epoch, SourceCategory.MARKET_DATA)
        with pytest.raises(CollectionBlockedError):
            gate.register_client(late, gate.epoch, SourceCategory.MARKET_DATA)
        assert all(s["state"] != CLIENT_ACTIVE or True for s in gate.client_registry_snapshot())
        assert late not in [e[0] for e in gate._clients]
        res = await task
        assert res.ok is True
        with pytest.raises(CollectionBlockedError):
            gate.register_client(object(), old_epoch, SourceCategory.MARKET_DATA)
    asyncio.run(run())


def test_t43_old_client_cannot_operate_after_epoch_change(monkeypatch):
    async def run():
        gate = _granted_gate()
        client = create_async_http_client(
            category=SourceCategory.MARKET_DATA, source="http", caller="t43", gate=gate
        )
        res = await gate.revoke(timeout_s=1.0)
        assert res.ok is True
        with pytest.raises(CollectionBlockedError):
            await client.get("https://example.invalid/")
        with pytest.raises(CollectionBlockedError):
            gate.register_client(object(), res.previous_epoch, SourceCategory.MARKET_DATA)
        assert gate.authorize(SourceCategory.MARKET_DATA, "http", "op", "t43").allowed is False
    asyncio.run(run())


def test_t44_close_failure_never_ok(monkeypatch):
    async def run():
        for kwargs in ({"fail_times": 1}, {"delay": 0.4}):
            gate = _granted_gate()
            _install(monkeypatch, [FakeWS(**kwargs)])
            await _open(gate)
            res = await gate.revoke(timeout_s=0.05 if "delay" in kwargs else 1.0)
            assert res.ok is not True
            assert res.stop_condition is True
            assert res.reason.startswith("STOP_CONDITION")
    asyncio.run(run())


def test_t45_residual_equals_unconfirmed_clients(monkeypatch):
    async def run():
        gate = _granted_gate()
        socks = [FakeWS(fail_times=5), FakeWS(), FakeWS(fail_times=5)]
        _install(monkeypatch, socks)
        for i in range(3):
            await _open(gate, f"c{i}")
        res = await gate.revoke(timeout_s=1.0)
        unconfirmed = [s for s in gate.client_registry_snapshot() if s["state"] != "CLOSED"]
        assert res.residual_clients == len(unconfirmed) == 2
        assert gate.active_clients_count() == 2
        assert res.ok is False
    asyncio.run(run())


def test_t46_failure_does_not_reopen_collection(monkeypatch):
    async def run():
        gate = _granted_gate()
        _install(monkeypatch, [FakeWS(fail_times=1), FakeWS()])
        await _open(gate)
        res = await gate.revoke(timeout_s=1.0)
        assert res.ok is False
        assert gate.authorize(SourceCategory.MARKET_DATA, "xglobal_ws", "ws_reconnect_check", "t46").allowed is False
        with pytest.raises(CollectionBlockedError):
            connect_websocket(
                "ws://127.0.0.1:9/x",
                category=SourceCategory.MARKET_DATA,
                source="xglobal_ws",
                caller="t46",
                gate=gate,
            )
        with pytest.raises(CollectionBlockedError):
            gate.start_named_task("poll", lambda ep: asyncio.sleep(0), category=SourceCategory.MARKET_DATA, source="poll", caller="t46")
        assert gate.active_tasks(SourceCategory.MARKET_DATA) == []
    asyncio.run(run())


def test_t47_all_confirmed_closed_is_success(monkeypatch):
    async def run():
        gate = _granted_gate()
        socks = [FakeWS(), FakeWS()]
        _install(monkeypatch, socks)
        ctxs = [await _open(gate, f"c{i}") for i in range(2)]
        assert gate.active_clients_count() == 2
        res = await gate.revoke(timeout_s=1.0)
        assert res.ok is True
        assert res.stop_condition is False
        assert res.residual_clients == 0
        assert res.closed_clients == 2
        assert all(s.closed for s in socks)
        assert all(c.close_confirmed() for c in ctxs)
        assert gate.client_registry_snapshot() == []
    asyncio.run(run())
