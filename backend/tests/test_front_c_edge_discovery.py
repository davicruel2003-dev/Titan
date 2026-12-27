"""Unit & integration tests for TITAN VISION AI — Front C Edge Discovery & LOSS Diagnosis."""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.front_b_predictive_intelligence import (
    CausalLossRegimeDetector,
    SelectiveAbstentionGate,
    UncertaintyCalibrator,
    build_directional_targets,
    extract_minimal_causal_features,
)
from app.front_c_edge_discovery import (
    ALL_LOSS_CAUSES,
    BREAKEVEN_WIN_RATE_80,
    DEFAULT_M1_ARCHIVE_DIR,
    DEFAULT_UNION_OBS_PATH,
    FEATURE_ENGINE_NAMES,
    FRONT_C_MODE,
    HOLDOUT_STATUS,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE_POLICY,
    OPERATIONAL_DECISION,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    VERDICT_DATA_BLOCKED,
    VERDICT_DIAGNOSTIC_ONLY,
    VERDICT_PROMOTED,
    VERDICT_REJECTED,
    MicrostructureFeedContract,
    TickQuoteRecord,
    audit_ohlcv_data_and_microstructure_gaps,
    audit_real_union_losses,
    classify_engine_verdict,
    compute_causal_loss_cause_tags,
    evaluate_causal_anti_loss_filter_oos,
    run_front_c_full_validation,
    validate_microstructure_feed,
    verify_front_c_anti_leakage,
)


