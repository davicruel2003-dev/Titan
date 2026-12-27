"""TITAN VISION AI — Front K Mandatory Test Suite (28 Blocks — Section 14)."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from app.front_g_independent_edge_and_loss import (
    PROTECTED_FILES_SHA256,
    verify_protected_files_sha256,
)
from app.front_h_microstructure_orderflow import (
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_XGLOBAL_OTC,
    validate_market_isolation,
)
from app.front_i_edge_persistence import (
    CausalMarketRegimeClassifier,
    validate_period_separation,
)
from app.front_j_economic_feasibility import (
    MODALITY_CONVENTIONAL_EXCHANGE,
    STATUS_DATA_BLOCKED,
    STATUS_INSUFFICIENT_EVIDENCE,
    STATUS_NEGATIVE_EDGE,
    STATUS_NOT_PROMOTED,
    STATUS_PROMOTION_CANDIDATE,
)
from app.front_k_opportunity_prediction import (
    FEASIBILITY_ECONOMICALLY_FEASIBLE,
    FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS,
    FEASIBILITY_NOT_FEASIBLE,
    FRONT_K_LOSS_FACTOR_MAP,
    GATE_AGUARDAR,
    GATE_COMPRAR,
    GATE_VENDER,
    HOLDOUT,
    LIVE_BROKER_CONNECTION_ENABLED,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION,
    MARTINGALE,
    OPP_STATE_INSUFFICIENT_DATA,
    OPP_STATE_NO_OPPORTUNITY,
    OPP_STATE_OPPORTUNITY,
    OPP_STATE_STALE_SIGNAL,
    OPERATIONAL_DECISION,
    PAID_MANDATORY_DEPENDENCY,
    REAL_ORDERS,
    SYNTHETIC_DATA,
    XGLOBAL_DEPENDENCY_ENABLED,
    DynamicEconomicFeasibility,
    MovementDistributionEstimator,
    OpportunityDecisionGate,
    OpportunityDetector,
    SignalValidityContract,
    classify_front_k_hypothesis,
    evaluate_dataset_front_k,
    evaluate_front_k_loss_engine,
    extract_causal_movement_features,
    guardrails_snapshot,
    verify_front_k_anti_leakage,
)
from app.frontier_signal_investigation import apply_multiple_testing_corrections

REPO_ROOT = Path(__file__).resolve().parents[2]
REAL_BTC_A_NPZ = Path("/workspace/gb107-front-h-data/processed/fut_btcusdt_book_2024.npz")
REAL_BTC_A_JSON = Path("/workspace/gb107-front-h-data/processed/fut_btcusdt_book_2024.json")


def _make_deterministic_bars(n: int = 360, *, has_book: bool = True, seed: int = 42) -> dict:
    """Deterministic unit-test fixture (strictly for unit tests, never used as empirical evidence)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.int64) * 60_000 + 1_704_067_200_000
    close_ts = t + 59_999
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 42_000.0 * np.exp(np.cumsum(rets))
    o = np.roll(c, 1)
    o[0] = c[0]
    spread_raw = np.abs(rng.normal(0.0006, 0.0003, size=n))
    h = np.maximum(o, c) * (1.0 + spread_raw)
    l = np.minimum(o, c) * (1.0 - spread_raw)
    v = rng.uniform(10.0, 200.0, size=n)
    buy_vol = v * rng.uniform(0.35, 0.65, size=n)
    sell_vol = v - buy_vol
    trade_count = rng.integers(50, 500, size=n).astype(np.float64)
    buy_count = np.round(trade_count * rng.uniform(0.35, 0.65, size=n))
    sell_count = np.maximum(trade_count - buy_count, 0.0)
    large_buy_vol = buy_vol * rng.uniform(0.05, 0.25, size=n)
    large_sell_vol = sell_vol * rng.uniform(0.05, 0.25, size=n)
    vwap = (o + h + l + c) / 4.0
    intrabar_rv = np.abs(rets) + 0.0002
    bars: dict = {
        "symbol": "BTCUSDT",
        "market": MARKET_CRYPTO_FUTURES,
        "period_id": "UNIT_TEST_PERIOD",
        "has_book": has_book,
        "t": t,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "trade_count": trade_count,
        "buy_count": buy_count,
        "sell_count": sell_count,
        "large_buy_vol": large_buy_vol,
        "large_sell_vol": large_sell_vol,
        "vwap": vwap,
        "intrabar_rv": intrabar_rv,
    }
    if has_book:
        bars["spread_bps"] = rng.uniform(0.02, 0.15, size=n)
        bars["mean_liq_imb"] = rng.uniform(-0.8, 0.8, size=n)
        bars["ofi_book"] = rng.normal(0.0, 1.0, size=n)
        bars["bid"] = c * (1.0 - bars["spread_bps"] / 20_000.0)
        bars["ask"] = c * (1.0 + bars["spread_bps"] / 20_000.0)
        bars["bid_qty"] = rng.uniform(1.0, 20.0, size=n)
        bars["ask_qty"] = rng.uniform(1.0, 20.0, size=n)
        bars["max_spread_bps"] = bars["spread_bps"] * 1.5
        bars["mean_spread_bps"] = bars["spread_bps"]
    return bars


