"""Testes automatizados da Frente V — Auditoria de Suficiência, Representatividade, Proveniência e Cobertura dos Dados."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path

import numpy as np
import pytest

from app.front_g_independent_edge_and_loss import PROTECTED_FILES_SHA256
from app.front_t_incremental_predictive_audit import DEV_CUTOFF_MS, SUPPORTED_DOMAINS
from app.front_v_data_sufficiency_audit import (
    FRONT_V_LOCK_STATE,
    NEVER_OBSERVED_FIELDS,
    REAL_DATASETS_CATALOG,
    VALID_DOMAIN_SUFFICIENCY_VERDICTS,
    VALID_FIELD_CLASSIFICATIONS,
    assert_real_evidence_provenance,
    audit_statistical_sufficiency,
    build_domain_sufficiency_matrix,
    build_field_provenance_registry,
    build_independent_evidence_acquisition_plan,
    compute_effective_sample_size_newey_west,
    compute_mde_bps,
    run_adversarial_synchronization_and_leakage_suite,
    validate_domain_sufficiency_matrix,
    validate_field_provenance_registry,
    verify_five_protected_hashes,
)

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_unit_code_fixture(n: int = 360, seed: int = 20261227) -> dict[str, np.ndarray]:
    """Fixture determinística exclusivamente para teste unitário de código (NUNCA evidência de mercado)."""
    rng = np.random.default_rng(seed)
    t = np.arange(n, dtype=np.int64) * 60_000 + 1_704_067_200_000
    close_ts = t + 59_999
    rets = rng.normal(0.0, 0.0012, size=n)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.concatenate([[100.0], c[:-1]])
    span = np.abs(rng.normal(0.0008, 0.0002, size=n)) * c
    h = np.maximum(o, c) + span
    l = np.maximum(1e-6, np.minimum(o, c) - span)
    v = rng.uniform(50.0, 500.0, size=n)
    bid = c * (1.0 - 0.00005)
    ask = c * (1.0 + 0.00005)
    spread_bps = (ask - bid) / (0.5 * (ask + bid)) * 10_000.0
    return {
        "t": t,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "bid": bid,
        "ask": ask,
        "spread_bps": spread_bps,
    }


# 1. Preservação das travas operacionais
def test_front_v_operational_locks_and_decision_aguardar():
    assert FRONT_V_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_V_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_V_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_V_LOCK_STATE["LIVE_EXECUTION"] == "DISABLED"
    assert FRONT_V_LOCK_STATE["LIVE_COLLECTION_ENABLED"] is False
    assert FRONT_V_LOCK_STATE["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert FRONT_V_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_V_LOCK_STATE["SYNTHETIC_DATA"] == "PROHIBITED"
    assert FRONT_V_LOCK_STATE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert FRONT_V_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_V_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_V_LOCK_STATE["can_change_decision_from_aguardar"] is False
    assert FRONT_V_LOCK_STATE["DECISION"] == "AGUARDAR"


# 2. Proveniência e bloqueio de evidência sintética
def test_provenance_catalog_and_synthetic_evidence_blocker():
    assert len(REAL_DATASETS_CATALOG) == 11
    assert_real_evidence_provenance("REAL_PUBLIC_CONVENTIONAL")
    for bad in ("SYNTHETIC", "TEST_FIXTURE_ONLY", "SIMULATED", "ARTIFICIAL", "MOCK", "synthetic_data", ""):
        with pytest.raises(ValueError):
            assert_real_evidence_provenance(bad)


# 3. Campos desconhecidos e proibição de classificar estimado/desconhecido como observado
def test_field_provenance_blocks_estimated_or_unknown_as_observed_and_no_zero_coercion():
    reg = build_field_provenance_registry()
    summary = validate_field_provenance_registry(reg)
    assert summary["valid"] is True
    assert set(summary["counts_by_classification"].keys()) == set(VALID_FIELD_CLASSIFICATIONS)

    # Tentar classificar um campo desconhecido/estimado como OBSERVED deve falhar
    for field in NEVER_OBSERVED_FIELDS:
        broken = deepcopy(reg)
        broken[field]["classification"] = "OBSERVED"
        with pytest.raises(ValueError):
            validate_field_provenance_registry(broken)

    # Tentar preencher campo UNKNOWN ou UNAVAILABLE com zero deve falhar
    broken_zero = deepcopy(reg)
    broken_zero["slippage_bps"]["default_numeric_if_missing"] = 0.0
    with pytest.raises(ValueError):
        validate_field_provenance_registry(broken_zero)


# 4 & 5. Integridade temporal, sincronização OHLCV×L1, testes adversariais e zero leakage (MAX_ABS_DIFF = 0.0)
def test_synchronization_adversarial_checks_and_zero_future_leakage():
    fix = _make_unit_code_fixture(n=360)
    ds_wrap = {"symbol": "UNIT", "period": "TEST", "data": fix}
    res = run_adversarial_synchronization_and_leakage_suite([ds_wrap])

    assert res["future_perturbation_front_t_and_u"]["all_zero_leakage"] is True
    assert res["future_perturbation_front_t_and_u"]["max_abs_diff"] == 0.0
    assert res["adversarial_lookahead_injection_detected"]["passed"] is True
    assert res["adversarial_selection_bias_dev_cutoff_enforced"]["passed"] is True
    assert res["adversarial_impossible_theoretical_execution"]["passed"] is True
    assert res["adversarial_post_entry_information_leakage"]["passed"] is True
    assert res["adversarial_post_entry_information_leakage"]["max_abs_diff"] == 0.0

    # Injetar timestamp pós-cutoff deve reprovar o teste adversarial de DEV_CUTOFF_MS
    fix_post = deepcopy(fix)
    fix_post["t"][-1] = DEV_CUTOFF_MS + 60_000
    res_post = run_adversarial_synchronization_and_leakage_suite([{"symbol": "UNIT", "period": "POST", "data": fix_post}])
    assert res_post["adversarial_selection_bias_dev_cutoff_enforced"]["passed"] is False

    # Injetar stale L1 (> 20 bps de divergência) deve ser detectado
    fix_stale = deepcopy(fix)
    fix_stale["bid"][100] = fix_stale["c"][100] * 0.95
    fix_stale["ask"][100] = fix_stale["c"][100] * 0.9501
    res_stale = run_adversarial_synchronization_and_leakage_suite([{"symbol": "UNIT", "period": "STALE", "data": fix_stale}])
    assert res_stale["adversarial_unavailable_l1_price_at_decision"]["finding_detected"] is True
    assert res_stale["adversarial_unavailable_l1_price_at_decision"]["bars_with_close_vs_l1_mid_gt_20bps"] >= 1


# 6. Amostras insuficientes, tamanho efetivo (n_eff) e MDE
def test_effective_sample_size_mde_and_small_sample_flagging():
    # Série altamente autocorrelacionada deve ter n_eff < n_raw
    rng = np.random.default_rng(7)
    eps = rng.normal(0.0, 1.0, size=500)
    ar1 = np.zeros(500)
    for i in range(1, 500):
        ar1[i] = 0.75 * ar1[i - 1] + eps[i]
    nw = compute_effective_sample_size_newey_west(ar1)
    assert nw["n_raw"] == 500
    assert nw["n_eff"] < 250.0

    # MDE com amostra pequena (50) deve ser muito maior que com amostra grande (3000)
    mde_small = compute_mde_bps(sigma_bps=50.0, n_eff=50.0, n_hypotheses=24)
    mde_large = compute_mde_bps(sigma_bps=50.0, n_eff=3000.0, n_hypotheses=24)
    assert mde_small["mde_bonferroni_80pct_bps"] > mde_large["mde_bonferroni_80pct_bps"] * 5.0

    # Auditoria estatística em amostra curta (360 barras) deve marcar H1 como small_sample_warning
    fix = _make_unit_code_fixture(n=360)
    st = audit_statistical_sufficiency([{"symbol": "UNIT", "period": "SHORT", "data": fix}])
    assert st["by_horizon"]["H1"]["small_sample_warning"] is True


# 7. Separação entre domínios e matriz de suficiência
def test_domain_sufficiency_matrix_separation_and_verdicts():
    matrix = build_domain_sufficiency_matrix()
    assert set(matrix.keys()) == set(SUPPORTED_DOMAINS)
    for dom, entry in matrix.items():
        assert entry["verdict"] in VALID_DOMAIN_SUFFICIENCY_VERDICTS
        assert entry["authorizes_predictive_influence"] is False
        assert entry["authorizes_financial_execution"] is False

    assert matrix["CRYPTO_FUTURES"]["verdict"] == "PARTIALLY_SUFFICIENT"
    assert matrix["CRYPTO_SPOT"]["verdict"] == "INSUFFICIENT_DATA"
    assert matrix["FX_SPOT"]["verdict"] == "DATA_BLOCKED"
    assert matrix["CONVENTIONAL_OTHER"]["verdict"] == "DATA_BLOCKED"
    assert matrix["XGLOBAL_OTC"]["verdict"] == "DATA_BLOCKED"

    # Tentar autorizar influência preditiva na matriz deve falhar
    broken = deepcopy(matrix)
    broken["CRYPTO_FUTURES"]["authorizes_predictive_influence"] = True
    with pytest.raises(ValueError):
        validate_domain_sufficiency_matrix(broken)


# 8. Custos não mensurados e plano independente sem XGlobal nem pagos obrigatórios
def test_unmeasured_costs_and_independent_acquisition_plan():
    plan = build_independent_evidence_acquisition_plan()
    assert len(plan) >= 5
    by_id = {p["source_id"]: p for p in plan}
    assert by_id["SRC_05_L2_ORDERBOOK_AND_REAL_FILLS"]["availability"] == "UNAVAILABLE_FREE"
    assert by_id["SRC_06_ISOLATED_LATENCY_BENCHMARK"]["availability"] == "BLOCKED_BY_CURRENT_LOCK"
    for item in plan:
        assert "xglobal" not in str(item.get("url_reference") or "").lower()


# 9. Integridade dos 5 hashes protegidos (arquivos presentes no repo sempre conferem; externos conferem quando no box)
def test_protected_files_sha256_integrity():
    check = verify_five_protected_hashes(REPO_ROOT)
    for key, info in check["files"].items():
        p = Path(key) if Path(key).is_absolute() else REPO_ROOT / key
        if p.exists():
            assert info["match"] is True, f"SHA-256 mismatch for protected file {key}"
            assert info["actual"] == PROTECTED_FILES_SHA256[key]
