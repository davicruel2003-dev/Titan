"""Testes de integridade, adversariais e causalidade da Frente X.

Cobre integralmente os 16 cenários obrigatórios da Seção 9 do Prompt Mestre — Frente X,
além da perturbação futura com MAX_ABS_DIFF == 0.0, travas operacionais (DECISION = AGUARDAR),
taxonomia de custos (UNKNOWN nunca vira zero) e múltiplas hipóteses (BH/FDR e Bonferroni).
"""

from __future__ import annotations

import datetime as dt
import hashlib
import math
import zipfile
from pathlib import Path

import numpy as np
import pytest

from app.front_h_microstructure_orderflow import (
    MARKET_CRYPTO_FUTURES,
    MARKET_XGLOBAL_OTC,
)
from app.front_t_incremental_predictive_audit import DEV_CUTOFF_MS
from app.front_w_bookticker_integrity import (
    DEFAULT_BAR_STEP_MS,
    aggregate_bookticker_events_to_bars,
)
from app.front_x_bookticker_coverage_audit import (
    COST_TAXONOMY_FRONT_X,
    FRONT_X_FIELD_CLASSIFICATIONS,
    FRONT_X_LOCK_STATE,
    benjamini_hochberg_adjust,
    compute_causal_volatility_regimes,
    compute_ohlcv_l1_sync_metrics,
    compute_spread_and_cost_audit,
    detect_duplicate_inventory_files,
    evaluate_front_x_horizons_and_robustness,
    ingest_daily_bookticker_with_front_w_parser,
    inspect_daily_bookticker_zip,
    verify_front_x_causality,
)

DAY_STR = "2024-01-05"
DAY_START_MS = int(dt.datetime(2024, 1, 5, 0, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)


def _make_bars(n: int = 10, start_ms: int = DAY_START_MS) -> tuple[np.ndarray, np.ndarray]:
    open_ts = np.array([start_ms + i * DEFAULT_BAR_STEP_MS for i in range(n)], dtype=np.int64)
    close_ts = open_ts + DEFAULT_BAR_STEP_MS - 1
    return open_ts, close_ts


def _write_bookticker_zip(path: Path, member_name: str, rows: list[list[str]]) -> str:
    lines = ["update_id,best_bid_price,best_bid_qty,best_ask_price,best_ask_qty,transaction_time,event_time"]
    for r in rows:
        lines.append(",".join(r))
    payload = ("\n".join(lines) + "\n").encode("utf-8")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member_name, payload)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _sample_valid_rows(open_ts: np.ndarray, *, skip_bars: set[int] | None = None) -> list[list[str]]:
    skip = skip_bars or set()
    rows: list[list[str]] = []
    uid = 1000
    for i, ots in enumerate(open_ts):
        if i in skip:
            continue
        for k in range(3):
            uid += 1
            tx = int(ots) + 5_000 + k * 15_000
            ev = tx + 2
            bid = 42000.0 + i * 2.0 + k * 0.1
            ask = bid + 0.5
            rows.append([str(uid), f"{bid:.2f}", "1.5", f"{ask:.2f}", "2.0", str(tx), str(ev)])
    return rows


# 1. Travas invioláveis e taxonomia de custos
def test_front_x_locks_and_cost_taxonomy() -> None:
    assert FRONT_X_LOCK_STATE["DECISION"] == "AGUARDAR"
    assert FRONT_X_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_X_LOCK_STATE["PAID_MANDATORY_DEPENDENCY"] is False
    assert FRONT_X_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_X_LOCK_STATE["LIVE_EXECUTION"] == "DISABLED"
    assert FRONT_X_LOCK_STATE["LIVE_COLLECTION_ENABLED"] is False
    assert FRONT_X_LOCK_STATE["LIVE_BROKER_CONNECTION_ENABLED"] is False
    assert FRONT_X_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_X_LOCK_STATE["SYNTHETIC_DATA"] == "PROHIBITED"
    assert FRONT_X_LOCK_STATE["MARTINGALE"] == "1.0x_HARD_BLOCKED"
    assert FRONT_X_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_X_LOCK_STATE["can_override_operational_contract"] is False
    assert FRONT_X_LOCK_STATE["can_change_decision_from_aguardar"] is False

    assert FRONT_X_FIELD_CLASSIFICATIONS["slippage_bps"] == "UNKNOWN"
    assert FRONT_X_FIELD_CLASSIFICATIONS["sub_bar_latency_ms"] == "UNKNOWN"
    assert FRONT_X_FIELD_CLASSIFICATIONS["market_impact_bps"] == "UNKNOWN"
    assert "min_observable_cost_bps" in COST_TAXONOMY_FRONT_X