def _valid_contract(ts: int = 1_704_067_260_000, ttl_ms: int = 5_000) -> SignalValidityContract:
    return SignalValidityContract(
        source_timestamp=ts - 10,
        event_timestamp=ts,
        available_timestamp=ts + 5,
        decision_timestamp=ts + 20,
        expiry_timestamp=ts + ttl_ms,
        source_origin="BINANCE_PUBLIC_DATA_VISION",
        signal_id="sig-1",
        data_complete=True,
    )


# 1. Detecção causal de oportunidade
def test_01_causal_opportunity_detection() -> None:
    det = OpportunityDetector()
    assert det.auto_convert_to_order is False
    res_opp = det.detect_single(
        validity_contract=_valid_contract(),
        expected_move_bps=25.0,
        expected_adverse_move_bps=12.0,
        move_uncertainty_se_bps=2.0,
        prob_exceed_cost=0.72,
        regime_uncertainty=0.30,
        fee_bps=10.0,
        spread_bps=0.05,
        slippage_bps=0.5,
    )
    assert res_opp["state"] == OPP_STATE_OPPORTUNITY
    assert res_opp["auto_convert_to_order"] is False

    res_no = det.detect_single(
        validity_contract=_valid_contract(),
        expected_move_bps=6.0,
        expected_adverse_move_bps=8.0,
        move_uncertainty_se_bps=2.0,
        prob_exceed_cost=0.20,
        regime_uncertainty=0.30,
        fee_bps=10.0,
        spread_bps=0.05,
        slippage_bps=0.5,
    )
    assert res_no["state"] == OPP_STATE_NO_OPPORTUNITY


# 2. Estimativa de magnitude
def test_02_magnitude_estimation() -> None:
    bars = _make_deterministic_bars(320, has_book=True)
    est = MovementDistributionEstimator(n_splits=3)
    res = est.evaluate_oos(bars, horizon=1, cost_bps=10.0, include_microstructure=True)
    assert res["n_oos"] > 0
    assert res["mean_pred_abs_bps"] >= 0.0
    assert res["mean_obs_abs_bps"] >= 0.0
    assert np.isfinite(res["mae_bps"]) and np.isfinite(res["rmse_bps"])


# 3. Distribuição de retornos (quantis, MFE, MAE, FP, TB)
def test_03_return_distribution_quantiles_and_excursions() -> None:
    bars = _make_deterministic_bars(320, has_book=True)
    est = MovementDistributionEstimator(n_splits=3)
    res = est.evaluate_oos(bars, horizon=3, cost_bps=10.0, include_microstructure=True)
    q = res["quantiles_pred_mean_bps"]
    assert q["q25"] <= q["q50"] <= q["q75"] <= q["q90"]
    assert 0.0 <= res["prob_exceed_cost_pred_mean"] <= 1.0
    assert res["mean_obs_mfe_bps"] >= res["mean_obs_mae_bps"]
    assert 0.0 <= res["first_passage_hit_rate"] <= 1.0


