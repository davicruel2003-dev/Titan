"""Produção: piso de 59% e veto do OnlineLossLearner no caminho do scanner."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from types import SimpleNamespace

from app.meta_labeling import evaluate_sniper_gate, select_sniper_expiry
from app.online_loss_learner import extract_causal_fingerprint
from app.auto_paper import AutoPaper
from app.scanner import Scanner
from app.store import Store
from tests.test_sniper_mode import _choppy_bars, _trending_bars


def _meta():
    return {
        "meta_decision": "ENTER",
        "meta_label_score": 0.80,
        "mtf_confluence": {
            "tfs_used": ["1m", "5m", "15m"],
            "mtf_by_tf": {"1m": 1.0, "5m": 1.0, "15m": 1.0},
            "mtf_aligned_count": 3,
            "mtf_n_conflict": 0,
        },
        "regime_details": {"regime_veto": False},
        "volatility_filter": {"stretched": False},
        "impulse_timing": {"stage": "FRESH_IMPULSE"},
    }


def _cert(wr: float, exp: float = 0.20):
    return {
        "selected_expiry": "15m",
        "selected_cert_lock": {
            "certified_positive": True,
            "backtest_expectancy": exp,
            "backtest_win_rate": wr,
        },
        "candidates": {},
    }


def _gate(**kwargs):
    return evaluate_sniper_gate(
        symbol="XRPUSDT",
        direction="VENDA",
        frames_by_tf={},
        probs={"15m": 0.18},
        consensus=0.82,
        meta_gate=_meta(),
        is_top_asset=True,
        **kwargs,
    )


def test_floor_and_learner_combinations():
    ok = _gate(sniper_expiry_eval=_cert(0.72), online_loss_vetoed=False, online_loss_consulted=True)
    assert ok["sniper_decision"] == "ENTER"
    assert ok["families_dropped"] == []
    assert "skip_after_previous_loss" not in ok["families_kept"]
    assert "candle_rejection_wick" not in ok["families_dropped"]

    vetoed = _gate(sniper_expiry_eval=_cert(0.72), online_loss_vetoed=True, online_loss_consulted=True)
    assert vetoed["sniper_decision"] == "VETO"
    assert "OnlineLossLearner" in vetoed["reason"]

    low = _gate(sniper_expiry_eval=_cert(0.55), online_loss_vetoed=False, online_loss_consulted=True)
    assert low["sniper_decision"] == "VETO"
    assert "BELOW_59_PCT_FLOOR" in low["reason"]

    low_and_veto = _gate(sniper_expiry_eval=_cert(0.55), online_loss_vetoed=True, online_loss_consulted=True)
    assert low_and_veto["sniper_decision"] == "VETO"
    assert "BELOW_59_PCT_FLOOR" in low_and_veto["reason"]

    missing = _gate(sniper_expiry_eval=_cert(0.72), online_loss_consulted=False)
    assert missing["sniper_decision"] == "VETO"
    assert "indisponível" in missing["reason"]


def test_expiry_ranking_reads_backtest_win_rate():
    frames = {
        "1m": _trending_bars(120, step=0.10, step_ms=60_000),
        "5m": _trending_bars(120, step=0.20, step_ms=300_000),
        "15m": _trending_bars(120, step=0.30, step_ms=900_000),
        "30m": _choppy_bars(120, amp=0.30, step_ms=1_800_000),
    }
    sel = select_sniper_expiry(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf=frames,
        probs={"1m": 0.78, "5m": 0.79, "15m": 0.82, "30m": 0.55},
    )
    chosen = sel["selected_expiry"]
    assert chosen in ("5m", "15m", "30m")
    cand = sel["candidates"][chosen]
    assert cand["backtest_hit_rate"] is not None
    assert cand["backtest_hit_rate"] == cand["cert_lock"]["backtest_win_rate"]


def _seed_learner(db: Path, symbol: str, direction: str, veto: bool) -> None:
    conn = sqlite3.connect(db)
    conn.executescript(
        """
        CREATE TABLE shadow_loss_learner_weights (
            scope_key TEXT PRIMARY KEY,
            bias REAL NOT NULL,
            weights_json TEXT NOT NULL,
            losses_learned INTEGER NOT NULL DEFAULT 0,
            wins_learned INTEGER NOT NULL DEFAULT 0,
            vetoes_triggered INTEGER NOT NULL DEFAULT 0,
            updated_at_ms INTEGER NOT NULL
        );
        CREATE TABLE shadow_loss_pattern_stats (
            pattern_key TEXT PRIMARY KEY,
            alpha REAL NOT NULL,
            beta REAL NOT NULL,
            total_losses INTEGER NOT NULL DEFAULT 0,
            total_wins INTEGER NOT NULL DEFAULT 0,
            posterior_wr REAL NOT NULL,
            n_eff REAL NOT NULL,
            active_veto INTEGER NOT NULL DEFAULT 0,
            updated_at_ms INTEGER NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO shadow_loss_learner_weights VALUES ('global_1m', 2.0, '[0,0,0,0,0,0]', 0, 30, 0, 1)"
    )
    if veto:
        conn.execute(
            "INSERT INTO shadow_loss_pattern_stats VALUES (?, 1, 9, 9, 1, 0.20, 12, 1, 1)",
            (f"{symbol}|{direction}",),
        )
    conn.commit()
    conn.close()


