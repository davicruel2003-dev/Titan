"""TITAN VISION AI — Front H Regression & Integrity Tests (15 Mandatory Blocks).

Covers all 15 required test blocks from Prompt Mestre Frente H (Section 12):
1. Trade stream integrity
2. Order book reconstruction
3. Bid/ask & liquidity imbalance calculation
4. Volume delta calculation (is_buyer_maker sign convention)
5. Delayed events exclusion (receive_ts > bar_close_ts)
6. Duplicate events deduplication
7. Out-of-order events handling
8. Inconsistent timestamps rejection
9. Missing/unknown costs -> INCONCLUSIVE_UNKNOWN_COSTS classification
10. Temporal leakage perturbation (max_abs_diff == 0.0 across H1-H8)
11. Strict market separation (blocks Crypto/FX -> OTC equivalence claims)
12. Separation between real data and test fixtures (SYNTHETIC_DATA=PROHIBITED)
13. Frozen holdout integrity (SHA-256)
14. Five protected files SHA-256 integrity
15. Regression of previous Fronts B-G + MINIMAL_FROZEN_BASELINE
"""

from __future__ import annotations

import hashlib
from pathlib import Path

import numpy as np
import pytest

from app.broker_evidence_manifest import verify_minimal_frozen_baseline_profile
from app.front_g_independent_edge_and_loss import (
    PROTECTED_FILES_SHA256,
    verify_protected_files_sha256,
)
from app.front_h_microstructure_orderflow import (
    DATA_CLASS_ORDER_BOOK,
    DATA_CLASS_TRADES,
    DATA_PROVENANCE_REAL_PUBLIC,
    DATA_PROVENANCE_TEST_FIXTURE,
    FRONT_H_HYPOTHESES_CATALOG,
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_XGLOBAL_OTC,
    MARTINGALE,
    OPERATIONAL_DECISION,
    PAID_MANDATORY_DEPENDENCY,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    XGLOBAL_DEPENDENCY_ENABLED,
    aggregate_microstructure_m1_to_timeframe,
    build_market_compatibility_matrix,
    build_microstructure_bars_from_trades,
    build_new_predictive_targets,
    build_public_microstructure_sources_inventory,
    compute_microstructure_hypothesis_features,
    evaluate_event_stream_integrity,
    evaluate_market_cost_model,
    guardrails_snapshot,
    normalize_timestamp_ms,
    reconstruct_order_book_snapshot,
    run_incremental_value_comparison,
    validate_market_isolation,
    verify_front_h_anti_leakage,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_test_fixture_bars(n: int = 240, has_book: bool = True) -> dict:
    """Explicitly labeled TEST_FIXTURE_ONLY deterministic dataset (never presented as real market evidence)."""
    rng = np.random.default_rng(12345)
    t0 = 1_704_067_200_000  # 2024-01-01T00:00:00Z
    t = t0 + np.arange(n, dtype=np.int64) * 60_000
    close_ts = t + 59_999
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 42_000.0 * np.exp(np.cumsum(rets))
    o = np.concatenate([[42_000.0], c[:-1]])
    h = np.maximum(o, c) * (1.0 + np.abs(rng.normal(0.0, 0.0004, size=n)))
    l = np.minimum(o, c) * (1.0 - np.abs(rng.normal(0.0, 0.0004, size=n)))
    buy_vol = rng.uniform(5.0, 25.0, size=n)
    sell_vol = rng.uniform(5.0, 25.0, size=n)
    v = buy_vol + sell_vol
    buy_count = rng.integers(20, 120, size=n).astype(np.float64)
    sell_count = rng.integers(20, 120, size=n).astype(np.float64)
    bid = c - 0.5
    ask = c + 0.5
    bid_qty = rng.uniform(2.0, 20.0, size=n)
    ask_qty = rng.uniform(2.0, 20.0, size=n)
    mid = 0.5 * (bid + ask)
    sp = 10_000.0 * (ask - bid) / mid
    li = (bid_qty - ask_qty) / (bid_qty + ask_qty)
    return {
        "symbol": "FIXTURE_BTCUSDT",
        "market": MARKET_CRYPTO_FUTURES,
        "timeframe": "M1",
        "provenance": DATA_PROVENANCE_TEST_FIXTURE,
        "t": t,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "buy_count": buy_count,
        "sell_count": sell_count,
        "trade_count": buy_count + sell_count,
        "large_buy_vol": buy_vol * 0.25,
        "large_sell_vol": sell_vol * 0.25,
        "intrabar_rv": np.abs(rng.normal(0.0006, 0.0002, size=n)),
        "vwap": 0.5 * (o + c),
        "has_book": has_book,
        "bid": bid if has_book else np.full(n, np.nan),
        "ask": ask if has_book else np.full(n, np.nan),
        "bid_qty": bid_qty if has_book else np.full(n, np.nan),
        "ask_qty": ask_qty if has_book else np.full(n, np.nan),
        "spread_bps": sp if has_book else np.full(n, np.nan),
        "mean_spread_bps": sp if has_book else np.full(n, np.nan),
        "max_spread_bps": (sp * 1.2) if has_book else np.full(n, np.nan),
        "mean_liq_imb": li if has_book else np.full(n, np.nan),
        "ofi_book": rng.normal(0.0, 5.0, size=n) if has_book else np.zeros(n),
    }


# 1. Trade stream integrity
def test_01_trade_stream_integrity():
    events = [
        {"event_id": 1, "event_ts": 1_704_067_200_100, "price": 42000.0, "qty": 0.5, "is_buyer_maker": False},
        {"event_id": 2, "event_ts": 1_704_067_200_200, "price": -10.0, "qty": 0.2, "is_buyer_maker": True},   # invalid price
        {"event_id": 3, "event_ts": 1_704_067_200_300, "price": 42001.0, "qty": -1.0, "is_buyer_maker": True},  # invalid qty
        {"event_id": 4, "event_ts": 1_704_067_200_400_000, "price": 42002.0, "qty": 0.3, "is_buyer_maker": True},  # us -> ms
    ]
    res = evaluate_event_stream_integrity(events)
    assert res["accepted_count"] == 2
    assert res["invalid_value_count"] == 2
    assert res["accepted_events"][1]["event_ts"] == 1_704_067_200_400


# 2. Order book reconstruction
def test_02_order_book_reconstruction():
    snap = reconstruct_order_book_snapshot(
        bids=[(99.5, 4.0), (100.0, 6.0), (99.0, 10.0)],
        asks=[(100.5, 5.0), (100.2, 2.0), (101.0, 8.0)],
        depth_levels=2,
    )
    assert snap["best_bid"] == 100.0
    assert snap["best_ask"] == 100.2
    assert snap["best_ask"] >= snap["best_bid"] > 0.0
    assert snap["bids_sorted"] == [(100.0, 6.0), (99.5, 4.0)]
    assert snap["asks_sorted"] == [(100.2, 2.0), (100.5, 5.0)]
    with pytest.raises(ValueError, match="Crossed order book"):
        reconstruct_order_book_snapshot(bids=[(101.0, 1.0)], asks=[(100.0, 1.0)])


# 3. Bid/ask & liquidity imbalance calculation
def test_03_bid_ask_liquidity_imbalance():
    snap = reconstruct_order_book_snapshot(
        bids=[(100.0, 7.5), (99.9, 2.5)],
        asks=[(100.1, 2.5), (100.2, 2.5)],
        depth_levels=2,
    )
    assert snap["liquidity_imbalance_l1"] == pytest.approx((7.5 - 2.5) / 10.0)
    assert snap["liquidity_imbalance_l2"] == pytest.approx((10.0 - 5.0) / 15.0)
    assert snap["spread_bps"] == pytest.approx(10_000.0 * 0.1 / 100.05)


# 4. Volume delta calculation (is_buyer_maker sign convention)
def test_04_volume_delta_sign_convention():
    t0 = 1_704_067_200_000
    klines = [{"open_ts": t0, "close_ts": t0 + 59_999, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0}]
    trades = [
        {"event_id": 1, "event_ts": t0 + 1000, "price": 100.1, "qty": 7.0, "is_buyer_maker": False},  # aggressive BUY
        {"event_id": 2, "event_ts": t0 + 2000, "price": 100.0, "qty": 3.0, "is_buyer_maker": True},   # aggressive SELL
    ]
    bars = build_microstructure_bars_from_trades(trades, klines)
    assert bars["buy_vol"][0] == pytest.approx(7.0)
    assert bars["sell_vol"][0] == pytest.approx(3.0)
    assert (bars["buy_vol"][0] - bars["sell_vol"][0]) == pytest.approx(4.0)


# 5. Delayed events exclusion (receive_ts > bar_close_ts never leaks into bar t)
def test_05_delayed_events_excluded_from_bar():
    t0 = 1_704_067_200_000
    klines = [{"open_ts": t0, "close_ts": t0 + 59_999, "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5, "volume": 10.0}]
    trades = [
        {"event_id": 1, "event_ts": t0 + 10_000, "receive_ts": t0 + 10_050, "price": 100.1, "qty": 2.0, "is_buyer_maker": False},
        # Delayed arrival after bar close -> MUST be excluded from bar 0!
        {"event_id": 2, "event_ts": t0 + 59_990, "receive_ts": t0 + 60_500, "price": 100.9, "qty": 99.0, "is_buyer_maker": False},
    ]
    bars = build_microstructure_bars_from_trades(trades, klines)
    assert bars["buy_vol"][0] == pytest.approx(2.0)
    assert bars["integrity"]["trade_delayed_excluded"] == 1


# 6. Duplicate events deduplication
def test_06_duplicate_events_deduplicated():
    t0 = 1_704_067_200_000
    events = [
        {"event_id": "dup-1", "event_ts": t0 + 100, "price": 100.0, "qty": 1.0},
        {"event_id": "dup-1", "event_ts": t0 + 100, "price": 100.0, "qty": 1.0},
        {"event_id": "uniq-2", "event_ts": t0 + 200, "price": 100.5, "qty": 2.0},
    ]
    res = evaluate_event_stream_integrity(events)
    assert res["duplicate_count"] == 1
    assert res["accepted_count"] == 2


# 7. Out-of-order events handling
def test_07_out_of_order_events_detected_and_sorted():
    t0 = 1_704_067_200_000
    events = [
        {"event_id": 1, "event_ts": t0 + 500, "price": 100.5, "qty": 1.0},
        {"event_id": 2, "event_ts": t0 + 100, "price": 100.0, "qty": 1.0},
        {"event_id": 3, "event_ts": t0 + 300, "price": 100.2, "qty": 1.0},
    ]
    res = evaluate_event_stream_integrity(events)
    assert res["out_of_order_count"] >= 1
    assert [e["event_ts"] for e in res["accepted_events"]] == [t0 + 100, t0 + 300, t0 + 500]


# 8. Inconsistent timestamps rejection
def test_08_inconsistent_timestamps_rejected():
    t0 = 1_704_067_200_000
    events = [
        {"event_id": 1, "event_ts": 0, "price": 100.0, "qty": 1.0},
        {"event_id": 2, "event_ts": -50, "price": 100.0, "qty": 1.0},
        # receive_ts < event_ts is physically inconsistent
        {"event_id": 3, "event_ts": t0 + 500, "receive_ts": t0 + 100, "price": 100.0, "qty": 1.0},
        {"event_id": 4, "event_ts": t0 + 600, "receive_ts": t0 + 605, "price": 100.0, "qty": 1.0},
    ]
    res = evaluate_event_stream_integrity(events)
    assert res["inconsistent_ts_count"] == 3
    assert res["accepted_count"] == 1
    with pytest.raises(ValueError):
        normalize_timestamp_ms(0)


# 9. Missing/unknown costs -> INCONCLUSIVE_UNKNOWN_COSTS classification
def test_09_missing_unknown_costs_marked_inconclusive():
    g = np.array([0.001, -0.0005, 0.002, 0.0003])
    pos = np.array([1.0, -1.0, 1.0, 1.0])
    # Spot without observed spread -> INCONCLUSIVE_UNKNOWN_COSTS
    res_spot = evaluate_market_cost_model(MARKET_CRYPTO_SPOT, g, pos, observed_spread_bps=None)
    assert res_spot["cost_status"] == "INCONCLUSIVE_UNKNOWN_COSTS"
    assert "observed_bid_ask_spread_bps" in res_spot["missing_cost_components"]
    # FX Spot without documented fee or spread -> INCONCLUSIVE_UNKNOWN_COSTS
    res_fx = evaluate_market_cost_model(MARKET_FX_SPOT, g, pos, observed_spread_bps=None)
    assert res_fx["cost_status"] == "INCONCLUSIVE_UNKNOWN_COSTS"
    assert "documented_venue_fee_bps" in res_fx["missing_cost_components"]
    # Futures with documented fee AND observed spread -> COMPLETE_DOCUMENTED_AND_OBSERVED
    res_fut = evaluate_market_cost_model(MARKET_CRYPTO_FUTURES, g, pos, observed_spread_bps=np.full(4, 0.05))
    assert res_fut["cost_status"] == "COMPLETE_DOCUMENTED_AND_OBSERVED"


# 10. Temporal leakage perturbation (max_abs_diff == 0.0 across H1-H8)
def test_10_temporal_leakage_perturbation_zero_diff():
    bars = _make_test_fixture_bars(n=240, has_book=True)
    leak = verify_front_h_anti_leakage(bars)
    assert leak["passed"] is True
    assert leak["max_abs_diff"] == 0.0
    for item in FRONT_H_HYPOTHESES_CATALOG:
        assert leak["per_hypothesis_max_diff"][item["id"]] == 0.0


# 11. Strict market separation (blocks Crypto/FX -> OTC equivalence claims)
def test_11_strict_market_separation():
    ok = validate_market_isolation(MARKET_CRYPTO_SPOT, MARKET_CRYPTO_SPOT, DATA_CLASS_TRADES, DATA_PROVENANCE_REAL_PUBLIC)
    assert ok["isolated"] is True
    assert ok["otc_equivalence_allowed"] is False
    with pytest.raises(ValueError, match="Cross-market equivalence prohibited"):
        validate_market_isolation(MARKET_CRYPTO_SPOT, MARKET_XGLOBAL_OTC, DATA_CLASS_TRADES, DATA_PROVENANCE_REAL_PUBLIC)
    with pytest.raises(ValueError, match="Cross-market equivalence prohibited"):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC, DATA_CLASS_ORDER_BOOK, DATA_PROVENANCE_REAL_PUBLIC)
    matrix = build_market_compatibility_matrix()
    for row in matrix:
        if row["market"] != MARKET_XGLOBAL_OTC:
            assert row["otc_settlement_compatible"] is False


# 12. Separation between real data and test fixtures (SYNTHETIC_DATA=PROHIBITED)
def test_12_real_data_vs_fixtures_and_guardrails():
    snap = guardrails_snapshot()
    assert snap["REAL_ORDERS"] == 0
    assert snap["LIVE_EXECUTION"] == "DISABLED"
    assert snap["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert snap["LIVE_COLLECTION_ENABLED"] is False
    assert snap["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert snap["SYNTHETIC_DATA"] == "PROHIBITED"
    assert snap["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert snap["OPERATIONAL_DECISION"] == "AGUARDAR"
    assert snap["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert snap["PAID_MANDATORY_DEPENDENCY"] is False
    with pytest.raises(ValueError, match="SYNTHETIC_DATA is PROHIBITED"):
        validate_market_isolation(MARKET_CRYPTO_SPOT, MARKET_CRYPTO_SPOT, DATA_CLASS_TRADES, "SYNTHETIC")
    with pytest.raises(ValueError, match="Test fixtures"):
        validate_market_isolation(MARKET_XGLOBAL_OTC, MARKET_XGLOBAL_OTC, DATA_CLASS_TRADES, DATA_PROVENANCE_TEST_FIXTURE)
    # Also verify H3/H5 honestly report DATA_BLOCKED when has_book=False
    bars_nobook = _make_test_fixture_bars(n=100, has_book=False)
    _, _, st3 = compute_microstructure_hypothesis_features(bars_nobook, "H3_SPREAD_AND_LIQUIDITY")
    _, _, st5 = compute_microstructure_hypothesis_features(bars_nobook, "H5_LIQUIDITY_IMBALANCE")
    assert st3 == "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK"
    assert st5 == "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK"


# 13. Frozen holdout integrity (SHA-256)
def test_13_frozen_holdout_integrity():
    holdout_path = Path("/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json")
    expected_sha = PROTECTED_FILES_SHA256[str(holdout_path)]
    if holdout_path.exists():
        actual_sha = hashlib.sha256(holdout_path.read_bytes()).hexdigest()
        assert actual_sha == expected_sha
    else:
        pytest.skip("External holdout archive not mounted in CI runner")


# 14. Five protected files SHA-256 integrity
def test_14_protected_files_sha256_integrity():
    check = verify_protected_files_sha256(REPO_ROOT)
    assert check["all_present_match"] is True
    by_path = {row["path"]: row for row in check["checks"]}
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert by_path[rel]["matches"] is True


# 15. Regression of previous Fronts B-G + MINIMAL_FROZEN_BASELINE + end-to-end Front H pipeline
def test_15_regression_previous_fronts_and_pipeline():
    baseline = verify_minimal_frozen_baseline_profile()
    assert baseline["passed"] is True
    inv = build_public_microstructure_sources_inventory()
    assert inv["xglobal_dependency_count"] == 0
    assert inv["paid_mandatory_dependency_count"] == 0
    assert len(inv["fields_audited"]) == 16

    bars = _make_test_fixture_bars(n=240, has_book=True)
    m5 = aggregate_microstructure_m1_to_timeframe(bars, "M5")
    assert len(m5["c"]) == 48
    targets = build_new_predictive_targets(bars)
    assert targets["separate_from_1candle_directional_wr"] is True

    ev = run_incremental_value_comparison(bars, MARKET_CRYPTO_FUTURES, m5_bars=m5, n_folds=3, embargo=3)
    assert ev["otc_equivalence_claimed"] is False
    fw = ev["five_way_comparison"]
    assert set(fw.keys()) == {
        "M1_OHLCV_FROZEN_BASELINE",
        "M2_MICROSTRUCTURE_ONLY",
        "M3_TRADE_FLOW_ONLY",
        "M4_COMBINED_OHLCV_PLUS_MICROSTRUCTURE",
        "M5_COMBINED_WITH_ABSTENTION_GATE",
    }
    assert fw["M5_COMBINED_WITH_ABSTENTION_GATE"]["real_orders"] == 0
    assert fw["M5_COMBINED_WITH_ABSTENTION_GATE"]["operational_decision"] == "AGUARDAR"
