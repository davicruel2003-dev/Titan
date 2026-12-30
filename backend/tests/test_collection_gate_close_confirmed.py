"""Contrato explícito de confirmação de fechamento: somente close_confirmed is True remove o cliente."""

from __future__ import annotations

import asyncio

from app.collection_gate import (
    CLIENT_ACTIVE,
    CLIENT_FAILED,
    CollectionGate,
    GatedAsyncHttpClient,
    SourceCategory,
    connect_websocket,
    create_async_http_client,
)


class Client:
    def __init__(self, *, delay: float = 0.0, **attrs):
        self.delay = delay
        self.close_calls = 0
        for k, v in attrs.items():
            setattr(self, k, v)

    async def aclose(self):
        self.close_calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)


class RaisingClient(Client):
    @property
    def close_confirmed(self):
        raise RuntimeError("acesso a close_confirmed falhou")


def _gate(*clients):
    g = CollectionGate()
    ep = g.grant_for_isolated_test(SourceCategory.MARKET_DATA)
    for c in clients:
        g.register_client(c, ep, SourceCategory.MARKET_DATA)
    return g


def _entry(g, c):
    return [e for e in g._clients if e[0] is c]


def _assert_gate_closed(g):
    assert g.authorize(SourceCategory.MARKET_DATA, "cc", "op", "test").allowed is False
    assert g.authorize(SourceCategory.PERSISTENCE_EXTERNAL, "neon_postgres", "op", "test").allowed is False


def _assert_retained(g, c, res, residual=1):
    entries = _entry(g, c)
    assert len(entries) == 1
    assert entries[0][3] == CLIENT_FAILED
    assert g.client_state(c) == CLIENT_FAILED
    assert res.ok is False
    assert res.stop_condition is True
    assert res.residual_clients == residual
    assert res.closed_clients + res.residual_clients >= 1
    _assert_gate_closed(g)

    # Nenhum caminho alternativo remove um cliente sem confirmação explícita.
    g.confirm_client_closed(c)
    g.unregister_client(c)
    g.revoke_sync()
    entries = _entry(g, c)
    assert len(entries) == 1
    assert entries[0][3] == CLIENT_FAILED
    _assert_gate_closed(g)


async def _unconfirmed_case(c):
    g = _gate(c)
    assert g.client_state(c) == CLIENT_ACTIVE
    res = await g.revoke(timeout_s=1.0)
    assert g._close_confirmed(c) is False
    assert res.closed_clients == 0
    _assert_retained(g, c, res)
    retry = await g.revoke(timeout_s=1.0)
    assert c.close_calls == 2
    _assert_retained(g, c, retry)


def test_cc01_close_confirmed_true(monkeypatch):
    async def run():
        c = Client(close_confirmed=True)
        g = _gate(c)
        res = await g.revoke(timeout_s=1.0)
        assert res.ok is True
        assert res.stop_condition is False
        assert res.residual_clients == 0
        assert res.closed_clients == 1
        assert _entry(g, c) == []
        _assert_gate_closed(g)

        # Clientes reais do gate também fornecem confirmação explícita booleana.
        import websockets

        class WS:
            closed = False

            async def close(self):
                self.closed = True

        ws = WS()

        class CM:
            async def __aenter__(self):
                return ws

            async def __aexit__(self, *a):
                return False

        monkeypatch.setattr(websockets, "connect", lambda url, **kw: CM())
        g = _gate()
        wsctx = connect_websocket("ws://127.0.0.1:9/x", category=SourceCategory.MARKET_DATA,
                                  source="cc", caller="test", gate=g)
        await wsctx.__aenter__()
        http = create_async_http_client(category=SourceCategory.MARKET_DATA,
                                        source="cc", caller="test", gate=g)
        assert isinstance(http, GatedAsyncHttpClient)
        assert wsctx.close_confirmed() is False
        assert http.close_confirmed() is False
        res = await g.revoke(timeout_s=1.0)
        assert wsctx.close_confirmed() is True
        assert http.close_confirmed() is True
        assert res.ok is True
        assert res.closed_clients == 2
        assert g._clients == []
        _assert_gate_closed(g)

    asyncio.run(run())


def test_cc02_close_confirmed_false():
    asyncio.run(_unconfirmed_case(Client(close_confirmed=False)))


def test_cc03_close_confirmed_missing():
    c = Client()
    assert not hasattr(c, "close_confirmed")
    asyncio.run(_unconfirmed_case(c))


def test_cc04_close_confirmed_none():
    asyncio.run(_unconfirmed_case(Client(close_confirmed=None)))


def test_cc05_close_confirmed_invalid_values():
    async def run():
        for value in (1, "true", object(), [True], lambda: 1, lambda: "true", lambda: None):
            await _unconfirmed_case(Client(close_confirmed=value))

    asyncio.run(run())


def test_cc06_close_confirmed_property_raises():
    asyncio.run(_unconfirmed_case(RaisingClient()))


def test_cc07_unconfirmed_after_timeout():
    async def run():
        for c in (Client(delay=1.0), Client(delay=1.0, close_confirmed=True)):
            g = _gate(c)
            res = await g.revoke(timeout_s=0.02)
            assert res.closed_clients == 0
            entries = _entry(g, c)
            assert len(entries) == 1 and entries[0][3] == CLIENT_FAILED
            assert res.ok is False
            assert res.stop_condition is True
            assert res.residual_clients == 1
            _assert_gate_closed(g)
            if not hasattr(c, "close_confirmed"):
                _assert_retained(g, c, res)
            # Nova tentativa continua localizando o cliente pendente.
            retry = await g.revoke(timeout_s=0.02)
            assert c.close_calls == 2
            assert len(_entry(g, c)) == 1
            assert _entry(g, c)[0][3] == CLIENT_FAILED
            assert retry.ok is False
            assert retry.stop_condition is True
            assert retry.residual_clients == 1
            _assert_gate_closed(g)

    asyncio.run(run())


def test_cc08_mixed_confirmed_and_unconfirmed():
    async def run():
        good = Client(close_confirmed=lambda: True)
        bad = Client()
        g = _gate(good, bad)
        res = await g.revoke(timeout_s=1.0)
        assert _entry(g, good) == []
        assert res.closed_clients == 1
        assert [e[0] for e in g._clients] == [bad]
        _assert_retained(g, bad, res)

    asyncio.run(run())


def test_cc09_retry_after_explicit_confirmation():
    async def run():
        c = Client()
        g = _gate(c)
        first = await g.revoke(timeout_s=1.0)
        _assert_retained(g, c, first)

        c.close_confirmed = True
        second = await g.revoke(timeout_s=1.0)
        assert c.close_calls == 2
        assert second.ok is True
        assert second.stop_condition is False
        assert second.residual_clients == 0
        assert second.closed_clients == 1
        assert _entry(g, c) == []
        _assert_gate_closed(g)

    asyncio.run(run())


def test_cc10_concurrent_revokes_with_unconfirmed_client():
    async def run():
        c = Client(delay=0.02)
        g = _gate(c)
        results = await asyncio.gather(g.revoke(timeout_s=1.0), g.revoke(timeout_s=1.0))
        assert results[1].previous_epoch == results[0].new_epoch
        for res in results:
            _assert_retained(g, c, res)
        assert c.close_calls == 2

    asyncio.run(run())
