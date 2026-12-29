import time

from app.method_discovery import (
    CLASSIC_COHORT_CAP,
    COMBINED_FEATURES,
    COMBINED_MODEL,
    MethodDiscovery,
)


def _bars(n=80, start=1_700_000_000_000, step=900_000):
    bars = []
    price = 100.0
    for i in range(n):
        o = price
        c = price + (1.2 if i % 3 else -0.8) + (0.4 if i % 5 == 0 else -0.2)
        bars.append({
            "open_time_ms": start + i * step,
            "open": o,
            "high": max(o, c) + 0.3,
            "low": min(o, c) - 0.3,
            "close": c,
        })
        price = c
    return bars


def test_classic_cohort_does_not_change_existing_variants(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    before = [
        (r["id"], r["active"], r["created_at_ms"], r["family"])
        for r in eng._conn.execute("SELECT id, active, created_at_ms, family FROM discovery_variants")
    ]
    added = eng.ensure_classic_cohort(int(time.time() * 1000))
    assert added == 13
    assert eng.ensure_classic_cohort(int(time.time() * 1000)) == 0
    after = {
        r["id"]: (r["active"], r["created_at_ms"], r["family"])
        for r in eng._conn.execute("SELECT id, active, created_at_ms, family FROM discovery_variants")
    }
    for vid, active, created, family in before:
        assert after[vid] == (active, created, family)
    rows = list(eng._conn.execute(
        "SELECT family, domain FROM discovery_variants WHERE cohort='classic_tools' AND active=1"
    ))
    families = {r["family"] for r in rows}
    assert families == {
        "pullback", "sr_breakout", "sr_bounce", "engulfing", "rsi",
        "ma_cross", "bollinger", "htf_confirm", "frozen_logit", "combined_tools",
        "swing_structure", "double_reversal",
    }
    combined_domains = {r["domain"] for r in rows if r["family"] == "combined_tools"}
    assert combined_domains == {"XGLOBAL_OTC", "XGLOBAL_REAL"}
    assert len(rows) <= CLASSIC_COHORT_CAP
    status = eng.status()
    assert status["active_count"] == len(before)
    assert status["classic_cohort_active"] == 13
    assert status["DECISION"] == "AGUARDAR"
    assert status["REAL_ORDERS"] == 0
    registry = eng._conn.execute("SELECT COUNT(*) AS n FROM variant_registry").fetchone()["n"]
    assert registry == len(before) + 13


def test_every_family_is_an_input_of_the_combined_model(tmp_path):
    expected = {
        "sign_entropy", "autocorr_regime", "pattern_match", "round_number", "market_breadth",
        "candle_flow", "change_point", "online_logit", "move_speed", "move_acceleration",
        "exhaustion", "trend_vol_context", "cross_asset_lead", "pullback", "sr_breakout",
        "sr_bounce", "engulfing", "rsi", "ma_cross", "bollinger", "htf_confirm", "frozen_logit", "swing_structure", "double_reversal",
    }
    assert set(COMBINED_FEATURES) == expected
    for domain, spec in COMBINED_MODEL.items():
        assert spec["features"] == COMBINED_FEATURES
        assert len(spec["weights"]) == len(COMBINED_FEATURES) + 1
    eng = MethodDiscovery(tmp_path / "d.db")
    bars = _bars()
    cand = {"domain": "XGLOBAL_REAL", "interval": "15m", "id": "combined"}
    seen = []
    original = eng._tool_signal

    def wrapped(family, param, cand, bars, i, symbol, breadth):
        seen.append(family)
        return original(family, param, cand, bars, i, symbol, breadth)

    eng._tool_signal = wrapped
    eng._combined_direction(cand, bars, 60, "BTCUSDT", {})
    assert expected - {"online_logit", "frozen_logit"} <= set(seen)
    assert eng._causal_online_logit("BTCUSDT", "15m", bars, 60) in (-1, 0, 1)


def test_classic_signals_return_direction_or_abstain(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    bars = _bars(120)
    cand = {"domain": "XGLOBAL_OTC", "interval": "15m", "id": "x"}
    for family, param in (
        ("pullback", 5), ("sr_breakout", 10), ("sr_bounce", 20), ("engulfing", 1),
        ("rsi", 7), ("ma_cross", 8), ("bollinger", 1), ("htf_confirm", 1),
        ("frozen_logit", 1), ("combined_tools", 1), ("swing_structure", 2), ("double_reversal", 1),
    ):
        value = eng._tool_signal(family, param, cand, bars, 90, "BTCUSDT.OTC", {})
        assert value in (-1, 0, 1)


def test_combined_prediction_is_written_before_outcome(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    now = int(time.time() * 1000)
    eng.ensure_classic_cohort(now - 3_600_000)
    row = eng._conn.execute(
        "SELECT * FROM discovery_variants WHERE family='combined_tools' AND domain='XGLOBAL_REAL'"
    ).fetchone()
    assert row is not None
    step = 900_000
    start = now - 80 * step
    bars = _bars(80, start=start, step=step)
    for symbol in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        for b in bars:
            eng._conn.execute(
                """INSERT OR IGNORE INTO discovery_candles
                   (symbol, domain, interval, open_time_ms, open, high, low, close)
                   VALUES (?,?,?,?,?,?,?,?)""",
                (symbol, "XGLOBAL_REAL", "15m", b["open_time_ms"], b["open"], b["high"], b["low"], b["close"]),
            )
    eng._conn.commit()
    eng._combined_direction = lambda *args, **kwargs: 1
    eng.record_ledger(now)
    logged = list(eng._conn.execute(
        "SELECT written_at_ms, decision_ts, state, direction FROM prediction_ledger WHERE model_id=?",
        (row["id"],),
    ))
    assert logged
    for item in logged:
        assert int(item["written_at_ms"]) < int(item["decision_ts"]) + step
        assert int(item["direction"]) == 1
        assert item["state"] != "SETTLED"


def test_swing_pivot_ignores_unconfirmed_future_bars(tmp_path):
    eng = MethodDiscovery(tmp_path / "d.db")
    bars = _bars(90)
    i = 50
    before = eng._swing_structure(bars, i)
    changed = [dict(b) for b in bars]
    for j in range(i + 1, len(changed)):
        changed[j]["high"] += 50
        changed[j]["low"] -= 50
        changed[j]["close"] += 20
    assert eng._swing_structure(changed, i) == before
    assert eng._double_reversal(changed, i) == eng._double_reversal(bars, i)
