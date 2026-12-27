"""Testes da Frente Y — Cobertura L1 90d, Reconciliação, Checkpoint, Integridade e Causalidade.

Cobre todos os 17 cenários obrigatórios da Seção 10 do Prompt Master da Frente Y.
"""

from __future__ import annotations

import datetime as dt
import io
import json
import zipfile
from pathlib import Path

import numpy as np
import pytest

from app.front_h_microstructure_orderflow import (
    DATA_CLASS_ORDER_BOOK,
    DATA_PROVENANCE_REAL_PUBLIC,
    MARKET_CRYPTO_FUTURES,
    validate_market_isolation,
)
from app.front_t_incremental_predictive_audit import DEV_CUTOFF_MS
from app.front_w_bookticker_integrity import (
    DEFAULT_BAR_STEP_MS,
    aggregate_bookticker_events_to_bars,
    sha256_file,
)
from app.front_x_bookticker_coverage_audit import (
    benjamini_hochberg_adjust,
    evaluate_front_x_horizons_and_robustness,
    verify_front_x_causality,
)
from app.front_y_full_90d_bookticker_audit import (
    FRONT_Y_DOMAIN,
    FRONT_Y_LOCK_STATE,
    PARSER_VERSION_CANONICAL,
    PROHIBITED_EXTRAPOLATION_DOMAINS,
    VALID_MANIFEST_STATES,
    build_coverage_matrix_90d,
    check_disk_safety_guard,
    compute_spread_by_weekday_weekend,
    estimate_ingestion_resources,
    evaluate_seven_mandatory_questions,
    ingest_single_asset_day_front_y,
    load_manifest,
    reconcile_inventory_and_artifacts,
    run_front_y_causality_suite,
    save_manifest_atomic,
    transition_manifest_record,
)


def _make_90d_inventory_270() -> list[dict]:
    start = dt.date(2024, 1, 1)
    records = []
    for sym in ("BTCUSDT", "ETHUSDT", "SOLUSDT"):
        for d_off in range(90):
            day = (start + dt.timedelta(days=d_off)).strftime("%Y-%m-%d")
            fname = f"{sym}-bookTicker-{day}.zip"
            records.append(
                {
                    "symbol": sym,
                    "date": day,
                    "filename": fname,
                    "url": f"https://example.invalid/{fname}",
                    "content_length": 1000,
                    "official_sha256": None,
                }
            )
    return records


def _make_bookticker_zip(
    path: Path,
    member_name: str,
    rows: list[list[object]],
) -> Path:
    buf = io.StringIO()
    buf.write("update_id,best_bid_price,best_bid_qty,best_ask_price,best_ask_qty,transaction_time,event_time\n")
    for r in rows:
        buf.write(",".join(str(x) for x in r) + "\n")
    with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(member_name, buf.getvalue().encode("utf-8"))
    return path


def _make_bars_for_day(day: str, n_bars: int = 10) -> tuple[np.ndarray, np.ndarray]:
    t0 = int(dt.datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp() * 1000)
    open_ts = np.arange(n_bars, dtype=np.int64) * DEFAULT_BAR_STEP_MS + t0
    close_ts = open_ts + DEFAULT_BAR_STEP_MS - 1
    return open_ts, close_ts


