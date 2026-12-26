"""Tests for FRENTE M — Market Domain Compatibility, Free Evidence & Transferability.

Implements all 14 mandatory behavioral tests from Section 11 plus structural
integrity tests for the 5-domain inventory, 11x5 capability matrix, product
operational contract audit, and reproducible artifact generation.
"""

from __future__ import annotations

import math
from pathlib import Path

import pytest

from app.front_m_market_domain_transferability import (
    CAPABILITIES_LIST,
    CAP_DATA_BLOCKED,
    CAP_VALIDATED,
    HOLDOUT_FREEZE_PATH,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_UNKNOWN,
    MARKET_XGLOBAL_OTC,
    OPERATIONAL_DECISION,
    PROVENANCE_REAL_PUBLIC,
    PROVENANCE_SYNTHETIC,
    SOURCE_INSUFFICIENT_DATA,
    SOURCE_LICENSE_BLOCKED,
    SOURCE_USABLE_FOR_DIRECTIONAL_TEST,
    SOURCE_USABLE_FOR_EXECUTION_SIMULATION,
    SOURCE_USABLE_FOR_RESEARCH,
    VALID_CAPABILITY_STATUSES,
    VALID_DOMAINS,
    VALID_SOURCE_CLASSIFICATIONS,
    DomainTransferError,
    OperationalContract,
    PublicSourceRecord,
    assess_domain_execution_readiness,
    assert_operational_guardrails,
    audit_titan_codebase_contract,
    build_capability_matrix,
    build_domain_inventory,
    build_evidence_transfer_matrix,
    build_public_sources_catalog,
    compute_net_return_guarded,
    evaluate_all_domains_research_gate,
    evaluate_operational_decision,
    get_operational_guardrails,
    identify_operational_domain,
    run_front_m_audit,
    validate_chronological_period_separation,
    validate_cost_transfer,
    validate_data_provenance,
    validate_directional_claim_from_magnitude,
    validate_evidence_transfer,
    validate_model_asset_compatibility,
    validate_source_promotion,
    validate_timeframe_coverage,
    validate_ui_decision_payload,
    verify_holdout_untouched,
    verify_protected_files_sha256,
)


# 1. Impedir transferencia de resultados de Futures para Spot.
def test_01_block_transfer_futures_to_spot() -> None:
    res = validate_evidence_transfer(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_SPOT, artifact_type="empirical_result")
    assert res["allowed"] is False
    assert res["forced_decision"] == OPERATIONAL_DECISION
    with pytest.raises(DomainTransferError):
        validate_evidence_transfer(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_SPOT, strict=True)

    # Reverse (Spot -> Futures) is also blocked.
    rev = validate_evidence_transfer(MARKET_CRYPTO_SPOT, MARKET_CRYPTO_FUTURES, artifact_type="empirical_result")
    assert rev["allowed"] is False


# 2. Impedir transferencia de resultados de Binance para OTC.
def test_02_block_transfer_binance_to_otc() -> None:
    res = validate_evidence_transfer(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC, artifact_type="H5_signal")
    assert res["allowed"] is False
    assert res["forced_decision"] == "AGUARDAR"
    with pytest.raises(DomainTransferError):
        validate_evidence_transfer(MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC, strict=True)

    # UI safety validator must reject presenting Binance evidence as XGlobal OTC.
    ui_res = validate_ui_decision_payload({
        "decision": "AGUARDAR",
        "data_origin": "BINANCE_UM_FUTURES",
        "market_domain": MARKET_XGLOBAL_OTC,
        "contract_type": "BINARY_OTC",
        "cost_bps": 10.0,
    })
    assert ui_res["valid"] is False
    assert any("Binance" in v for v in ui_res["violations"])


# 3. Impedir uso de custos de um mercado em outro.
def test_03_block_cross_market_cost_usage() -> None:
    for target in (MARKET_CRYPTO_SPOT, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC):
        res = validate_cost_transfer(MARKET_CRYPTO_FUTURES, target, explicit_justification="assumed similar")
        assert res["allowed"] is False
        with pytest.raises(DomainTransferError):
            validate_cost_transfer(MARKET_CRYPTO_FUTURES, target, strict=True)

    same = validate_cost_transfer(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_FUTURES)
    assert same["allowed"] is True


