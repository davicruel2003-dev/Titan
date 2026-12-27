"""Frente R — Testes automatizados da Camada Visual Preditiva, Overlays Causais e Scanner Interno."""

from __future__ import annotations

import hashlib
import math
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from app.front_n_operational_domain_contract import PROTECTED_FILES_SHA256
from app.front_r_visual_predictive_layer import (
    FRONT_R_GUARDRAILS,
    build_visual_predictive_layer,
    compute_moving_averages_r1,
    compute_swings_r3,
    compute_trend_channel_r2,
    extract_causal_visual_feature_matrix,
    sanitize_closed_candles,
)
from app.main import build_app

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_trend_candles(
    n: int = 80,
    *,
    slope: float = 0.25,
    amp: float = 0.8,
    base_price: float = 100.0,
    tf_ms: int = 60_000,
    start_ms: int = 1_700_000_000_000,
) -> list[dict]:
    candles = []
    for i in range(n):
        wave = amp * math.sin(i * 0.7)
        c = base_price + slope * i + wave
        o = base_price + slope * max(0, i - 1) + amp * math.sin(max(0, i - 1) * 0.7)
        h = max(o, c) + 0.35
        l = min(o, c) - 0.35
        candles.append(
            {
                "open_time_ms": start_ms + i * tf_ms,
                "close_time_ms": start_ms + (i + 1) * tf_ms,
                "open": round(o, 6),
                "high": round(h, 6),
                "low": round(l, 6),
                "close": round(c, 6),
                "volume": 100.0 + (i % 7) * 10.0,
                "is_closed": True,
            }
        )
    return candles


def test_r1_moving_averages_slope_crossovers_and_alignment():
    up_candles = _make_trend_candles(80, slope=0.4, amp=0.15, base_price=100.0)
    r1_up = compute_moving_averages_r1(up_candles)
    assert r1_up["status"] == "OK"
    assert set(r1_up["selected"]) == {"ema_9", "ema_21", "sma_50"}
    assert r1_up["metrics"]["ema_9"]["direction"] == "UP"
    assert r1_up["metrics"]["ema_9"]["slope_bps"] > 0
    assert r1_up["alignment_state"] == "ALIGNED_UP"
    assert r1_up["separation"]["spread_fast_mid_bps"] > 0
    assert "NÃO constitui previsão confiável" in r1_up["isolated_crossover_warning"]

    down_candles = _make_trend_candles(80, slope=-0.35, amp=0.1, base_price=200.0)
    r1_down = compute_moving_averages_r1(down_candles)
    assert r1_down["alignment_state"] == "ALIGNED_DOWN"
    assert r1_down["metrics"]["ema_9"]["direction"] == "DOWN"

    # Série com reversão para produzir cruzamento confirmado em candle fechado
    rev_candles = _make_trend_candles(35, slope=-0.3, amp=0.05, base_price=150.0)
    last_ts = rev_candles[-1]["open_time_ms"]
    last_px = rev_candles[-1]["close"]
    for i in range(1, 35):
        px = last_px + 0.55 * i
        rev_candles.append(
            {
                "open_time_ms": last_ts + i * 60_000,
                "close_time_ms": last_ts + (i + 1) * 60_000,
                "open": px - 0.2,
                "high": px + 0.3,
                "low": px - 0.4,
                "close": px,
                "volume": 120.0,
                "is_closed": True,
            }
        )
    r1_cross = compute_moving_averages_r1(rev_candles)
    assert any(c["type"] == "BULLISH_CROSS" for c in r1_cross["crossovers"])
    assert all(c["confirmed_closed_candle"] is True for c in r1_cross["crossovers"])
    assert all(c["reliable_standalone_forecast"] is False for c in r1_cross["crossovers"])


