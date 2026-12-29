"""Rigorous tests for Explainable Anti-Loss Level 1 and Shadow 24h Dynamic Scanner."""
from __future__ import annotations

import base64
import math
import sqlite3
import threading
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.all_assets_scanner import (
    SHADOW_BREAKEVEN_85,
    scan_shadow_opportunities,
)
from app.chart_exhaustion_shadow import (
    ANTI_LOSS_LEVEL2_INVERSION_ENABLED,
    VETO_LOSS_CLUSTER_COOLDOWN,
    VETO_SHORT_AMPLITUDE_LT_6BP,
    VETO_TAKER_ALIGNED_BREAKOUT,
    VETO_TRENDING_ER_VR_REGIME,
    ChartExhaustionShadowTracker,
    compute_causal_anti_loss_diagnostics,
    compute_causal_chart_features,
    evaluate_explainable_anti_loss,
    predict_shadow_chart_signal,
)
from app.main import build_app
from app.shadow_learning import DOMAIN_CRYPTO_SPOT, ShadowLearningEngine


def _auth(password: str = "test-secret-pass") -> dict[str, str]:
    tok = base64.b64encode(f"titan:{password}".encode()).decode()
    return {"Authorization": f"Basic {tok}"}


def _make_candles(
    n: int,
    *,
    start_ms: int = 1_700_000_000_000,
    step_ms: int = 60_000,
    base_price: float = 100.0,
    amp: float = 0.25,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    p = base_price
    for i in range(n):
        wave = amp * (1.0 if i % 2 == 0 else -1.0)
        o = p
        c = p + wave
        h = max(o, c) + amp * 0.3
        l = min(o, c) - amp * 0.3
        rows.append(
            {
                "open_time_ms": start_ms + i * step_ms,
                "open": o,
                "high": h,
                "low": l,
                "close": c,
                "volume": 100.0 + (i % 7) * 10.0,
                "taker_buy_base_vol": 55.0 if c > o else 45.0,
            }
        )
        p = c
    return rows


# ---------------------------------------------------------------------------
# 1. Strict causality (future_perturbation max_diff == 0.0)
# ---------------------------------------------------------------------------


def test_antiloss_diagnostics_and_prediction_strictly_causal() -> None:
    candles = _make_candles(360, amp=0.20)
    split = 330

    f_before = compute_causal_chart_features(candles)
    d_before = compute_causal_anti_loss_diagnostics(candles)
    pred_before = predict_shadow_chart_signal(candles[: split + 1], interval="1m")

    perturbed = [dict(c) for c in candles]
    for i in range(split + 1, len(perturbed)):
        perturbed[i]["open"] *= 1.45
        perturbed[i]["high"] *= 1.55
        perturbed[i]["low"] *= 0.65
        perturbed[i]["close"] *= 1.38
        perturbed[i]["volume"] *= 3.7
        perturbed[i]["taker_buy_base_vol"] = perturbed[i]["volume"] * 0.99

    f_after = compute_causal_chart_features(perturbed)
    d_after = compute_causal_anti_loss_diagnostics(perturbed)
    pred_after = predict_shadow_chart_signal(perturbed[: split + 1], interval="1m")

    max_diff = 0.0
    for i in range(split + 1):
        for k, v in f_before[i].items():
            max_diff = max(max_diff, abs(v - f_after[i][k]))
        for k, v in d_before[i].items():
            v2 = d_after[i][k]
            if v is None or v2 is None:
                assert v is v2
            else:
                max_diff = max(max_diff, abs(v - v2))

    assert max_diff == 0.0
    assert pred_before["direction"] == pred_after["direction"]
    assert pred_before["anti_loss_allowed"] == pred_after["anti_loss_allowed"]
    assert pred_before["anti_loss_veto_reason"] == pred_after["anti_loss_veto_reason"]
    assert pred_before["htf_trend_aligned"] == pred_after["htf_trend_aligned"]
    assert pred_before["level2_inversion_enabled"] is False


# ---------------------------------------------------------------------------
# 2. Explainable Level 1 Vetoes (1m & 15m), HTF Tag, and Level 2 strictly OFF
# ---------------------------------------------------------------------------


def test_explainable_antiloss_level1_vetoes_1m() -> None:
    assert ANTI_LOSS_LEVEL2_INVERSION_ENABLED is False

    # Veto 1: 1m short amplitude (< 6 bps)
    res_amp = evaluate_explainable_anti_loss(
        interval="1m",
        direction="CALL",
        diagnostics={
            "atr_bps": 4.2,
            "body_ratio": 0.40,
            "rng_atr": 1.0,
            "htf_trend_slope": 0.5,
            "taker_aligned_with_candle": 0.1,
        },
    )
    assert res_amp["anti_loss_allowed"] is False
    assert res_amp["anti_loss_veto_reason"] == VETO_SHORT_AMPLITUDE_LT_6BP
    assert res_amp["htf_trend_aligned"] is True
    assert res_amp["level2_inversion_enabled"] is False

    # Veto 2a: 1m taker-aligned breakout (explicit taker volume)
    res_brk = evaluate_explainable_anti_loss(
        interval="1m",
        direction="PUT",
        diagnostics={
            "atr_bps": 10.5,
            "body_ratio": 0.72,
            "rng_atr": 1.2,
            "htf_trend_slope": 0.3,  # PUT against positive HTF -> not aligned
            "taker_aligned_with_candle": 0.48,
        },
    )
    assert res_brk["anti_loss_allowed"] is False
    assert res_brk["anti_loss_veto_reason"] == VETO_TAKER_ALIGNED_BREAKOUT
    assert res_brk["htf_trend_aligned"] is False
    assert res_brk["level2_inversion_enabled"] is False

    # Veto 2b: 1m OHLCV breakout proxy when taker_aligned_with_candle is None
    res_brk_ohlcv = evaluate_explainable_anti_loss(
        interval="1m",
        direction="PUT",
        diagnostics={
            "atr_bps": 9.0,
            "body_ratio": 0.75,
            "close_at_extreme": 0.92,
            "rng_atr": 1.8,
            "candle_sign": 1.0,  # strong bull breakout candle opposing PUT reversion
            "htf_trend_slope": -0.4,
            "taker_aligned_with_candle": None,
        },
    )
    assert res_brk_ohlcv["anti_loss_allowed"] is False
    assert res_brk_ohlcv["anti_loss_veto_reason"] == VETO_TAKER_ALIGNED_BREAKOUT
    assert res_brk_ohlcv["htf_trend_aligned"] is True

    # Allowed 1m trade
    res_ok = evaluate_explainable_anti_loss(
        interval="1m",
        direction="CALL",
        diagnostics={
            "atr_bps": 8.5,
            "body_ratio": 0.45,
            "rng_atr": 1.1,
            "htf_trend_slope": 0.25,
            "taker_aligned_with_candle": 0.10,
        },
    )
    assert res_ok["anti_loss_allowed"] is True
    assert res_ok["anti_loss_veto_reason"] is None
    assert res_ok["htf_trend_aligned"] is True
    assert res_ok["level2_inversion_enabled"] is False


def test_explainable_antiloss_level1_vetoes_15m_and_consec_losses() -> None:
    # Veto 3: 15m trending ER/VR regime (er14 >= 0.45 and vr4 >= 1.05)
    res_trend = evaluate_explainable_anti_loss(
        interval="15m",
        direction="PUT",
        diagnostics={"er14": 0.52, "vr4": 1.12, "htf_trend_slope": -0.8},
        consec_losses=0,
    )
    assert res_trend["anti_loss_allowed"] is False
    assert res_trend["anti_loss_veto_reason"] == VETO_TRENDING_ER_VR_REGIME
    assert res_trend["htf_trend_aligned"] is True
    assert res_trend["level2_inversion_enabled"] is False

    # Veto 4: 15m causal loss cluster cooldown (consec_losses >= 2)
    res_cool = evaluate_explainable_anti_loss(
        interval="15m",
        direction="CALL",
        diagnostics={"er14": 0.20, "vr4": 0.90, "htf_trend_slope": 0.4},
        consec_losses=2,
    )
    assert res_cool["anti_loss_allowed"] is False
    assert res_cool["anti_loss_veto_reason"] == VETO_LOSS_CLUSTER_COOLDOWN
    assert res_cool["htf_trend_aligned"] is True
    assert res_cool["level2_inversion_enabled"] is False

    # Allowed 15m trade (consec_losses == 1 and non-trending)
    res_ok = evaluate_explainable_anti_loss(
        interval="15m",
        direction="PUT",
        diagnostics={"er14": 0.30, "vr4": 0.95, "htf_trend_slope": -0.2},
        consec_losses=1,
    )
    assert res_ok["anti_loss_allowed"] is True
    assert res_ok["anti_loss_veto_reason"] is None
    assert res_ok["htf_trend_aligned"] is True


# ---------------------------------------------------------------------------
# 3. Safe SQLite Migration, Causal consec_losses Memory, and Separated Scoreboards
# ---------------------------------------------------------------------------


def test_legacy_table_migration_causal_consec_losses_and_scoreboards(tmp_path: Path) -> None:
    db_path = tmp_path / "shadow_learning.db"
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row

    # Create legacy table WITHOUT the 3 new anti-loss columns
    conn.executescript(
        """
        CREATE TABLE chart_exhaustion_shadow_signals (
          id INTEGER PRIMARY KEY AUTOINCREMENT,
          symbol TEXT NOT NULL,
          domain TEXT NOT NULL,
          interval TEXT NOT NULL,
          basis_open_time_ms INTEGER NOT NULL,
          target_open_time_ms INTEGER NOT NULL,
          direction TEXT NOT NULL,
          p_up REAL NOT NULL,
          confidence REAL NOT NULL,
          tau REAL NOT NULL,
          trained_samples INTEGER NOT NULL DEFAULT 0,
          reason TEXT NOT NULL,
          close_price_t REAL NOT NULL,
          next_open_price REAL,
          exit_close_price REAL,
          observed_slippage_bps REAL,
          outcome_close_to_close TEXT,
          hit_close_to_close INTEGER,
          outcome_open_to_close TEXT,
          hit_open_to_close INTEGER,
          created_at_ms INTEGER NOT NULL,
          settled_at_ms INTEGER,
          UNIQUE (symbol, domain, interval, target_open_time_ms)
        );
        """
    )
    conn.commit()

    tracker = ChartExhaustionShadowTracker(conn, threading.RLock())
    cols = {r[1] for r in conn.execute("PRAGMA table_info(chart_exhaustion_shadow_signals)").fetchall()}
    assert {"anti_loss_veto_reason", "anti_loss_allowed", "htf_trend_aligned"}.issubset(cols)

    # Seed 4 settled rows covering unfiltered, level1_filtered, htf_selective, and consec_losses
    rows_seed = [
        # 1m CALL allowed + HTF aligned -> WIN
        ("BTCUSDT", DOMAIN_CRYPTO_SPOT, "1m", 1000, 2000, "CALL", 0.72, 0.72, 0.60, 250, "SIGNAL_EMITTED", None, 1, 1, 100.0, 100.0, 101.0, 0.0, "UP", 1, "UP", 1, 1500, 2500),
        # 1m PUT vetoed by short amplitude -> LOSS (excluded from level1 & htf)
        ("BTCUSDT", DOMAIN_CRYPTO_SPOT, "1m", 2000, 3000, "PUT", 0.28, 0.72, 0.60, 250, "SIGNAL_EMITTED", VETO_SHORT_AMPLITUDE_LT_6BP, 0, 0, 101.0, 101.0, 102.0, 0.0, "UP", 0, "UP", 0, 2500, 3500),
        # 15m PUT allowed but NOT HTF aligned -> LOSS (counts in consec_losses)
        ("ETHUSDT", DOMAIN_CRYPTO_SPOT, "15m", 10_000, 20_000, "PUT", 0.30, 0.70, 0.60, 250, "SIGNAL_EMITTED", None, 1, 0, 200.0, 200.0, 201.0, 0.0, "UP", 0, "UP", 0, 15_000, 25_000),
        # 15m PUT allowed + HTF aligned -> LOSS (2nd consecutive loss for ETHUSDT 15m)
        ("ETHUSDT", DOMAIN_CRYPTO_SPOT, "15m", 20_000, 30_000, "PUT", 0.29, 0.71, 0.60, 250, "SIGNAL_EMITTED", None, 1, 1, 201.0, 201.0, 202.0, 0.0, "UP", 0, "UP", 0, 25_000, 35_000),
        # 15m PUT vetoed by VETO_LOSS_CLUSTER_COOLDOWN -> LOSS
        ("ETHUSDT", DOMAIN_CRYPTO_SPOT, "15m", 30_000, 40_000, "PUT", 0.25, 0.75, 0.60, 250, "SIGNAL_EMITTED", VETO_LOSS_CLUSTER_COOLDOWN, 0, 1, 202.0, 202.0, 203.0, 0.0, "UP", 0, "UP", 0, 35_000, 45_000),
    ]
    conn.executemany(
        """INSERT INTO chart_exhaustion_shadow_signals (
             symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
             direction, p_up, confidence, tau, trained_samples, reason,
             anti_loss_veto_reason, anti_loss_allowed, htf_trend_aligned,
             close_price_t, next_open_price, exit_close_price, observed_slippage_bps,
             outcome_close_to_close, hit_close_to_close, outcome_open_to_close, hit_open_to_close,
             created_at_ms, settled_at_ms
           ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        rows_seed,
    )
    conn.commit()

    # Causal consecutive losses check for ETHUSDT 15m at basis_open_time_ms=30_000 -> 2 (ignores row settling at 40_000)
    assert tracker._causal_consec_losses(
        symbol="ETHUSDT",
        domain=DOMAIN_CRYPTO_SPOT,
        interval="15m",
        basis_open_time_ms=30_000,
    ) == 2

    st = tracker.status()
    assert st["level2_inversion_enabled"] is False
    assert st["anti_loss_policy"]["level1_enabled"] is True
    assert st["anti_loss_policy"]["level2_inversion_enabled"] is False

    # Unfiltered: 5 settled (1 win, 4 losses)
    assert st["unfiltered_scoreboard"]["overall"]["n"] == 5
    assert st["unfiltered_scoreboard"]["overall"]["hits"] == 1

    # Level 1 filtered: 3 allowed (1 win, 2 losses), 2 vetoed
    assert st["level1_filtered_scoreboard"]["overall"]["n"] == 3
    assert st["level1_filtered_scoreboard"]["overall"]["hits"] == 1
    assert st["level1_filtered_scoreboard"]["overall"]["vetoed"] == 2

    # HTF selective: 2 allowed & HTF aligned (1 win, 1 loss -> 50%)
    assert st["htf_selective_scoreboard"]["overall"]["n"] == 2
    assert st["htf_selective_scoreboard"]["overall"]["hits"] == 1
    assert st["htf_selective_scoreboard"]["overall"]["hit_rate"] == pytest.approx(0.5, abs=1e-6)

    # Veto counts by reason
    vc = st["anti_loss_veto_counts_by_reason"]
    assert vc[VETO_SHORT_AMPLITUDE_LT_6BP] == 1
    assert vc[VETO_LOSS_CLUSTER_COOLDOWN] == 1
    assert vc[VETO_TAKER_ALIGNED_BREAKOUT] == 0
    assert vc[VETO_TRENDING_ER_VR_REGIME] == 0
    conn.close()


# ---------------------------------------------------------------------------
# 4. Shadow 24h Dynamic Scanner (1m/5m/15m, CALL/PUT, microstructure, Level 1)
# ---------------------------------------------------------------------------


def _seed_shadow_db(db_path: Path) -> None:
    engine = ShadowLearningEngine(db_path)
    now_ms = 1_700_100_000_000
    with engine._lock:
        # 1. SOLUSDT 1m CALL: 25 wins / 35 total = 71.4% (qualified, >= 58%, LCB >= 54.05%)
        for i in range(35):
            hit = 1 if i < 25 else 0
            engine._conn.execute(
                """INSERT INTO shadow_predictions (
                     symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                     basis_close, prediction, raw_prediction, p_up, created_at_ms,
                     outcome, target_close, hit, scored_at_ms
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "SOLUSDT", DOMAIN_CRYPTO_SPOT, "1m",
                    now_ms + i * 60_000, now_ms + (i + 1) * 60_000,
                    100.0, "SHADOW_UP", "SHADOW_UP", 0.65, now_ms,
                    "UP" if hit else "DOWN", 101.0 if hit else 99.0, hit, now_ms + 60_000,
                ),
            )
        # 2. ETHUSDT 5m PUT: 15 wins / 25 total = 60.0% (qualified, >= 58%)
        for i in range(25):
            hit = 1 if i < 15 else 0
            engine._conn.execute(
                """INSERT INTO shadow_predictions (
                     symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                     basis_close, prediction, raw_prediction, p_up, created_at_ms,
                     outcome, target_close, hit, scored_at_ms
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "ETHUSDT", DOMAIN_CRYPTO_SPOT, "5m",
                    now_ms + i * 300_000, now_ms + (i + 1) * 300_000,
                    2000.0, "SHADOW_DOWN", "SHADOW_DOWN", 0.35, now_ms,
                    "DOWN" if hit else "UP", 1990.0 if hit else 2010.0, hit, now_ms + 300_000,
                ),
            )
        # 3. BTCUSDT 15m CALL: 12 wins / 25 total = 48.0% (DISQUALIFIED: below 54.05%)
        for i in range(25):
            hit = 1 if i < 12 else 0
            engine._conn.execute(
                """INSERT INTO shadow_predictions (
                     symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                     basis_close, prediction, raw_prediction, p_up, created_at_ms,
                     outcome, target_close, hit, scored_at_ms
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "BTCUSDT", DOMAIN_CRYPTO_SPOT, "15m",
                    now_ms + i * 900_000, now_ms + (i + 1) * 900_000,
                    50000.0, "SHADOW_UP", "SHADOW_UP", 0.60, now_ms,
                    "UP" if hit else "DOWN", 50100.0 if hit else 49900.0, hit, now_ms + 900_000,
                ),
            )
        # 4. ADAUSDT 1m PUT: 8 wins / 10 total = 80.0% (DISQUALIFIED: n < 20)
        for i in range(10):
            hit = 1 if i < 8 else 0
            engine._conn.execute(
                """INSERT INTO shadow_predictions (
                     symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                     basis_close, prediction, raw_prediction, p_up, created_at_ms,
                     outcome, target_close, hit, scored_at_ms
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    "ADAUSDT", DOMAIN_CRYPTO_SPOT, "1m",
                    now_ms + i * 60_000, now_ms + (i + 1) * 60_000,
                    0.5, "SHADOW_DOWN", "SHADOW_DOWN", 0.30, now_ms,
                    "DOWN" if hit else "UP", 0.49 if hit else 0.51, hit, now_ms + 60_000,
                ),
            )

        # Microstructure table + latest snapshot for SOLUSDT
        engine._conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS microstructure_snapshots (
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              domain TEXT NOT NULL,
              symbol TEXT NOT NULL,
              captured_at_ms INTEGER NOT NULL,
              source TEXT NOT NULL,
              mid_price REAL NOT NULL,
              spread_bps REAL,
              obi_l1 REAL,
              obi_l5 REAL,
              cvd_60s REAL,
              aggressor_imbalance_60s REAL,
              cvd_300s REAL
            );
            """
        )
        engine._conn.execute(
            """INSERT INTO microstructure_snapshots (
                 domain, symbol, captured_at_ms, source, mid_price,
                 spread_bps, obi_l1, obi_l5, cvd_60s, aggressor_imbalance_60s, cvd_300s
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
            (DOMAIN_CRYPTO_SPOT, "SOLUSDT", now_ms, "KRAKEN", 100.0, 1.8, 0.28, 0.32, 150.0, 0.25, 420.0),
        )

        # Chart exhaustion shadow Level 1 row for SOLUSDT 1m CALL
        engine._conn.execute(
            """INSERT INTO chart_exhaustion_shadow_signals (
                 symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                 direction, p_up, confidence, tau, trained_samples, reason,
                 anti_loss_veto_reason, anti_loss_allowed, htf_trend_aligned,
                 close_price_t, next_open_price, exit_close_price, observed_slippage_bps,
                 outcome_close_to_close, hit_close_to_close, outcome_open_to_close, hit_open_to_close,
                 created_at_ms, settled_at_ms
               ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                "SOLUSDT", DOMAIN_CRYPTO_SPOT, "1m", now_ms, now_ms + 60_000,
                "CALL", 0.72, 0.72, 0.60, 250, "SIGNAL_EMITTED",
                None, 1, 1,
                100.0, 100.01, 100.5, 1.0,
                "UP", 1, "UP", 1,
                now_ms, now_ms + 60_000,
            ),
        )
        engine._conn.commit()
    engine.close()


def test_shadow_scanner_ranks_1m_5m_15m_call_put_and_respects_guardrails(tmp_path: Path) -> None:
    db_path = tmp_path / "shadow_learning.db"
    _seed_shadow_db(db_path)

    scan = scan_shadow_opportunities(db_path, min_outcomes=20)
    assert scan["mode"] == "READ_ONLY_SCANNER"
    assert scan["decision"] == "AGUARDAR"
    assert scan["real_orders"] == 0
    assert scan["martingale"] == "1.0x_HARD_BLOCKED"
    assert scan["breakeven_hit_rate_85"] == pytest.approx(SHADOW_BREAKEVEN_85, abs=1e-5)
    assert scan["total_combinations_evaluated"] == 4
    assert scan["qualified_count"] == 2
    assert scan["target_58_count"] == 2

    top = scan["top_opportunity"]
    assert top is not None
    assert (top["symbol"], top["interval"], top["direction"]) == ("SOLUSDT", "1m", "CALL")
    assert top["qualified"] is True
    assert top["meets_target_58"] is True
    assert top["microstructure"]["available"] is True
    assert top["microstructure"]["obi_l5"] == pytest.approx(0.32)
    assert top["chart_exhaustion_shadow"]["supported"] is True
    assert top["chart_exhaustion_shadow"]["anti_loss_allowed"] is True
    assert top["chart_exhaustion_shadow"]["htf_trend_aligned"] is True
    assert top["chart_exhaustion_shadow"]["level1_n"] == 1

    # Verify BTCUSDT 15m CALL and ADAUSDT 1m PUT are disqualified
    by_key = {(x["symbol"], x["interval"], x["direction"]): x for x in scan["all_ranked_opportunities"]}
    assert by_key[("BTCUSDT", "15m", "CALL")]["qualified"] is False
    assert "BELOW_BREAKEVEN_85" in by_key[("BTCUSDT", "15m", "CALL")]["disqualify_reasons"]
    assert by_key[("ADAUSDT", "1m", "PUT")]["qualified"] is False
    assert "INSUFFICIENT_SETTLED_OUTCOMES" in by_key[("ADAUSDT", "1m", "PUT")]["disqualify_reasons"]
    assert by_key[("ETHUSDT", "5m", "PUT")]["qualified"] is True
    assert by_key[("ETHUSDT", "5m", "PUT")]["chart_exhaustion_shadow"]["supported"] is False


def test_api_routes_expose_antiloss_scoreboards_and_shadow_scanner_fallback(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.http_auth import reset_lockouts

    monkeypatch.setenv("APP_PASSWORD", "test-secret-pass")
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow_learning.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    reset_lockouts()

    from app.store import Store

    _seed_shadow_db(tmp_path / "shadow_learning.db")
    app = build_app(store=Store(tmp_path / "titan.db"))
    with TestClient(app) as client:
        # 1. /api/shadow/chart-exhaustion/status exposes separated scoreboards & Level 2 OFF
        r_ces = client.get("/api/shadow/chart-exhaustion/status", headers=_auth())
        assert r_ces.status_code == 200
        ces_body = r_ces.json()
        assert ces_body["DECISION"] == "AGUARDAR"
        assert ces_body["REAL_ORDERS"] == 0
        assert ces_body["level2_inversion_enabled"] is False
        assert "unfiltered_scoreboard" in ces_body
        assert "level1_filtered_scoreboard" in ces_body
        assert "htf_selective_scoreboard" in ces_body
        assert "anti_loss_veto_counts_by_reason" in ces_body

        # 2. /api/scanner/top-ranked operates strictly X Global ONLY (zero Binance/CRYPTO_SPOT fallback when bridge is empty)
        r_rank = client.get("/api/scanner/top-ranked?limit=all", headers=_auth())
        assert r_rank.status_code == 200
        rank_body = r_rank.json()
        assert rank_body["mode"] == "READ_ONLY_SCANNER"
        assert rank_body["decision"] == "AGUARDAR"
        assert rank_body["real_orders"] == 0
        assert rank_body["martingale"] == "1.0x_HARD_BLOCKED"
        assert rank_body["xglobal_only_mode"] is True
        assert rank_body["binance_enabled"] is False
        assert rank_body["shadow_fallback_active"] is False
        assert rank_body["selection_status"] == "NO_QUALIFIED_OPEN_ASSET"
        assert rank_body["qualified_count"] == 0
        assert rank_body["selected_asset"] is None
        assert rank_body["shadow_opportunities"]["qualified_count"] == 2

        # 3. /api/scanner/top-one preserves guardrails in X Global ONLY mode
        r_one = client.get("/api/scanner/top-one", headers=_auth())
        assert r_one.status_code == 200
        one_body = r_one.json()
        assert one_body["limit"] == 1
        assert one_body["selected_assets"] == []
        assert one_body["selected_asset"] is None
        assert one_body["decision"] == "AGUARDAR"
        assert one_body["real_orders"] == 0
