"""Testes da Conclusao Tecnica Final do TITAN VISION AI (Fases 1-10).

Cobre:
- Fase 1: Integridade de imports relativos em todos os modulos de backend/app.
- Fase 2: Persistencia SQLite WAL, insercao fora de ordem, duplicidade, conflito OHLCV,
          recuperacao apos reinicio, backup_to() e agregacao M1->M5/M15/M30/H1.
- Fase 3: Todas as 10 verificacoes do Candle Quality Gate + fail-closed AGUARDAR.
- Fase 4: Auditoria causal, anti-leakage e fail-closed dos 13 motores + baseline minimalista.
- Fases 6-7: Qualificacao externa, XGlobal UNQUALIFIED, 0/8 docs, BLOCKED_AGUARDAR.
- Fase 9: Integridade estatica, responsividade, CHART_TF (1m..1h) e seguranca do frontend.
- Fase 10: Travas absolutas e SHA-256 dos arquivos protegidos do repositorio.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pytest

from app.broker_evidence_manifest import (
    audit_union_obs_settlement_sync,
    build_current_xglobal_manifest,
    verify_minimal_frozen_baseline_profile,
)
from app.candle_quality_gate import (
    evaluate_candle_quality_gate,
    validate_mtf_consistency,
    verify_expiration_sync,
)
from app.candles import Candle, aggregate, check_integrity
from app.causal_edge_features import compute_causal_edge_features
from app.engine_pipeline import audit_14_engine_graph, evaluate_integrated_engines
from app.evidence_acquisition_protocol import integrate_document_protocol_with_evidence_gate
from app.prospective_validation_protocol import validate_prospective_readiness
from app.provider_qualification_matrix import build_default_provider_matrix
from app.safety import LIVE_EXECUTION, MARTINGALE, REAL_ORDERS, SYNTHETIC_DATA
from app.store import Store

REPO_ROOT = Path(__file__).resolve().parents[2]
UNION_OBS_PATH = Path("/workspace/gb70-audit/union_obs.json")


def _make_clean_m1_series(count: int = 60, *, symbol: str = "BTCUSDT.OTC") -> list[Candle]:
    base_ts = 1_765_000_800_000 - (1_765_000_800_000 % 3_600_000)
    out: list[Candle] = []
    for i in range(count):
        ts = base_ts + i * 60_000
        price = 100.0 + i * 0.05
        c = Candle(
            symbol=symbol,
            interval="1m",
            open_time_ms=ts,
            open=price,
            high=price + 0.4,
            low=price - 0.3,
            close=price + 0.1,
            volume=15.0 + i,
            source="LIVE_WS",
            received_at_ms=ts + 60_200,
        )
        out.append(check_integrity(c, now_ms=ts + 60_200))
    return out


# =====================================================================
# FASE 1 — INTEGRIDADE DE IMPORTS DO REPOSITORIO
# =====================================================================


def test_phase1_all_backend_app_modules_import_as_package() -> None:
    app_dir = REPO_ROOT / "backend" / "app"
    py_files = sorted(p for p in app_dir.glob("*.py") if p.name != "__init__.py")
    assert len(py_files) >= 75
    for p in py_files:
        mod = importlib.import_module(f"app.{p.stem}")
        assert mod is not None


# =====================================================================
# FASE 2 — PERSISTENCIA, RECONEXAO/FORA DE ORDEM E RECUPERACAO
# =====================================================================


def test_phase2_persistence_out_of_order_conflict_backup_and_restart(tmp_path: Path) -> None:
    db_path = tmp_path / "titan_phase2.db"
    bak_path = tmp_path / "titan_phase2_bak.db"
    series = _make_clean_m1_series(60)

    store = Store(db_path)
    # Insercao fora de ordem (reversa)
    inserted = sum(1 for c in reversed(series) if store.insert_candle(c))
    assert inserted == 60
    # Duplicidade identica rejeitada
    assert store.insert_candle(series[0]) is False
    # Conflito OHLCV rejeitado e auditado sem sobrescrever
    conflict = Candle(
        symbol=series[0].symbol,
        interval="1m",
        open_time_ms=series[0].open_time_ms,
        open=series[0].open,
        high=series[0].high + 5.0,
        low=series[0].low,
        close=series[0].close + 2.0,
        volume=series[0].volume,
        source="REST_HISTORICAL",
        received_at_ms=series[0].received_at_ms + 1000,
    )
    assert store.insert_candle(conflict) is False
    audits = store.recent_audit(kind="candle_content_conflict", limit=10)
    assert len(audits) == 1

    bak_info = store.backup_to(bak_path)
    assert bak_path.exists() and bak_path.stat().st_size > 0
    assert Path(bak_info["path"]).name == "titan_phase2_bak.db"
    store.close()

    # Simula reinicio do backend: reabre o banco e verifica continuidade + MTF
    reopened = Store(db_path)
    rows = reopened.recent_candles("BTCUSDT.OTC", "1m", 100)
    reopened.close()
    assert len(rows) == 60
    ts_list = [int(r["open_time_ms"]) for r in rows]
    assert ts_list == sorted(ts_list)
    rec_candles = [
        Candle(
            symbol=r["symbol"],
            interval=r["interval"],
            open_time_ms=int(r["open_time_ms"]),
            open=float(r["open"]),
            high=float(r["high"]),
            low=float(r["low"]),
            close=float(r["close"]),
            volume=float(r["volume"]),
            source=r["source"],
            received_at_ms=int(r["received_at_ms"]),
            complete=bool(r["complete"]),
            integrity_ok=bool(r["integrity_ok"]),
        )
        for r in rows
    ]
    assert len(aggregate(rec_candles, "5m")) == 12
    assert len(aggregate(rec_candles, "15m")) == 4
    assert len(aggregate(rec_candles, "30m")) == 2
    assert len(aggregate(rec_candles, "1h")) == 1


# =====================================================================
# FASE 3 — GATE DE QUALIDADE DE CANDLES (10 VERIFICACOES)
# =====================================================================


def test_phase3_clean_60_m1_passes_all_10_checks_and_mtf() -> None:
    series = _make_clean_m1_series(60)
    last = series[-1]
    close_ms = last.open_time_ms + 60_000
    rep = evaluate_candle_quality_gate(
        series,
        symbol="BTCUSDT.OTC",
        interval="1m",
        min_bars=30,
        now_ms=close_ms + 200,
        horizon=1,
        decided_at_ms=close_ms + 100,
        due_at_ms=close_ms + 60_000,
        check_mtf=True,
    )
    assert rep.allowed is True
    assert rep.decision == "ALLOW_EVALUATION"
    assert all(rep.checks.values())
    assert rep.metrics["mtf"]["all_consistent"] is True
    assert rep.metrics["mtf"]["timeframes"]["5m"]["bars"] == 12
    assert rep.metrics["mtf"]["timeframes"]["15m"]["bars"] == 4
    assert rep.metrics["mtf"]["timeframes"]["30m"]["bars"] == 2
    assert rep.metrics["mtf"]["timeframes"]["1h"]["bars"] == 1


def test_phase3_blocks_non_monotonic_duplicate_gap_and_incomplete() -> None:
    series = _make_clean_m1_series(35)

    # 1. Non-monotonic
    bad_order = list(series)
    bad_order[10], bad_order[11] = bad_order[11], bad_order[10]
    r_mono = evaluate_candle_quality_gate(bad_order, symbol="BTCUSDT.OTC", interval="1m")
    assert r_mono.decision == "AGUARDAR"
    assert "NON_MONOTONIC_SEQUENCE" in r_mono.reasons

    # 2. Incomplete candle
    bad_inc = list(series)
    bad_inc[-1] = Candle(
        symbol=series[-1].symbol,
        interval="1m",
        open_time_ms=series[-1].open_time_ms,
        open=100.0, high=101.0, low=99.0, close=100.5, volume=10.0,
        source="LIVE_WS", received_at_ms=series[-1].open_time_ms + 30_000,
        complete=False, integrity_ok=True,
    )
    r_inc = evaluate_candle_quality_gate(bad_inc, symbol="BTCUSDT.OTC", interval="1m")
    assert r_inc.decision == "AGUARDAR"
    assert "INCOMPLETE_CANDLE" in r_inc.reasons

    # 3. Duplicate
    bad_dup = list(series)
    bad_dup.insert(5, series[5])
    r_dup = evaluate_candle_quality_gate(bad_dup, symbol="BTCUSDT.OTC", interval="1m")
    assert r_dup.decision == "AGUARDAR"
    assert "DUPLICATE_TIMESTAMP" in r_dup.reasons

    # 4. Gap
    bad_gap = series[:10] + series[11:]
    r_gap = evaluate_candle_quality_gate(bad_gap, symbol="BTCUSDT.OTC", interval="1m")
    assert r_gap.decision == "AGUARDAR"
    assert "TEMPORAL_GAP" in r_gap.reasons


def test_phase3_blocks_late_bad_provenance_bad_ohlcv_expiry_and_short() -> None:
    series = _make_clean_m1_series(35)
    last = series[-1]
    close_ms = last.open_time_ms + 60_000

    # 5. Late data
    r_late = evaluate_candle_quality_gate(
        series, symbol="BTCUSDT.OTC", interval="1m", now_ms=close_ms + 25_000, max_delay_ms=10_000
    )
    assert r_late.decision == "AGUARDAR"
    assert "LATE_CANDLE_DATA" in r_late.reasons

    # 6. Bad provenance
    bad_prov = list(series)
    bad_prov[0] = Candle(
        symbol="BTCUSDT.OTC", interval="1m", open_time_ms=series[0].open_time_ms,
        open=100.0, high=101.0, low=99.0, close=100.5, volume=10.0,
        source="UNKNOWN_EXTERNAL", received_at_ms=series[0].received_at_ms,
    )
    r_prov = evaluate_candle_quality_gate(bad_prov, symbol="BTCUSDT.OTC", interval="1m")
    assert r_prov.decision == "AGUARDAR"
    assert "MISSING_OR_INVALID_PROVENANCE" in r_prov.reasons

    # 7. Bad OHLCV (high < close)
    bad_ohlc = list(series)
    bad_ohlc[2] = Candle(
        symbol="BTCUSDT.OTC", interval="1m", open_time_ms=series[2].open_time_ms,
        open=100.0, high=99.0, low=98.0, close=101.0, volume=10.0,
        source="LIVE_WS", received_at_ms=series[2].received_at_ms,
    )
    r_ohlc = evaluate_candle_quality_gate(bad_ohlc, symbol="BTCUSDT.OTC", interval="1m")
    assert r_ohlc.decision == "AGUARDAR"
    assert "INVALID_OHLCV" in r_ohlc.reasons

    # 9. Expiration sync mismatch (mid-candle entry +22s)
    ok_exp, _ = verify_expiration_sync(last, horizon=1, decided_at_ms=close_ms + 22_000, due_at_ms=close_ms + 60_000)
    assert ok_exp is False
    r_exp = evaluate_candle_quality_gate(
        series, symbol="BTCUSDT.OTC", interval="1m", decided_at_ms=close_ms + 22_000, due_at_ms=close_ms + 60_000
    )
    assert r_exp.decision == "AGUARDAR"
    assert "EXPIRATION_SYNC_MISMATCH" in r_exp.reasons

    # 10. Insufficient candles
    r_short = evaluate_candle_quality_gate(series[:5], symbol="BTCUSDT.OTC", interval="1m", min_bars=30)
    assert r_short.decision == "AGUARDAR"
    assert "INSUFFICIENT_CANDLES" in r_short.reasons


def test_phase3_mtf_consistency_helper() -> None:
    series = _make_clean_m1_series(60)
    res = validate_mtf_consistency(series)
    assert res["all_consistent"] is True
    assert set(res["timeframes"].keys()) == {"5m", "15m", "30m", "1h"}


# =====================================================================
# FASE 4 — AUDITORIA DOS 13 MOTORES, ANTI-LEAKAGE E BASELINE MINIMALISTA
# =====================================================================


def test_phase4_engines_graph_causal_anti_leakage_and_fail_closed() -> None:
    graph = audit_14_engine_graph()
    assert graph["total_engines"] == 14
    assert all(v["causal"] is True for v in graph["runtime_map"].values())

    # Causal perturbation test (+25% on last 40 bars)
    n = 260
    base_ts = 1_765_000_800_000
    t = np.array([base_ts + i * 60_000 for i in range(n)], dtype=np.int64)
    rng = np.random.default_rng(42)
    rets = rng.normal(0.0, 0.001, size=n)
    c = 100.0 * np.exp(np.cumsum(rets))
    o = np.roll(c, 1); o[0] = 100.0
    h = np.maximum(o, c) * 1.001
    l = np.minimum(o, c) * 0.999

    f1 = compute_causal_edge_features(t, o, h, l, c)
    o2, h2, l2, c2 = o.copy(), h.copy(), l.copy(), c.copy()
    o2[-40:] *= 1.25; h2[-40:] *= 1.25; l2[-40:] *= 1.25; c2[-40:] *= 1.25
    f2 = compute_causal_edge_features(t, o2, h2, l2, c2)

    x1 = np.asarray(f1["X"], dtype=float)[:-40]
    x2 = np.asarray(f2["X"], dtype=float)[:-40]
    mask = np.isfinite(x1) & np.isfinite(x2)
    assert np.any(mask)
    assert float(np.max(np.abs(x1[mask] - x2[mask]))) == 0.0

    # Incomplete candle fail-closed
    res_inc = evaluate_integrated_engines(
        timeframe="1m", open_time_ms=t, open_=o, high=h, low=l, close=c,
        ai_prob_up=0.65, candle_complete=False,
    )
    assert res_inc["allow"] is False and res_inc["decision"] == "AGUARDAR"

    # Baseline minimalista preservado
    profile = verify_minimal_frozen_baseline_profile()
    assert profile["passed"] is True


# =====================================================================
# FASES 6 & 7 — QUALIFICACAO EXTERNA, XGLOBAL E GATE DE EVIDENCIAS
# =====================================================================


def test_phase6_7_external_qualification_and_prospective_readiness_blocked() -> None:
    matrix = build_default_provider_matrix().evaluate()
    assert matrix["qualified_providers"] == []
    readiness = validate_prospective_readiness()
    assert readiness["status"] == "NOT_READY_BLOCKED_AGUARDAR"


@pytest.mark.skipif(not UNION_OBS_PATH.exists(), reason="Local union_obs.json not present on remote CI runner")
def test_phase7_local_union_obs_remains_blocked_aguardar() -> None:
    raw = json.loads(UNION_OBS_PATH.read_text(encoding="utf-8"))
    rows = raw if isinstance(raw, list) else raw.get("observations", raw.get("rows", []))
    assert len(rows) == 51
    manifest = build_current_xglobal_manifest(rows, provenance_sha256_valid=True, holdout_frozen_intact=True)
    sync_rep = audit_union_obs_settlement_sync(rows)
    gate_int = integrate_document_protocol_with_evidence_gate(manifest, received=[])
    assert sync_rep["n_records"] == 51
    assert gate_int["status"] == "BLOCKED_AGUARDAR"
    assert gate_int["decision"] == "AGUARDAR"


# =====================================================================
# FASE 9 & 10 — FRONTEND, TRAVAS DE SEGURANCA E SHA-256 PROTEGIDOS
# =====================================================================


def test_phase9_frontend_responsive_chart_tf_and_security() -> None:
    idx = (REPO_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    app_js = (REPO_ROOT / "frontend" / "app.js").read_text(encoding="utf-8")
    sw_js = (REPO_ROOT / "frontend" / "sw.js").read_text(encoding="utf-8")

    assert "viewport-fit=cover" in idx
    assert 'manifest.webmanifest' in idx
    for tf in ('"1m"', '"5m"', '"15m"', '"30m"', '"1h"'):
        assert tf in app_js
    assert "AGUARDAR" in app_js
    assert "setTimeout(connectStream" in app_js
    # Feed externo removido: connectPriceFeed não abre WebSocket nem agenda reconexão alternativa.
    price_feed_fn = app_js.split("function connectPriceFeed", 1)[1].split("\nfunction ", 1)[0]
    assert "new WebSocket" not in price_feed_fn
    assert "setTimeout" not in price_feed_fn
    assert "mybrokerdev.com" not in app_js and "XGLOBAL_WS" not in app_js
    assert app_js.count("new WebSocket(") == 1 and "new WebSocket(streamUrl())" in app_js
    assert "window.location.host" in app_js.split("function streamUrl", 1)[1].split("\n}", 1)[0]
    assert "/api/" in sw_js and "/ws" in sw_js

    for forbidden in ("TITAN_APP_PASSWORD", "DATABASE_URL", "postgres://", "hf_"):
        assert forbidden not in app_js

    if shutil.which("node"):
        for js_file in ("frontend/app.js", "frontend/sw.js"):
            proc = subprocess.run(["node", "--check", str(REPO_ROOT / js_file)], capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr


def test_phase10_guardrails_and_protected_repo_sha256() -> None:
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert SYNTHETIC_DATA == "PROHIBITED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"

    expected = {
        "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
        "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
        "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    }
    for rel, exp_hash in expected.items():
        actual = hashlib.sha256((REPO_ROOT / rel).read_bytes()).hexdigest()
        assert actual == exp_hash, f"Protected file modified: {rel}"