def test_r2_trend_channels_and_causal_breakout():
    up = _make_trend_candles(40, slope=0.35, amp=0.2, base_price=100.0)
    r2_up = compute_trend_channel_r2(up, window=20)
    assert r2_up["status"] == "OK"
    assert r2_up["channel_type"] == "UP_CHANNEL"
    assert r2_up["slope_bps_per_bar"] > 0
    assert r2_up["width_bps"] > 0
    assert r2_up["uses_future_information"] is False

    down = _make_trend_candles(40, slope=-0.35, amp=0.2, base_price=200.0)
    r2_down = compute_trend_channel_r2(down, window=20)
    assert r2_down["channel_type"] == "DOWN_CHANNEL"
    assert r2_down["slope_bps_per_bar"] < 0

    sideways = _make_trend_candles(40, slope=0.0, amp=0.4, base_price=100.0)
    r2_side = compute_trend_channel_r2(sideways, window=20)
    assert r2_side["channel_type"] == "SIDEWAYS_CHANNEL"

    # Rompimento confirmado por candle fechado acima do canal lateral anterior
    brk = list(sideways)
    last_ts = brk[-1]["open_time_ms"]
    brk.append(
        {
            "open_time_ms": last_ts + 60_000,
            "close_time_ms": last_ts + 120_000,
            "open": 100.2,
            "high": 105.0,
            "low": 100.0,
            "close": 104.5,
            "volume": 300.0,
            "is_closed": True,
        }
    )
    r2_brk = compute_trend_channel_r2(brk, window=20)
    assert r2_brk["confirmed_breakout"] == "BULLISH_BREAKOUT"
    assert r2_brk["breakout_confirmed_by_closed_candle"] is True
    assert r2_brk["regime_shift_candidate"] is True


def test_r3_causal_swings_structure_and_bos():
    up_wave = _make_trend_candles(70, slope=0.22, amp=1.8, base_price=100.0)
    r3_up = compute_swings_r3(up_wave, confirm_bars=2)
    assert r3_up["status"] == "OK"
    assert r3_up["causal_confirmation_enforced"] is True
    assert len(r3_up["swing_highs"]) >= 2
    assert len(r3_up["swing_lows"]) >= 2
    for sh in r3_up["swing_highs"]:
        assert sh["confirmed_at_index"] == sh["pivot_index"] + 2
        assert sh["confirmed_at_index"] <= len(up_wave) - 1
        assert sh["confirmed_closed_candle"] is True
    for sl in r3_up["swing_lows"]:
        assert sl["confirmed_at_index"] == sl["pivot_index"] + 2
        assert sl["confirmed_at_index"] <= len(up_wave) - 1
    assert r3_up["structure"] == "ASCENDING_HH_HL"
    assert len(r3_up["support_levels"]) >= 1
    assert len(r3_up["resistance_levels"]) >= 1

    down_wave = _make_trend_candles(70, slope=-0.22, amp=1.8, base_price=200.0)
    r3_down = compute_swings_r3(down_wave, confirm_bars=2)
    assert r3_down["structure"] == "DESCENDING_LH_LL"

    # Rompimento estrutural BOS_UP
    bos = list(up_wave)
    top_px = max(sh["price"] for sh in r3_up["swing_highs"])
    bos.append(
        {
            "open_time_ms": bos[-1]["open_time_ms"] + 60_000,
            "close_time_ms": bos[-1]["close_time_ms"] + 60_000,
            "open": top_px,
            "high": top_px + 5.0,
            "low": top_px - 0.5,
            "close": top_px + 4.5,
            "volume": 200.0,
            "is_closed": True,
        }
    )
    assert compute_swings_r3(bos, confirm_bars=2)["structural_break"] == "BOS_UP"