# 2. Arquivo diário ausente
def test_missing_daily_file(tmp_path: Path) -> None:
    missing = tmp_path / "BTCUSDT-bookTicker-2024-01-05.zip"
    res = inspect_daily_bookticker_zip(missing, expected_symbol="BTCUSDT", expected_date=DAY_STR)
    assert res["valid"] is False
    assert res["status"] == "MISSING_FILE"


# 3. Arquivo corrompido (BadZipFile, vazio e checksum divergente)
def test_corrupt_and_checksum_mismatch_file(tmp_path: Path) -> None:
    bad = tmp_path / "BTCUSDT-bookTicker-2024-01-05.zip"
    bad.write_bytes(b"NOT_A_VALID_ZIP_PAYLOAD")
    res_bad = inspect_daily_bookticker_zip(bad, expected_symbol="BTCUSDT", expected_date=DAY_STR)
    assert res_bad["valid"] is False
    assert res_bad["status"] == "CORRUPT_ZIP"

    empty = tmp_path / "ETHUSDT-bookTicker-2024-01-05.zip"
    empty.write_bytes(b"")
    res_empty = inspect_daily_bookticker_zip(empty, expected_symbol="ETHUSDT", expected_date=DAY_STR)
    assert res_empty["valid"] is False
    assert res_empty["status"] == "CORRUPT_EMPTY_FILE"

    open_ts, _ = _make_bars(5)
    good = tmp_path / "SOLUSDT-bookTicker-2024-01-05.zip"
    _write_bookticker_zip(good, "SOLUSDT-bookTicker-2024-01-05.csv", _sample_valid_rows(open_ts))
    res_csum = inspect_daily_bookticker_zip(
        good,
        expected_symbol="SOLUSDT",
        expected_date=DAY_STR,
        expected_sha256="0" * 64,
    )
    assert res_csum["valid"] is False
    assert res_csum["status"] == "CHECKSUM_MISMATCH"


# 4. Arquivo duplicado
def test_duplicate_inventory_files_detection() -> None:
    recs = [
        {"symbol": "BTCUSDT", "date": "2024-01-05", "filename": "a.zip", "sha256": "aaa"},
        {"symbol": "BTCUSDT", "date": "2024-01-05", "filename": "b.zip", "sha256": "bbb"},
        {"symbol": "ETHUSDT", "date": "2024-01-06", "filename": "c.zip", "sha256": "aaa"},
    ]
    dup = detect_duplicate_inventory_files(recs)
    assert dup["has_duplicates"] is True
    assert "BTCUSDT:2024-01-05" in dup["duplicate_symbol_dates"]
    assert "aaa" in dup["duplicate_sha256"]