# 4. Impedir calculo liquido com custos desconhecidos.
def test_04_block_net_return_with_unknown_costs() -> None:
    res_none = compute_net_return_guarded(
        gross_return_bps=0.31,
        entry_cost_bps=5.0,
        exit_cost_bps=5.0,
        spread_bps=None,
    )
    assert res_none["net_return_bps"] is None
    assert res_none["total_known_cost_bps"] is None
    assert res_none["cost_status"] == "INCONCLUSIVE_UNKNOWN_COSTS"
    assert "spread_bps" in res_none["missing_components"]

    res_nan = compute_net_return_guarded(
        gross_return_bps=0.31,
        entry_cost_bps=math.nan,
        exit_cost_bps=5.0,
        spread_bps=0.03,
    )
    assert res_nan["net_return_bps"] is None
    with pytest.raises(DomainTransferError):
        compute_net_return_guarded(0.31, 5.0, 5.0, None, strict=True)

    # Valid finite costs produce exact arithmetic net return.
    res_ok = compute_net_return_guarded(0.31, 5.0, 5.0, 0.03, slippage_bps=0.0)
    assert res_ok["net_return_bps"] == pytest.approx(-9.72, abs=1e-6)


# 5. Impedir classificacao de dados sinteticos como reais.
def test_05_block_synthetic_data_as_real() -> None:
    res_syn = validate_data_provenance(PROVENANCE_SYNTHETIC, is_synthetic=True)
    assert res_syn["allowed"] is False
    with pytest.raises(DomainTransferError):
        validate_data_provenance("REAL_PUBLIC_CONVENTIONAL", is_synthetic=True, strict=True)

    fake_source = PublicSourceRecord(
        source_id="synthetic_fx_ticks",
        name="Synthetic FX Generator",
        public_url="https://example.invalid/synth",
        market_covered=MARKET_FX_SPOT,
        instruments=("EURUSD",),
        timeframes=("M1",),
        historical_period="2024",
        resolution="1m",
        available_fields=("bid", "ask"),
        known_costs="0 bps",
        limitations="synthetic",
        license="MIT",
        reproducibility="HIGH",
        classification=SOURCE_USABLE_FOR_EXECUTION_SIMULATION,
        http_probe_status=200,
        provenance_verified=True,
        is_synthetic=True,
    )
    promo = validate_source_promotion(fake_source, SOURCE_USABLE_FOR_RESEARCH)
    assert promo["promoted"] is False


# 6. Impedir promocao de fonte sem procedencia.
def test_06_block_source_promotion_without_provenance() -> None:
    unverified = PublicSourceRecord(
        source_id="mystery_csv",
        name="Unknown Broker Dump",
        public_url="https://example.invalid/dump.csv",
        market_covered=MARKET_FX_SPOT,
        instruments=("EURUSD",),
        timeframes=("M1",),
        historical_period="2024",
        resolution="1m",
        available_fields=("open", "high", "low", "close"),
        known_costs="UNKNOWN",
        limitations="No provenance",
        license="UNKNOWN",
        reproducibility="LOW",
        classification=SOURCE_USABLE_FOR_EXECUTION_SIMULATION,
        http_probe_status=200,
        provenance_verified=False,
    )
    res = validate_source_promotion(unverified, SOURCE_USABLE_FOR_EXECUTION_SIMULATION)
    assert res["promoted"] is False
    assert any("provenance" in r.lower() for r in res["reasons"])

    # Every LICENSE_BLOCKED / INSUFFICIENT_DATA / account-gated source in catalog must be blocked.
    for src in build_public_sources_catalog():
        if src.classification in {SOURCE_LICENSE_BLOCKED, SOURCE_INSUFFICIENT_DATA} or src.requires_account:
            assert validate_source_promotion(src, SOURCE_USABLE_FOR_DIRECTIONAL_TEST)["promoted"] is False


# 7. Impedir validacao de timeframe sem cobertura suficiente.
def test_07_block_timeframe_validation_without_sufficient_coverage() -> None:
    low_m1 = validate_timeframe_coverage("M1", n_bars=250)
    assert low_m1["allowed"] is False
    with pytest.raises(DomainTransferError):
        validate_timeframe_coverage("M15", n_bars=80, strict=True)

    ok_m1 = validate_timeframe_coverage("M1", n_bars=4320)
    assert ok_m1["allowed"] is True


