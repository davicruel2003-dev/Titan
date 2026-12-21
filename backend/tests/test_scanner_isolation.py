"""Regressões para isolamento de falhas por ativo no scanner."""

from types import SimpleNamespace

from app.safety import ASSETS
from app.scanner import Scanner


def test_one_asset_evaluation_failure_does_not_block_remaining_assets():
    audit_events = []
    calls = []

    class AuditStore:
        def audit(self, kind, payload):
            audit_events.append((kind, payload))

    hub = SimpleNamespace(store=AuditStore())
    scanner = Scanner()

    def evaluate(_hub, symbol, *_args, **_kwargs):
        calls.append(symbol)
        if symbol == ASSETS[0]:
            raise RuntimeError("falha simulada de um ativo")
        return {"symbol": symbol}

    scanner._evaluate_one = evaluate
    evaluated, errors = scanner._evaluate_assets(
        hub=hub,
        now_ms=1_800_000_000_000,
        enabled=False,
        panels={},
        trades=[],
        open_symbols=set(),
        max_open=1,
        is_sniper=False,
    )

    assert calls == list(ASSETS)
    assert [row["symbol"] for row in evaluated] == list(ASSETS[1:])
    assert errors == [{
        "symbol": ASSETS[0],
        "stage": "evaluation",
        "error": "RuntimeError",
        "at_ms": 1_800_000_000_000,
    }]
    assert audit_events == [("scanner_symbol_stage_error", errors[0])]


def test_scanner_audit_failure_does_not_stop_other_asset_evaluations():
    calls = []

    class BrokenAuditStore:
        def audit(self, *_args, **_kwargs):
            raise RuntimeError("falha simulada de auditoria")

    hub = SimpleNamespace(store=BrokenAuditStore())
    scanner = Scanner()

    def evaluate(_hub, symbol, *_args, **_kwargs):
        calls.append(symbol)
        if symbol == ASSETS[0]:
            raise ValueError("falha simulada de um ativo")
        return {"symbol": symbol}

    scanner._evaluate_one = evaluate
    evaluated, errors = scanner._evaluate_assets(
        hub=hub,
        now_ms=1_800_000_000_000,
        enabled=False,
        panels={},
        trades=[],
        open_symbols=set(),
        max_open=1,
        is_sniper=False,
    )

    assert calls == list(ASSETS)
    assert len(evaluated) == len(ASSETS) - 1
    assert errors[0]["error"] == "ValueError"