def _item(frames, wr=0.72):
    return {
        "symbol": "XRPUSDT",
        "probs": {"1m": 0.20, "5m": 0.18, "15m": 0.18, "30m": 0.20},
        "threshold": 0.5,
        "price": 1.0,
        "fresh": True,
        "live_candle_ok": True,
        "entry_time_ms": 1798217100000,
        "live_candle_source": "TEST",
        "paused": None,
        "has_open": False,
        "market_closed": False,
        "trades": [],
        "rank_prob": 0.8,
        "confidence": 0.7,
        "ev": 0.2,
        "decision": {
            "verdict": "VENDA",
            "reason": "teste",
            "expiry": "15m",
            "consensus": 0.82,
            "votes": [],
            "agreeing": 3,
            "trace": {"expectancy": 0.2, "stages": []},
            "pause": {},
        },
        "meta_gate": _meta(),
        "cert_lock": {"certified_positive": True},
        "frames_by_tf": {"1m": frames, "5m": frames, "15m": frames, "30m": frames},
        "sniper_expiry_eval": _cert(wr),
    }


def _finalize(tmp_path, *, veto: bool, wr: float, seed: bool = True):
    store = Store(tmp_path / "titan.sqlite")
    db = Path(store.path).parent / "shadow_learning.db"
    if seed:
        _seed_learner(db, "XRPUSDT", "PUT", veto)
    hub = SimpleNamespace(store=store, auto=AutoPaper(store))
    frames = _trending_bars(80, step=0.05, step_ms=60_000)
    row = Scanner()._finalize_one(hub, _item(frames, wr), 1798217100000, False, is_sniper=True, is_top_asset=True)
    return row["sniper_gate"]


def test_production_scanner_wires_learner_and_floor(tmp_path, monkeypatch):
    monkeypatch.delenv("TITAN_SHADOW_DB", raising=False)
    passed = _finalize(tmp_path / "ok", veto=False, wr=0.72)
    assert passed["online_loss_consult"]["consulted"] is True
    assert passed["online_loss_consult"]["vetoed"] is False
    assert passed["sniper_decision"] == "ENTER"

    blocked = _finalize(tmp_path / "veto", veto=True, wr=0.72)
    # Learner desligado: o veto antigo não bloqueia o Sniper.
    assert blocked["online_loss_consult"]["consulted"] is True
    assert blocked["online_loss_consult"]["vetoed"] is False
    assert blocked["sniper_decision"] == "ENTER"

    low = _finalize(tmp_path / "low", veto=False, wr=0.55)
    assert low["sniper_decision"] == "VETO"
    assert "BELOW_59_PCT_FLOOR" in low["reason"]

    low_veto = _finalize(tmp_path / "lowveto", veto=True, wr=0.55)
    assert low_veto["sniper_decision"] == "VETO"
    assert "BELOW_59_PCT_FLOOR" in low_veto["reason"]

    missing = _finalize(tmp_path / "missing", veto=False, wr=0.72, seed=False)
    # Desligado não é tratado como indisponível.
    assert missing["online_loss_consult"]["consulted"] is True
    assert missing["online_loss_consult"]["vetoed"] is False
    assert missing["sniper_decision"] == "ENTER"
