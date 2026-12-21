"""Testes de regressão para o horário nominal do fluxo experimental."""

from types import SimpleNamespace

from app.candles import Candle
from app.service import Hub


def _frames_5m(symbol: str, start: int) -> list[Candle]:
    return [
        Candle(
            symbol, "5m", start + index * 300_000,
            100.0, 101.0, 99.0, 100.5, 1.0,
            "LIVE_WS", start + (index + 1) * 300_000,
        )
        for index in range(30)
    ]


def test_touch_experimental_uses_nominal_m1_close_time():
    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 300_000
    calls = {"settled": [], "opened": []}

    hub = object.__new__(Hub)
    hub.interval = "5m"
    hub.experimental = SimpleNamespace(
        settle_due_candle=lambda candle: calls["settled"].append(candle),
        try_open=lambda **kwargs: calls["opened"].append(kwargs),
    )
    hub._quality = lambda _symbol: (1.0, True)
    hub._frames = lambda _symbol, _interval: _frames_5m(symbol, start)
    hub.probability_panel = lambda _interval: {
        "rows": [{"symbol": symbol, "suggestion": "COMPRA", "horizon": 1}]
    }
    hub.store = SimpleNamespace(account=lambda: {"hypothetical_payout": 0.8})

    candle = Candle(
        symbol, "1m", start + 4 * 60_000,
        100.0, 101.0, 99.0, 100.5, 1.0,
        "LIVE_WS", start + 5 * 60_000 + 250,
    )

    # Executa o método real: antes da correção, isso lançava NameError.
    hub._touch_experimental(candle)

    assert calls["settled"] == [candle]
    assert len(calls["opened"]) == 1
    assert calls["opened"][0]["now_ms"] == start + 5 * 60_000
    assert calls["opened"][0]["now_ms"] != candle.received_at_ms


def test_touch_experimental_skips_non_boundary_m1_close():
    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 300_000
    settled = []

    hub = object.__new__(Hub)
    hub.interval = "5m"
    hub.experimental = SimpleNamespace(
        settle_due_candle=lambda candle: settled.append(candle),
    )
    hub._quality = lambda _symbol: (_ for _ in ()).throw(
        AssertionError("não deve consultar qualidade fora do fechamento M5")
    )

    candle = Candle(
        symbol, "1m", start + 60_000,
        100.0, 101.0, 99.0, 100.5, 1.0,
        "LIVE_WS", start + 120_000,
    )

    hub._touch_experimental(candle)

    assert settled == [candle]


def test_closed_candle_pipeline_isolates_and_audits_independent_stage_failures(monkeypatch):
    from app import service as service_module

    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 300_000
    events = []

    class AuditStore:
        def audit(self, kind, payload):
            events.append((kind, payload))

    hub = object.__new__(Hub)
    hub.store = AuditStore()
    hub.artifact = {"assets": {}}
    hub._quality = lambda _symbol: (1.0, True)
    hub._auto_consider = lambda candle, decision, fresh: events.append(("auto_consider", {}))

    def fail(*_args, **_kwargs):
        raise RuntimeError("falha simulada")

    monkeypatch.setattr(service_module, "resolve_due_decisions", fail)
    hub._settle_due = fail
    hub._touch_experimental = fail

    candle = Candle(
        symbol, "1m", start + 60_000,
        100.0, 101.0, 99.0, 100.5, 1.0,
        "LIVE_WS", start + 120_000,
    )
    hub._on_closed_m1(candle)

    audited_stages = {
        payload["stage"]
        for kind, payload in events
        if kind == "candle_pipeline_stage_error"
    }
    assert audited_stages == {
        "resolve_due_decisions", "settle_paper", "touch_experimental"
    }
    assert any(kind == "auto_consider" for kind, _payload in events)


def test_pending_decision_failure_does_not_block_other_decisions():
    from app.service import resolve_due_decisions

    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 60_000
    rows = [
        {"id": 1, "interval": "1m", "horizon": 1, "close_at_decision": 100.0,
         "decided_at_ms": start, "signal": "COMPRA"},
        {"id": 2, "interval": "1m", "horizon": 1, "close_at_decision": 100.0,
         "decided_at_ms": start, "signal": "COMPRA"},
    ]
    audit = []
    resolved = []

    class DecisionStore:
        def pending_decisions(self, _symbol):
            return rows

        def candle_close_at(self, _symbol, close_at_ms):
            return {"close": 100.0 if close_at_ms == start else 101.0}

        def resolve_decision(self, decision_id, outcome, exit_close, due_at_ms):
            if decision_id == 1:
                raise RuntimeError("falha simulada")
            resolved.append((decision_id, outcome, exit_close, due_at_ms))

        def audit(self, kind, payload):
            audit.append((kind, payload))

    candle = Candle(
        symbol, "1m", start + 60_000,
        101.0, 101.0, 101.0, 101.0, 1.0,
        "LIVE_WS", start + 120_000,
    )
    assert resolve_due_decisions(DecisionStore(), candle) == 1
    assert resolved == [(2, "alta", 101.0, start + 60_000)]
    assert audit[0][0] == "candle_pipeline_stage_error"
    assert audit[0][1]["decision_id"] == 1


def test_paper_trade_settlement_failure_does_not_skip_decision_resolution():
    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 60_000
    audit = []
    resolved = []
    trade = {
        "id": 7, "symbol": symbol, "opened_at_ms": start,
        "entry_close": 100.0, "horizon": 1, "decision_id": 9,
    }

    class SettlementStore:
        def open_trades(self):
            return [trade]

        def candle_close_at(self, _symbol, close_at_ms):
            return {"close": 100.0} if close_at_ms == start else None

        def resolve_decision(self, *args):
            resolved.append(args)

        def audit(self, kind, payload):
            audit.append((kind, payload))

    hub = object.__new__(Hub)
    hub.store = SettlementStore()
    hub.artifact = {"assets": {symbol: {"timeframe": "1m"}}}

    def fail_settlement(*_args, **_kwargs):
        raise RuntimeError("falha simulada no paper.settle")

    hub.paper = SimpleNamespace(settle=fail_settlement)
    candle = Candle(
        symbol, "1m", start,
        101.0, 101.0, 101.0, 101.0, 1.0,
        "LIVE_WS", start + 60_000,
    )

    hub._settle_due(candle)

    assert len(audit) == 1
    assert audit[0][0] == "candle_pipeline_stage_error"
    assert audit[0][1]["stage"] == "paper_trade_settlement"
    assert resolved == [(9, "alta", 101.0, start + 60_000)]


def test_market_analysis_failure_is_audited_and_auto_stage_still_runs():
    symbol = "BTCUSDT.OTC"
    start = 1_700_000_000_000
    start -= start % 300_000
    events = []

    class AuditStore:
        def audit(self, kind, payload):
            events.append((kind, payload))

    hub = object.__new__(Hub)
    hub.store = AuditStore()
    hub.artifact = {"assets": {}}
    hub._quality = lambda _symbol: (_ for _ in ()).throw(
        RuntimeError("falha simulada na análise")
    )
    hub._auto_consider = lambda candle, decision, fresh: events.append(
        ("auto_consider", {"signal": decision["signal"], "fresh": fresh})
    )

    candle = Candle(
        symbol, "1m", start + 60_000,
        100.0, 101.0, 99.0, 100.5, 1.0,
        "LIVE_WS", start + 120_000,
    )
    hub._on_closed_m1(candle)

    assert any(
        kind == "candle_pipeline_stage_error"
        and payload["stage"] == "market_analysis"
        for kind, payload in events
    )
    assert any(kind == "auto_consider" for kind, _payload in events)
