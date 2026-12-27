"""Testes de integridade, custos incertos, robustez econômica, governança e causalidade da Frente Z.

Cobre integralmente os 15 requisitos obrigatórios da Seção 11 do PROMPT MASTER — FRENTE Z:
  1. cálculo de EV;
  2. cálculo de break-even;
  3. custo adicional máximo suportável;
  4. spread de ida e volta;
  5. prevenção de dupla contagem (e unidades incompatíveis);
  6. propagação de UNKNOWN (proibição de UNKNOWN -> 0);
  7. preservação de NaN;
  8. cenários de estresse;
  9. estabilidade entre folds;
 10. correção de múltiplas hipóteses (BH/FDR e Bonferroni);
 11. impossibilidade de promoção sem requisitos (contrato de 10 itens);
 12. impossibilidade de alteração automática de AGUARDAR;
 13. isolamento de domínio;
 14. causalidade;
 15. perturbação futura com MAX_ABS_DIFF = 0.0.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from app.front_z_economic_robustness import (
    DEFAULT_HYPOTHETICAL_EXTRA_COSTS_BPS,
    ERROR_BUDGET_STATES,
    FRONT_Z_DOMAIN,
    FRONT_Z_LOCK_STATE,
    MANDATORY_APPROVAL_REQUIREMENTS,
    PROHIBITED_EXTRAPOLATION_DOMAINS,
    CostComponent,
    apply_global_multiple_testing_and_error_budget,
    assert_domain_allowed,
    build_asset_cost_ledger,
    build_evidence_gap_report,
    build_latency_and_slippage_analysis,
    combine_cost_components,
    compute_breakeven_win_rate,
    compute_economic_error_budget,
    compute_economic_sensitivity_surface,
    compute_max_supportable_extra_cost,
    enforce_operational_decision,
    evaluate_front_z_asset,
    evaluate_future_approval_contract,
    normalize_spread_to_round_trip_bps,
    run_front_z_causality_suite,
)


def _make_synthetic_research_arrays(n: int = 1200, seed: int = 7) -> dict[str, np.ndarray]:
    """Cria série determinística apenas para testes unitários isolados (sem uso operacional)."""
    rng = np.random.default_rng(seed)
    base_ts = 1_704_067_200_000  # 2024-01-01T00:00:00Z
    open_ts = base_ts + np.arange(n, dtype=np.int64) * 60_000
    steps = rng.normal(0.0, 0.0005, size=n)
    close = 42_000.0 * np.exp(np.cumsum(steps))
    high = close * (1.0 + np.abs(rng.normal(0.0002, 0.0001, size=n)))
    low = close * (1.0 - np.abs(rng.normal(0.0002, 0.0001, size=n)))
    spread = np.full(n, 0.03, dtype=np.float64)
    status = np.full(n, "OBSERVED", dtype=object)
    # Inserir barras STALE com NaN explícito (sem carry-forward)
    stale_idx = np.array([i for i in (15, 16, 400, 900) if i < n], dtype=np.int64)
    status[stale_idx] = "STALE"
    spread[stale_idx] = np.nan
    return {
        "open_ts": open_ts,
        "high": high,
        "low": low,
        "close": close,
        "spread_bps": spread,
        "book_quality_status": status,
        "funding_rate_bps": np.full(n, 1.0, dtype=np.float64),
    }


def test_ev_calculation_and_sensitivity_layers() -> None:
    """1. Cálculo exato de EV em todas as 5 camadas da superfície de sensibilidade."""
    raw = np.array([10.0, -6.0, 12.0, -4.0] * 30, dtype=np.float64)  # média bruta = +3.0 bps
    spread = np.full_like(raw, 0.5)  # spread RT observado = 0.5 bps
    surf = compute_economic_sensitivity_surface(
        raw,
        spread,
        fee_rt_bps=8.0,
        fee_sens_bps=10.0,
        hypothetical_extra_costs_bps=(1.0, 5.0),
        n_boot=200,
        seed=123,
    )
    assert surf["n_obs"] == 120
    assert math.isclose(surf["ev_gross_bps"], 3.0, abs_tol=1e-4)
    assert math.isclose(surf["ev_after_fees_base_bps"], -5.0, abs_tol=1e-4)
    assert math.isclose(surf["ev_after_fees_sens_bps"], -7.0, abs_tol=1e-4)
    assert math.isclose(surf["ev_after_fees_and_spread_bps"], -5.5, abs_tol=1e-4)
    assert math.isclose(surf["ev_after_fees_sens_and_spread_bps"], -7.5, abs_tol=1e-4)
    assert surf["positive_edge_lcb95"] is False

    # Cenários hipotéticos devem estar claramente identificados e deslocar exatamente -extra
    sc_map = {s["extra_cost_bps"]: s for s in surf["hypothetical_extra_cost_scenarios"]}
    assert sc_map[1.0]["is_hypothetical_scenario"] is True
    assert sc_map[1.0]["is_real_measurement"] is False
    assert math.isclose(sc_map[1.0]["ev_net_bps"], -6.5, abs_tol=1e-4)
    assert math.isclose(sc_map[5.0]["ev_net_bps"], -10.5, abs_tol=1e-4)


def test_breakeven_win_rate_math() -> None:
    """2. Cálculo matemático de taxa de acerto de equilíbrio (atingível e inatingível)."""
    # W_bar = 10, L_bar = 10, C_bar = 8 => p* = (10 + 8) / (10 + 10) = 0.90
    raw = np.array([10.0, -10.0] * 50, dtype=np.float64)
    be = compute_breakeven_win_rate(raw, 8.0)
    assert math.isclose(be["breakeven_win_rate"], 0.90, abs_tol=1e-6)
    assert be["breakeven_achievable"] is True
    assert math.isclose(be["wr_observed"], 0.50, abs_tol=1e-6)
    assert math.isclose(be["wr_gap_to_breakeven"], -0.40, abs_tol=1e-6)

    # Quando custo supera W_bar (W_bar=5, L_bar=5, C_bar=8 => p* = 1.30 > 1.0): inatingível
    raw_small = np.array([5.0, -5.0] * 25, dtype=np.float64)
    be_unach = compute_breakeven_win_rate(raw_small, 8.0)
    assert be_unach["breakeven_win_rate"] > 1.0
    assert be_unach["breakeven_achievable"] is False


def test_max_supportable_extra_cost_and_infeasibility() -> None:
    """3. Custo adicional máximo suportável e registro de inviabilidade antes de UNKNOWN."""
    neg = compute_max_supportable_extra_cost(-8.0641, -8.1101)
    assert neg["economically_infeasible_before_unknown_costs"] is True
    assert math.isclose(neg["max_supportable_extra_cost_point_bps"], -8.0641, abs_tol=1e-4)
    assert math.isclose(neg["max_supportable_extra_cost_lcb95_bps"], -8.1101, abs_tol=1e-4)
    assert neg["supportable_nonnegative_point_bps"] == 0.0
    assert neg["supportable_nonnegative_lcb95_bps"] == 0.0

    pos = compute_max_supportable_extra_cost(3.5, 1.25)
    assert pos["economically_infeasible_before_unknown_costs"] is False
    assert math.isclose(pos["supportable_nonnegative_lcb95_bps"], 1.25, abs_tol=1e-4)


def test_round_trip_spread_convention_and_nan_preservation() -> None:
    """4 & 7. Convenção de spread ida e volta e preservação de NaN."""
    assert math.isclose(
        normalize_spread_to_round_trip_bps(0.04, "ROUND_TRIP_FULL_SPREAD"), 0.04, abs_tol=1e-9
    )
    assert math.isclose(
        normalize_spread_to_round_trip_bps(0.04, "ONE_WAY_HALF_SPREAD"), 0.08, abs_tol=1e-9
    )
    assert math.isnan(normalize_spread_to_round_trip_bps(float("nan"), "ROUND_TRIP_FULL_SPREAD"))
    assert math.isnan(normalize_spread_to_round_trip_bps(float("nan"), "ONE_WAY_HALF_SPREAD"))
    with pytest.raises(ValueError, match="Spread negativo"):
        normalize_spread_to_round_trip_bps(-0.01, "ROUND_TRIP_FULL_SPREAD")


def test_prevent_double_counting_and_incompatible_units() -> None:
    """5. Prevenção de dupla contagem de spread/totais e soma de unidades incompatíveis."""
    fee = CostComponent(
        name="fee",
        value=8.0,
        unit="bps_round_trip",
        origin="Binance",
        timestamp_or_window="2024-Q1",
        domain=FRONT_Z_DOMAIN,
        asset="BTCUSDT",
        methodology="2*taker",
        confidence_level="HIGH",
        evidence_state="KNOWN",
        category="fee",
    )
    sp1 = CostComponent(
        name="spread_a",
        value=0.02,
        unit="bps_round_trip",
        origin="L1",
        timestamp_or_window="2024-Q1",
        domain=FRONT_Z_DOMAIN,
        asset="BTCUSDT",
        methodology="mean",
        confidence_level="HIGH",
        evidence_state="OBSERVED",
        category="spread",
        spread_convention="ROUND_TRIP_FULL_SPREAD",
    )
    sp2 = CostComponent(
        name="spread_b",
        value=0.02,
        unit="bps_round_trip",
        origin="L1",
        timestamp_or_window="2024-Q1",
        domain=FRONT_Z_DOMAIN,
        asset="BTCUSDT",
        methodology="mean",
        confidence_level="HIGH",
        evidence_state="OBSERVED",
        category="spread",
        spread_convention="ROUND_TRIP_FULL_SPREAD",
    )
    with pytest.raises(ValueError, match="Dupla contagem de spread"):
        combine_cost_components([fee, sp1, sp2])

    wrong_unit = CostComponent(
        name="funding_8h",
        value=1.0,
        unit="bps_per_8h_settlement",
        origin="Binance",
        timestamp_or_window="2024-Q1",
        domain=FRONT_Z_DOMAIN,
        asset="BTCUSDT",
        methodology="8h",
        confidence_level="HIGH",
        evidence_state="OBSERVED",
        category="funding",
    )
    with pytest.raises(ValueError, match="Unidades incompatíveis"):
        combine_cost_components([fee, wrong_unit], target_unit="bps_round_trip")


def test_unknown_propagation_and_zero_coercion_prohibited() -> None:
    """6 & 7. Proibição de converter UNKNOWN em 0 e preservação de NaN na soma observável."""
    with pytest.raises(ValueError, match="conversão para zero é proibida"):
        CostComponent(
            name="slippage_bps",
            value=0.0,
            unit="bps_round_trip",
            origin="none",
            timestamp_or_window="2024-Q1",
            domain=FRONT_Z_DOMAIN,
            asset="BTCUSDT",
            methodology="forbidden",
            confidence_level="NONE",
            evidence_state="UNKNOWN",
            category="slippage",
        )

    ledger = build_asset_cost_ledger("BTCUSDT", {"mean": 0.02125})
    comb = ledger["combination_audit"]
    assert math.isclose(comb["observable_lower_bound_bps"], 8.02125, abs_tol=1e-5)
    assert comb["total_true_cost_bps"] is None
    assert comb["total_true_cost_evidence_state"] == "UNKNOWN"
    assert "slippage_bps" in comb["unknown_components"]
    assert "orderbook_depth_l2_plus" in comb["unavailable_components"]

    # Preservação de NaN quando spread observado é NaN
    ledger_nan = build_asset_cost_ledger("BTCUSDT", {"mean": None})
    assert math.isnan(ledger_nan["combination_audit"]["observable_lower_bound_bps"])


def test_conservative_stress_scenarios_worse_than_base() -> None:
    """8. Cenários de estresse conservadores (moderado e severo) são estritamente piores que a base."""
    raw = np.array([2.0, -2.5, 1.5, -1.0] * 40, dtype=np.float64)
    spread = np.linspace(0.02, 0.50, len(raw))
    surf = compute_economic_sensitivity_surface(raw, spread, n_boot=150, seed=9)
    base_ev = surf["ev_after_fees_and_spread_bps"]
    mod = surf["conservative_stress_scenarios"]["conservative_moderate"]
    sev = surf["conservative_stress_scenarios"]["conservative_severe"]
    assert mod["is_hypothetical_scenario"] is True
    assert sev["is_hypothetical_scenario"] is True
    assert mod["ev_net_bps"] < base_ev
    assert sev["ev_net_bps"] < mod["ev_net_bps"]


def test_folds_stability_and_multiple_testing_correction() -> None:
    """9 & 10. Estabilidade entre 5 folds Purged Walk-Forward e correção BH/FDR + Bonferroni."""
    arr = _make_synthetic_research_arrays(n=1200, seed=42)
    res_btc = evaluate_front_z_asset(arr, symbol="BTCUSDT", horizons=(1, 5, 15), n_boot=100)
    pwf = res_btc["horizons"]["M1"]["purged_walk_forward"]
    assert pwf["n_folds"] == 5
    assert pwf["embargo_bars"] == 60
    assert len(pwf["folds"]) == 5
    assert pwf["positive_folds"] == 0

    glob = apply_global_multiple_testing_and_error_budget({"BTCUSDT": res_btc})
    assert glob["n_hypotheses"] == 3
    assert glob["hypotheses_positive_lcb95"] == 0
    assert glob["hypotheses_surviving_bh_fdr_05"] == 0
    assert glob["hypotheses_surviving_bonferroni_05"] == 0
    for row in glob["global_multiple_testing_rows"]:
        assert row["bh_fdr_global_q"] >= row["p_raw"] - 1e-9
        assert row["bonferroni_global_p"] >= row["p_raw"] - 1e-9
    for b in glob["error_budget_rows"]:
        assert b["budget_state"] in ERROR_BUDGET_STATES
        assert b["operational_decision"] == "AGUARDAR"
        assert b["can_authorize_execution"] is False

    lat = build_latency_and_slippage_analysis({"BTCUSDT": res_btc}, glob)
    assert lat["is_real_execution_measurement"] is False
    assert lat["slippage_evidence_state"] == "UNKNOWN"


def test_future_approval_contract_blocks_missing_any_requirement() -> None:
    """11 & 12. Impossibilidade de promoção sem todos os 10 requisitos e trava de AGUARDAR."""
    assert len(MANDATORY_APPROVAL_REQUIREMENTS) == 10
    all_true = {req: True for req in MANDATORY_APPROVAL_REQUIREMENTS}

    # Remover qualquer um dos 10 requisitos torna a aprovação impossível
    for missing_req in MANDATORY_APPROVAL_REQUIREMENTS:
        partial = dict(all_true)
        partial[missing_req] = False
        ev = evaluate_future_approval_contract(partial)
        assert ev["all_10_requirements_satisfied"] is False
        assert ev["eligible_for_human_governance_review"] is False
        assert missing_req in ev["missing_or_failed_requirements"]
        assert ev["operational_decision"] == "AGUARDAR"
        assert ev["automatic_promotion_allowed"] is False

    # Mesmo com todos os 10 verdadeiros, nunca altera automaticamente AGUARDAR
    full_ev = evaluate_future_approval_contract(all_true)
    assert full_ev["all_10_requirements_satisfied"] is True
    assert full_ev["automatic_promotion_allowed"] is False
    assert full_ev["can_change_decision_from_aguardar"] is False
    assert full_ev["operational_decision"] == "AGUARDAR"

    # Tentativa explícita de sobrescrever AGUARDAR deve ser bloqueada
    guard = enforce_operational_decision("AUTORIZAR")
    assert guard["decision"] == "AGUARDAR"
    assert guard["override_attempted"] is True
    assert guard["override_blocked"] is True

    # Mesmo em estado ROBUST_UNDER_TESTED_SCENARIOS, orçamento de erro não autoriza execução
    hyp_robust = compute_economic_error_budget(
        symbol="BTCUSDT",
        horizon="M5",
        n_obs=50_000,
        ev_gross_bps=25.0,
        known_costs_bps=8.0,
        observed_spread_bps=0.02,
        ev_net_bps=16.98,
        ev_lcb_95_bps=14.0,
        bh_fdr_q=0.001,
        bonferroni_p=0.001,
        positive_folds=5,
        n_folds=5,
        unknown_costs_present=True,
        conservative_stress_lcb95_bps=5.0,
    )
    assert hyp_robust["budget_state"] == "ROBUST_UNDER_TESTED_SCENARIOS"
    assert hyp_robust["can_authorize_execution"] is False
    assert hyp_robust["can_change_decision_from_aguardar"] is False
    assert hyp_robust["operational_decision"] == "AGUARDAR"


def test_domain_isolation_and_locks_and_evidence_gaps() -> None:
    """13. Isolamento estrito em CRYPTO_FUTURES, travas obrigatórias e relatório de lacunas."""
    assert assert_domain_allowed("CRYPTO_FUTURES") == "CRYPTO_FUTURES"
    for forbidden in PROHIBITED_EXTRAPOLATION_DOMAINS:
        with pytest.raises(ValueError, match="Extrapolação proibida"):
            assert_domain_allowed(forbidden)

    assert FRONT_Z_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_Z_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_Z_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_Z_LOCK_STATE["LIVE_EXECUTION"] == "DISABLED"
    assert FRONT_Z_LOCK_STATE["LIVE_COLLECTION_ENABLED"] is False
    assert FRONT_Z_LOCK_STATE["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert FRONT_Z_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_Z_LOCK_STATE["SYNTHETIC_DATA"] == "PROHIBITED"
    assert FRONT_Z_LOCK_STATE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert FRONT_Z_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_Z_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_Z_LOCK_STATE["can_change_decision_from_aguardar"] is False
    assert FRONT_Z_LOCK_STATE["DECISION"] == "AGUARDAR"

    gaps = build_evidence_gap_report()
    assert gaps["xglobal_dependency"] is False
    assert gaps["real_orders_used"] == 0
    assert set(gaps["categories"].keys()) == {
        "available",
        "partially_available",
        "unknown",
        "unavailable",
        "prohibited_by_safety_constraints",
    }


def test_causality_and_future_perturbation_max_abs_diff_zero() -> None:
    """14 & 15. Causalidade estrita e perturbação futura com MAX_ABS_DIFF = 0.0."""
    arr = _make_synthetic_research_arrays(n=800, seed=11)
    caus = run_front_z_causality_suite(arr, domain=FRONT_Z_DOMAIN, split_ratio=0.6)
    assert caus["all_passed"] is True
    assert caus["max_abs_diff"] == 0.0
    assert caus["vol_regime_mismatch"] == 0
    assert caus["nan_preserved_on_non_observed"] is True
    assert caus["carry_forward_blocked"] is True
    assert caus["cutoff_respected"] is True
    assert caus["domain_isolation_verified"] is True

    # Verificar que violação de NaN em barra STALE é detectada
    arr_bad = dict(arr)
    bad_sp = arr["spread_bps"].copy()
    bad_sp[15] = 0.0  # carry-forward/zero proibido em barra STALE
    arr_bad["spread_bps"] = bad_sp
    caus_bad = run_front_z_causality_suite(arr_bad, domain=FRONT_Z_DOMAIN)
    assert caus_bad["nan_preserved_on_non_observed"] is False
    assert caus_bad["all_passed"] is False
