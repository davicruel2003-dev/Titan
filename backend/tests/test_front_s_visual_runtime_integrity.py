"""Frente S — Auditoria de Integração Real, Atualização Contínua e Confiabilidade da Camada Visual.

Fixtures sintéticas controladas (sempre identificadas como FIXTURE) usadas exclusivamente
em testes automatizados para validar integridade de runtime, concorrência, consistência R1–R5,
os 10 testes adversariais de causalidade (MAX_ABS_DIFF = 0.0), observabilidade, isolamento dos
5 domínios, separação TITAN vs XGlobal e preservação dos 5 SHA-256 protegidos.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import hashlib
import math
from pathlib import Path

from fastapi.testclient import TestClient
import numpy as np
import pytest

from app.candles import Candle
from app.front_n_operational_domain_contract import PROTECTED_FILES_SHA256, get_decision_trace
from app.front_r_visual_predictive_layer import (
    FRONT_R_GUARDRAILS,
    KNOWN_DOMAINS,
    VISUAL_LAYER_VERSION,
    build_visual_predictive_layer,
    compute_moving_averages_r1,
    compute_swings_r3,
    compute_trend_channel_r2,
    extract_causal_visual_feature_matrix,
    sanitize_closed_candles,
)
from app.main import build_app
from app.service import Hub
from app.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]
EXTERNAL_PROTECTED_SHA256 = {
    Path("/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json"): (
        "feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af"
    ),
    Path("/workspace/gb70-audit/union_obs.json"): (
        "0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551"
    ),
}


def _fixture_candles(
    n: int = 80,
    *,
    mode: str = "up",
    tf_ms: int = 60_000,
    base_ts: int = 1_766_700_000_000,
    symbol: str = "BTCUSDT.OTC",
    interval: str = "1m",
) -> list[dict]:
    """FIXTURE determinística de candles fechados exclusivamente para testes automatizados."""
    # Alinhar base_ts na grade do timeframe
    aligned_base = (base_ts // tf_ms) * tf_ms
    candles: list[dict] = []
    price = 100.0
    for i in range(n):
        if mode == "up":
            drift = 0.28 + 0.55 * math.sin(i * 0.72)
        elif mode == "down":
            drift = -0.28 + 0.55 * math.sin(i * 0.72)
        else:
            drift = 0.0
        open_p = price
        close_p = (100.0 + 0.08 * math.sin(i * (math.pi / 2.0))) if mode == "flat" else max(10.0, open_p + drift)
        high_p = max(open_p, close_p) + 0.30 + 0.12 * abs(math.cos(i * 0.5))
        low_p = max(1.0, min(open_p, close_p) - 0.30 - 0.12 * abs(math.sin(i * 0.5)))
        ts = aligned_base + i * tf_ms
        candles.append(
            {
                "symbol": symbol,
                "interval": interval,
                "open_time_ms": ts,
                "close_time_ms": ts + tf_ms,
                "open": round(open_p, 6),
                "high": round(high_p, 6),
                "low": round(low_p, 6),
                "close": round(close_p, 6),
                "volume": 100.0 + (i % 10) * 5.0,
                "is_closed": True,
                "complete": True,
                "integrity_ok": True,
                "source": "LIVE_WS",
            }
        )
        price = close_p
    return candles


def _make_client_with_fixture_candles(tmp_path: Path, monkeypatch, n_m1: int = 90) -> tuple[TestClient, object, int]:
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", "teste-front-s")
    """Cria app real com Store temporário e candles M1 (FIXTURE) injetados no caminho real."""
    db_path = tmp_path / "front_s_runtime.sqlite"
    store = Store(db_path)
    app = build_app(store=store)
    hub = Hub(store)
    app.state.hub = hub
    import time
    now_aligned = (int(time.time() * 1000) // 60_000) * 60_000
    fixture = _fixture_candles(n=n_m1, mode="up", tf_ms=60_000, base_ts=now_aligned - (n_m1 + 2) * 60_000, symbol="BTCUSDT.OTC", interval="1m")
    for row in fixture:
        candle = Candle(
            symbol=row["symbol"],
            interval="1m",
            open_time_ms=row["open_time_ms"],
            open=row["open"],
            high=row["high"],
            low=row["low"],
            close=row["close"],
            volume=row["volume"],
            source="LIVE_WS",
            received_at_ms=row["close_time_ms"] + 50,
            complete=True,
            integrity_ok=True,
        )
        hub.store.insert_candle(candle)
    hub._frame_cache.clear()
    last_close_ts = fixture[-1]["close_time_ms"]
    return TestClient(app), hub, last_close_ts


# =============================================================================
# SEÇÃO 3 — AUDITORIA DO FLUXO REAL DE DADOS (candles.py -> service -> main -> API)
# =============================================================================


def test_real_data_flow_end_to_end_m1_m5_m15_and_forming_exclusion(tmp_path: Path, monkeypatch):
    client, hub, last_close_ts = _make_client_with_fixture_candles(tmp_path, monkeypatch, n_m1=90)
    # Simular candle em formação no builder do ativo (não pode contaminar M1, M5 ou M15)
    hub.builders["BTCUSDT.OTC"].update(
        {"time_ms": last_close_ts + 15_000, "open": 998.0, "high": 999.5, "low": 997.5, "close": 999.0, "volume": 5.0},
        received_at_ms=last_close_ts + 15_000,
    )

    for tf, expected_interval, expected_min_bars in (("M1", "1m", 80), ("M5", "5m", 15), ("M15", "15m", 5)):
        res = client.get(f"/api/visual-layer?symbol=BTCUSDT.OTC&tf={tf}", auth=("titan", "teste-front-s"))
        assert res.status_code == 200
        body = res.json()
        assert body["symbol"] == "BTCUSDT.OTC"
        assert body["timeframe"] == tf
        assert body["interval"] == expected_interval
        assert body["market_domain"] == "XGLOBAL_OTC"
        assert body["contract_type"] == "OTC_BINARY_OPTION"
        assert body["decision"] == "AGUARDAR"
        assert body["render_target"] == "TITAN_INTERNAL_UI_ONLY"
        assert body["xglobal_injection"] is False
        assert body["candles_used"] >= expected_min_bars
        dq = body["causal_features"]["data_quality"]
        assert dq["incomplete_excluded"] >= 1
        assert "INCOMPLETE_CANDLE_EXCLUDED" in dq["issues"]
        # Nenhum candle exibido pode conter o preço extremo 999.0 do candle em formação
        for c in body["visualization"]["candles"]:
            assert c["close"] < 500.0
            assert c["is_closed"] is True


def test_continuous_update_new_candle_closed_and_stale_replacement(tmp_path: Path, monkeypatch):
    client, hub, last_close_ts = _make_client_with_fixture_candles(tmp_path, monkeypatch, n_m1=60)
    res1 = client.get("/api/visual-layer?symbol=BTCUSDT.OTC&tf=M1", auth=("titan", "teste-front-s")).json()
    count1 = res1["candles_used"]
    ts1 = res1["data_timestamp"]

    # 1. Atualização apenas do candle em formação (ainda aberto) NÃO altera candles_used nem data_timestamp
    hub.builders["BTCUSDT.OTC"].update({"time_ms": last_close_ts + 10_000, "open": 149.5, "high": 150.5, "low": 149.0, "close": 150.0, "volume": 1.0}, received_at_ms=last_close_ts + 10_000)
    res_open = client.get("/api/visual-layer?symbol=BTCUSDT.OTC&tf=M1", auth=("titan", "teste-front-s")).json()
    assert res_open["candles_used"] == count1
    assert res_open["data_timestamp"] == ts1

    # 2. Fechamento de novo candle M1 atualiza candles_used e avança data_timestamp
    new_open = last_close_ts
    new_close_ts = new_open + 60_000
    new_candle = Candle(
        symbol="BTCUSDT.OTC",
        interval="1m",
        open_time_ms=new_open,
        open=120.0,
        high=122.0,
        low=119.5,
        close=121.5,
        volume=150.0,
        source="LIVE_WS",
        received_at_ms=new_close_ts + 100,
        complete=True,
        integrity_ok=True,
    )
    hub.store.insert_candle(new_candle)
    hub._frame_cache.clear()

    res2 = client.get("/api/visual-layer?symbol=BTCUSDT.OTC&tf=M1", auth=("titan", "teste-front-s")).json()
    assert res2["candles_used"] == count1 + 1
    assert res2["data_timestamp"] > ts1
    assert res2["visualization"]["candles"][-1]["open_time_ms"] == new_open


def test_backend_concurrent_requests_no_cross_contamination(tmp_path: Path, monkeypatch):
    client, _, _ = _make_client_with_fixture_candles(tmp_path, monkeypatch, n_m1=90)
    queries = [
        ("BTCUSDT.OTC", "M1", "XGLOBAL_OTC"),
        ("BTCUSDT.OTC", "M5", "XGLOBAL_OTC"),
        ("BTCUSDT.OTC", "M15", "XGLOBAL_OTC"),
        ("ETHUSDT.OTC", "M1", "XGLOBAL_OTC"),
        ("EURUSD", "M5", "FX_SPOT"),
        ("BTCUSDT", "M1", "CRYPTO_FUTURES"),
    ] * 4

    def _call(item: tuple[str, str, str]):
        sym, tf, dom = item
        r = client.get(f"/api/visual-layer?symbol={sym}&tf={tf}&domain={dom}", auth=("titan", "teste-front-s"))
        return item, r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=6) as pool:
        results = list(pool.map(_call, queries))

    for (sym, tf, dom), status, body in results:
        assert status == 200
        assert body["symbol"] == sym
        assert body["timeframe"] == tf
        assert body["market_domain"] == dom
        assert body["decision"] == "AGUARDAR"


def test_unavailable_data_representation(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("TITAN_CONNECT", "0")
    monkeypatch.setenv("APP_PASSWORD", "teste-front-s")
    db_path = tmp_path / "front_s_empty.sqlite"
    store = Store(db_path)
    app = build_app(store=store)
    app.state.hub = Hub(store)
    client = TestClient(app)
    res = client.get("/api/visual-layer?symbol=ETHUSDT.OTC&tf=M1", auth=("titan", "teste-front-s"))
    assert res.status_code == 200
    body = res.json()
    assert body["candles_used"] == 0
    assert body["data_timestamp"] is None
    assert body["data_quality_status"] == "MISSING_DATA"
    assert body["update_status"] == "UNAVAILABLE"
    assert body["unavailable_reason"] is not None
    assert body["causal_features"]["r4_scanner"]["status"] == "INSUFFICIENT_DATA"
    assert body["decision"] == "AGUARDAR"


# =============================================================================
# SEÇÃO 5 — CONSISTÊNCIA INTERNA R1–R5 SOBRE O MESMO CONJUNTO DE CANDLES
# =============================================================================


@pytest.mark.parametrize("mode", ["up", "down", "flat"])
def test_r1_to_r5_internal_consistency(mode: str):
    candles = _fixture_candles(n=75, mode=mode, symbol="BTCUSDT", interval="1m")
    ref_ts = candles[-1]["close_time_ms"] + 5_000
    payload = build_visual_predictive_layer(
        symbol="BTCUSDT",
        timeframe="M1",
        candles=candles,
        market_domain="CRYPTO_FUTURES",
        data_source="BINANCE_PUBLIC_DATA_VISION_FUTURES",
        reference_ts_ms=ref_ts,
    )
    cf = payload["causal_features"]
    r1 = cf["r1_moving_averages"]
    r2 = cf["r2_trend_channel"]
    r3 = cf["r3_swings"]
    r4 = cf["r4_scanner"]
    r5 = cf["r5_explanation"]

    # Mesmo conjunto de candles
    assert payload["candles_used"] == len(candles)
    assert cf["data_quality"]["closed_count"] == len(candles)
    assert r4["data_quality"]["closed_candles"] == len(candles)

    # R1 completo (EMA 9, EMA 21, SMA 50)
    assert set(r1["selected"]) == {"ema_9", "ema_21", "sma_50"}
    for ma in ("ema_9", "ema_21", "sma_50"):
        assert r1["metrics"][ma]["value"] is not None
        assert r1["metrics"][ma]["slope_bps"] is not None
        assert r1["metrics"][ma]["price_distance_bps"] is not None

    # R2 coerente com R4
    assert r2["available"] is True
    assert r4["slope_bps_per_bar"] == r2["slope_bps_per_bar"]
    if mode == "up":
        assert r2["channel_type"] == "UP_CHANNEL"
        assert r4["trend"] == "UPTREND"
    elif mode == "down":
        assert r2["channel_type"] == "DOWN_CHANNEL"
        assert r4["trend"] == "DOWNTREND"
    else:
        assert r2["channel_type"] == "SIDEWAYS_CHANNEL"
        assert r4["trend"] == "SIDEWAYS"

    # R3 coerente com R4
    assert r4["price_structure"] == r3["structure"]
    assert r3["causal_confirmation_enforced"] is True

    # R5 coerente com contexto e R4
    assert r5["symbol"] == payload["symbol"]
    assert r5["timeframe"] == payload["timeframe"]
    assert r5["market_domain"] == payload["market_domain"]
    assert r5["trace_id"] == payload["trace_id"]
    assert r4["alignment_status"] in r5["why_aguardar"]
    assert r5["decision"] == "AGUARDAR"


# =============================================================================
# SEÇÃO 6 — OS 10 TESTES ADVERSARIAIS DE CAUSALIDADE (MAX_ABS_DIFF = 0.0)
# =============================================================================


def test_adversarial_01_future_candle_perturbation_max_abs_diff_zero():
    """1. Alterar candles futuros não muda resultados históricos (MAX_ABS_DIFF = 0.0)."""
    candles = _fixture_candles(n=90, mode="up")
    cut = 60
    c1 = np.array([x["close"] for x in candles], dtype=np.float64)
    h1 = np.array([x["high"] for x in candles], dtype=np.float64)
    l1 = np.array([x["low"] for x in candles], dtype=np.float64)

    c2, h2, l2 = c1.copy(), h1.copy(), l1.copy()
    c2[cut:] = c2[cut:] * 2.5 + 75.0
    h2[cut:] = np.maximum(h2[cut:] * 2.5 + 90.0, c2[cut:] + 5.0)
    l2[cut:] = np.minimum(l2[cut:] * 0.4, c2[cut:] - 5.0)

    mat1, _ = extract_causal_visual_feature_matrix(c1, h1, l1)
    mat2, _ = extract_causal_visual_feature_matrix(c2, h2, l2)
    valid = np.isfinite(mat1[:cut]) & np.isfinite(mat2[:cut])
    assert np.any(valid)
    max_abs_diff = float(np.max(np.abs(mat1[:cut][valid] - mat2[:cut][valid])))
    assert max_abs_diff == 0.0


def test_adversarial_02_incomplete_candles_blocked():
    """2. Inserir candles incompletos (is_closed=False, complete=False, forming_candle, close_ts > ref)."""
    base = _fixture_candles(n=40, mode="up")
    ref_ts = base[-1]["close_time_ms"]
    extra_open = dict(base[-1], open_time_ms=ref_ts, close_time_ms=ref_ts + 60_000, close=999.0, high=999.0, is_closed=False)
    extra_complete_false = dict(base[-1], open_time_ms=ref_ts + 60_000, close_time_ms=ref_ts + 120_000, close=888.0, high=888.0, complete=False)
    extra_future_close = dict(base[-1], open_time_ms=ref_ts - 10_000, close_time_ms=ref_ts + 50_000, close=777.0, high=777.0)

    clean = build_visual_predictive_layer(symbol="BTCUSDT.OTC", timeframe="M1", candles=base, reference_ts_ms=ref_ts)
    dirty = build_visual_predictive_layer(
        symbol="BTCUSDT.OTC",
        timeframe="M1",
        candles=base + [extra_open, extra_complete_false, extra_future_close],
        forming_candle={"open": 100.0, "close": 500.0},
        reference_ts_ms=ref_ts,
    )
    assert dirty["candles_used"] == clean["candles_used"] == 40
    assert dirty["causal_features"]["data_quality"]["incomplete_excluded"] == 4
    diff_ema9 = abs(
        dirty["causal_features"]["r1_moving_averages"]["metrics"]["ema_9"]["value"]
        - clean["causal_features"]["r1_moving_averages"]["metrics"]["ema_9"]["value"]
    )
    assert diff_ema9 == 0.0


def test_adversarial_03_tampered_timestamps():
    """3. Alterar timestamps (zero/negativo, close <= open, futuro explícito, fora de ordem)."""
    base = _fixture_candles(n=30, mode="up")
    ref_ts = base[-1]["close_time_ms"]
    bad_zero = dict(base[0], open_time_ms=0, close_time_ms=60_000)
    bad_inv = dict(base[0], open_time_ms=base[0]["open_time_ms"] - 60_000, close_time_ms=base[0]["open_time_ms"] - 120_000)
    bad_future = dict(base[-1], open_time_ms=ref_ts + 120_000, close_time_ms=ref_ts + 180_000)
    bad_integrity = dict(base[0], open_time_ms=base[0]["open_time_ms"] - 180_000, integrity_ok=False)

    shuffled = list(reversed(base)) + [bad_zero, bad_inv, bad_future, bad_integrity]
    san = sanitize_closed_candles(shuffled, timeframe="M1", reference_ts_ms=ref_ts)
    assert san["closed_count"] == 30
    assert san["out_of_order_detected"] is True
    assert san["future_timestamp_excluded"] == 1
    assert san["invalid_excluded"] >= 3
    assert "OUT_OF_ORDER_TIMESTAMP" in san["issues"]
    assert "FUTURE_TIMESTAMP_EXCLUDED" in san["issues"]
    assert "INTEGRITY_FAILED_EXCLUDED" in san["issues"]
    # Saída deve estar estritamente ordenada
    ts_list = [c["open_time_ms"] for c in san["closed_candles"]]
    assert ts_list == sorted(ts_list)


def test_adversarial_04_duplicate_candles_rejected():
    """4. Inserir duplicatas e confirmar deduplicação estrita."""
    base = _fixture_candles(n=25, mode="up")
    with_dups = base + [dict(base[5]), dict(base[10]), dict(base[-1])]
    san = sanitize_closed_candles(with_dups, timeframe="M1", reference_ts_ms=base[-1]["close_time_ms"])
    assert san["closed_count"] == 25
    assert san["duplicates_removed"] == 3
    assert "DUPLICATE_TIMESTAMP" in san["issues"]
    assert san["quality_status"] == "DEGRADED"


def test_adversarial_05_missing_intermediate_candles_gaps():
    """5. Remover candles intermediários e confirmar detecção de lacuna (MISSING_GAP)."""
    base = _fixture_candles(n=30, mode="up")
    with_gap = base[:10] + base[14:]  # remove 4 candles intermediários
    san = sanitize_closed_candles(with_gap, timeframe="M1", reference_ts_ms=base[-1]["close_time_ms"])
    assert san["gaps_detected"] >= 1
    assert "MISSING_GAP" in san["issues"]
    assert san["quality_status"] == "DEGRADED"


def test_adversarial_06_update_delay_staleness():
    """6. Simular atraso de atualização e confirmar classificação STALE."""
    base = _fixture_candles(n=30, mode="up")
    delayed_ref = base[-1]["close_time_ms"] + 600_000  # 10 min de atraso em M1 (> 3*60s)
    payload = build_visual_predictive_layer(
        symbol="BTCUSDT.OTC",
        timeframe="M1",
        candles=base,
        reference_ts_ms=delayed_ref,
    )
    assert payload["data_quality_status"] == "STALE"
    assert payload["update_status"] == "STALE"
    assert payload["causal_features"]["data_quality"]["stale"] is True
    assert "STALE_DATA" in payload["causal_features"]["data_quality"]["issues"]


def test_adversarial_07_causal_pivot_confirmation():
    """7. Confirmar que pivôs R3 respeitam confirmed_at_index = pivot_index + k <= n - 1."""
    base = _fixture_candles(n=60, mode="flat")
    k = 2
    r3 = compute_swings_r3(base, confirm_bars=k)
    assert r3["causal_confirmation_enforced"] is True
    for p in r3["swing_highs"] + r3["swing_lows"]:
        assert p["confirmed_at_index"] == p["pivot_index"] + k
        assert p["confirmed_at_index"] <= len(base) - 1
        assert p["pivot_index"] <= len(base) - 1 - k

    # Perturbar o último candle após a confirmação de pivôs anteriores não pode alterar pivôs já confirmados
    if r3["swing_highs"]:
        earlier_sh = [p for p in r3["swing_highs"] if p["confirmed_at_index"] < len(base) - 1]
        mod = [dict(c) for c in base]
        mod[-1]["high"] = mod[-1]["high"] * 5.0
        mod[-1]["close"] = mod[-1]["high"] - 0.1
        r3_mod = compute_swings_r3(mod, confirm_bars=k)
        earlier_sh_mod = {p["pivot_index"]: p for p in r3_mod["swing_highs"] if p["confirmed_at_index"] < len(base) - 1}
        for p in earlier_sh:
            assert p["pivot_index"] in earlier_sh_mod
            assert earlier_sh_mod[p["pivot_index"]] == p


def test_adversarial_08_open_candle_crossover_not_confirmed():
    """8. Cruzamento que só ocorreria em candle ainda aberto NÃO pode ser confirmado."""
    base = _fixture_candles(n=45, mode="down")
    ref_ts = base[-1]["close_time_ms"]
    r1_closed = compute_moving_averages_r1(base)

    # Candle aberto com salto extremo de preço que forçaria EMA9 > EMA21 se fosse incluído
    open_spike = dict(
        base[-1],
        open_time_ms=ref_ts,
        close_time_ms=ref_ts + 60_000,
        open=base[-1]["close"],
        high=base[-1]["close"] * 3.0,
        low=base[-1]["close"],
        close=base[-1]["close"] * 3.0,
        is_closed=False,
    )
    payload_with_open = build_visual_predictive_layer(
        symbol="BTCUSDT.OTC",
        timeframe="M1",
        candles=base + [open_spike],
        forming_candle=open_spike,
        reference_ts_ms=ref_ts,
    )
    r1_after = payload_with_open["causal_features"]["r1_moving_averages"]
    assert r1_after["crossovers"] == r1_closed["crossovers"]
    assert r1_after["alignment_state"] == r1_closed["alignment_state"]
    assert abs(r1_after["metrics"]["ema_9"]["value"] - r1_closed["metrics"]["ema_9"]["value"]) == 0.0


def test_adversarial_09_channel_ols_window_boundaries():
    """9. Verificar limites exatos da janela OLS de R2 (alterações antes de n-window têm MAX_ABS_DIFF = 0.0)."""
    base = _fixture_candles(n=55, mode="up")
    window = 20
    r2_base = compute_trend_channel_r2(base, window=window)
    assert r2_base["window_bars"] == window
    assert len(r2_base["lines"]["middle"]) == window

    # Perturbar fortemente os primeiros n - window - 1 candles (fora da janela atual e da janela anterior)
    mod = [dict(c) for c in base]
    for i in range(0, len(base) - window - 2):
        mod[i]["open"] *= 4.0
        mod[i]["high"] *= 4.0
        mod[i]["low"] *= 4.0
        mod[i]["close"] *= 4.0
    r2_mod = compute_trend_channel_r2(mod, window=window)
    assert abs(r2_mod["slope_bps_per_bar"] - r2_base["slope_bps_per_bar"]) == 0.0
    assert abs(r2_mod["width_bps"] - r2_base["width_bps"]) == 0.0
    assert r2_mod["current_levels"] == r2_base["current_levels"]


def test_adversarial_10_timeframe_and_symbol_isolation():
    """10. Verificar isolamento estrito entre timeframes (M1/M5/M15) e entre ativos."""
    m1_candles = _fixture_candles(n=35, mode="up", tf_ms=60_000, symbol="BTCUSDT.OTC", interval="1m")
    m5_intruder = _fixture_candles(n=5, mode="down", tf_ms=300_000, symbol="BTCUSDT.OTC", interval="5m")
    other_sym_intruder = _fixture_candles(n=5, mode="down", tf_ms=60_000, symbol="ETHUSDT.OTC", interval="1m")
    ref_ts = max(c["close_time_ms"] for c in m1_candles + m5_intruder + other_sym_intruder)

    clean = build_visual_predictive_layer(
        symbol="BTCUSDT.OTC", timeframe="M1", candles=m1_candles, reference_ts_ms=ref_ts
    )
    mixed = build_visual_predictive_layer(
        symbol="BTCUSDT.OTC",
        timeframe="M1",
        candles=m1_candles + m5_intruder + other_sym_intruder,
        reference_ts_ms=ref_ts,
    )
    dq = mixed["causal_features"]["data_quality"]
    assert mixed["candles_used"] == clean["candles_used"] == 35
    assert dq["timeframe_mismatch_excluded"] == 5
    assert dq["symbol_mismatch_excluded"] == 5
    assert "TIMEFRAME_MISMATCH_EXCLUDED" in dq["issues"]
    assert "SYMBOL_MISMATCH_EXCLUDED" in dq["issues"]
    assert abs(
        mixed["causal_features"]["r1_moving_averages"]["metrics"]["ema_9"]["value"]
        - clean["causal_features"]["r1_moving_averages"]["metrics"]["ema_9"]["value"]
    ) == 0.0


# =============================================================================
# SEÇÃO 7, 9 e 11 — OBSERVABILIDADE, 5 DOMÍNIOS, TRAVAS E 5 SHA-256 PROTEGIDOS
# =============================================================================


def test_observability_fields_and_volatile_trace_integration():
    candles = _fixture_candles(n=40, mode="up")
    ref_ts = candles[-1]["close_time_ms"] + 1_000
    payload = build_visual_predictive_layer(
        symbol="BTCUSDT.OTC",
        timeframe="M1",
        candles=candles,
        reference_ts_ms=ref_ts,
    )
    obs = payload["observability"]
    for field in (
        "analysis_id",
        "trace_id",
        "symbol",
        "timeframe",
        "market_domain",
        "contract_type",
        "data_timestamp",
        "candles_used",
        "data_quality_status",
        "calculation_version",
        "update_status",
        "unavailable_reason",
    ):
        assert field in obs, f"Campo obrigatório da Seção 7 ausente em observability: {field}"

    assert obs["calculation_version"] == VISUAL_LAYER_VERSION
    assert obs["candles_used"] == 40
    assert obs["data_timestamp"] == candles[-1]["close_time_ms"]
    assert obs["update_status"] == "FRESH"
    assert obs["unavailable_reason"] is None
    assert obs["trace_storage_mode"] == "IN_MEMORY_VOLATILE"
    assert obs["trace_persistent"] is False
    # trace_id está registrado no registro volátil em memória
    rec = get_decision_trace(obs["trace_id"])
    assert rec is not None
    assert rec["symbol"] == "BTCUSDT.OTC"


@pytest.mark.parametrize("domain", KNOWN_DOMAINS)
def test_five_domains_isolation_and_decision_separation(domain: str):
    sym = "BTCUSDT.OTC" if domain == "XGLOBAL_OTC" else ("EURUSD" if domain == "FX_SPOT" else "BTCUSDT")
    candles = _fixture_candles(n=40, mode="up", symbol=sym, interval="1m")
    payload = build_visual_predictive_layer(
        symbol=sym,
        timeframe="M1",
        candles=candles,
        market_domain=domain,
        reference_ts_ms=candles[-1]["close_time_ms"] + 1_000,
    )
    assert payload["market_domain"] == domain
    assert payload["decision"] == "AGUARDAR"
    assert payload["predictive_influence"]["predictive_influence_authorized"] is False
    assert payload["predictive_influence"]["can_override_operational_contract"] is False
    assert payload["predictive_influence"]["can_change_decision_from_aguardar"] is False
    assert payload["guardrails"]["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert payload["guardrails"]["PAID_MANDATORY_DEPENDENCY"] is False
    assert payload["guardrails"]["REAL_ORDERS"] == 0
    assert payload["guardrails"]["LIVE_EXECUTION"] == "DISABLED"
    assert payload["guardrails"]["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert payload["guardrails"]["MARTINGALE"] == "1.0x_HARD_BLOCKED"


def test_five_protected_sha256_and_xglobal_untouched():
    for rel, expected in PROTECTED_FILES_SHA256.items():
        target = Path(rel) if Path(rel).is_absolute() else (REPO_ROOT / rel)
        if not target.is_absolute() or target.exists():
            actual = hashlib.sha256(target.read_bytes()).hexdigest()
            assert actual == expected, f"SHA-256 violado em {rel}: {actual} != {expected}"
    for path, expected in EXTERNAL_PROTECTED_SHA256.items():
        if path.exists():
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            assert actual == expected, f"SHA-256 violado em {path}: {actual} != {expected}"

    bridge = (REPO_ROOT / "backend" / "app" / "bridge_routes.py").read_text(encoding="utf-8")
    for forbidden in ("visual-layer", "front-r-visual-section", "visual-layer-svg", "v2-visual-card"):
        assert forbidden not in bridge