def test_data_quality_edge_cases_missing_incomplete_stale_duplicate_out_of_order():
    # Dados ausentes
    empty_res = build_visual_predictive_layer(symbol="BTCUSDT.OTC", timeframe="M1", candles=[])
    assert empty_res["causal_features"]["data_quality"]["status"] == "MISSING_DATA"
    assert empty_res["causal_features"]["r4_scanner"]["status"] == "INSUFFICIENT_DATA"
    assert empty_res["decision"] == "AGUARDAR"

    base = _make_trend_candles(25, slope=0.1, amp=0.3, tf_ms=60_000, start_ms=1_700_000_000_000)
    ref_ts = base[-1]["close_time_ms"] + 1_000

    # Candle incompleto (is_closed=False) + forming_candle devem ser estritamente excluídos
    with_incomplete = list(base) + [
        {
            "open_time_ms": base[-1]["open_time_ms"] + 60_000,
            "close_time_ms": base[-1]["close_time_ms"] + 60_000,
            "open": 102.0,
            "high": 150.0,
            "low": 90.0,
            "close": 149.0,
            "is_closed": False,
        }
    ]
    san_inc = sanitize_closed_candles(
        with_incomplete,
        timeframe="M1",
        reference_ts_ms=ref_ts,
        forming_candle={"open_time_ms": base[-1]["open_time_ms"] + 60_000, "close": 149.0},
    )
    assert san_inc["closed_count"] == 25
    assert san_inc["incomplete_excluded"] == 2
    assert "INCOMPLETE_CANDLE_EXCLUDED" in san_inc["issues"]

    # Duplicados e fora de ordem
    messy = [base[5], base[2], base[2], base[0], base[1]] + base[3:]
    san_messy = sanitize_closed_candles(messy, timeframe="M1", reference_ts_ms=ref_ts)
    assert san_messy["duplicates_removed"] >= 2
    assert san_messy["out_of_order_detected"] is True
    assert "DUPLICATE_TIMESTAMP" in san_messy["issues"]
    assert "OUT_OF_ORDER_TIMESTAMP" in san_messy["issues"]
    assert san_messy["quality_status"] == "DEGRADED"

    # Candles atrasados (STALE)
    stale_ref = base[-1]["close_time_ms"] + 60_000 * 10
    san_stale = sanitize_closed_candles(base, timeframe="M1", reference_ts_ms=stale_ref)
    assert san_stale["stale"] is True
    assert san_stale["quality_status"] == "STALE"
    assert "STALE_DATA" in san_stale["issues"]


def test_zero_lookahead_future_perturbation_invariant():
    candles = _make_trend_candles(100, slope=0.15, amp=1.2, base_price=100.0)
    t_split = 65
    ref_split = candles[t_split - 1]["close_time_ms"] + 1_000

    # 1. Payload em t_split usando apenas 0..t_split-1
    res_prefix = build_visual_predictive_layer(
        symbol="BTCUSDT",
        timeframe="M5",
        candles=candles[:t_split],
        market_domain="CRYPTO_FUTURES",
        reference_ts_ms=ref_split,
    )

    # 2. Mesmo prefixo mas com futuros (t_split..99) absurdamente alterados e close_time_ms > ref_split
    perturbed = list(candles[:t_split])
    for row in candles[t_split:]:
        p = dict(row)
        p["open"] *= 4.0
        p["high"] *= 5.0
        p["low"] *= 3.0
        p["close"] *= 4.5
        perturbed.append(p)
    res_with_future = build_visual_predictive_layer(
        symbol="BTCUSDT",
        timeframe="M5",
        candles=perturbed,
        market_domain="CRYPTO_FUTURES",
        reference_ts_ms=ref_split,
    )
    assert res_prefix["causal_features"]["r1_moving_averages"]["metrics"] == res_with_future["causal_features"]["r1_moving_averages"]["metrics"]
    assert res_prefix["causal_features"]["r2_trend_channel"]["current_levels"] == res_with_future["causal_features"]["r2_trend_channel"]["current_levels"]
    assert res_prefix["causal_features"]["r3_swings"]["swing_highs"] == res_with_future["causal_features"]["r3_swings"]["swing_highs"]

    # 3. Matriz de features causais: perturbar t > t_split nunca altera linhas 0..t_split
    closes = np.array([c["close"] for c in candles], dtype=np.float64)
    highs = np.array([c["high"] for c in candles], dtype=np.float64)
    lows = np.array([c["low"] for c in candles], dtype=np.float64)
    m_orig, _ = extract_causal_visual_feature_matrix(closes, highs, lows)

    c_pert = closes.copy()
    h_pert = highs.copy()
    l_pert = lows.copy()
    c_pert[t_split + 1 :] *= 3.0
    h_pert[t_split + 1 :] *= 3.2
    l_pert[t_split + 1 :] *= 2.8
    m_pert, _ = extract_causal_visual_feature_matrix(c_pert, h_pert, l_pert)

    diff = np.nan_to_num(m_orig[: t_split + 1] - m_pert[: t_split + 1], nan=0.0)
    assert float(np.max(np.abs(diff))) == 0.0