def _make_deterministic_ohlcv(n: int = 500, step_ms: int = 60_000, seed: int = 42) -> dict[str, np.ndarray]:
    """Deterministic unit-test fixture ONLY (never used as performance evidence)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.int64) * step_ms + 1_794_405_600_000
    t[200:] += step_ms * 3
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 1.1000 * np.exp(np.cumsum(rets))
    o = np.empty_like(c)
    o[0] = c[0]
    o[1:] = c[:-1]
    spread_hi = np.abs(rng.normal(0.0004, 0.0002, size=n))
    spread_lo = np.abs(rng.normal(0.0004, 0.0002, size=n))
    h = np.maximum(o, c) + spread_hi
    l = np.minimum(o, c) - spread_lo
    v = rng.uniform(500.0, 3500.0, size=n)
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": v}


def _make_valid_ticks(n: int = 120) -> list[TickQuoteRecord]:
    out: list[TickQuoteRecord] = []
    base_ts = 1_795_000_000_000
    for i in range(n):
        bid = 1.1000 + (i % 7) * 0.00005
        ask = bid + 0.00012
        out.append(
            TickQuoteRecord(
                symbol="EURUSD.OTC",
                timestamp_ms=base_ts + i * 500,
                bid=bid,
                ask=ask,
                mid=0.5 * (bid + ask),
                volume=10.0 + (i % 5),
                receive_timestamp_ms=base_ts + i * 500 + 35,
                source_name="UNIT_TEST_FIXTURE_ONLY",
                is_synthetic=False,
                market_type="OTC",
                sequence_id=i + 1,
                depth_bid_qty=100.0,
                depth_ask_qty=120.0,
            )
        )
    return out


def test_front_c_guardrails_hard_locked() -> None:
    assert FRONT_C_MODE == "OFFLINE_DIAGNOSTIC_ONLY"
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE_POLICY == "1.0x_HARD_BLOCKED"
    assert OPERATIONAL_DECISION == "AGUARDAR"
    assert math.isclose(BREAKEVEN_WIN_RATE_80, 1.0 / 1.80, rel_tol=1e-9)


def test_front_b_components_preserved_and_importable() -> None:
    cal = UncertaintyCalibrator()
    det = CausalLossRegimeDetector()
    assert cal is not None
    assert det is not None
    assert SelectiveAbstentionGate is not None


def test_microstructure_feed_contract_validation() -> None:
    with pytest.raises(ValueError):
        MicrostructureFeedContract(live_collection_enabled=True)

    ticks = _make_valid_ticks(120)
    res_ok = validate_microstructure_feed(ticks)
    assert res_ok["valid"] is True
    assert res_ok["status"] == "VALID_OFFLINE_FEED"
    assert res_ok["live_collection_enabled"] is False
    assert res_ok["quality_metrics"]["mean_spread"] > 0.0

    res_small = validate_microstructure_feed(ticks[:10])
    assert res_small["valid"] is False
    assert res_small["status"] == "INSUFFICIENT_DATA"

    synth_ticks = list(ticks)
    synth_ticks[5] = TickQuoteRecord(
        symbol="EURUSD.OTC",
        timestamp_ms=ticks[5].timestamp_ms,
        bid=1.1000,
        ask=1.1001,
        mid=1.10005,
        volume=10.0,
        receive_timestamp_ms=ticks[5].receive_timestamp_ms,
        source_name="SYNTH",
        is_synthetic=True,
    )
    res_synth = validate_microstructure_feed(synth_ticks)
    assert res_synth["valid"] is False
    assert res_synth["status"] == "REJECTED_SYNTHETIC_DATA"

    inv_ticks = list(ticks)
    inv_ticks[10] = TickQuoteRecord(
        symbol="EURUSD.OTC",
        timestamp_ms=ticks[10].timestamp_ms,
        bid=1.1005,
        ask=1.1001,
        mid=1.1003,
        volume=10.0,
        receive_timestamp_ms=ticks[10].receive_timestamp_ms,
        source_name="UNIT_TEST_FIXTURE_ONLY",
        is_synthetic=False,
    )
    res_inv = validate_microstructure_feed(inv_ticks)
    assert res_inv["valid"] is False
    assert res_inv["status"] == "REJECTED_INVALID_QUOTES"

    bad_ts = list(ticks)
    bad_ts[20] = TickQuoteRecord(
        symbol="EURUSD.OTC",
        timestamp_ms=ticks[19].timestamp_ms - 100,
        bid=1.1000,
        ask=1.1001,
        mid=1.10005,
        volume=10.0,
        receive_timestamp_ms=ticks[20].receive_timestamp_ms,
        source_name="UNIT_TEST_FIXTURE_ONLY",
        is_synthetic=False,
    )
    res_ts = validate_microstructure_feed(bad_ts)
    assert res_ts["valid"] is False
    assert res_ts["status"] == "REJECTED_NON_MONOTONIC_TIMESTAMPS"


@pytest.mark.parametrize("timeframe", ["M1", "M5", "M15"])
def test_strict_anti_leakage_all_front_c_engines(timeframe: str) -> None:
    step_ms = {"M1": 60_000, "M5": 300_000, "M15": 900_000}[timeframe]
    ohlcv = _make_deterministic_ohlcv(n=300, step_ms=step_ms, seed=101)
    chk = verify_front_c_anti_leakage(ohlcv, timeframe=timeframe, cut_index=150)
    assert chk["all_passed"] is True
    for eng in FEATURE_ENGINE_NAMES:
        assert chk["per_engine"][eng]["max_diff"] == 0.0
        assert chk["per_engine"][eng]["passed"] is True


def test_engine_screening_non_decorative_gate() -> None:
    assert (
        classify_engine_verdict(
            "early_movement_engine",
            ev_lcb_95=-0.05,
            coverage=1.0,
            n_selected=5000,
            bh_fdr_significant=True,
            bonferroni_significant=True,
            delta_brier=0.0001,
            delta_ece=0.0001,
        )
        == VERDICT_REJECTED
    )
    assert (
        classify_engine_verdict(
            "microstructure_proxy_engine",
            ev_lcb_95=-0.10,
            coverage=1.0,
            n_selected=5000,
            bh_fdr_significant=False,
            bonferroni_significant=False,
            delta_brier=0.0,
            delta_ece=0.0,
        )
        == VERDICT_DATA_BLOCKED
    )
    assert (
        classify_engine_verdict(
            "false_breakout_engine",
            ev_lcb_95=-0.09,
            coverage=1.0,
            n_selected=5000,
            bh_fdr_significant=False,
            bonferroni_significant=False,
            delta_brier=-0.0002,
            delta_ece=-0.002,
        )
        == VERDICT_DIAGNOSTIC_ONLY
    )
    assert (
        classify_engine_verdict(
            "exhaustion_engine",
            ev_lcb_95=0.02,
            coverage=0.15,
            n_selected=500,
            bh_fdr_significant=True,
            bonferroni_significant=True,
            delta_brier=-0.005,
            delta_ece=-0.003,
        )
        == VERDICT_PROMOTED
    )


def test_individual_loss_attribution_and_causal_anti_loss_filter() -> None:
    ohlcv = _make_deterministic_ohlcv(n=600, step_ms=60_000, seed=77)
    y = build_directional_targets(ohlcv["c"], horizon=1)
    ohlcv_trim = {k: v[: len(y)] for k, v in ohlcv.items()}
    det = CausalLossRegimeDetector()
    regimes = det.evaluate_series(
        ohlcv_trim["o"], ohlcv_trim["h"], ohlcv_trim["l"], ohlcv_trim["c"]
    )["regimes"]

    causes_info = compute_causal_loss_cause_tags(ohlcv_trim, regimes, timeframe="M1")
    tags = causes_info["primary_cause"]
    assert len(tags) == len(y)
    assert set(tags).issubset(set(ALL_LOSS_CAUSES))
    assert bool(np.any(causes_info["is_post_gap"]))

    X_base = extract_minimal_causal_features(
        ohlcv_trim["o"], ohlcv_trim["h"], ohlcv_trim["l"], ohlcv_trim["c"]
    )
    al = evaluate_causal_anti_loss_filter_oos(
        X_base, y, tags, regimes, n_folds=3, embargo_bars=5
    )
    assert len(al["wins"]) > 0
    assert len(al["keep_cause"]) == len(al["wins"])
    assert len(al["keep_comb"]) == len(al["wins"])


def test_real_union_losses_audit_read_only() -> None:
    if not DEFAULT_UNION_OBS_PATH.exists():
        pytest.skip("union_obs.json not available in remote CI environment")
    res = audit_real_union_losses(DEFAULT_UNION_OBS_PATH)
    assert res["available"] is True
    assert res["total_observations"] == 51
    assert res["total_real_losses"] == 25
    assert len(res["individual_losses"]) == 25
    for item in res["individual_losses"]:
        assert "broker_operation_id" in item["missing_external_fields"]


def test_real_archive_front_c_smoke_integration() -> None:
    if not DEFAULT_M1_ARCHIVE_DIR.exists() or not list(DEFAULT_M1_ARCHIVE_DIR.glob("*.csv")):
        pytest.skip("Local M1 archive not available in remote CI environment")
    gap_audit = audit_ohlcv_data_and_microstructure_gaps(DEFAULT_M1_ARCHIVE_DIR)
    assert gap_audit["n_assets"] == 10
    assert gap_audit["missing_microstructure_fields"]["bid_ask_quotes"] == "MISSING_REQUIRES_LEGITIMATE_SOURCE"
    smoke = run_front_c_full_validation(
        DEFAULT_M1_ARCHIVE_DIR,
        DEFAULT_UNION_OBS_PATH,
        timeframes=("M1", "M5", "M15"),
        n_folds=2,
        n_boot=50,
        max_assets=1,
    )
    assert smoke["operational_decision"] == "AGUARDAR"
    assert smoke["guardrails"]["REAL_ORDERS"] == 0
    assert smoke["guardrails"]["LIVE_COLLECTION_ENABLED"] is False
    assert smoke["global_multiple_testing"]["promoted_engines_count"] == 0
    for tf in ("M1", "M5", "M15"):
        assert smoke["timeframes"][tf]["anti_leakage_all_passed"] is True
