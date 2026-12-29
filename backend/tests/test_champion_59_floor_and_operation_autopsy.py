"""Piso de 59% e analisador operação a operação 5m/15m/30m."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from app.all_assets_scanner import (
    BELOW_59_PCT_FLOOR,
    MIN_CHAMPION_ACCURACY,
    meets_champion_accuracy_floor,
    select_dynamic_champion_asset,
    select_multi_asset_ranking,
)
from app.operation_autopsy import build_operation_autopsy, summarize_operations
from app.shadow_modes import mode_discard_state


def _opp(symbol, interval, direction, n, hit_rate, lcb, ev85, above_be=True):
    wins = int(round(n * hit_rate))
    return {
        "symbol": symbol,
        "interval": interval,
        "direction": direction,
        "settled_outcomes": n,
        "wins": wins,
        "losses": n - wins,
        "hit_rate": hit_rate,
        "wilson_lcb_95": lcb,
        "ev_85": ev85,
        "above_breakeven_85": above_be,
    }


def test_floor_constant_is_59_percent():
    assert MIN_CHAMPION_ACCURACY == 0.59
    assert meets_champion_accuracy_floor({"hit_rate": 0.59})
    assert not meets_champion_accuracy_floor({"hit_rate": 0.589744})
    assert meets_champion_accuracy_floor({"settled_outcomes": 100, "wins": 60})


def test_champion_below_59_is_not_selected():
    weak = _opp("XRPUSDT", "5m", "PUT", 156, 92 / 156, 0.51, 0.09)
    strong = _opp("ADAUSDT", "5m", "PUT", 100, 0.60, 0.50, 0.11)
    selected = select_dynamic_champion_asset([weak, strong])
    champ = selected["current_champion_asset"]
    assert champ is not None
    assert champ["symbol"] == "ADAUSDT"
    assert champ["hit_rate"] >= 0.59


def test_champion_exact_5897_does_not_qualify_alone():
    weak = _opp("XRPUSDT", "5m", "PUT", 156, 92 / 156, 0.51, 0.09)
    selected = select_dynamic_champion_asset([weak])
    assert selected["current_champion_asset"] is None


def test_multi_asset_marks_below_59_floor():
    weak = _opp("XRPUSDT", "5m", "PUT", 156, 92 / 156, 0.51, 0.09)
    strong = _opp("ADAUSDT", "5m", "PUT", 100, 0.60, 0.50, 0.11)
    ranked = select_multi_asset_ranking([weak, strong])
    active = {a["symbol"] for a in ranked["active_assets"]}
    assert "ADAUSDT" in active
    assert "XRPUSDT" not in active
    cut = {r["symbol"]: r for r in ranked["live_asset_ranking"]}
    assert cut["XRPUSDT"]["cut_reason"] == BELOW_59_PCT_FLOOR
    assert cut["XRPUSDT"]["qualified"] is False


def test_mode_below_59_is_not_selectable():
    daily = {"n": 10, "wins": 5, "hit_rate": 0.50, "simulated_profit_usd_1x": 0.5}
    window = {"n": 20, "wins": 11, "hit_rate": 0.55, "simulated_profit_usd_1x": 1.0}
    selectable, status, reason = mode_discard_state(daily, window)
    assert selectable is False
    assert reason == "BELOW_59_PCT_FLOOR"
    assert status == "DISCARDED_BELOW_59_PCT_FLOOR"


def test_mode_at_59_stays_selectable_when_profitable():
    daily = {"n": 10, "wins": 6, "hit_rate": 0.60, "simulated_profit_usd_1x": 1.0}
    window = {"n": 100, "wins": 59, "hit_rate": 0.59, "simulated_profit_usd_1x": 2.0}
    selectable, status, reason = mode_discard_state(daily, window)
    assert selectable is True
    assert reason is None
    assert status == "ACTIVE_PROFITABLE"


def test_operation_summary_marks_loss_cause_and_streak():
    trades = [
        {"entry_time_ms": 1798217100000, "symbol": "XRPUSDT", "timeframe": "5m", "direction": "PUT", "outcome": "LOSS", "hit": 0, "regime": "RANGING", "volatility_bucket": "MEDIUM", "rsi": 40.0, "bb_z": -1.0},
        {"entry_time_ms": 1798217400000, "symbol": "XRPUSDT", "timeframe": "5m", "direction": "PUT", "outcome": "LOSS", "hit": 0, "regime": "RANGING", "volatility_bucket": "MEDIUM", "rsi": 45.0, "bb_z": -0.4},
        {"entry_time_ms": 1798217700000, "symbol": "XRPUSDT", "timeframe": "5m", "direction": "PUT", "outcome": "WIN", "hit": 1, "regime": "TREND_UP", "volatility_bucket": "MEDIUM", "rsi": 72.0, "bb_z": 1.4},
    ]
    summary = summarize_operations(trades)
    assert summary["n"] == 3
    assert summary["wins"] == 1
    assert summary["losses"] == 2
    assert summary["max_loss_streak"] == 2
    assert summary["operations"][0]["loss_cause"] == "PUT_SEM_ESTICAMENTO_RSI_ABAIXO_50"
    assert summary["operations"][1]["loss_streak_before"] == 1
    assert summary["operations"][2]["loss_cause"] is None
    assert summary["below_59_pct_floor"] is True


def _seed(db: Path) -> None:
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE shadow_predictions (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          symbol TEXT, domain TEXT, interval TEXT,
          basis_open_time_ms INTEGER, prediction TEXT,
          hit INTEGER, outcome TEXT, regime TEXT, volatility_bucket TEXT,
          rsi REAL, bb_z REAL
        );
        CREATE TABLE shadow_candles (
          symbol TEXT, domain TEXT, interval TEXT, open_time_ms INTEGER,
          open REAL, high REAL, low REAL, close REAL, volume REAL
        );
        """
    )
    base = 1798217100000
    for i in range(8):
        conn.execute(
            "INSERT INTO shadow_predictions (symbol, domain, interval, basis_open_time_ms, prediction, hit, outcome, regime, volatility_bucket, rsi, bb_z) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("XRPUSDT", "CRYPTO_SPOT", "5m", base + i * 300000, "SHADOW_DOWN", 1 if i % 2 == 0 else 0, "DOWN", "RANGING", "MEDIUM", 62.0, 1.1),
        )
        conn.execute(
            "INSERT INTO shadow_predictions (symbol, domain, interval, basis_open_time_ms, prediction, hit, outcome, regime, volatility_bucket, rsi, bb_z) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("XRPUSDT", "CRYPTO_SPOT", "15m", base + i * 900000, "SHADOW_DOWN", 1 if i < 5 else 0, "DOWN", "RANGING", "LOW", 55.0, 0.2),
        )
    # 5m candles covering several 30m buckets
    price = 1.0
    for i in range(6 * 40):
        t = base + i * 300000
        o = price
        c = price + (0.002 if i % 3 else -0.001)
        conn.execute(
            "INSERT INTO shadow_candles (symbol, domain, interval, open_time_ms, open, high, low, close, volume) VALUES (?,?,?,?,?,?,?,?,?)",
            ("XRPUSDT", "CRYPTO_SPOT", "5m", t, o, max(o, c) + 0.001, min(o, c) - 0.001, c, 10.0),
        )
        price = c
    conn.commit()
    conn.close()