# 1, 2, 3: Inventário 270, reconciliação dos 99 anteriores e identificação dos 171 pendentes
def test_inventory_270_reconcile_99_and_identify_171_pending(tmp_path: Path) -> None:
    inv = _make_90d_inventory_270()
    assert len(inv) == 270

    raw_dir = tmp_path / "raw"
    rec_dir = tmp_path / "rec"
    raw_dir.mkdir()
    rec_dir.mkdir()

    # Simular exatamente 99 ativo-dias já reconstruídos (42 BTC, 29 ETH, 28 SOL)
    counts = {"BTCUSDT": 42, "ETHUSDT": 29, "SOLUSDT": 28}
    seen = {"BTCUSDT": 0, "ETHUSDT": 0, "SOLUSDT": 0}
    for r in inv:
        sym = r["symbol"]
        if seen[sym] < counts[sym]:
            seen[sym] += 1
            raw_p = raw_dir / r["filename"]
            raw_p.write_bytes(b"x" * 1000)
            npz_p = rec_dir / f"{sym.lower()}_{r['date']}_v2.npz"
            js_p = rec_dir / f"{sym.lower()}_{r['date']}_v2.json"
            npz_p.write_bytes(b"npz")
            js_p.write_text(
                json.dumps(
                    {
                        "symbol": sym,
                        "date": r["date"],
                        "checksum_match": True,
                        "source_sha256": "abc123",
                        "summary": {
                            "schema_version": PARSER_VERSION_CANONICAL,
                            "raw_row_count": 100,
                            "bars_observed": 1440,
                            "bars_stale": 0,
                            "bars_missing": 0,
                            "bars_invalid": 0,
                            "output_sha256": "deadbeef",
                        },
                    }
                ),
                encoding="utf-8",
            )

    manifest = reconcile_inventory_and_artifacts(
        inv, raw_search_dirs=[raw_dir], reconstructed_search_dirs=[rec_dir]
    )
    rs = manifest["reconciliation_summary"]
    assert rs["total_inventoried"] == 270
    assert rs["already_reconstructed"] == 99
    assert rs["pending_reconstruction"] == 171
    assert rs["pending_download"] == 171
    assert rs["counts_by_state"]["RECONSTRUCTED"] == 99
    assert rs["counts_by_state"]["INVENTORIED"] == 171


# 4: Validação de checksum oficial
def test_official_checksum_validation_pass_and_fail(tmp_path: Path) -> None:
    day = "2024-01-15"
    open_ts, close_ts = _make_bars_for_day(day, n_bars=5)
    rows = [
        [1, 42000.0, 1.0, 42000.5, 1.0, int(open_ts[i]) + 1000, int(open_ts[i]) + 1005]
        for i in range(5)
    ]
    zpath = _make_bookticker_zip(
        tmp_path / "BTCUSDT-bookTicker-2024-01-15.zip",
        "BTCUSDT-bookTicker-2024-01-15.csv",
        rows,
    )
    good_sha = sha256_file(zpath)

    res = ingest_single_asset_day_front_y(
        zpath, symbol="BTCUSDT", date=day, open_ts=open_ts, close_ts=close_ts, expected_sha256=good_sha
    )
    assert res["checksum_match"] is True
    assert res["parser_version"] == PARSER_VERSION_CANONICAL

    with pytest.raises(ValueError, match="CHECKSUM_MISMATCH"):
        ingest_single_asset_day_front_y(
            zpath,
            symbol="BTCUSDT",
            date=day,
            open_ts=open_ts,
            close_ts=close_ts,
            expected_sha256="0" * 64,
        )


# 5 & 6: Checkpoint atômico e retomada limpa após interrupção
def test_atomic_checkpoint_and_resume_after_interruption(tmp_path: Path) -> None:
    inv = _make_90d_inventory_270()[:10]
    manifest = reconcile_inventory_and_artifacts(
        inv, raw_search_dirs=[tmp_path], reconstructed_search_dirs=[tmp_path]
    )
    # Simular progresso parcial + interrupção
    for rec in manifest["records"][:3]:
        transition_manifest_record(rec, "DOWNLOADED", reason="Downloaded")
        transition_manifest_record(rec, "CHECKSUM_VERIFIED", reason="SHA-256 OK")
        transition_manifest_record(rec, "PARSED", reason="Parsed v2")
        transition_manifest_record(rec, "RECONSTRUCTED", reason="Saved")

    m_path = tmp_path / "manifest_270d.json"
    save_manifest_atomic(manifest, m_path)
    loaded = load_manifest(m_path)

    done_ids = [r["id"] for r in loaded["records"] if r["state"] == "RECONSTRUCTED"]
    pending_ids = [r["id"] for r in loaded["records"] if r["state"] != "RECONSTRUCTED"]
    assert len(done_ids) == 3
    assert len(pending_ids) == 7
    assert [t["to_state"] for t in loaded["records"][0]["transitions"]] == [
        "INVENTORIED",
        "DOWNLOADED",
        "CHECKSUM_VERIFIED",
        "PARSED",
        "RECONSTRUCTED",
    ]
    assert set(VALID_MANIFEST_STATES) == {
        "INVENTORIED",
        "DOWNLOADED",
        "CHECKSUM_VERIFIED",
        "PARSED",
        "RECONSTRUCTED",
        "AUDITED",
        "FAILED",
        "DEFERRED",
    }


