"""Frente AJ: regressão anti-lookahead das features e da revisão shadow da evolução."""

import math
from types import SimpleNamespace

import pytest

from app.candles import Candle
from app.evolution import Evolution, _feature_candles_at, _shadow_closes_at
from app.store import Store

M = 60_000
START = 1_700_000_000_000 - (1_700_000_000_000 % (15 * M))
SYMBOL = "BTCUSDT.OTC"


def _row(i, close=None, interval_ms=M, **over):
    price = 10.0 + i * 0.1 if close is None else close
    row = {
        "symbol": SYMBOL,
        "interval": "1m",
        "open_time_ms": START + i * interval_ms,
        "open": price,
        "high": price + 0.2,
        "low": price - 0.1,
        "close": price + 0.05,
        "volume": 1.0,
        "source": "REST_HISTORICAL",
        "received_at_ms": START + (i + 1) * interval_ms,
        "complete": 1,
        "integrity_ok": 1,
    }
    row.update(over)
    return row


def _closes(rows):
    return [r["close"] for r in rows]


def _legacy_select(candles, opened):
    """Critério anterior da main (open_time_ms <= opened), só para reproduzir a falha."""
    return [c for c in candles if int(c["open_time_ms"]) <= opened]


# 1. Candle fechado exatamente no instante de corte -> incluído.
def test_candle_closed_exactly_at_cutoff_is_included():
    rows = [_row(0), _row(1)]
    cutoff = START + 2 * M
    assert _closes(_feature_candles_at(rows, cutoff, "1m")) == _closes(rows)


# 2. Candle ainda aberto -> rejeitado.
def test_candle_still_open_at_cutoff_is_rejected():
    rows = [_row(0), _row(1)]
    cutoff = START + M + 30_000  # candle 1 abriu, ainda não fechou
    assert _closes(_feature_candles_at(rows, cutoff, "1m")) == _closes([_row(0)])


# 3. Candle fechado depois do corte -> rejeitado.
def test_candle_closing_after_cutoff_is_rejected():
    rows = [_row(0), _row(1), _row(2)]
    cutoff = START + 2 * M - 1
    assert _closes(_feature_candles_at(rows, cutoff, "1m")) == _closes([_row(0)])


# 4. Candle futuro -> rejeitado.
def test_future_candle_is_rejected():
    rows = [_row(0), _row(5), _row(9)]
    cutoff = START + M
    assert _closes(_feature_candles_at(rows, cutoff, "1m")) == _closes([_row(0)])


# 5. Timestamp inválido -> rejeitado / fail-closed.
@pytest.mark.parametrize("bad", [None, "abc", "", -M, float("nan"), float("inf"), True, START + 1, [1], {}])
def test_invalid_candle_timestamp_is_rejected(bad):
    rows = [_row(0), _row(1, open_time_ms=bad)]
    assert _closes(_feature_candles_at(rows, START + 10 * M, "1m")) == _closes([_row(0)])


@pytest.mark.parametrize("bad_cutoff", [None, "abc", -1, float("nan"), float("inf"), True])
def test_invalid_cutoff_fails_closed(bad_cutoff):
    assert _feature_candles_at([_row(0)], bad_cutoff, "1m") == []


def test_incomplete_or_untrusted_candles_are_rejected():
    rows = [
        _row(0),
        _row(1, complete=0),
        _row(2, integrity_ok=0),
        _row(3, source="SYNTHETIC"),
        _row(4, close=float("nan")),
    ]
    assert _closes(_feature_candles_at(rows, START + 10 * M, "1m")) == _closes([_row(0)])


