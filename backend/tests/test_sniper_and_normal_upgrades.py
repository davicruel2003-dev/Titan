"""Testes rigorosos das 5 melhorias do Modo Sniper e Modo Normal (somente sombra, R$ 0)."""

from __future__ import annotations

import base64
import sqlite3
from pathlib import Path

import pytest

from app.microstructure_shadow import (
    DOMAIN,
    SHADOW_ABSTAIN,
    SHADOW_DOWN,
    SHADOW_UP,
    MicrostructureShadowCollector,
    confluence_priority,
    evaluate_sniper_chart_context,
    sniper_signal,
)
from app.shadow_learning import (
    NORMAL_BREAKEVEN_HIT_RATE,
    NORMAL_PROSPECTIVE_MIN_N,
    ShadowLearningEngine,
)
from app.triple_barrier_shadow import (
    MAKER_ROUND_TRIP,
    TAKER_ROUND_TRIP,
    evaluate_filtered_signals_asymmetric,
    evaluate_signal_timestamps_triple_barrier,
)

T0 = 1_798_500_000_000


def _book(bids, asks):
    return {"bids": [(p, q, None) for p, q in bids], "asks": [(p, q, None) for p, q in asks]}


def _strong_book(direction: str, base_price: float = 100.0):
    if direction == "up":
        return _book(
            [(base_price, 10.0), (base_price - 0.01, 10.0), (base_price - 0.02, 10.0)],
            [(base_price + 0.01, 1.0), (base_price + 0.02, 1.0), (base_price + 0.03, 1.0)],
        )
    return _book(
        [(base_price, 1.0), (base_price - 0.01, 1.0), (base_price - 0.02, 1.0)],
        [(base_price + 0.01, 10.0), (base_price + 0.02, 10.0), (base_price + 0.03, 10.0)],
    )


def _flow(ts: int, direction: str, price: float = 100.0):
    side = "buy" if direction == "up" else "sell"
    other = "sell" if direction == "up" else "buy"
    return [
        {"price": price, "qty": 6.0, "ts_ms": ts - 5_000, "aggressor": side},
        {"price": price, "qty": 1.0, "ts_ms": ts - 6_000, "aggressor": other},
    ]


def _make_trend_candles(n: int, start_ms: int, step_ms: int, start_px: float, step_px: float) -> list[dict]:
    out = []
    px = start_px
    for i in range(n):
        nxt = px + step_px
        hi = max(px, nxt) + abs(step_px) * 0.25 + 0.02
        lo = min(px, nxt) - abs(step_px) * 0.25 - 0.02
        out.append({
            "open_time_ms": start_ms + i * step_ms,
            "open": px,
            "high": hi,
            "low": lo,
            "close": nxt,
        })
        px = nxt
    return out