# 5. Arquivo com data incorreta
def test_wrong_date_file_rejected(tmp_path: Path) -> None:
    wrong_day_ms = int(dt.datetime(2024, 1, 9, 0, 0, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
    open_ts, _ = _make_bars(5, start_ms=wrong_day_ms)
    zp = tmp_path / "BTCUSDT-bookTicker-2024-01-05.zip"
    _write_bookticker_zip(zp, "BTCUSDT-bookTicker-2024-01-05.csv", _sample_valid_rows(open_ts))
    res = inspect_daily_bookticker_zip(zp, expected_symbol="BTCUSDT", expected_date="2024-01-05")
    assert res["valid"] is False
    assert res["status"] == "WRONG_DATE_CONTENT"


# 6. CSV truncado
def test_truncated_csv_rejected(tmp_path: Path) -> None:
    zp = tmp_path / "BTCUSDT-bookTicker-2024-01-05.zip"
    truncated_rows = [
        ["1001", "42000.0", "1.0"],
        ["1002", "42001.0"],
        ["1003", "bad_float", "1.0", "42002.0", "1.0", str(DAY_START_MS + 1000), str(DAY_START_MS + 1002)],
    ]
    _write_bookticker_zip(zp, "BTCUSDT-bookTicker-2024-01-05.csv", truncated_rows)
    res = inspect_daily_bookticker_zip(zp, expected_symbol="BTCUSDT", expected_date=DAY_STR)
    assert res["valid"] is False
    assert res["status"] in ("TRUNCATED_OR_EMPTY_CSV", "TRUNCATED_CSV")


# 7. Eventos fora de ordem e reprocessamento determinístico
def test_out_of_order_events_and_deterministic_reprocessing(tmp_path: Path) -> None:
    open_ts, close_ts = _make_bars(6)
    ordered = _sample_valid_rows(open_ts)
    shuffled = list(reversed(ordered))

    agg_ord = aggregate_bookticker_events_to_bars(open_ts, close_ts, ordered, cutoff_ms=DEV_CUTOFF_MS)
    agg_shuf = aggregate_bookticker_events_to_bars(open_ts, close_ts, shuffled, cutoff_ms=DEV_CUTOFF_MS)

    assert agg_shuf["summary"]["out_of_order_input_rows"] > 0
    assert agg_ord["summary"]["output_sha256"] == agg_shuf["summary"]["output_sha256"]

    zp = tmp_path / "BTCUSDT-bookTicker-2024-01-05.zip"
    sha = _write_bookticker_zip(zp, "BTCUSDT-bookTicker-2024-01-05.csv", shuffled)
    run1 = ingest_daily_bookticker_with_front_w_parser(
        zp, symbol="BTCUSDT", date=DAY_STR, open_ts=open_ts, close_ts=close_ts, expected_sha256=sha
    )
    run2 = ingest_daily_bookticker_with_front_w_parser(
        zp, symbol="BTCUSDT", date=DAY_STR, open_ts=open_ts, close_ts=close_ts, expected_sha256=sha
    )
    assert run1["summary"]["output_sha256"] == run2["summary"]["output_sha256"]
    assert run1["checksum_match"] is True


# 8. Eventos duplicados, eventos futuros, timestamp inválido e bid/ask inválidos
def test_duplicate_future_invalid_ts_and_invalid_bid_ask() -> None:
    open_ts, close_ts = _make_bars(4)
    base = _sample_valid_rows(open_ts)
    # Duplicado exato
    dup_row = list(base[0])
    # Evento futuro (tx dentro da barra 1, mas ev_ts > close_ts[1])
    future_row = ["9001", "42000.0", "1.0", "42000.5", "1.0", str(int(open_ts[1]) + 1000), str(int(close_ts[1]) + 5000)]
    # Timestamp inválido
    bad_ts_row = ["9002", "42000.0", "1.0", "42000.5", "1.0", "not_a_ts", str(int(open_ts[1]) + 1000)]
    # Bid > Ask (book cruzado inválido) e bid <= 0
    crossed_row = ["9003", "42010.0", "1.0", "42000.0", "1.0", str(int(open_ts[2]) + 1000), str(int(open_ts[2]) + 1002)]
    neg_bid_row = ["9004", "-10.0", "1.0", "42000.0", "1.0", str(int(open_ts[2]) + 2000), str(int(open_ts[2]) + 2002)]

    rows = base + [dup_row, future_row, bad_ts_row, crossed_row, neg_bid_row]
    agg = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows, cutoff_ms=DEV_CUTOFF_MS)
    s = agg["summary"]
    assert s["duplicate_exact_count"] >= 1
    assert s["future_rejected_count"] >= 1
    assert s["invalid_count"] >= 3


# 9. Ausência de eventos na barra (MISSING) e estado STALE (sem carry-forward silencioso)
def test_missing_and_stale_states_never_zero_spread() -> None:
    open_ts, close_ts = _make_bars(5)
    # Barra 0 sem evento -> MISSING; barra 1 com evento -> OBSERVED; barra 2 sem evento -> STALE
    rows = _sample_valid_rows(open_ts, skip_bars={0, 2})
    agg = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows, cutoff_ms=DEV_CUTOFF_MS)
    arr = agg["arrays"]

    assert arr["book_quality_status"][0] == "MISSING"
    assert bool(arr["book_missing"][0]) is True
    assert math.isnan(float(arr["spread_bps"][0]))

    assert arr["book_quality_status"][1] == "OBSERVED"
    assert int(arr["book_bar_tick_count"][1]) == 3
    assert math.isfinite(float(arr["spread_bps"][1]))

    assert arr["book_quality_status"][2] == "STALE"
    assert bool(arr["book_stale"][2]) is True
    assert int(arr["book_bar_tick_count"][2]) == 0
    assert math.isnan(float(arr["spread_bps"][2]))
    assert math.isfinite(float(arr["last_known_spread_bps"][2]))