# 6. Intervalos diferentes.
@pytest.mark.parametrize("interval,bar", [("1m", M), ("5m", 5 * M), ("15m", 15 * M), ("1h", 60 * M)])
def test_different_intervals_use_their_own_close_time(interval, bar):
    rows = [_row(0, interval_ms=bar), _row(1, interval_ms=bar)]
    # Corte no meio do segundo candle: só o primeiro fechou.
    assert len(_feature_candles_at(rows, START + bar + bar // 2, interval)) == 1
    # Corte exatamente no fechamento do segundo: ambos.
    assert len(_feature_candles_at(rows, START + 2 * bar, interval)) == 2


@pytest.mark.parametrize("interval", ["2m", "", None, "1d"])
def test_unknown_interval_fails_closed(interval):
    assert _feature_candles_at([_row(0)], START + 10 * M, interval) == []


# 7. Ausência de candles elegíveis.
def test_no_eligible_candles_returns_empty():
    assert _feature_candles_at([], START, "1m") == []
    assert _feature_candles_at(None, START, "1m") == []
    assert _feature_candles_at([_row(3), _row(4)], START + M, "1m") == []


# 8. Dados fora de ordem -> ordem cronológica.
def test_out_of_order_input_is_returned_chronologically():
    rows = [_row(2), _row(0), _row(3), _row(1)]
    got = _feature_candles_at(rows, START + 10 * M, "1m")
    assert _closes(got) == _closes([_row(0), _row(1), _row(2), _row(3)])


# 9. Duplicatas.
def test_duplicate_timestamps_are_deduplicated():
    rows = [_row(0), _row(1), _row(1), _row(2), _row(0)]
    got = _feature_candles_at(rows, START + 10 * M, "1m")
    assert _closes(got) == _closes([_row(0), _row(1), _row(2)])


# Regressão: reproduz a falha anterior (open_time_ms <= opened) e prova o bloqueio.
@pytest.mark.parametrize("opened", [START + 3 * M, START + 3 * M + 25_000])
def test_regression_legacy_open_time_rule_leaked_unfinished_candle(opened):
    rows = [_row(i) for i in range(6)]
    legacy = _legacy_select(rows, opened)
    assert any(c["open_time_ms"] + M > opened for c in legacy), "a regra antiga incluía candle não fechado"
    fixed = _feature_candles_at(rows, opened, "1m")
    assert all(START + (i + 1) * M <= opened for i in range(len(fixed)))
    assert len(fixed) == 3
    assert len(legacy) == 4


def _insert(store, i, close=None):
    r = _row(i, close)
    store.insert_candle(Candle(
        symbol=r["symbol"], interval="1m", open_time_ms=r["open_time_ms"], open=r["open"],
        high=r["high"], low=r["low"], close=r["close"], volume=r["volume"], source=r["source"],
        received_at_ms=r["received_at_ms"], complete=True, integrity_ok=True,
    ))


def _trade(store, opened, result="WIN"):
    store.add_auto_trade({
        "symbol": SYMBOL, "direction": "COMPRA", "stake": 1, "label": "TESTE", "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO", "payout_rate": 0.8, "payout_label": "PAYOUT SUPOSTO",
        "result": result, "pnl": 0.8, "balance_after": 20.8, "opened_at_ms": opened,
        "closed_at_ms": opened + M, "horizon": 1, "entry_close": 10, "interval": "1m",
        "signal_source": "suggestion",
    })


# 10. Ausência de lookahead em toda a janela, ponta a ponta via ingest_settled.
def test_ingest_settled_feature_window_has_no_lookahead(tmp_path):
    store = Store(tmp_path / "aj.db")
    for i in range(30):
        _insert(store, i)
    opened = START + 25 * M + 10_000  # entrada durante o candle 25, ainda em formação
    _trade(store, opened)
    hub = SimpleNamespace(store=store, auto=SimpleNamespace(store=store))
    assert Evolution(store).ingest_settled(hub, opened + 2 * M) == 1
    sample = store.learning_samples()[0]
    assert sample["features"]["n"] == 25  # candles 0..24; o legado gravava 26


def test_ingest_settled_window_unchanged_when_entry_is_on_candle_boundary(tmp_path):
    store = Store(tmp_path / "aj2.db")
    for i in range(30):
        _insert(store, i)
    opened = START + 25 * M  # candle 24 fechou exatamente na entrada
    _trade(store, opened)
    hub = SimpleNamespace(store=store, auto=SimpleNamespace(store=store))
    Evolution(store).ingest_settled(hub, opened + 2 * M)
    assert store.learning_samples()[0]["features"]["n"] == 25


def test_shadow_review_uses_only_candles_closed_by_entry(tmp_path):
    store = Store(tmp_path / "aj3.db")
    for i in range(40):
        _insert(store, i)
    hub = SimpleNamespace(store=store, auto=SimpleNamespace(store=store))
    opened = START + 20 * M + 5_000
    closes_1m = _shadow_closes_at(hub, SYMBOL, opened, "1m")
    assert len(closes_1m) == 20
    closes_15m = _shadow_closes_at(hub, SYMBOL, START + 30 * M, "15m")
    assert len(closes_15m) == 2  # baldes 0..14 e 15..29; 30..39 ainda incompleto
    assert _shadow_closes_at(hub, SYMBOL, START + 30 * M - 1, "15m") == closes_15m[:1]


def test_shadow_review_ignores_future_frames_end_to_end(tmp_path, monkeypatch):
    store = Store(tmp_path / "aj4.db")
    for i in range(40):
        _insert(store, i)
    opened = START + 20 * M
    _trade(store, opened, "LOSS")
    trade_id = store.settled_auto_trades()[0]["id"]
    store.add_evolution_rule({
        "rule_key": "rsi_extremo", "name": "x", "cause": "x", "rule_text": "x", "status": "EM TESTE",
        "proposed_at_ms": 1, "symbol": SYMBOL, "expiry": "1m", "trade_id": 0, "what_happened": "x", "reason": "x",
    })
    seen = []
    import app.evolution as evo_mod
    original = evo_mod.rule_blocks

    def spy(rule_key, direction, closes_15m, closes_1m, fresh, entry_ms):
        seen.append((list(closes_1m), list(closes_15m)))
        return original(rule_key, direction, closes_15m, closes_1m, fresh, entry_ms)

    monkeypatch.setattr(evo_mod, "rule_blocks", spy)
    hub = SimpleNamespace(store=store, auto=SimpleNamespace(store=store),
                          _frames=lambda *a, **k: (_ for _ in ()).throw(AssertionError("frames atuais não podem ser usados")))
    Evolution(store)._review_rules(hub, opened + 60 * M)
    assert trade_id
    assert seen and len(seen[0][0]) == 20
