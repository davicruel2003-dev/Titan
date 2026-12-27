"""Testes automatizados da Frente W — Integridade do BookTicker, Sincronização OHLCV × L1 e Causalidade.

NOTA DE PROVENIÊNCIA: Todos os eventos sintéticos controlados neste arquivo existem
EXCLUSIVAMENTE para validação unitária e adversarial do código do parser e da sincronização
OHLCV × L1. NUNCA constituem evidência de mercado.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pytest

from app.front_h_microstructure_orderflow import (
    DATA_CLASS_ORDER_BOOK,
    DATA_PROVENANCE_REAL_PUBLIC,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_XGLOBAL_OTC,
    validate_market_isolation,
)
from app.front_t_incremental_predictive_audit import (
    DEV_CUTOFF_MS,
    aggregate_ohlcv_causal,
)
from app.front_w_bookticker_integrity import (
    COST_TAXONOMY_FRONT_W,
    FRONT_W_LOCK_STATE,
    aggregate_bookticker_events_to_bars,
    verify_front_w_causality,
    verify_protected_files_integrity,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
BASE_TS = 1_704_283_740_000  # 2024-01-03T12:09:00Z (início exato do flash crash auditado na Frente V)


def _make_bars(n: int, start_ms: int = BASE_TS, step_ms: int = 60_000) -> tuple[np.ndarray, np.ndarray]:
    open_ts = np.array([start_ms + i * step_ms for i in range(n)], dtype=np.int64)
    close_ts = open_ts + (step_ms - 1)
    return open_ts, close_ts


def _row(uid: int, bid: float, bq: float, ask: float, aq: float, tx_ts: int, ev_ts: int | None = None) -> list[str]:
    return [
        str(uid),
        f"{bid:.4f}",
        f"{bq:.4f}",
        f"{ask:.4f}",
        f"{aq:.4f}",
        str(tx_ts),
        str(tx_ts + 5 if ev_ts is None else ev_ts),
    ]


# ---------------------------------------------------------------------------
# 15 casos adversariais obrigatórios (Seção 5)
# ---------------------------------------------------------------------------
def test_01_out_of_order_csv_rows_sorted_deterministically():
    open_ts, close_ts = _make_bars(2)
    rows_ordered = [
        ["update_id", "best_bid_price", "best_bid_qty", "best_ask_price", "best_ask_qty", "transaction_time", "event_time"],
        _row(101, 45000.0, 2.0, 45001.0, 3.0, int(open_ts[0]) + 1000),
        _row(102, 45005.0, 1.5, 45006.0, 2.5, int(open_ts[0]) + 20000),
        _row(103, 45010.0, 4.0, 45011.0, 1.0, int(open_ts[0]) + 55000),
        _row(201, 45020.0, 3.0, 45021.0, 2.0, int(open_ts[1]) + 10000),
    ]
    rows_scrambled = [rows_ordered[0], rows_ordered[3], rows_ordered[1], rows_ordered[4], rows_ordered[2]]

    res_ord = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows_ordered)
    res_scr = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows_scrambled)

    assert res_scr["summary"]["out_of_order_input_rows"] > 0
    assert res_scr["summary"]["sorted_event_count"] == 4
    assert res_ord["summary"]["output_sha256"] == res_scr["summary"]["output_sha256"]
    assert res_scr["arrays"]["bid"][0] == pytest.approx(45010.0)
    assert res_scr["arrays"]["first_book_tx_ts"][0] == int(open_ts[0]) + 1000
    assert res_scr["arrays"]["last_book_tx_ts"][0] == int(open_ts[0]) + 55000


def test_02_duplicate_timestamps_deterministic_tie_break():
    open_ts, close_ts = _make_bars(1)
    ts = int(open_ts[0]) + 15_000
    rows_a = [_row(502, 101.0, 1.0, 101.2, 1.0, ts, ts + 4), _row(501, 100.0, 1.0, 100.2, 1.0, ts, ts + 4)]
    rows_b = list(reversed(rows_a))

    res_a = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows_a)
    res_b = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows_b)

    assert res_a["summary"]["output_sha256"] == res_b["summary"]["output_sha256"]
    assert res_a["arrays"]["bid"][0] == pytest.approx(101.0)
    assert res_a["arrays"]["book_bar_tick_count"][0] == 2


def test_03_bar_without_any_l1_event_is_missing_or_stale_never_observed():
    open_ts, close_ts = _make_bars(3)
    rows = [_row(1, 100.0, 1.0, 100.1, 1.0, int(open_ts[1]) + 10_000)]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    arr = res["arrays"]

    assert arr["book_bar_tick_count"][0] == 0
    assert arr["book_quality_status"][0] == "MISSING"
    assert arr["sync_state"][0] == "L1_MISSING"
    assert bool(arr["book_missing"][0]) is True
    assert bool(arr["book_stale"][0]) is False
    assert bool(arr["l1_usable_for_cost_analysis"][0]) is False
    assert np.isnan(arr["bid"][0]) and np.isnan(arr["ask"][0]) and np.isnan(arr["spread_bps"][0])

    assert arr["book_bar_tick_count"][1] == 1
    assert arr["book_quality_status"][1] == "OBSERVED"
    assert bool(arr["l1_usable_for_cost_analysis"][1]) is True

    assert arr["book_bar_tick_count"][2] == 0
    assert arr["book_quality_status"][2] == "STALE"
    assert arr["sync_state"][2] == "L1_PRIOR_STALE"
    assert bool(arr["book_missing"][2]) is True
    assert bool(arr["book_stale"][2]) is True
    assert bool(arr["l1_usable_for_cost_analysis"][2]) is False
    assert np.isnan(arr["bid"][2]) and np.isnan(arr["ask"][2]) and np.isnan(arr["spread_bps"][2])
    assert arr["last_known_bid"][2] == pytest.approx(100.0)
    assert arr["observation_age_ms"][2] == pytest.approx(float(close_ts[2] - (int(open_ts[1]) + 10_000)))


def test_04_bar_with_single_l1_event():
    open_ts, close_ts = _make_bars(1)
    tx = int(open_ts[0]) + 30_000
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, [_row(1, 2000.0, 5.0, 2000.2, 4.0, tx)])
    arr = res["arrays"]
    assert arr["book_bar_tick_count"][0] == 1
    assert arr["book_update_count"][0] == 1
    assert arr["first_book_tx_ts"][0] == tx
    assert arr["last_book_tx_ts"][0] == tx
    assert arr["book_quality_status"][0] == "OBSERVED"
    assert arr["spread_bps"][0] == pytest.approx(10_000.0 * 0.2 / 2000.1, rel=1e-6)


def test_05_future_l1_event_after_bar_close_rejected():
    open_ts, close_ts = _make_bars(2)
    rows = [
        _row(1, 100.0, 1.0, 100.1, 1.0, int(open_ts[0]) + 59_990, int(close_ts[0]) + 100),
        _row(2, 105.0, 1.0, 105.1, 1.0, int(open_ts[1]) + 1_000, int(open_ts[1]) + 1_005),
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    assert res["summary"]["future_rejected_count"] == 1
    assert res["arrays"]["book_bar_tick_count"][0] == 0
    assert res["arrays"]["book_quality_status"][0] == "MISSING"
    assert res["arrays"]["sync_state"][0] == "L1_FUTURE_REJECTED"
    assert np.isnan(res["arrays"]["bid"][0])
    assert res["arrays"]["book_bar_tick_count"][1] == 1


def test_06_reproduce_front_v_flash_crash_silent_carry_forward_blocked():
    open_ts, close_ts = _make_bars(15, start_ms=BASE_TS - 60_000)
    rows = [
        _row(1, 45000.0, 2.0, 45000.5, 2.0, int(open_ts[0]) + 50_000),
        _row(2, 43300.0, 1.0, 43305.0, 1.0, int(open_ts[14]) + 5_000),
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    arr = res["arrays"]

    assert arr["book_quality_status"][0] == "OBSERVED"
    assert arr["book_quality_status"][14] == "OBSERVED"
    for i in range(1, 14):
        assert arr["book_bar_tick_count"][i] == 0
        assert arr["book_quality_status"][i] == "STALE"
        assert arr["book_quality_status"][i] != "OBSERVED"
        assert bool(arr["book_stale"][i]) is True
        assert bool(arr["l1_usable_for_cost_analysis"][i]) is False
        assert np.isnan(arr["bid"][i])
        assert np.isnan(arr["ask"][i])
        assert np.isnan(arr["mid"][i])
        assert np.isnan(arr["spread_bps"][i])
        assert arr["last_known_bid"][i] == pytest.approx(45000.0)
        assert arr["observation_age_ms"][i] > 60_000.0


def test_07_crossed_book_bid_gt_ask_rejected():
    open_ts, close_ts = _make_bars(1)
    rows = [_row(1, 101.0, 1.0, 100.0, 1.0, int(open_ts[0]) + 1000)]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    assert res["summary"]["invalid_count"] == 1
    assert res["summary"]["invalid_reasons"]["CROSSED_BOOK_BID_GT_ASK"] == 1
    assert res["arrays"]["book_bar_tick_count"][0] == 0
    assert res["arrays"]["book_quality_status"][0] == "INVALID"


def test_08_zero_or_negative_prices_rejected():
    open_ts, close_ts = _make_bars(1)
    rows = [
        _row(1, 0.0, 1.0, 100.0, 1.0, int(open_ts[0]) + 1000),
        _row(2, -10.0, 1.0, 100.0, 1.0, int(open_ts[0]) + 2000),
        _row(3, 100.0, 1.0, -5.0, 1.0, int(open_ts[0]) + 3000),
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    assert res["summary"]["invalid_count"] == 3
    assert res["summary"]["invalid_reasons"]["NON_POSITIVE_PRICE"] == 3
    assert res["arrays"]["book_bar_tick_count"][0] == 0


def test_09_invalid_timestamp_rejected():
    open_ts, close_ts = _make_bars(1)
    rows = [
        ["1", "100.0", "1.0", "100.1", "1.0", "not_a_ts", "1704283741000"],
        ["2", "100.0", "1.0", "100.1", "1.0", "-100", "1704283741000"],
        ["3", "100.0", "1.0", "100.1", "1.0", "0", "0"],
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    assert res["summary"]["invalid_count"] == 3
    assert res["summary"]["invalid_reasons"]["INVALID_TIMESTAMP"] == 3


def test_10_events_near_bar_boundaries():
    open_ts, close_ts = _make_bars(2)
    rows = [
        _row(1, 100.0, 1.0, 100.1, 1.0, int(open_ts[0]), int(open_ts[0])),
        _row(2, 101.0, 1.0, 101.1, 1.0, int(close_ts[0]), int(close_ts[0])),
        _row(3, 102.0, 1.0, 102.1, 1.0, int(open_ts[1]), int(open_ts[1])),
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    arr = res["arrays"]
    assert arr["book_bar_tick_count"][0] == 2
    assert arr["book_bar_tick_count"][1] == 1
    assert arr["bid"][0] == pytest.approx(101.0)
    assert arr["bid"][1] == pytest.approx(102.0)
    assert arr["bar_close_minus_last_tx_ms"][0] == pytest.approx(0.0)


def test_11_events_crossing_utc_day_boundary():
    day_boundary_prev = 1_704_153_540_000
    open_ts, close_ts = _make_bars(2, start_ms=day_boundary_prev)
    rows = [
        _row(1, 44000.0, 1.0, 44000.5, 1.0, day_boundary_prev + 59_995, day_boundary_prev + 59_999),
        _row(2, 44010.0, 1.0, 44010.5, 1.0, day_boundary_prev + 60_001, day_boundary_prev + 60_005),
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    assert res["arrays"]["book_bar_tick_count"][0] == 1
    assert res["arrays"]["book_bar_tick_count"][1] == 1
    assert res["arrays"]["bid"][0] == pytest.approx(44000.0)
    assert res["arrays"]["bid"][1] == pytest.approx(44010.0)


def test_12_gaps_during_high_volatility_and_staleness_tolerance():
    open_ts, close_ts = _make_bars(4)
    rows = [
        _row(1, 100.0, 1.0, 100.1, 1.0, int(open_ts[0]) + 10_000),
        _row(2, 115.0, 1.0, 115.5, 1.0, int(open_ts[3]) + 55_000),
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows, max_staleness_ms=10_000)
    arr = res["arrays"]
    assert arr["book_bar_tick_count"][0] == 1
    assert arr["book_quality_status"][0] == "STALE"
    assert bool(arr["l1_usable_for_cost_analysis"][0]) is False
    assert arr["book_quality_status"][1] == "STALE"
    assert arr["book_quality_status"][2] == "STALE"
    assert arr["book_quality_status"][3] == "OBSERVED"
    assert bool(arr["l1_usable_for_cost_analysis"][3]) is True


def test_13_deterministic_reprocessing_identical_sha256():
    open_ts, close_ts = _make_bars(3)
    rows = [
        _row(3, 102.0, 2.0, 102.1, 2.0, int(open_ts[2]) + 30_000),
        _row(1, 100.0, 1.0, 100.1, 1.0, int(open_ts[0]) + 10_000),
        _row(2, 101.0, 3.0, 101.2, 1.5, int(open_ts[0]) + 40_000),
    ]
    r1 = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    r2 = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    assert r1["summary"]["output_sha256"] == r2["summary"]["output_sha256"]


def test_14_exact_event_duplication_auditable_and_neutral():
    open_ts, close_ts = _make_bars(2)
    r_a = _row(10, 100.0, 1.0, 100.2, 2.0, int(open_ts[0]) + 5_000)
    r_b = _row(11, 100.1, 2.0, 100.3, 1.0, int(open_ts[0]) + 25_000)
    res_clean = aggregate_bookticker_events_to_bars(open_ts, close_ts, [r_a, r_b])
    res_dup = aggregate_bookticker_events_to_bars(open_ts, close_ts, [r_a, r_b, r_a, r_b, r_a])

    assert res_dup["summary"]["duplicate_exact_count"] == 3
    assert res_dup["arrays"]["book_bar_tick_count"][0] == 2
    assert res_clean["summary"]["output_sha256"] == res_dup["summary"]["output_sha256"]


def test_15_partial_or_truncated_historical_csv_row_handled():
    open_ts, close_ts = _make_bars(1)
    rows = [
        _row(1, 100.0, 1.0, 100.1, 1.0, int(open_ts[0]) + 5_000),
        ["2", "100.2", "1.0"],
        ["3", "100.3", "nan", "100.4", "1.0", str(int(open_ts[0]) + 9_000), str(int(open_ts[0]) + 9_005)],
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows)
    assert res["summary"]["invalid_reasons"]["TRUNCATED_OR_MALFORMED"] == 1
    assert res["summary"]["invalid_reasons"]["NON_FINITE_VALUE"] == 1
    assert res["arrays"]["book_bar_tick_count"][0] == 1
    assert res["arrays"]["book_quality_status"][0] == "OBSERVED"


# ---------------------------------------------------------------------------
# Causalidade (Seção 11 — MAX_ABS_DIFF = 0.0 em todas as 8 perturbações)
# ---------------------------------------------------------------------------
def test_causality_all_perturbations_max_abs_diff_zero():
    open_ts, close_ts = _make_bars(6)
    rows = [
        _row(1, 100.0, 2.0, 100.1, 2.0, int(open_ts[0]) + 5_000),
        _row(2, 100.2, 3.0, 100.3, 1.5, int(open_ts[0]) + 40_000),
        _row(3, 100.5, 1.0, 100.7, 2.0, int(open_ts[1]) + 15_000),
        _row(4, 101.0, 2.5, 101.2, 2.5, int(open_ts[3]) + 20_000),
        _row(5, 102.0, 1.5, 102.3, 3.0, int(open_ts[4]) + 10_000),
        _row(6, 103.0, 4.0, 103.4, 2.0, int(open_ts[5]) + 30_000),
    ]
    res = verify_front_w_causality(open_ts, close_ts, rows, cut_bar_idx=3)
    assert res["passed"] is True
    assert res["MAX_ABS_DIFF"] == 0.0
    assert res["alter_future_max_abs_diff"] == 0.0
    assert res["remove_future_max_abs_diff"] == 0.0
    assert res["reorder_input_max_abs_diff"] == 0.0
    assert res["delayed_event_max_abs_diff"] == 0.0
    assert res["duplicate_events_max_abs_diff"] == 0.0
    assert res["out_of_window_max_abs_diff"] == 0.0


def test_causality_timeframe_swap_m1_vs_m5_and_domain_isolation():
    n = 25
    open_ts, close_ts = _make_bars(n)
    o = np.linspace(100.0, 110.0, n)
    h = o + 0.5
    l = o - 0.5
    c = o + 0.1
    v = np.full(n, 10.0)
    cut = 14
    ds_base = {"t": open_ts, "close_ts": close_ts, "o": o, "h": h, "l": l, "c": c, "v": v}
    m5_base = aggregate_ohlcv_causal(ds_base, 5)
    c_pert = c.copy()
    c_pert[cut + 1 :] *= 1.8
    h_pert = np.maximum(h, c_pert)
    ds_pert = {"t": open_ts, "close_ts": close_ts, "o": o, "h": h_pert, "l": l, "c": c_pert, "v": v}
    m5_pert = aggregate_ohlcv_causal(ds_pert, 5)
    assert float(np.max(np.abs(m5_base["c"][:3] - m5_pert["c"][:3]))) == 0.0

    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC, DATA_CLASS_ORDER_BOOK, DATA_PROVENANCE_REAL_PUBLIC)
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_SPOT, DATA_CLASS_ORDER_BOOK, DATA_PROVENANCE_REAL_PUBLIC)
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_FX_SPOT, DATA_CLASS_ORDER_BOOK, DATA_PROVENANCE_REAL_PUBLIC)


# ---------------------------------------------------------------------------
# Governança, cutoff, taxonomia de custos e 5 hashes protegidos
# ---------------------------------------------------------------------------
def test_cutoff_blocks_post_cutoff_bookticker_events():
    open_ts, close_ts = _make_bars(2, start_ms=DEV_CUTOFF_MS - 60_000)
    rows = [
        _row(1, 100.0, 1.0, 100.1, 1.0, int(open_ts[0]) + 10_000),
        _row(2, 105.0, 1.0, 105.1, 1.0, int(open_ts[1]) + 10_000),
    ]
    res = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows, cutoff_ms=DEV_CUTOFF_MS)
    assert res["summary"]["post_cutoff_rejected_count"] == 1
    assert res["arrays"]["book_bar_tick_count"][0] == 1
    assert res["arrays"]["book_bar_tick_count"][1] == 0
    assert res["arrays"]["book_quality_status"][1] == "STALE"


def test_locks_cost_taxonomy_and_five_protected_hashes():
    assert FRONT_W_LOCK_STATE["DECISION"] == "AGUARDAR"
    assert FRONT_W_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_W_LOCK_STATE["LIVE_EXECUTION"] == "DISABLED"
    assert FRONT_W_LOCK_STATE["LIVE_COLLECTION_ENABLED"] is False
    assert FRONT_W_LOCK_STATE["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert FRONT_W_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_W_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_W_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_W_LOCK_STATE["SYNTHETIC_DATA"] == "PROHIBITED"
    assert FRONT_W_LOCK_STATE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert FRONT_W_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_W_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_W_LOCK_STATE["can_change_decision_from_aguardar"] is False

    for k in ("slippage_bps", "sub_bar_latency_ms", "market_impact_bps"):
        assert COST_TAXONOMY_FRONT_W[k]["classification"] == "UNKNOWN"

    integrity = verify_protected_files_integrity(REPO_ROOT)
    for label, info in integrity["files"].items():
        if info["exists"]:
            assert info["match"] is True, f"Protected file hash mismatch: {label}"