# 8. Impedir uso de modelo sem compatibilidade de ativo.
def test_08_block_model_without_asset_compatibility() -> None:
    cross_asset = validate_model_asset_compatibility(
        model_asset="BTCUSDT",
        model_domain=MARKET_CRYPTO_FUTURES,
        target_asset="SOLUSDT",
        target_domain=MARKET_CRYPTO_FUTURES,
        target_independently_validated=False,
    )
    assert cross_asset["allowed"] is False
    with pytest.raises(DomainTransferError):
        validate_model_asset_compatibility("BTCUSDT", MARKET_CRYPTO_FUTURES, "BTCUSDT", MARKET_CRYPTO_SPOT, strict=True)

    same = validate_model_asset_compatibility("BTCUSDT", MARKET_CRYPTO_FUTURES, "BTCUSDT", MARKET_CRYPTO_FUTURES)
    assert same["allowed"] is True


# 9. Impedir previsao direcional baseada apenas em AUC de magnitude.
def test_09_block_directional_prediction_from_magnitude_auc_only() -> None:
    res = validate_directional_claim_from_magnitude(
        magnitude_auc=0.88,
        directional_ev_lcb_95=-9.71,
        directional_oos_validated=False,
    )
    assert res["allowed"] is False
    with pytest.raises(DomainTransferError):
        validate_directional_claim_from_magnitude(0.92, directional_ev_lcb_95=None, strict=True)

    ui_check = validate_ui_decision_payload({
        "decision": "AGUARDAR",
        "data_origin": "BINANCE_UM_FUTURES",
        "market_domain": MARKET_CRYPTO_FUTURES,
        "contract_type": "PERPETUAL_LINEAR",
        "cost_bps": 10.03,
        "magnitude_presented_as_direction": True,
        "auc_presented_as_operational_wr": True,
    })
    assert ui_check["valid"] is False
    assert len(ui_check["violations"]) >= 2


# 10. Impedir decisao operacional quando o dominio estiver DATA_BLOCKED.
def test_10_block_operational_decision_when_domain_data_blocked() -> None:
    for blocked_domain in (MARKET_XGLOBAL_OTC, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_CRYPTO_SPOT):
        contract = OperationalContract(
            asset="BTCUSDT.OTC" if blocked_domain == MARKET_XGLOBAL_OTC else "EURUSD",
            market_domain=blocked_domain,
            timeframe="M1",
            contract_type="BINARY_OTC" if blocked_domain == MARKET_XGLOBAL_OTC else "FX_SPOT",
            horizon_bars=1,
            reference_price=1.0850,
            data_source="PUBLIC_CHECK",
            timestamp_ms=1704067200000,
            cost_bps=None,
            expiration_ms=1704067260000,
        )
        out = evaluate_operational_decision(contract, proposed_signal="COMPRAR", ev_lcb_95=1.5)
        assert out["decision"] == "AGUARDAR"
        assert out["blocked"] is True
        assert out["is_system_error"] is False
        with pytest.raises(DomainTransferError):
            evaluate_operational_decision(contract, proposed_signal="VENDER", ev_lcb_95=1.5, strict=True)

    # Ambiguous symbol/source mismatch must also return MARKET_UNKNOWN and force AGUARDAR.
    amb = identify_operational_domain("BTCUSDT.OTC", source_hint="BINANCE_UM_FUTURES")
    assert amb["confident"] is False
    assert amb["identified_domain"] == MARKET_UNKNOWN
    assert amb["forced_decision"] == "AGUARDAR"


# 11. Verificar rastreabilidade da fonte.
def test_11_verify_source_traceability() -> None:
    catalog = build_public_sources_catalog()
    assert len(catalog) >= 12
    usable = [s for s in catalog if s.classification in {SOURCE_USABLE_FOR_RESEARCH, SOURCE_USABLE_FOR_DIRECTIONAL_TEST, SOURCE_USABLE_FOR_EXECUTION_SIMULATION}]
    assert len(usable) >= 1
    for src in usable:
        assert src.public_url.startswith("https://")
        assert src.provenance_verified is True
        assert src.http_probe_status == 200

    # Provenance validator rejects missing URL.
    bad = validate_data_provenance(PROVENANCE_REAL_PUBLIC, source_url="NONE")
    assert bad["allowed"] is False

    # UI decision payload requires data_origin, market_domain, contract_type.
    missing_origin = validate_ui_decision_payload({"decision": "AGUARDAR", "cost_bps": 10.0})
    assert missing_origin["valid"] is False


# 12. Verificar separacao de periodos.
def test_12_verify_period_separation() -> None:
    ok = validate_chronological_period_separation(
        train_dates=("2024-01-01", "2024-01-02", "2024-01-03"),
        eval_dates=("2024-03-01", "2024-03-02"),
        holdout_dates=("2026-12-19",),
    )
    assert ok["allowed"] is True

    overlap = validate_chronological_period_separation(
        train_dates=("2024-01-01", "2024-01-02"),
        eval_dates=("2024-01-02", "2024-01-03"),
    )
    assert overlap["allowed"] is False

    with pytest.raises(DomainTransferError):
        validate_chronological_period_separation(
            train_dates=("2024-03-01",),
            eval_dates=("2024-01-01",),
            strict=True,
        )