# 4. Cálculo de custos e separação de modalidade
def test_04_cost_calculation_and_modality_separation() -> None:
    feas = DynamicEconomicFeasibility()
    out = feas.assess_opportunity(
        expected_move_bps=20.0,
        expected_adverse_move_bps=10.0,
        move_uncertainty_se_bps=1.5,
        fee_bps=10.0,
        spread_bps=0.05,
        slippage_bps=0.5,
    )
    assert out["EXPECTED_COST_BPS"] == pytest.approx(10.55, abs=1e-4)
    assert out["EXPECTED_NET_MOVE_BPS"] == pytest.approx(9.45, abs=1e-4)
    with pytest.raises(ValueError, match="MODALITY_VIOLATION"):
        feas.assess_opportunity(
            expected_move_bps=20.0,
            expected_adverse_move_bps=10.0,
            move_uncertainty_se_bps=1.5,
            fee_bps=10.0,
            spread_bps=0.05,
            slippage_bps=0.5,
            modality=MODALITY_CONVENTIONAL_EXCHANGE,
            binary_payout=0.80,
        )


# 5. Custos desconhecidos
def test_05_unknown_costs_never_replaced_by_zero() -> None:
    feas = DynamicEconomicFeasibility()
    out = feas.assess_opportunity(
        expected_move_bps=30.0,
        expected_adverse_move_bps=5.0,
        move_uncertainty_se_bps=1.0,
        fee_bps=10.0,
        spread_bps=None,
        slippage_bps=0.0,
    )
    assert out["feasibility_status"] == FEASIBILITY_INCONCLUSIVE_UNKNOWN_COSTS
    assert out["economically_feasible"] is False
    assert out["unknown_costs_replaced_with_zero"] is False
    assert "spread_bps" in out["missing_cost_components"]


# 6. Limite inferior de movimento líquido
def test_06_net_move_lcb_95_enforcement() -> None:
    feas = DynamicEconomicFeasibility()
    # Positive expected net (+2 bps) but SE=2.0 -> LCB95 = 2 - 3.92 = -1.92 <= 0 -> NOT_FEASIBLE
    out = feas.assess_opportunity(
        expected_move_bps=12.0,
        expected_adverse_move_bps=5.0,
        move_uncertainty_se_bps=2.0,
        fee_bps=10.0,
        spread_bps=0.0,
        slippage_bps=0.0,
    )
    assert out["EXPECTED_NET_MOVE_BPS"] > 0.0
    assert out["NET_MOVE_LCB_95_BPS"] < 0.0
    assert out["feasibility_status"] == FEASIBILITY_NOT_FEASIBLE
    assert out["economically_feasible"] is False


# 7. Contrato temporal
def test_07_temporal_contract_fields_and_age() -> None:
    c = _valid_contract(1_704_067_260_000)
    res = c.validate()
    assert res["is_valid"] is True
    assert res["signal_age_ms"] == 20.0
    for key in ("event_timestamp", "available_timestamp", "decision_timestamp", "expiry_timestamp", "source_timestamp", "signal_age_ms"):
        assert key in res


# 8. Expiração de sinais
def test_08_expired_signal_rejected_as_stale() -> None:
    ts = 1_704_067_260_000
    expired = SignalValidityContract(
        source_timestamp=ts - 10,
        event_timestamp=ts,
        available_timestamp=ts + 5,
        decision_timestamp=ts + 6_000,
        expiry_timestamp=ts + 5_000,
        source_origin="BINANCE_PUBLIC_DATA_VISION",
    )
    res = expired.validate()
    assert res["is_valid"] is False
    assert res["state"] == OPP_STATE_STALE_SIGNAL
    assert "EXPIRED_SIGNAL" in res["reasons"]


# 9. Eventos fora de ordem
def test_09_out_of_order_events_rejected() -> None:
    c1 = _valid_contract(1_704_067_320_000)
    c2 = _valid_contract(1_704_067_260_000)
    stream = SignalValidityContract.validate_stream([c1, c2])
    assert stream["accepted"] == 1
    assert stream["rejected"] == 1
    assert stream["rejected_counts"].get("OUT_OF_ORDER") == 1


# 10. Eventos duplicados
def test_10_duplicate_events_rejected() -> None:
    c1 = _valid_contract(1_704_067_260_000)
    c2 = _valid_contract(1_704_067_260_000)
    stream = SignalValidityContract.validate_stream([c1, c2])
    assert stream["accepted"] == 1
    assert stream["rejected"] == 1
    assert stream["rejected_counts"].get("DUPLICATE_EVENT") == 1


