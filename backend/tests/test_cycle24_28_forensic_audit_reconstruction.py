"""Testes unitários e forenses — Ciclos 24 a 28 (TITAN VISION AI).

Valida:
- Ciclo 24: auditoria forense de candles M1/M5/M15 (sem mutação dos dados originais) e verificação de rótulos/liquidação.
- Ciclo 25: breakeven exato sob payout/custos (55,56% a 80%/0%) e N_eff/autocorrelação serial.
- Ciclo 26: autópsia individual de erros nas 12 categorias, separação fatos comprovados vs hipóteses,
  causality_proven=False, is_real_execution=False e classificação corrigível vs limitação preditiva.
"""

from __future__ import annotations

import copy
import math

import numpy as np
import pytest

from app.forensic_audit import (
    ENGINEERING_FIXABLE_SET,
    ERROR_AUTOPSY_CATEGORIES,
    PREDICTIVE_LIMITATION_SET,
    audit_candle_series_forensics,
    autopsy_prediction_error,
    compute_effective_sample_size,
    compute_exact_breakeven,
    verify_label_causality_and_settlement,
)


class TestCycle24CandleSeriesForensics:
    def test_clean_m1_series_reports_zero_inconsistencies_and_zero_mutation(self):
        t = np.array([1_700_000_040_000 + i * 60_000 for i in range(10)], dtype=np.int64)
        o = np.linspace(100.0, 109.0, 10)
        h = o + 1.0
        l = o - 1.0
        c = o + 0.5
        v = np.full(10, 50.0)
        t_snap, o_snap = t.copy(), o.copy()

        rep = audit_candle_series_forensics(t, o, h, l, c, v, bar_ms=60_000, symbol="TEST.OTC")
        assert rep["total_bars"] == 10
        assert rep["duplicate_timestamps"] == 0
        assert rep["out_of_order_timestamps"] == 0
        assert rep["utc_misaligned_timestamps"] == 0
        assert rep["gap_count"] == 0
        assert rep["missing_bars_total"] == 0
        assert rep["invalid_ohlc_geometry_bars"] == 0
        assert rep["non_finite_price_bars"] == 0
        assert rep["non_positive_price_bars"] == 0
        assert rep["zero_range_flat_bars"] == 0
        assert rep["inconsistencies_found"] is False
        assert rep["original_data_modified"] is False
        assert np.array_equal(t, t_snap)
        assert np.array_equal(o, o_snap)

    def test_detects_duplicates_gaps_out_of_order_misalignment_invalid_ohlc_and_zero_range(self):
        base = 1_700_000_100_000  # múltiplo de 60_000? 1700000100000 % 60000 == 0
        assert base % 60_000 == 0
        t = np.array([
            base,
            base,                 # duplicate
            base + 180_000,       # gap (2 missing bars)
            base + 120_000,       # out of order
            base + 240_500,       # utc misaligned
            base + 300_000,
        ], dtype=np.int64)
        o = np.array([100.0, 100.0, 101.0, math.nan, -5.0, 102.0])
        h = np.array([99.0,  100.0, 102.0, 101.0,    -4.0, 102.0])  # bar 0 invalid high < open; bar 1 & 5 flat
        l = np.array([98.0,  100.0, 100.5, 99.0,     -6.0, 102.0])
        c = np.array([99.5,  100.0, 101.5, 100.0,    -5.0, 102.0])
        v = np.array([10.0,  10.0,  -1.0,  10.0,     10.0, 10.0])

        rep = audit_candle_series_forensics(t, o, h, l, c, v, bar_ms=60_000, symbol="BROKEN.OTC")
        assert rep["duplicate_timestamps"] == 1
        assert rep["out_of_order_timestamps"] == 1
        assert rep["utc_misaligned_timestamps"] == 1
        assert rep["gap_count"] >= 1
        assert rep["missing_bars_total"] >= 2
        assert rep["non_finite_price_bars"] == 1
        assert rep["non_positive_price_bars"] == 1
        assert rep["invalid_ohlc_geometry_bars"] == 1
        assert rep["zero_range_flat_bars"] == 2
        assert rep["invalid_volume_bars"] == 1
        assert rep["inconsistencies_found"] is True
        assert rep["original_data_modified"] is False

    def test_htf_aggregation_completeness_detects_incomplete_m5_and_m15_blocks(self):
        # Bucket 0: 5 M1 bars (complete M5). Bucket 1: only 3 M1 bars (incomplete M5).
        b0 = 1_700_000_100_000  # divisible by 300_000? Let's align to 900_000
        b0 = (1_700_000_000_000 // 900_000) * 900_000
        m1_ts = np.array(
            [b0 + i * 60_000 for i in range(5)] + [b0 + 300_000 + i * 60_000 for i in range(3)],
            dtype=np.int64,
        )
        m5_ts = np.array([b0, b0 + 300_000], dtype=np.int64)
        o = np.array([10.0, 11.0])
        h = np.array([12.0, 13.0])
        l = np.array([9.0, 10.0])
        c = np.array([11.0, 12.0])

        rep = audit_candle_series_forensics(
            m5_ts, o, h, l, c, bar_ms=300_000, m1_open_time_ms=m1_ts, symbol="M5TEST.OTC"
        )
        htf = rep["htf_aggregation_audit"]
        assert htf is not None
        assert htf["expected_m1_per_bar"] == 5
        assert htf["complete_htf_bars"] == 1
        assert htf["incomplete_htf_bars"] == 1
        assert htf["incomplete_samples"][0]["missing_m1_bars"] == 2
        assert rep["inconsistencies_found"] is True


class TestCycle24LabelCausalityAndSettlement:
    def test_detects_label_mismatch_pnl_mismatch_early_settlement_and_preserves_input(self):
        records = [
            {
                "id": 1,
                "symbol": "EURUSD.OTC",
                "timeframe": "5m",
                "direction": "COMPRA",
                "entry_close": 1.1000,
                "exit_close": 1.1020,
                "result": "WIN",
                "hypothetical_pnl": 0.8,
                "bucket_ms": 1_700_000_100_000,
                "decided_at_ms": 1_700_000_101_000,
                "due_at_ms": 1_700_000_401_000,
                "settled_at_ms": 1_700_000_405_000,
                "horizon": 1,
            },
            {
                "id": 2,
                "symbol": "BTCUSDT.OTC",
                "timeframe": "5m",
                "direction": "VENDA",
                "entry_close": 100.0,
                "exit_close": 105.0,  # recomputed LOSS
                "result": "WIN",      # wrong label!
                "hypothetical_pnl": 0.8,
                "bucket_ms": 1_700_000_100_000,
                "decided_at_ms": 1_700_000_160_000,  # mid-candle (+60s)
                "due_at_ms": 1_700_000_460_000,
                "settled_at_ms": 1_700_000_450_000,  # early settlement!
                "horizon": 1,
            },
        ]
        snap = copy.deepcopy(records)
        rep = verify_label_causality_and_settlement(records, payout=0.80)
        assert rep["total_records"] == 2
        assert rep["label_mismatches"] == 1
        assert rep["pnl_mismatches"] == 1
        assert rep["early_settlements"] == 1
        assert rep["mid_candle_entries"] == 1
        assert rep["original_records_modified"] is False
        assert records == snap


class TestCycle25BreakevenAndEffectiveSampleSize:
    def test_exact_breakeven_80pct_zero_cost_is_55_5556(self):
        be = compute_exact_breakeven(0.80, 0.0)
        assert abs(be["breakeven_wr_additive_cost"] - (1.0 / 1.80)) < 1e-12
        assert abs(be["breakeven_wr_payout_haircut"] - (1.0 / 1.80)) < 1e-12
        assert be["breakeven_pct_additive_cost"] == 55.5556

    def test_cost_strictly_increases_breakeven(self):
        be0 = compute_exact_breakeven(0.80, 0.0)
        be1 = compute_exact_breakeven(0.80, 0.01)
        be2 = compute_exact_breakeven(0.80, 0.02)
        assert be0["breakeven_wr_additive_cost"] < be1["breakeven_wr_additive_cost"] < be2["breakeven_wr_additive_cost"]
        assert be0["breakeven_wr_payout_haircut"] < be1["breakeven_wr_payout_haircut"] < be2["breakeven_wr_payout_haircut"]

    def test_effective_sample_size_drops_under_positive_autocorrelation(self):
        rng = np.random.default_rng(123)
        iid = rng.integers(0, 2, size=2000)
        # Highly persistent series (blocks of 20 identical outcomes)
        persistent = np.repeat(rng.integers(0, 2, size=100), 20)

        res_iid = compute_effective_sample_size(iid, max_lag=5)
        res_pers = compute_effective_sample_size(persistent, max_lag=5)
        assert res_iid["n_eff_ratio"] > 0.85
        assert res_pers["acf"][1] > 0.80
        assert res_pers["n_eff_ratio"] < 0.25


class TestCycle26ErrorAutopsy:
    def test_all_12_categories_partitioned_cleanly(self):
        assert len(ERROR_AUTOPSY_CATEGORIES) == 12
        assert ENGINEERING_FIXABLE_SET.isdisjoint(PREDICTIVE_LIMITATION_SET)
        assert ENGINEERING_FIXABLE_SET | PREDICTIVE_LIMITATION_SET == set(ERROR_AUTOPSY_CATEGORIES)

    def test_autopsy_separates_proven_facts_from_hypotheses_and_never_claims_causality(self):
        rec = {
            "id": 999,
            "symbol": "SOLUSDT.OTC",
            "timeframe": "5m",
            "direction": "VENDA",
            "entry_close": 144.15,
            "exit_close": 145.00,
            "result": "LOSS",
            "meta_label_score": 0.64,
            "mtf_score": 0.33,
            "regime_state": "STABLE",
            "bucket_ms": 1_797_784_200_000,
            "decided_at_ms": 1_797_784_222_409,  # +22.4s mid-candle -> ENTRADA_ATRASADA (fact)
            "due_at_ms": 1_797_784_522_409,
            "settled_at_ms": 1_797_784_560_000,  # +37.6s -> FEED_ATRASADO (fact)
            "horizon": 1,
            "false_breakout_up": True,
            "prev_bar_return": -0.002,
            "should_abstain": True,
            "approved": True,  # FALHA_DE_INTEGRACAO (fact)
        }
        out = autopsy_prediction_error(rec)
        assert out["causality_proven"] is False
        assert out["is_real_execution"] is False
        fact_cats = {f["category"] for f in out["proven_facts"]}
        hyp_cats = {h["category"] for h in out["hypotheses"]}
        assert "DIRECAO_INCORRETA" in fact_cats
        assert "ENTRADA_ATRASADA" in fact_cats
        assert "FEED_ATRASADO" in fact_cats
        assert "FALHA_DE_INTEGRACAO" in fact_cats
        assert "PROBABILIDADE_EXCESSIVAMENTE_CONFIANTE" in hyp_cats
        assert "FALSO_ROMPIMENTO" in hyp_cats
        assert "REVERSAO" in hyp_cats
        assert "MERCADO_LATERAL" in hyp_cats
        assert "REGIME_MAL_CLASSIFICADO" in hyp_cats
        assert all(h["causality_proven"] is False for h in out["hypotheses"])
        assert out["primary_classification"] == "MIXED"
