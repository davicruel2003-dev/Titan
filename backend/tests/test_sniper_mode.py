"""Testes dedicados do Modo SNIPER (1 ativo #1, prazo autônomo 5m/15m/30m, MTF 3/3, 1 loss pausa)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from fastapi.testclient import TestClient

from app.auto_paper import (
    AutoPaper,
    PORTFOLIO_MODE_SNIPER,
    SNIPER_EXPIRIES,
    max_assets_for_mode,
)
from app.filter_monitor import build_filter_monitor_report, record_filter_observation
import base64
import os
from app.main import build_app
from app.meta_labeling import (
    evaluate_sniper_gate,
    select_sniper_expiry,
)
from app.scanner import PAUSE_MS, SNIPER_PAUSE_LOSSES, pause_until
from app.store import Store


@dataclass
class _Bar:
    open_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float = 100.0


def _trending_bars(n: int = 120, start: float = 100.0, step: float = 0.08, step_ms: int = 60_000) -> list[_Bar]:
    """Velas causais com tendência limpa de alta (gera expectativa positiva no backtest causal)."""
    bars: list[_Bar] = []
    px = start
    t = 1_700_000_000_000
    for i in range(n):
        # Pequena oscilação saudável para não ficar constante, mas forte viés de alta
        delta = step * (1.35 if i % 4 != 0 else -0.35)
        o = px
        c = px + delta
        h = max(o, c) + abs(step) * 0.25
        l = min(o, c) - abs(step) * 0.20
        bars.append(_Bar(t + i * step_ms, o, h, l, c, 120.0))
        px = c
    return bars


def _choppy_bars(n: int = 120, start: float = 100.0, amp: float = 0.15, step_ms: int = 60_000) -> list[_Bar]:
    """Velas alternando sobe/desce (expectativa negativa/chop)."""
    bars: list[_Bar] = []
    px = start
    t = 1_700_000_000_000
    for i in range(n):
        delta = amp if i % 2 == 0 else -amp
        o = px
        c = px + delta
        h = max(o, c) + amp * 0.4
        l = min(o, c) - amp * 0.4
        bars.append(_Bar(t + i * step_ms, o, h, l, c, 100.0))
        px = c
    return bars


def test_api_auto_switch_to_sniper_mode(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", "testpass123")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    token = base64.b64encode(b"titan:testpass123").decode()
    headers = {"Authorization": f"Basic {token}"}
    app = build_app(Store(tmp_path / "titan.sqlite"))
    with TestClient(app) as client:
        res = client.post("/api/auto", json={"portfolio_mode": "SNIPER"}, headers=headers)
        assert res.status_code == 200
        body = res.json()
        assert body["portfolio_mode"] == PORTFOLIO_MODE_SNIPER
        assert body["max_assets_allowed"] == 1
        assert body["enabled"] is False
        assert body["real_orders"] == 0
        assert body["martingale"] == "1.0x_HARD_BLOCKED"
        assert body["sniper_expiries"] == ["5m", "15m", "30m"]
        assert "SNIPER" in body["portfolio_mode_label"]
        # Persiste no GET /api/auto
        got = client.get("/api/auto", headers=headers).json()
        assert got["portfolio_mode"] == "SNIPER"
        assert got["max_assets_allowed"] == 1
    assert max_assets_for_mode("SNIPER", 500.0) == 1
    assert max_assets_for_mode("SNIPER", 0.0) == 0


def test_sniper_autonomous_expiry_selects_best_among_5m_15m_30m_never_1m():
    # 5m é choppy (expectativa negativa), 15m tem tendência muito forte, 30m é choppy
    frames_by_tf = {
        "1m": _trending_bars(120, step=0.12, step_ms=60_000),
        "5m": _choppy_bars(120, amp=0.25, step_ms=300_000),
        "15m": _trending_bars(120, step=0.30, step_ms=900_000),
        "30m": _choppy_bars(120, amp=0.30, step_ms=1_800_000),
    }
    probs = {"1m": 0.90, "5m": 0.52, "15m": 0.80, "30m": 0.51}
    sel = select_sniper_expiry(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf=frames_by_tf,
        probs=probs,
    )
    assert sel["selected_expiry"] in SNIPER_EXPIRIES
    assert sel["selected_expiry"] == "15m"
    assert sel["selected_expiry"] != "1m"
    assert sel["selected_cert_lock"]["certified_positive"] is True

    # Quando nenhum dos 3 horizontes (5m/15m/30m) tem expectativa positiva, aguarda sem pressa
    all_chop = {
        "1m": _trending_bars(120, step=0.12, step_ms=60_000),
        "5m": _choppy_bars(120, amp=0.25, step_ms=300_000),
        "15m": _choppy_bars(120, amp=0.25, step_ms=900_000),
        "30m": _choppy_bars(120, amp=0.25, step_ms=1_800_000),
    }
    sel_wait = select_sniper_expiry(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf=all_chop,
        probs=probs,
    )
    assert sel_wait["selected_expiry"] is None
    assert "SNIPER_WAIT" in sel_wait["reason"]


def test_sniper_gate_vetoes_non_surgical_setups_and_approves_perfect_shot():
    frames_by_tf = {
        "1m": _trending_bars(120, step=0.10, step_ms=60_000),
        "5m": _trending_bars(120, step=0.20, step_ms=300_000),
        "15m": _trending_bars(120, step=0.30, step_ms=900_000),
        "30m": _choppy_bars(120, amp=0.30, step_ms=1_800_000),
    }
    probs = {"1m": 0.78, "5m": 0.79, "15m": 0.82, "30m": 0.55}
    exp_eval = select_sniper_expiry(symbol="BTCUSDT.OTC", direction="COMPRA", frames_by_tf=frames_by_tf, probs=probs)
    assert exp_eval["selected_expiry"] in SNIPER_EXPIRIES

    good_meta = {
        "meta_decision": "ENTER",
        "meta_label_score": 0.76,
        "mtf_confluence": {"tfs_used": ["1m", "5m", "15m"], "mtf_by_tf": {"1m": 1.0, "5m": 1.0, "15m": 1.0}, "mtf_aligned_count": 3, "mtf_n_conflict": 0, "mtf_score": 1.0, "mtf_state": "ALIGNED"},
        "regime_details": {"regime_veto": False, "regime_state": "TREND"},
        "volatility_filter": {"stretched": False},
        "impulse_timing": {"stage": "FRESH_IMPULSE", "dynamic_weight": 1.15},
    }

    # 1. Setup perfeito -> ENTER em prazo 5m/15m/30m
    ok = evaluate_sniper_gate(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf=frames_by_tf,
        probs=probs,
        consensus=0.80,
        meta_gate=good_meta,
        sniper_expiry_eval=exp_eval,
        is_top_asset=True,
    )
    assert ok["sniper_decision"] == "ENTER"
    assert ok["selected_expiry"] in SNIPER_EXPIRIES

    # 2. Alinhamento MTF < 3/3 -> VETO
    bad_mtf = dict(good_meta, mtf_confluence={"tfs_used": ["1m", "5m", "15m"], "mtf_by_tf": {"1m": 1.0, "5m": 1.0, "15m": -1.0}, "mtf_aligned_count": 2, "mtf_n_conflict": 1, "mtf_score": 0.33, "mtf_state": "NEUTRAL"})
    v_mtf = evaluate_sniper_gate(symbol="BTCUSDT.OTC", direction="COMPRA", frames_by_tf=frames_by_tf, probs=probs, consensus=0.80, meta_gate=bad_mtf, sniper_expiry_eval=exp_eval, is_top_asset=True)
    assert v_mtf["sniper_decision"] == "VETO"
    assert "3/3" in v_mtf["reason"]

    # 3. Impulso MID_STRETCH ou LATE_CHASE -> VETO
    for bad_stage in ("MID_STRETCH", "LATE_CHASE", "NEUTRAL"):
        bad_imp = dict(good_meta, impulse_timing={"stage": bad_stage, "dynamic_weight": 0.90})
        v_imp = evaluate_sniper_gate(symbol="BTCUSDT.OTC", direction="COMPRA", frames_by_tf=frames_by_tf, probs=probs, consensus=0.80, meta_gate=bad_imp, sniper_expiry_eval=exp_eval, is_top_asset=True)
        assert v_imp["sniper_decision"] == "VETO"
        assert "FRESH_IMPULSE" in v_imp["reason"]

    # 4. Probabilidade ou consenso abaixo do corte -> VETO
    v_prob = evaluate_sniper_gate(symbol="BTCUSDT.OTC", direction="COMPRA", frames_by_tf=frames_by_tf, probs={"1m": 0.65, "5m": 0.65, "15m": 0.65, "30m": 0.65}, consensus=0.80, meta_gate=good_meta, sniper_expiry_eval=exp_eval, is_top_asset=True)
    assert v_prob["sniper_decision"] == "VETO"
    v_cons = evaluate_sniper_gate(symbol="BTCUSDT.OTC", direction="COMPRA", frames_by_tf=frames_by_tf, probs=probs, consensus=0.60, meta_gate=good_meta, sniper_expiry_eval=exp_eval, is_top_asset=True)
    assert v_cons["sniper_decision"] == "VETO"

    # 5. Não é o ativo #1 -> VETO
    v_rank = evaluate_sniper_gate(symbol="ETHUSDT.OTC", direction="COMPRA", frames_by_tf=frames_by_tf, probs=probs, consensus=0.80, meta_gate=good_meta, sniper_expiry_eval=exp_eval, is_top_asset=False)
    assert v_rank["sniper_decision"] == "VETO"


def test_sniper_auto_paper_blocks_1m_and_caps_at_one_open_trade(tmp_path):
    store = Store(tmp_path / "titan.sqlite")
    auto = AutoPaper(store)
    auto.set_portfolio_mode("SNIPER")
    auto.set_enabled(True)

    good_meta = {"meta_decision": "ENTER", "meta_label_score": 0.78, "regime_state": "TREND"}
    good_cert = {"certified_positive": True, "backtest_expectancy": 0.25, "backtest_samples": 60}
    good_sniper = {"sniper_decision": "ENTER", "selected_expiry": "15m", "reason": "SNIPER_ENTER"}

    # Nunca abre em 1m no Modo SNIPER
    r_1m = auto._maybe_open(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=95000.0,
        now_ms=1_700_000_000_000,
        interval="1m",
        horizon=1,
        complete=True,
        integrity_ok=True,
        has_live_probability=True,
        meta_gate=good_meta,
        cert_lock=good_cert,
        sniper_gate=good_sniper,
    )
    assert r_1m["opened"] is False
    assert r_1m["veto_stage"] == "VETOED_SNIPER"
    assert len(store.open_auto_trades()) == 0

    # Abre 1 tiro cirúrgico em 15m
    r_ok = auto._maybe_open(
        symbol="BTCUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=95000.0,
        now_ms=1_700_000_100_000,
        entry_time_ms=1_700_000_100_000,
        interval="15m",
        horizon=1,
        complete=True,
        integrity_ok=True,
        has_live_probability=True,
        meta_gate=good_meta,
        cert_lock=good_cert,
        sniper_gate=good_sniper,
    )
    assert r_ok["opened"] is True
    open_trades = store.open_auto_trades()
    assert len(open_trades) == 1
    assert open_trades[0]["interval"] in SNIPER_EXPIRIES
    assert open_trades[0]["interval"] == "15m"

    # Segundo ativo simultâneo é estritamente bloqueado (cap = 1)
    r_second = auto._maybe_open(
        symbol="ETHUSDT.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=3200.0,
        now_ms=1_700_000_100_000,
        entry_time_ms=1_700_000_100_000,
        interval="5m",
        horizon=1,
        complete=True,
        integrity_ok=True,
        has_live_probability=True,
        meta_gate=good_meta,
        cert_lock=good_cert,
        sniper_gate={"sniper_decision": "ENTER", "selected_expiry": "5m", "reason": "SNIPER_ENTER"},
    )
    assert r_second["opened"] is False
    assert "limite da carteira (1 ativos)" in r_second["reason"]
    assert len(store.open_auto_trades()) == 1


def test_sniper_single_loss_triggers_immediate_pause_and_filter_monitor_tracks_vetoes(tmp_path):
    now = 1_700_000_500_000
    trades = [
        {"id": 1, "symbol": "BTCUSDT.OTC", "result": "WIN", "closed_at_ms": now - 120_000},
        {"id": 2, "symbol": "BTCUSDT.OTC", "result": "LOSS", "closed_at_ms": now - 60_000},
    ]
    # Modo normal (3 perdas) ainda não pausa com 1 loss
    assert pause_until(trades, "BTCUSDT.OTC", now) is None
    # Modo SNIPER pausa imediatamente após 1 único loss por PAUSE_MS (15 min)
    until = pause_until(trades, "BTCUSDT.OTC", now, pause_losses=SNIPER_PAUSE_LOSSES)
    assert until == (now - 60_000) + PAUSE_MS

    # Filter monitor registra VETOED_SNIPER sem mexer na banca
    store = Store(tmp_path / "fm.sqlite")
    bal_before = float(store.auto_account()["balance"])
    record_filter_observation(
        store,
        decided_at_ms=now,
        symbol="BTCUSDT.OTC",
        timeframe="15m",
        direction="COMPRA",
        stage="VETOED_SNIPER",
        veto_reason="SNIPER_WAIT: exige alinhamento 3/3",
        meta_label_score=0.62,
        mtf_score=0.33,
        regime_state="TREND",
        cert_positive=True,
        cert_expectancy=0.12,
        entry_close=95000.0,
        horizon=1,
        trade_id=None,
    )
    report = build_filter_monitor_report(store)
    assert report["sniper_blocks"]["count"] == 1
    assert float(store.auto_account()["balance"]) == bal_before


def test_frontend_sniper_pill_and_cache_bust_markers():
    root = Path(__file__).resolve().parents[2] / "frontend"
    js = (root / "app.js").read_text(encoding="utf-8")
    css = (root / "app.css").read_text(encoding="utf-8")
    html = (root / "index.html").read_text(encoding="utf-8")
    assert 'data-portfolio="SNIPER"' in js
    assert 'data-mode="SNIPER"' in js
    assert "mode-sniper" in js and ".mode-sniper.on" in css
    assert "#fbbf24" in css
    assert "20261220i" in html