# 11. Dados incompletos & origem desconhecida
def test_11_incomplete_data_and_unknown_origin_rejected() -> None:
    ts = 1_704_067_260_000
    c_inc = SignalValidityContract(
        source_timestamp=ts - 5,
        event_timestamp=ts,
        available_timestamp=ts + 2,
        decision_timestamp=ts + 10,
        expiry_timestamp=ts + 1000,
        source_origin="UNKNOWN",
        data_complete=False,
    )
    res = c_inc.validate()
    assert res["is_valid"] is False
    assert res["state"] == OPP_STATE_INSUFFICIENT_DATA
    assert "INCOMPLETE_DATA" in res["reasons"]
    assert "UNKNOWN_TEMPORAL_ORIGIN" in res["reasons"]


# 12. Separação entre magnitude e direção
def test_12_separation_between_magnitude_and_direction() -> None:
    est = MovementDistributionEstimator()
    det = OpportunityDetector()
    assert est.separate_magnitude_from_direction is True
    assert det.separate_from_directional_prediction is True
    assert det.auto_convert_to_order is False


# 13. Separação entre mercados
def test_13_market_separation_blocks_crypto_to_otc() -> None:
    ok = validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_FUTURES)
    assert ok["isolated"] is True
    assert ok["otc_equivalence_allowed"] is False
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC)
    with pytest.raises(ValueError):
        validate_market_isolation(MARKET_CRYPTO_SPOT, MARKET_XGLOBAL_OTC)


# 14. Estabilidade por ativo
def test_14_cross_asset_evaluation_stability() -> None:
    b1 = _make_deterministic_bars(280, seed=11)
    b1["symbol"] = "BTCUSDT"
    b2 = _make_deterministic_bars(280, seed=22)
    b2["symbol"] = "ETHUSDT"
    e1 = evaluate_dataset_front_k(b1, timeframe="M1", horizons=(1, 2))
    e2 = evaluate_dataset_front_k(b2, timeframe="M1", horizons=(1, 2))
    assert e1["symbol"] == "BTCUSDT" and e2["symbol"] == "ETHUSDT"
    assert "h1" in e1["horizons"] and "h1" in e2["horizons"]


# 15. Estabilidade por período
def test_15_cross_period_separation() -> None:
    b1 = _make_deterministic_bars(100, seed=1)
    b1["period_id"] = "PERIOD_A_2024_01"
    b2 = _make_deterministic_bars(100, seed=2)
    b2["period_id"] = "PERIOD_B_2024_03"
    b2["t"] = b2["t"] + 5_000_000_000
    b2["close_ts"] = b2["close_ts"] + 5_000_000_000
    sep = validate_period_separation([b1, b2])
    assert sep["valid"] is True


# 16. Estabilidade por regime
def test_16_regime_breakdown_present() -> None:
    bars = _make_deterministic_bars(320, has_book=True)
    ev = evaluate_dataset_front_k(bars, timeframe="M1", horizons=(1,))
    rb = ev["horizons"]["h1"]["regime_breakdown"]
    assert isinstance(rb, dict)
    assert len(rb) >= 1


# 17. Gate de três estados
def test_17_three_state_decision_gate() -> None:
    gate = OpportunityDecisionGate()
    assert gate.real_orders == 0
    assert gate.live_execution == "DISABLED"

    buy = gate.decide(
        data_valid=True,
        validity_contract=_valid_contract(),
        regime_uncertainty=0.25,
        directional_prob_up=0.65,
        expected_move_bps=25.0,
        expected_adverse_move_bps=10.0,
        move_uncertainty_se_bps=1.5,
        directional_ev_lcb95_bps=2.5,
        fee_bps=10.0,
        spread_bps=0.05,
        slippage_bps=0.5,
    )
    assert buy["decision"] == GATE_COMPRAR

    sell = gate.decide(
        data_valid=True,
        validity_contract=_valid_contract(),
        regime_uncertainty=0.25,
        directional_prob_up=0.30,
        expected_move_bps=25.0,
        expected_adverse_move_bps=10.0,
        move_uncertainty_se_bps=1.5,
        directional_ev_lcb95_bps=2.5,
        fee_bps=10.0,
        spread_bps=0.05,
        slippage_bps=0.5,
    )
    assert sell["decision"] == GATE_VENDER

    # Failing ANY condition (e.g. directional_ev_lcb95_bps <= 0) must return AGUARDAR
    wait = gate.decide(
        data_valid=True,
        validity_contract=_valid_contract(),
        regime_uncertainty=0.25,
        directional_prob_up=0.65,
        expected_move_bps=25.0,
        expected_adverse_move_bps=10.0,
        move_uncertainty_se_bps=1.5,
        directional_ev_lcb95_bps=-0.1,
        fee_bps=10.0,
        spread_bps=0.05,
        slippage_bps=0.5,
    )
    assert wait["decision"] == GATE_AGUARDAR
    assert "7_NON_POSITIVE_DIRECTIONAL_EV_LCB95" in wait["failed_conditions"]