# 7 & 8: Arquivos corrompidos e arquivos duplicados
def test_corrupt_zip_rejected_and_duplicates_detected(tmp_path: Path) -> None:
    day = "2024-01-16"
    open_ts, close_ts = _make_bars_for_day(day, n_bars=4)
    corrupt = tmp_path / "BTCUSDT-bookTicker-2024-01-16.zip"
    corrupt.write_bytes(b"NOT_A_VALID_ZIP_FILE_CONTENT")

    with pytest.raises(ValueError, match="CORRUPT_ZIP"):
        ingest_single_asset_day_front_y(
            corrupt, symbol="BTCUSDT", date=day, open_ts=open_ts, close_ts=close_ts
        )

    # Duplicado em dois diretórios diferentes
    d1 = tmp_path / "d1"
    d2 = tmp_path / "d2"
    d1.mkdir()
    d2.mkdir()
    inv = _make_90d_inventory_270()[:1]
    fname = inv[0]["filename"]
    (d1 / fname).write_bytes(b"a" * 1000)
    (d2 / fname).write_bytes(b"a" * 1000)

    manifest = reconcile_inventory_and_artifacts(
        inv, raw_search_dirs=[d1, d2], reconstructed_search_dirs=[tmp_path]
    )
    assert len(manifest["reconciliation_summary"]["duplicates_detected"]) == 1


# 9, 10, 11, 12, 13, 14: Fora de ordem, futuros, ausência, stale, NaN preservado e determinismo
def test_out_of_order_future_missing_stale_nan_and_determinism(tmp_path: Path) -> None:
    day = "2024-01-17"
    open_ts, close_ts = _make_bars_for_day(day, n_bars=6)
    # Barra 0: vazia (MISSING)
    # Barra 1: 2 eventos fora de ordem + 1 duplicado exato
    # Barra 2: sem eventos -> STALE (há evento anterior na barra 1, mas > 60s depois vira STALE)
    # Barra 3: sem eventos -> STALE
    # Barra 4: evento válido + evento futuro (após close_ts[5]) rejeitado
    # Barra 5: evento válido
    rows = [
        [20, 42001.0, 1.0, 42002.0, 1.0, int(open_ts[1]) + 20_000, int(open_ts[1]) + 20_005],
        [10, 42000.0, 1.0, 42001.0, 1.0, int(open_ts[1]) + 10_000, int(open_ts[1]) + 10_005],
        [20, 42001.0, 1.0, 42002.0, 1.0, int(open_ts[1]) + 20_000, int(open_ts[1]) + 20_005],  # dup
        [30, 42010.0, 1.0, 42012.0, 1.0, int(open_ts[4]) + 5_000, int(open_ts[4]) + 5_005],
        [98, 49999.0, 1.0, 50000.0, 1.0, int(open_ts[4]) + 59_999, int(close_ts[4]) + 500],  # future ev_ts > close_ts[4]
        [99, 49999.0, 1.0, 50000.0, 1.0, int(close_ts[5]) + 120_000, int(close_ts[5]) + 120_005],  # out_of_window
        [40, 42020.0, 1.0, 42021.0, 1.0, int(open_ts[5]) + 5_000, int(open_ts[5]) + 5_005],
    ]
    zpath = _make_bookticker_zip(
        tmp_path / "BTCUSDT-bookTicker-2024-01-17.zip",
        "BTCUSDT-bookTicker-2024-01-17.csv",
        rows,
    )

    r1 = ingest_single_asset_day_front_y(
        zpath, symbol="BTCUSDT", date=day, open_ts=open_ts, close_ts=close_ts
    )
    r2 = ingest_single_asset_day_front_y(
        zpath, symbol="BTCUSDT", date=day, open_ts=open_ts, close_ts=close_ts
    )

    # Determinismo bit-a-bit
    assert r1["summary"]["output_sha256"] == r2["summary"]["output_sha256"]
    assert r1["summary"]["out_of_order_input_rows"] >= 1
    assert r1["summary"]["duplicate_exact_count"] == 1
    assert r1["summary"]["future_rejected_count"] == 1
    assert r1["summary"]["out_of_window_count"] == 1

    st = r1["arrays"]["book_quality_status"]
    assert st[0] == "MISSING"
    assert st[1] == "OBSERVED"
    assert st[2] == "STALE"
    assert st[3] == "STALE"
    assert st[4] == "OBSERVED"
    assert st[5] == "OBSERVED"

    # Preservação estrita de NaN (nunca zero nem carry-forward) em barras MISSING e STALE
    for idx in (0, 2, 3):
        for col in ("bid", "ask", "mid", "spread_abs", "spread_bps"):
            assert np.isnan(r1["arrays"][col][idx]), f"{col}[{idx}] must be NaN"
    # spread_abs válido nas barras OBSERVED
    assert pytest.approx(r1["arrays"]["spread_abs"][1], rel=1e-9) == 1.0
    assert pytest.approx(r1["arrays"]["spread_abs"][4], rel=1e-9) == 2.0