def test_autopsy_endpoint_payload_reads_5m_15m_and_simulates_30m(tmp_path):
    db = tmp_path / "shadow.db"
    _seed(db)
    report = build_operation_autopsy(db, symbol="XRPUSDT", limit=100)
    assert report["ok"] is True
    assert report["DECISION"] == "AGUARDAR"
    assert report["REAL_ORDERS"] == 0
    assert report["read_only"] is True
    assert set(report["timeframes"]) == {"5m", "15m", "30m"}
    assert report["timeframes"]["5m"]["n"] == 8
    assert report["timeframes"]["15m"]["n"] == 8
    op = report["timeframes"]["5m"]["operations"][0]
    for key in ("entry_time_ms", "symbol", "timeframe", "direction", "outcome", "hour_brt", "session"):
        assert key in op
    assert report["timeframes"]["30m"]["n"] >= 1
    assert all(o["timeframe"] == "30m" for o in report["timeframes"]["30m"]["operations"])


def test_autopsy_rejects_unknown_timeframe(tmp_path):
    report = build_operation_autopsy(tmp_path / "missing.db", timeframe="1m")
    assert report["ok"] is False
    assert report["error"] == "UNSUPPORTED_TIMEFRAME"
    assert report["REAL_ORDERS"] == 0


def test_sniper_surgeon_vetoes_below_59_and_learner():
    from app.meta_labeling import evaluate_sniper_gate

    meta = {
        "meta_decision": "ENTER",
        "meta_label_score": 0.80,
        "mtf_confluence": {
            "tfs_used": ["1m", "5m", "15m"],
            "mtf_by_tf": {"1m": 1.0, "5m": 1.0, "15m": 1.0},
            "mtf_aligned_count": 3,
            "mtf_n_conflict": 0,
        },
        "regime_details": {"regime_veto": False},
        "volatility_filter": {"stretched": False},
        "impulse_timing": {"stage": "FRESH_IMPULSE"},
    }
    low = {
        "selected_expiry": "15m",
        "selected_cert_lock": {
            "certified_positive": True,
            "backtest_expectancy": 0.05,
            "backtest_win_rate": 0.55,
        },
        "candidates": {},
    }
    veto = evaluate_sniper_gate(
        symbol="XRPUSDT",
        direction="VENDA",
        frames_by_tf={},
        probs={"15m": 0.20},
        consensus=0.80,
        meta_gate=meta,
        sniper_expiry_eval=low,
        is_top_asset=True,
    )
    assert veto["sniper_decision"] == "VETO"
    assert "BELOW_59_PCT_FLOOR" in veto["reason"]
    assert veto["sniper_role"] == "MODO_CIRURGIAO"

    high = {
        "selected_expiry": "15m",
        "selected_cert_lock": {
            "certified_positive": True,
            "backtest_expectancy": 0.20,
            "backtest_win_rate": 0.72,
        },
        "candidates": {},
    }
    ok = evaluate_sniper_gate(
        symbol="XRPUSDT",
        direction="VENDA",
        frames_by_tf={},
        probs={"15m": 0.18},
        consensus=0.82,
        meta_gate=meta,
        sniper_expiry_eval=high,
        is_top_asset=True,
    )
    assert ok["sniper_decision"] == "ENTER"

    blocked = evaluate_sniper_gate(
        symbol="XRPUSDT",
        direction="VENDA",
        frames_by_tf={},
        probs={"15m": 0.18},
        consensus=0.82,
        meta_gate=meta,
        sniper_expiry_eval=high,
        is_top_asset=True,
        online_loss_vetoed=True,
    )
    assert blocked["sniper_decision"] == "VETO"
    assert "OnlineLossLearner" in blocked["reason"]