# 18. Abstenção e cobertura
def test_18_abstention_and_coverage_zero_not_success() -> None:
    bars = _make_deterministic_bars(360, has_book=False)
    ev = evaluate_dataset_front_k(bars, timeframe="M1", horizons=(1,))
    m7 = ev["horizons"]["h1"]["models_m1_to_m7"]["M7_ECONOMIC_ABSTENTION_GATE"]
    assert m7["coverage"] == 0.0
    assert m7["zero_coverage_note"] == "ZERO_COVERAGE_NOT_SUCCESS"


# 19. Falsos positivos
def test_19_false_positives_and_precision() -> None:
    bars = _make_deterministic_bars(320, has_book=True)
    reg = CausalMarketRegimeClassifier().classify(bars)
    est = MovementDistributionEstimator(n_splits=3)
    mov = est.evaluate_oos(bars, horizon=1, cost_bps=5.0, include_microstructure=True)
    det = OpportunityDetector(min_prob_exceed_cost=0.40)
    od = det.evaluate_oos_series(
        bars=bars,
        mov_arrays=mov["_arrays"],
        regime_out=reg,
        fee_bps=5.0,
        spread_bps_known=0.05,
    )
    assert od["tp"] + od["fp"] + od["fn"] + od["tn"] == od["n_oos"]
    assert od["fp"] >= 0
    assert 0.0 <= od["precision"] <= 1.0


# 20. Falsos negativos
def test_20_false_negatives_and_recall() -> None:
    bars = _make_deterministic_bars(320, has_book=True)
    reg = CausalMarketRegimeClassifier().classify(bars)
    est = MovementDistributionEstimator(n_splits=3)
    mov = est.evaluate_oos(bars, horizon=1, cost_bps=5.0, include_microstructure=True)
    det = OpportunityDetector(min_prob_exceed_cost=0.40)
    od = det.evaluate_oos_series(
        bars=bars,
        mov_arrays=mov["_arrays"],
        regime_out=reg,
        fee_bps=5.0,
        spread_bps_known=0.05,
    )
    assert od["fn"] >= 0
    assert 0.0 <= od["recall"] <= 1.0


# 21. Motor de LOSS
def test_21_loss_engine_nine_factors_and_epistemic_tag() -> None:
    bars = _make_deterministic_bars(300, has_book=True)
    reg = CausalMarketRegimeClassifier().classify(bars)
    oos_idx = np.arange(100, 290, dtype=np.int64)
    oos_p = np.linspace(0.4, 0.6, len(oos_idx))
    oos_y = (np.arange(len(oos_idx)) % 2).astype(np.float64)
    opp_mask = (np.arange(len(oos_idx)) % 3) == 0
    le = evaluate_front_k_loss_engine(
        bars=bars,
        oos_idx=oos_idx,
        oos_p=oos_p,
        oos_y=oos_y,
        regime_out=reg,
        opp_mask=opp_mask,
    )
    assert le["correlation_not_proven_cause"] is True
    assert set(le["factors"].keys()) == set(FRONT_K_LOSS_FACTOR_MAP.keys())
    assert "loss_recall_minus_false_block" in le["opportunity_filter_loss_avoidance"]


# 22. Purged Walk-Forward
def test_22_purged_walk_forward_chronological() -> None:
    bars = _make_deterministic_bars(360, has_book=True)
    est = MovementDistributionEstimator(n_splits=4)
    res_h10 = est.evaluate_oos(bars, horizon=10, cost_bps=10.0)
    assert res_h10["n_oos"] > 0
    assert np.all(np.diff(res_h10["_arrays"]["oos_idx"]) > 0)