def _seed_shadow_candles(db_path: Path, symbol: str, interval: str, candles: list[dict]) -> None:
    conn = sqlite3.connect(db_path)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS shadow_candles (
           symbol TEXT NOT NULL, domain TEXT NOT NULL, interval TEXT NOT NULL,
           open_time_ms INTEGER NOT NULL, open REAL NOT NULL, high REAL NOT NULL,
           low REAL NOT NULL, close REAL NOT NULL, volume REAL NOT NULL DEFAULT 1.0,
           PRIMARY KEY (symbol, domain, interval, open_time_ms))"""
    )
    for c in candles:
        conn.execute(
            "INSERT OR REPLACE INTO shadow_candles (symbol, domain, interval, open_time_ms, open, high, low, close, volume) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1.0)",
            (symbol, DOMAIN, interval, int(c["open_time_ms"]), c["open"], c["high"], c["low"], c["close"]),
        )
    conn.commit()
    conn.close()


# ---------------------------------------------------------------------------
# Item 1: Filtro causal de gráfico, regime e pós-salto no Modo Sniper
# ---------------------------------------------------------------------------

def test_item1_chart_filter_strictly_causal_and_blocks_bad_regimes():
    now_ms = T0 + 40 * 900_000
    c5_up = _make_trend_candles(30, now_ms - 30 * 300_000, 300_000, 100.0, 0.25)
    c15_up = _make_trend_candles(30, now_ms - 30 * 900_000, 900_000, 100.0, 0.60)

    ok_call = evaluate_sniper_chart_context(c5_up, c15_up, "CALL", now_ms, mid_price=c5_up[-1]["close"])
    assert ok_call["allowed"] is True and ok_call["reasons"] == []

    # Causalidade estrita: velas futuras (não fechadas até now_ms) não podem alterar o resultado
    future_crash_5m = c5_up + [{"open_time_ms": now_ms - 100_000, "open": 107.0, "high": 107.0, "low": 50.0, "close": 50.0}]
    future_crash_15m = c15_up + [{"open_time_ms": now_ms - 100_000, "open": 118.0, "high": 118.0, "low": 40.0, "close": 40.0}]
    ok_call_fut = evaluate_sniper_chart_context(future_crash_5m, future_crash_15m, "CALL", now_ms, mid_price=c5_up[-1]["close"])
    assert ok_call_fut == ok_call

    # PUT contra tendência de alta em 5m e 15m deve ser bloqueado
    bad_put = evaluate_sniper_chart_context(c5_up, c15_up, "PUT", now_ms, mid_price=c5_up[-1]["close"])
    assert bad_put["allowed"] is False
    assert "CHART_TREND_5M_MISALIGNED" in bad_put["reasons"]
    assert "CHART_TREND_15M_MISALIGNED" in bad_put["reasons"]

    # LOW_VOL_CHOP (mercado lateral morto) deve ser bloqueado
    c5_chop = [
        {"open_time_ms": now_ms - (30 - i) * 300_000, "open": 100.0, "high": 100.01, "low": 99.99, "close": 100.0}
        for i in range(30)
    ]
    chop_res = evaluate_sniper_chart_context(c5_chop, c15_up, "CALL", now_ms, mid_price=100.0)
    assert chop_res["allowed"] is False
    assert "CHART_REGIME_LOW_VOL_CHOP" in chop_res["reasons"]

    # Pós-salto (entrada atrasada logo após salto de preço) deve ser bloqueado
    c5_jump = [dict(c) for c in c5_up]
    c5_jump[-1]["close"] = c5_jump[-2]["close"] + 3.0  # 12x o passo médio de 0.25
    jump_res = evaluate_sniper_chart_context(c5_jump, c15_up, "CALL", now_ms, mid_price=c5_jump[-1]["close"])
    assert jump_res["allowed"] is False
    assert "CHART_POST_JUMP_LATE_ENTRY" in jump_res["reasons"]

    # Histórico insuficiente (< 20 velas fechadas) bloqueia
    insuff = evaluate_sniper_chart_context(c5_up[:10], c15_up[:10], "CALL", now_ms)
    assert insuff["allowed"] is False and "CHART_HISTORY_INSUFFICIENT" in insuff["reasons"]


def test_item1_collector_enforces_chart_filter_and_records_reason(tmp_path: Path):
    db = tmp_path / "sniper_chart.db"
    now_ms = T0 + 40 * 900_000
    c5_up = _make_trend_candles(30, now_ms - 30 * 300_000, 300_000, 100.0, 0.25)
    c15_up = _make_trend_candles(30, now_ms - 30 * 900_000, 900_000, 100.0, 0.60)
    _seed_shadow_candles(db, "BTCUSDT", "5m", c5_up)
    _seed_shadow_candles(db, "BTCUSDT", "15m", c15_up)

    c = MicrostructureShadowCollector(db, enabled=False)
    try:
        px = c5_up[-1]["close"]
        # PUT contra tendência de alta -> priority HIGH no livro, mas Sniper bloqueado pelo gráfico
        blocked = c.record_snapshot("BTCUSDT", _strong_book("down", px), _flow(now_ms, "down", px), now_ms, "KRAKEN")
        assert blocked["priority"] == "HIGH"
        assert blocked["sniper_signal"] == SHADOW_ABSTAIN
        assert "CHART_TREND_5M_MISALIGNED" in (blocked["sniper_filter_reason"] or "")

        # CALL alinhado com tendência de alta -> Sniper liberado
        allowed = c.record_snapshot("BTCUSDT", _strong_book("up", px), _flow(now_ms + 1_000, "up", px), now_ms + 1_000, "KRAKEN")
        assert allowed["priority"] == "HIGH"
        assert allowed["sniper_signal"] == SHADOW_UP
        assert allowed["sniper_filter_reason"] is None

        st = c.status()["sniper_mode"]
        assert st["filter_block_counts"].get("CHART_TREND_5M_MISALIGNED", 0) >= 1
        assert "raw_high_vs_filtered" in st
    finally:
        c.close()


# ---------------------------------------------------------------------------
# Item 2: Força mínima + cooldown 5m por ativo + trava correlacionada
# ---------------------------------------------------------------------------

def test_item2_minimum_strength_blocks_weak_residual_imbalances():
    weak_obi5 = {
        "obi_l1": 0.40,
        "obi_l5": 0.01,  # residual, antes disparava HIGH
        "aggressor_imbalance_60s": 0.35,
        "aggressor_imbalance_300s": 0.25,
        "microprice_offset_bps": 0.30,
        "spread_bps": 1.0,
        "mid_price": 100.0,
    }
    c1 = confluence_priority(weak_obi5, SHADOW_ABSTAIN)
    assert c1["priority"] != "HIGH"
    assert sniper_signal(c1) == SHADOW_ABSTAIN

    weak_flow300 = {**weak_obi5, "obi_l5": 0.35, "aggressor_imbalance_300s": 0.01}
    c2 = confluence_priority(weak_flow300, SHADOW_UP)
    assert c2["priority"] != "HIGH"
    assert sniper_signal(c2) == SHADOW_ABSTAIN

    strong = {**weak_obi5, "obi_l5": 0.35, "aggressor_imbalance_300s": 0.20}
    c3 = confluence_priority(strong, SHADOW_UP)
    assert c3["priority"] == "HIGH"
    assert len(c3["confluence_independent_groups"]) == 4
    assert sniper_signal(c3) == SHADOW_UP


def test_item2_symbol_cooldown_5m_and_correlated_direction_cap(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "dedup.db", enabled=False)
    try:
        # 1º sinal: ETHUSDT CALL entra
        s1 = c.record_snapshot("ETHUSDT", _strong_book("up"), _flow(T0, "up"), T0, "KRAKEN")
        assert s1["sniper_signal"] == SHADOW_UP

        # 60s depois no MESMO ativo (mesmo invertido para PUT): bloqueado por SYMBOL_COOLDOWN_5M
        s2 = c.record_snapshot("ETHUSDT", _strong_book("down"), _flow(T0 + 60_000, "down"), T0 + 60_000, "KRAKEN")
        assert s2["sniper_signal"] == SHADOW_ABSTAIN
        assert "SYMBOL_COOLDOWN_5M" in (s2["sniper_filter_reason"] or "")

        # 10s depois em SOLUSDT na MESMA direção (CALL): bloqueado por CORRELATED_DIRECTION_CAP
        s3 = c.record_snapshot("SOLUSDT", _strong_book("up"), _flow(T0 + 10_000, "up"), T0 + 10_000, "KRAKEN")
        assert s3["sniper_signal"] == SHADOW_ABSTAIN
        assert "CORRELATED_DIRECTION_CAP" in (s3["sniper_filter_reason"] or "")

        # Após 5 minutos (> 300_000 ms), ETHUSDT pode emitir novamente
        s4 = c.record_snapshot("ETHUSDT", _strong_book("up"), _flow(T0 + 301_000, "up"), T0 + 301_000, "KRAKEN")
        assert s4["sniper_signal"] == SHADOW_UP
    finally:
        c.close()


# ---------------------------------------------------------------------------
# Item 3: Abstenção agressiva no Modo Normal (15m e CALL abaixo de 54,05%)
# ---------------------------------------------------------------------------

def test_item3_normal_prospective_abstention_for_15m_and_call(tmp_path: Path):
    eng = ShadowLearningEngine(tmp_path / "shadow.db", fetch_enabled=False)
    try:
        # Semeia 25 previsões pontuadas de 15m com 40% de acerto (< 54,05%) e 25 CALL em 1m com 44% (< 54,05%)
        now = T0
        with eng._lock:
            for k in range(25):
                hit_15 = 1 if k < 10 else 0
                eng._conn.execute(
                    """INSERT INTO shadow_predictions
                       (symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                        basis_close, prediction, raw_prediction, p_up, anti_loss_guard,
                        repeat_loss_block, low_accuracy_suppression, regime, volatility_bucket,
                        created_at_ms, outcome, target_close, hit, scored_at_ms)
                       VALUES ('BTCUSDT','CRYPTO_SPOT','15m',?,?,100.0,?,?,0.40,0,0,0,'RANGING','MEDIUM',?,'DOWN',99.0,?,?)""",
                    (now + k * 900_000, now + (k + 1) * 900_000, SHADOW_DOWN, SHADOW_DOWN, now, hit_15, now),
                )
                hit_call = 1 if k < 11 else 0
                eng._conn.execute(
                    """INSERT INTO shadow_predictions
                       (symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                        basis_close, prediction, raw_prediction, p_up, anti_loss_guard,
                        repeat_loss_block, low_accuracy_suppression, regime, volatility_bucket,
                        created_at_ms, outcome, target_close, hit, scored_at_ms)
                       VALUES ('ETHUSDT','CRYPTO_SPOT','1m',?,?,100.0,?,?,0.60,0,0,0,'RANGING','MEDIUM',?,'UP',101.0,?,?)""",
                    (now + k * 60_000, now + (k + 1) * 60_000, SHADOW_UP, SHADOW_UP, now, hit_call, now),
                )
            eng._conn.commit()

        assert eng._prospective_normal_abstain_reason("15m", SHADOW_DOWN) == "NORMAL_TIMEFRAME_15M_BELOW_BREAKEVEN"
        assert eng._prospective_normal_abstain_reason("1m", SHADOW_UP) == "NORMAL_DIRECTION_CALL_BELOW_BREAKEVEN"
        # PUT em 1m/5m continua permitido (não é 15m nem CALL)
        assert eng._prospective_normal_abstain_reason("1m", SHADOW_DOWN) is None
        assert eng._prospective_normal_abstain_reason("5m", SHADOW_DOWN) is None

        st = eng.status()["normal_prospective_abstention"]
        assert st["breakeven_hit_rate"] == pytest.approx(NORMAL_BREAKEVEN_HIT_RATE, rel=1e-5)
        assert st["min_n"] == NORMAL_PROSPECTIVE_MIN_N
        assert st["timeframe_15m"]["suppressed"] is True
        assert st["direction_call"]["suppressed"] is True
        assert st["champions_prospective_target_n"] == 100
        assert st["diagnostic_raw_preserved"] is True
    finally:
        eng.close()


# ---------------------------------------------------------------------------
# Item 4: Separação de placares (bootstrap vs guard_approved) + observed_payout
# ---------------------------------------------------------------------------

def test_item4_separate_scoreboards_and_observed_payout(tmp_path: Path):
    c = MicrostructureShadowCollector(tmp_path / "scoreboards.db", enabled=False)
    try:
        # 1 trade com payout assumido (85% < 88%): entra no bootstrap, NÃO entra no guard_approved
        s1 = c.record_snapshot("BTCUSDT", _strong_book("up"), _flow(T0, "up"), T0, "KRAKEN")
        assert s1["sniper_signal"] == SHADOW_UP
        c.record_snapshot("BTCUSDT", _book([(101.00, 1.0)], [(101.01, 1.0)]), [], T0 + 5 * 60_000, "KRAKEN")
        c.score_pending(T0 + 6 * 60_000)

        sim = c.status()["sniper_mode"]["simulation"]
        boot = sim["bootstrap_collection_scoreboard"]
        ga = sim["guard_approved_scoreboard"]
        assert boot["trades"] == 1 and boot["wins"] == 1 and boot["cumulative_pnl"] == pytest.approx(0.85)
        assert ga["trades"] == 0 and ga["wins"] == 0 and ga["hit_rate"] is None

        # Acumula 15 vitórias espaçadas em dias distintos (evita DAILY_STOP_WIN_LOCK) com observed_payout = 0.90
        # para atingir p_LCB >= 0.58 e verificar que o guard_approved_scoreboard contabiliza estritamente os aprovados
        day_ms = 86_400_000
        base = T0 + day_ms
        for k in range(15):
            t = base + k * day_ms
            sn = c.record_snapshot(
                "BTCUSDT",
                _strong_book("up"),
                _flow(t, "up"),
                t,
                "KRAKEN",
                observed_payout=0.90,
                payout_source="OBSERVED_LIVE_FEED",
            )
            assert sn["sniper_signal"] == SHADOW_UP
            c.record_snapshot("BTCUSDT", _book([(101.00, 1.0)], [(101.01, 1.0)]), [], t + 5 * 60_000, "KRAKEN")
        c.score_pending(base + 16 * day_ms)

        sim2 = c.status()["sniper_mode"]["simulation"]
        boot2 = sim2["bootstrap_collection_scoreboard"]
        ga2 = sim2["guard_approved_scoreboard"]
        assert boot2["trades"] == 16
        assert boot2["observed_payout_count"] == 15
        assert ga2["trades"] > 0
        assert ga2["trades"] < boot2["trades"]  # primeiros trades ainda tinham p_LCB < 0.58
        assert ga2["observed_payout_count"] == ga2["trades"]
        assert "OBSERVED_LIVE_FEED" in ga2["payout_sources"]
        assert sim2["recent_trades"][0]["observed_payout"] == pytest.approx(0.90)
        assert sim2["recent_trades"][0]["payout_source"] == "OBSERVED_LIVE_FEED"
    finally:
        c.close()


# ---------------------------------------------------------------------------
# Item 5: Payoff assimétrico em sombra sobre sinais filtrados + rota autenticada
# ---------------------------------------------------------------------------

def test_item5_asymmetric_payoff_filtered_signals_and_route(tmp_path: Path, monkeypatch):
    db = tmp_path / "asym.db"
    start_ms = T0
    # 40 velas de 5m em tendência de alta limpa (TP deve ser atingido)
    c5 = _make_trend_candles(40, start_ms, 300_000, 100.0, 0.50)
    c15 = _make_trend_candles(35, start_ms - 20 * 900_000, 900_000, 95.0, 1.00)
    _seed_shadow_candles(db, "BTCUSDT", "5m", c5)
    _seed_shadow_candles(db, "BTCUSDT", "15m", c15)

    # Sinal emitido exatamente após fechar a barra 25 (estritamente causal)
    sig_ts = c5[25]["open_time_ms"] + 300_000
    res = evaluate_signal_timestamps_triple_barrier(
        {"BTCUSDT": c5},
        [{"symbol": "BTCUSDT", "timestamp_ms": sig_ts, "direction": "CALL"}],
        interval="5m",
        horizon=3,
    )
    assert res["signals_evaluated"] == 1
    assert res["maker"]["net_ev_bps"] < res["zero_cost_reference_only"]["net_ev_bps"]
    assert res["taker"]["net_ev_bps"] < res["maker"]["net_ev_bps"]
    assert res["zero_cost_reference_only"]["net_ev_bps"] - res["maker"]["net_ev_bps"] == pytest.approx(MAKER_ROUND_TRIP * 10_000, abs=0.05)
    assert res["zero_cost_reference_only"]["net_ev_bps"] - res["taker"]["net_ev_bps"] == pytest.approx(TAKER_ROUND_TRIP * 10_000, abs=0.05)
    assert res["DECISION"] == "AGUARDAR" and res["REAL_ORDERS"] == 0 and res["synthetic_data"] is False

    # Testa avaliação via SQLite + rota autenticada
    c = MicrostructureShadowCollector(db, enabled=False)
    try:
        px = c5[25]["close"]
        s = c.record_snapshot("BTCUSDT", _strong_book("up", px), _flow(sig_ts, "up", px), sig_ts, "KRAKEN")
        assert s["sniper_signal"] == SHADOW_UP
        rep = evaluate_filtered_signals_asymmetric(db)
        assert rep["available"] is True
        assert rep["sniper_filtered"]["signals_evaluated"] == 1
        assert c.status()["sniper_mode"]["asymmetric_payoff_shadow"]["available"] is True

        # Verifica rota /api/shadow/microstructure/asymmetric-payoff no build_app real (401 sem senha, 200 com senha)
        from fastapi.testclient import TestClient
        from app.http_auth import reset_lockouts
        from app.main import build_app

        monkeypatch.setenv("APP_PASSWORD", "test-pass-167")
        monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
        monkeypatch.setenv("TITAN_SHADOW_DB", str(db))
        monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
        monkeypatch.setenv("TITAN_CONNECT", "0")
        reset_lockouts()
        app = build_app()
        with TestClient(app) as client:
            assert client.get("/api/shadow/microstructure/asymmetric-payoff").status_code == 401
            tok = base64.b64encode(b"titan:test-pass-167").decode()
            r = client.get("/api/shadow/microstructure/asymmetric-payoff", headers={"Authorization": f"Basic {tok}"})
            assert r.status_code == 200
            body = r.json()
            assert body["available"] is True and body["REAL_ORDERS"] == 0 and body["DECISION"] == "AGUARDAR"
    finally:
        c.close()