# 15 & 16: Integridade dos resultados, travas, guarda de disco e causalidade MAX_ABS_DIFF = 0.0
def test_integrity_locks_domain_and_causality_zero_diff(tmp_path: Path) -> None:
    assert FRONT_Y_LOCK_STATE["DECISION"] == "AGUARDAR"
    assert FRONT_Y_LOCK_STATE["REAL_ORDERS"] == 0
    assert FRONT_Y_LOCK_STATE["HOLDOUT"] == "FROZEN_AND_UNTOUCHED"
    assert FRONT_Y_LOCK_STATE["XGLOBAL_DEPENDENCY_ENABLED"] is False
    assert FRONT_Y_LOCK_STATE["predictive_influence_authorized"] is False
    assert FRONT_Y_DOMAIN == MARKET_CRYPTO_FUTURES

    for forbidden in PROHIBITED_EXTRAPOLATION_DOMAINS:
        with pytest.raises(ValueError):
            validate_market_isolation(
                forbidden, FRONT_Y_DOMAIN, DATA_CLASS_ORDER_BOOK, DATA_PROVENANCE_REAL_PUBLIC
            )

    # Guarda de disco (incoming absurdamente grande deve bloquear)
    ok_big, _ = check_disk_safety_guard(tmp_path, min_free_gb=5.0, incoming_bytes=10**15)
    assert ok_big is False

    # Causalidade com perturbação futura: MAX_ABS_DIFF == 0.0
    n = 300
    t0 = int(dt.datetime(2024, 1, 1, tzinfo=dt.timezone.utc).timestamp() * 1000)
    open_ts = np.arange(n, dtype=np.int64) * DEFAULT_BAR_STEP_MS + t0
    close_ts = open_ts + DEFAULT_BAR_STEP_MS - 1
    rng = np.random.default_rng(42)
    close = 42000.0 + np.cumsum(rng.normal(0.0, 5.0, size=n))
    rows = [
        [i + 1, float(close[i] - 0.5), 1.0, float(close[i] + 0.5), 1.0, int(open_ts[i]) + 1000, int(open_ts[i]) + 1005]
        for i in range(n)
    ]

    fx_caus = verify_front_x_causality(open_ts, close_ts, close, rows, split_bar=180, cutoff_ms=DEV_CUTOFF_MS)
    assert fx_caus["causal_ok"] is True
    assert fx_caus["max_abs_diff"] == 0.0

    agg = aggregate_bookticker_events_to_bars(open_ts, close_ts, rows, cutoff_ms=DEV_CUTOFF_MS)
    arrays = dict(agg["arrays"])
    arrays["open_ts"] = open_ts
    arrays["close"] = close
    fy_caus = run_front_y_causality_suite(arrays, perturbation_idx=180)
    assert fy_caus["all_passed"] is True
    assert fy_caus["max_abs_diff"] == 0.0