# 23. Embargo
def test_23_embargo_scales_with_horizon() -> None:
    bars = _make_deterministic_bars(360, has_book=True)
    est = MovementDistributionEstimator(n_splits=4)
    res_h1 = est.evaluate_oos(bars, horizon=1, cost_bps=10.0)
    res_h10 = est.evaluate_oos(bars, horizon=10, cost_bps=10.0)
    assert res_h1["embargo"] == 5
    assert res_h10["embargo"] == 10


# 24. Ausência de leakage
def test_24_zero_future_leakage() -> None:
    bars = _make_deterministic_bars(300, has_book=True)
    leak = verify_front_k_anti_leakage(bars)
    assert leak["passed"] is True
    assert leak["max_abs_diff_movement_features"] == 0.0
    assert leak["regime_label_mismatches_before_split"] == 0


# 25. Correção de múltiplas hipóteses e classificação em 5 estados
def test_25_multiple_hypothesis_correction_and_five_way_classification() -> None:
    corr = apply_multiple_testing_corrections([0.001, 0.04, 0.25, 0.80], alpha=0.05)
    assert len(corr) == 4
    assert corr[0]["bh_significant"] is True
    assert corr[0]["bonferroni_significant"] is True
    assert corr[3]["bh_significant"] is False

    assert classify_front_k_hypothesis(
        data_blocked=True, n_oos=0, net_ev_bps=None, ev_lcb_95_bps=None,
        costs_known=False, bh_fdr_significant=False, anti_leakage_passed=True,
        beats_baseline=False, temporally_stable=False,
    ) == STATUS_DATA_BLOCKED
    assert classify_front_k_hypothesis(
        data_blocked=False, n_oos=50, net_ev_bps=5.0, ev_lcb_95_bps=1.0,
        costs_known=True, bh_fdr_significant=True, anti_leakage_passed=True,
        beats_baseline=True, temporally_stable=True,
    ) == STATUS_INSUFFICIENT_EVIDENCE
    assert classify_front_k_hypothesis(
        data_blocked=False, n_oos=500, net_ev_bps=-8.0, ev_lcb_95_bps=-10.0,
        costs_known=True, bh_fdr_significant=False, anti_leakage_passed=True,
        beats_baseline=False, temporally_stable=False,
    ) == STATUS_NEGATIVE_EDGE
    assert classify_front_k_hypothesis(
        data_blocked=False, n_oos=500, net_ev_bps=1.5, ev_lcb_95_bps=-0.5,
        costs_known=True, bh_fdr_significant=False, anti_leakage_passed=True,
        beats_baseline=True, temporally_stable=False,
    ) == STATUS_NOT_PROMOTED
    assert classify_front_k_hypothesis(
        data_blocked=False, n_oos=500, net_ev_bps=3.0, ev_lcb_95_bps=1.2,
        costs_known=True, bh_fdr_significant=True, anti_leakage_passed=True,
        beats_baseline=True, temporally_stable=True,
    ) == STATUS_PROMOTION_CANDIDATE


# 26. Preservação do holdout
def test_26_holdout_preserved_frozen_and_untouched() -> None:
    snap = guardrails_snapshot()
    assert snap["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert HOLDOUT == "FROZEN_AND_UNTOUCHED"


# 27. Preservação dos cinco SHA-256
def test_27_five_protected_sha256_intact() -> None:
    chk = verify_protected_files_sha256(REPO_ROOT)
    assert len(PROTECTED_FILES_SHA256) == 5
    assert chk["all_present_match"] is True


# 28. Todas as travas de segurança
def test_28_all_security_guardrails_hard_locked() -> None:
    snap = guardrails_snapshot()
    assert snap["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert snap["PAID_MANDATORY_DEPENDENCY"] is False
    assert snap["REAL_ORDERS"] == 0
    assert snap["LIVE_EXECUTION"] == "DISABLED"
    assert snap["LIVE_COLLECTION_ENABLED"] is False
    assert snap["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert snap["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert snap["SYNTHETIC_DATA"] == "PROHIBITED"
    assert snap["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert snap["OPERATIONAL_DECISION"] == "AGUARDAR"
    assert XGLOBAL_DEPENDENCY_ENABLED is False
    assert PAID_MANDATORY_DEPENDENCY is False
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert LIVE_COLLECTION_ENABLED is False
    assert LIVE_BROKER_CONNECTION_ENABLED is False
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"
    assert OPERATIONAL_DECISION == "AGUARDAR"