# 10. Separação por ativo, separação por domínio e respeito ao cutoff
def test_asset_domain_and_cutoff_isolation(tmp_path: Path) -> None:
    open_ts, close_ts = _make_bars(4)
    zp = tmp_path / "ETHUSDT-bookTicker-2024-01-05.zip"
    _write_bookticker_zip(zp, "ETHUSDT-bookTicker-2024-01-05.csv", _sample_valid_rows(open_ts))

    # Separação por ativo: tentar ingerir arquivo ETHUSDT como BTCUSDT
    res_sym = inspect_daily_bookticker_zip(zp, expected_symbol="BTCUSDT", expected_date=DAY_STR)
    assert res_sym["valid"] is False
    assert res_sym["status"] == "SYMBOL_MISMATCH"

    # Separação por domínio: tentar ingerir em domínio XGLOBAL_OTC
    with pytest.raises(Exception):
        ingest_daily_bookticker_with_front_w_parser(
            zp, symbol="ETHUSDT", date=DAY_STR, open_ts=open_ts, close_ts=close_ts, market=MARKET_XGLOBAL_OTC
        )

    # Respeito ao cutoff (>= DEV_CUTOFF_MS bloqueado)
    post_ts = np.array([DEV_CUTOFF_MS + i * DEFAULT_BAR_STEP_MS for i in range(3)], dtype=np.int64)
    post_close = post_ts + DEFAULT_BAR_STEP_MS - 1
    post_rows = _sample_valid_rows(post_ts)
    agg_cut = aggregate_bookticker_events_to_bars(post_ts, post_close, post_rows, cutoff_ms=DEV_CUTOFF_MS)
    assert agg_cut["summary"]["post_cutoff_rejected_count"] == len(post_rows)
    assert agg_cut["summary"]["bars_observed"] == 0


# 11. Perturbação futura -> MAX_ABS_DIFF == 0.0
def test_future_perturbation_causality_zero_diff() -> None:
    n = 180
    open_ts, close_ts = _make_bars(n)
    rng = np.random.default_rng(7)
    close_prices = 42000.0 + np.cumsum(rng.normal(0.0, 5.0, size=n))
    rows = _sample_valid_rows(open_ts, skip_bars={10, 50, 120})

    res = verify_front_x_causality(open_ts, close_ts, close_prices, rows, split_bar=100, cutoff_ms=DEV_CUTOFF_MS)
    assert res["causal_ok"] is True
    assert res["max_abs_diff"] == 0.0
    assert res["vol_label_mismatch"] == 0
    assert res["status_mismatch"] == 0


# 12. Auditoria de custos, sincronização, BH/FDR e avaliação M1..H1
def test_sync_cost_audit_and_horizon_evaluation() -> None:
    n = 240
    open_ts, close_ts = _make_bars(n)
    rng = np.random.default_rng(123)
    close_p = 42000.0 + np.cumsum(rng.normal(0.0, 4.0, size=n))
    open_p = np.concatenate([[close_p[0]], close_p[:-1]])
    high_p = np.maximum(open_p, close_p) + np.abs(rng.normal(1.0, 0.5, size=n))
    low_p = np.minimum(open_p, close_p) - np.abs(rng.normal(1.0, 0.5, size=n))

    rows = _sample_valid_rows(open_ts, skip_bars={0, 30, 31})
    agg = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows, cutoff_ms=DEV_CUTOFF_MS)
    arrays = dict(agg["arrays"])
    arrays.update({
        "open_ts": open_ts,
        "close_ts": close_ts,
        "open": open_p,
        "high": high_p,
        "low": low_p,
        "close": close_p,
        "funding_rate_bps": np.full(n, np.nan, dtype=np.float64),
    })
    arrays["funding_rate_bps"][0] = 1.0

    sync = compute_ohlcv_l1_sync_metrics(arrays, symbol="BTCUSDT", ingested_days=1, raw_event_totals=agg["summary"])
    assert sync["bars_missing"] == 1
    assert sync["bars_stale"] == 2
    assert sync["no_update_gap_streaks"]["max_streak_bars"] == 2
    assert sync["coverage_comparison"]["full_182d_l1_available"] is False

    cost = compute_spread_and_cost_audit(arrays, symbol="BTCUSDT")
    assert cost["by_l1_quality_status"]["STALE"]["n_obs"] == 0
    assert cost["by_l1_quality_status"]["MISSING"]["n_obs"] == 0
    assert cost["cost_breakdown"]["slippage_bps"]["classification"] == "UNKNOWN"
    assert cost["cost_breakdown"]["slippage_bps"]["value"] is None
    assert cost["cost_breakdown"]["spread_is_full_execution_cost"] is False

    ev = evaluate_front_x_horizons_and_robustness(
        arrays, symbol="BTCUSDT", period_label="unit_test", horizons=(1, 5, 15), n_boot=50
    )
    assert set(ev["horizons"].keys()) == {"M1", "M5", "M15"}
    assert "bh_fdr_q" in ev["horizons"]["M1"]
    assert "bonferroni_p" in ev["horizons"]["M1"]
    assert "weekdays_mon_fri" in ev["temporal_robustness"]
    assert "discontinuity_periods" in ev["temporal_robustness"]

    q = benjamini_hochberg_adjust([0.01, 0.04, 0.50])
    assert q[0] <= q[1] <= q[2]