# 13. Verificar preservacao do holdout.
def test_13_verify_holdout_preservation() -> None:
    res = verify_holdout_untouched(used_files=("fut_btcusdt_book_2024.npz",), used_dates=("2024-01-01",), holdout_dates=("2026-12-19",))
    assert res["ok"] is True
    assert res["holdout_status"] == "FROZEN_AND_UNTOUCHED"

    # Referencing holdout file or dates must raise DomainTransferError.
    with pytest.raises(DomainTransferError):
        verify_holdout_untouched(used_files=(HOLDOUT_FREEZE_PATH,))
    with pytest.raises(DomainTransferError):
        verify_holdout_untouched(used_dates=("2026-12-19",), holdout_dates=("2026-12-19",))


# 14. Verificar as travas operacionais.
def test_14_verify_operational_guardrails() -> None:
    check = assert_operational_guardrails()
    assert check["ok"] is True

    for key, bad_val in (
        ("XGLOBAL_DEPENDENCY_ENABLED", True),
        ("PAID_MANDATORY_DEPENDENCY", True),
        ("REAL_ORDERS", 1),
        ("LIVE_EXECUTION", "ENABLED"),
        ("LIVE_COLLECTION_ENABLED", True),
        ("LIVE_BROKER_CONNECTION_ENABLED", True),
        ("HOLDOUT", "USED"),
        ("SYNTHETIC_DATA", "ALLOWED"),
        ("MARTINGALE", "2.0x"),
        ("DECISION", "COMPRAR"),
    ):
        tampered = get_operational_guardrails()
        tampered[key] = bad_val
        with pytest.raises(DomainTransferError):
            assert_operational_guardrails(tampered)


# Additional structural & integration verification tests
def test_15_capability_matrix_11x5_and_domain_inventory_integrity() -> None:
    inv = build_domain_inventory()
    assert tuple(inv.keys()) or set(inv.keys()) == set(VALID_DOMAINS)
    assert set(inv.keys()) == set(VALID_DOMAINS)

    # Candles alone must NOT mark Spot/FX/Conventional as execution-simulation ready.
    for d in (MARKET_CRYPTO_SPOT, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC):
        assert assess_domain_execution_readiness(d)["execution_simulation_ready"] is False

    matrix = build_capability_matrix()
    assert set(matrix.keys()) == set(CAPABILITIES_LIST)
    for cap, per_domain in matrix.items():
        assert set(per_domain.keys()) == set(VALID_DOMAINS)
        for dom, info in per_domain.items():
            assert info["status"] in VALID_CAPABILITY_STATUSES
            if dom in {MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC}:
                assert info["status"] != CAP_VALIDATED
    # Decision BUY/SELL/WAIT must never be marked VALIDATED in any domain.
    for dom in VALID_DOMAINS:
        assert matrix["decisao_comprar_vender_aguardar"][dom]["status"] != CAP_VALIDATED


def test_16_codebase_contract_audit_and_full_reproducible_report() -> None:
    repo_root = Path(__file__).resolve().parents[2]
    audit = audit_titan_codebase_contract(repo_root=repo_root)
    assert audit["files_inspected"]["frontend/app.js"] is True
    assert audit["files_inspected"]["backend/app/service.py"] is True
    assert audit["ui_defaults_to_aguardar"] is True
    assert audit["mandatory_fallback_when_ambiguous"] == "AGUARDAR"

    # Verify repo-local protected files SHA-256.
    sha_res = verify_protected_files_sha256(repo_root=repo_root)
    for rel in ("backend/app/http_auth.py", "render.yaml", "backend/requirements.txt"):
        assert sha_res["files"][rel]["match"] is True

    # Research opportunity gate & full audit report.
    gate = evaluate_all_domains_research_gate()
    assert set(gate.keys()) == set(VALID_DOMAINS)
    for dom in (MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC):
        assert gate[dom]["all_passed"] is False

    report = run_front_m_audit(repo_root=repo_root)
    assert report["operational_decision"] == "AGUARDAR"
    assert len(report["evidence_transfer_matrix"]) >= 7
    for src in report["public_sources_catalog"]:
        assert src["classification"] in VALID_SOURCE_CLASSIFICATIONS