# 17: Reprodução das auditorias anteriores (matriz 90d×3 vs 182d, spread wk/we, 7 perguntas, BH/FDR)
def test_coverage_matrix_spread_wk_we_and_seven_questions(tmp_path: Path) -> None:
    inv = _make_90d_inventory_270()
    manifest = reconcile_inventory_and_artifacts(
        inv, raw_search_dirs=[tmp_path], reconstructed_search_dirs=[tmp_path]
    )
    est = estimate_ingestion_resources(manifest, workspace_path=tmp_path, workers=4)
    assert est["pending_asset_days"] == 270

    # Marcar os 270 como AUDITED para testar matriz completa
    for r in manifest["records"]:
        r["checksum_verified"] = True
        r["reconstructed_summary"] = {
            "bars_observed": 1439,
            "bars_stale": 1,
            "bars_missing": 0,
            "bars_invalid": 0,
        }
        transition_manifest_record(r, "AUDITED", reason="Audited in test")

    mat = build_coverage_matrix_90d(manifest, klines_total_days=182)
    assert mat["goal_270_270_achieved"] is True
    assert mat["total_asset_days_audited"] == 270
    assert mat["per_symbol"]["BTCUSDT"]["klines_m1_available_days_front_w"] == 182
    assert mat["per_symbol"]["BTCUSDT"]["full_182d_l1_available"] is False
    assert mat["totals"]["bars_observed"] == 270 * 1439
    assert mat["totals"]["bars_stale"] == 270

    # Spread dias úteis vs fins de semana (2024-01-05 sexta + 2024-01-06 sábado)
    t_fri = int(dt.datetime(2024, 1, 5, 12, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
    t_sat = int(dt.datetime(2024, 1, 6, 12, 0, tzinfo=dt.timezone.utc).timestamp() * 1000)
    arr_wk = {
        "open_ts": np.array([t_fri, t_fri + 60_000, t_sat, t_sat + 60_000], dtype=np.int64),
        "spread_bps": np.array([0.02, 0.04, 0.06, 0.08], dtype=np.float64),
        "book_quality_status": np.array(["OBSERVED", "OBSERVED", "OBSERVED", "OBSERVED"]),
    }
    wk_we = compute_spread_by_weekday_weekend(arr_wk)
    assert wk_we["weekdays_mon_fri"]["n_obs"] == 2
    assert wk_we["weekends_sat_sun"]["n_obs"] == 2

    # 7 perguntas obrigatórias + BH/FDR
    fdr = benjamini_hochberg_adjust([0.9, 0.8, 0.95])
    assert all(q >= 0.8 for q in fdr)
    fake_table = [
        {"ev_net_bps": -8.1, "positive_edge_lcb95": False, "significant_global_fdr_05": False, "bonferroni_global_p": 1.0}
    ]
    fake_hr = {"BTCUSDT": {"horizons": {"M5": {"purged_walk_forward": {"n_folds": 5, "positive_folds": 0}}}}}
    q7 = evaluate_seven_mandatory_questions(fake_table, fake_hr, total_reconstructed_days=270)
    assert q7["q1_expansion_altered_prior_conclusions"]["answer"] == "NAO"
    assert q7["q2_any_hypothesis_ev_lcb_95_positive"]["answer"] is False
    assert q7["q3_any_hypothesis_survives_bh_fdr_and_bonferroni"]["answer"] is False
    assert q7["q6_economically_positive_after_observable_costs"]["answer"] is False
    assert q7["q7_conclusions_still_limited_by_unknown_costs"]["answer"] is True