@pytest.mark.parametrize("tf", ["M1", "M5", "M15"])
@pytest.mark.parametrize(
    ("symbol", "domain"),
    [
        ("BTCUSDT", "CRYPTO_SPOT"),
        ("BTCUSDT", "CRYPTO_FUTURES"),
        ("EURUSD", "FX_SPOT"),
        ("AAPL", "CONVENTIONAL_OTHER"),
        ("BTCUSDT.OTC", "XGLOBAL_OTC"),
    ],
)
def test_timeframes_and_five_domains_isolation_and_contract_guardrails(tf: str, symbol: str, domain: str):
    tf_ms = {"M1": 60_000, "M5": 300_000, "M15": 900_000}[tf]
    candles = _make_trend_candles(60, slope=0.2, amp=0.9, tf_ms=tf_ms)
    res = build_visual_predictive_layer(
        symbol=symbol,
        timeframe=tf,
        candles=candles,
        market_domain=domain,
        reference_ts_ms=candles[-1]["close_time_ms"] + 1_000,
    )
    assert res["symbol"] == symbol
    assert res["timeframe"] == tf
    assert res["market_domain"] == domain
    assert res["decision"] == "AGUARDAR"
    assert res["operational_contract"]["decision"] == "AGUARDAR"
    assert res["operational_contract"]["market_domain"] == domain
    assert res["predictive_influence"]["predictive_influence_authorized"] is False
    assert res["predictive_influence"]["can_override_operational_contract"] is False
    assert res["predictive_influence"]["can_change_decision_from_aguardar"] is False
    assert res["render_target"] == "TITAN_INTERNAL_UI_ONLY"
    assert res["xglobal_injection"] is False
    assert res["guardrails"]["REAL_ORDERS"] == 0
    assert res["guardrails"]["LIVE_EXECUTION"] == "DISABLED"
    assert res["guardrails"]["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert res["causal_features"]["r5_explanation"]["timeframe"] == tf
    assert res["causal_features"]["r5_explanation"]["market_domain"] == domain
    assert res["causal_features"]["r5_explanation"]["trace_id"] == res["trace_id"]


def test_http_visual_layer_endpoint_and_absolute_titan_xglobal_separation(monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", "teste-front-r")
    app = build_app()
    with TestClient(app) as client:
        resp = client.get("/api/visual-layer?symbol=BTCUSDT.OTC&tf=M5", auth=("titan", "teste-front-r"))
    assert resp.status_code == 200
    body = resp.json()
    assert body["symbol"] == "BTCUSDT.OTC"
    assert body["timeframe"] == "M5"
    assert body["market_domain"] == "XGLOBAL_OTC"
    assert body["decision"] == "AGUARDAR"
    assert body["render_target"] == "TITAN_INTERNAL_UI_ONLY"
    assert body["xglobal_injection"] is False
    assert body["predictive_influence"]["predictive_influence_authorized"] is False

    # Verificação de separação absoluta: bridge_routes.py (ponte somente leitura) não tem overlays R1-R5
    bridge_path = REPO_ROOT / "backend" / "app" / "bridge_routes.py"
    bridge_text = bridge_path.read_text(encoding="utf-8")
    for forbidden in ("front_r_visual_predictive_layer", "visual-layer-svg", "injectOverlay", "xglobal.dom"):
        assert forbidden not in bridge_text

    # Guardrails permanentes
    assert FRONT_R_GUARDRAILS["XGLOBAL_OVERLAYS_ALLOWED"] is False
    assert FRONT_R_GUARDRAILS["XGLOBAL_DOM_INJECTION_ALLOWED"] is False
    assert FRONT_R_GUARDRAILS["DECISION"] == "AGUARDAR"


def test_protected_files_sha256_untouched():
    for rel_path, expected_sha in PROTECTED_FILES_SHA256.items():
        p = Path(rel_path) if Path(rel_path).is_absolute() else (REPO_ROOT / rel_path)
        if not p.exists():
            continue
        actual = hashlib.sha256(p.read_bytes()).hexdigest()
        assert actual == expected_sha, f"SHA-256 divergente em {rel_path}: {actual} != {expected_sha}"
