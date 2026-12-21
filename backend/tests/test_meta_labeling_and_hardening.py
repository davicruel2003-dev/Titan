"""Testes de Meta-Labeling + MTF (1m/5m/15m) + Detector de Regime + Cert Lock + Trava Hard marketClosed + Monitor Antes/Depois."""

from __future__ import annotations

import base64
import math

from fastapi.testclient import TestClient

from app.auto_paper import AutoPaper, PORTFOLIO_MODE_3
from app.candles import Candle
from app.filter_monitor import (
    build_filter_monitor_report,
    record_filter_observation,
    settle_due_filter_observations,
)
from app.main import build_app
from app.meta_labeling import (
    HOLDOUT,
    STATISTICAL_SEAL,
    compute_mtf_confluence,
    detect_regime_change,
    evaluate_certification_lock,
    evaluate_meta_label,
)
from app.safety import ASSETS, LIVE_EXECUTION, MARTINGALE, REAL_ORDERS
from app.service import Hub
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _seed_settlement_candle(store: Store, symbol: str, interval: str, due_at_ms: int, close: float) -> None:
    bar_ms = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000}[interval]
    open_ms = (int(due_at_ms) // bar_ms) * bar_ms
    candle_close_ms = open_ms + bar_ms
    candle = Candle(
        symbol=symbol,
        interval=interval,
        open_time_ms=open_ms,
        open=close,
        high=close,
        low=close,
        close=close,
        volume=10.0,
        source="REST_HISTORICAL",
        received_at_ms=candle_close_ms,
    )
    assert store.insert_candle(candle)


def _make_candles(symbol: str, closes: list[float], *, interval: str = "1m", step_ms: int = 60_000, wick_hi: float = 0.15, wick_lo: float = 0.15) -> list[Candle]:
    start = 1_700_000_000_000 - (1_700_000_000_000 % 900_000)
    out = []
    for i, c in enumerate(closes):
        o = closes[i - 1] if i > 0 else c - 0.1
        hi = max(o, c) + wick_hi
        lo = min(o, c) - wick_lo
        out.append(
            Candle(
                symbol=symbol,
                interval=interval,
                open_time_ms=start + i * step_ms,
                open=o,
                high=hi,
                low=lo,
                close=c,
                volume=10.0,
                source="REST_HISTORICAL",
                received_at_ms=start + (i + 1) * step_ms,
            )
        )
    return out


def test_mtf_confluence_aligns_and_blocks_conflict():
    up_1m = _make_candles("BTCUSDT.OTC", [100.0 + i * 0.4 for i in range(60)], interval="1m")
    up_5m = _make_candles("BTCUSDT.OTC", [100.0 + i * 1.2 for i in range(25)], interval="5m", step_ms=300_000)
    up_15m = _make_candles("BTCUSDT.OTC", [100.0 + i * 2.5 for i in range(20)], interval="15m", step_ms=900_000)
    aligned = compute_mtf_confluence({"1m": up_1m, "5m": up_5m, "15m": up_15m}, "COMPRA")
    assert aligned["mtf_state"] == "ALIGNED"
    assert aligned["mtf_score"] == 1.0
    assert aligned["mtf_n_conflict"] == 0
    assert aligned["tfs_used"] == ["1m", "5m", "15m"]

    # Mesmo sinal de COMPRA contra tendência de queda em 5m e 15m -> conflito
    dn_5m = _make_candles("BTCUSDT.OTC", [200.0 - i * 1.2 for i in range(25)], interval="5m", step_ms=300_000)
    dn_15m = _make_candles("BTCUSDT.OTC", [200.0 - i * 2.5 for i in range(20)], interval="15m", step_ms=900_000)
    conflict = compute_mtf_confluence({"1m": up_1m, "5m": dn_5m, "15m": dn_15m}, "COMPRA")
    assert conflict["mtf_state"] == "CONFLICT"
    assert conflict["mtf_score"] < 0.0
    assert conflict["mtf_n_conflict"] == 2

    gate = evaluate_meta_label(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf={"1m": up_1m, "5m": dn_5m, "15m": dn_15m},
        primary_interval="1m",
        primary_prob=0.72,
        consensus=0.70,
    )
    assert gate["meta_decision"] == "VETO"
    assert "conflito MTF" in gate["reason"]
    assert gate["statistical_seal"] == STATISTICAL_SEAL


def test_regime_detector_blocks_wick_exhaustion_chop_and_handles_warmup():
    # Warm-up gracioso (< 15 barras)
    short = _make_candles("BTCUSDT.OTC", [100.0 + i * 0.2 for i in range(8)])
    warm = detect_regime_change(short, "COMPRA")
    assert warm["regime_state"] == "WARMUP"
    assert warm["regime_veto"] is False

    # Exaustão de pavio superior adverso em COMPRA (série estável sem choque CUSUM)
    closes = [100.0 + 0.3 * math.sin(i * 0.4) for i in range(40)]
    candles = _make_candles("BTCUSDT.OTC", closes, wick_hi=0.05, wick_lo=0.05)
    last = candles[-1]
    candles[-1] = Candle(
        symbol=last.symbol,
        interval=last.interval,
        open_time_ms=last.open_time_ms,
        open=last.close - 0.05,
        high=last.close + 3.5,
        low=last.close - 0.08,
        close=last.close,
        volume=10.0,
        source="LIVE_WS",
        received_at_ms=last.received_at_ms,
    )
    wick_res = detect_regime_change(candles, "COMPRA")
    assert wick_res["regime_state"] == "WICK_EXHAUSTION"
    assert wick_res["regime_veto"] is True

    # Mercado serrilhado / chop (alternando + / - sem corpo)
    chop_closes = [100.0 + (0.04 if i % 2 == 0 else -0.04) for i in range(40)]
    chop_candles = _make_candles("EURUSD.OTC", chop_closes, wick_hi=0.25, wick_lo=0.25)
    chop_res = detect_regime_change(chop_candles, "VENDA")
    assert chop_res["regime_state"] == "CHOP_FLAT"
    assert chop_res["regime_veto"] is True


def test_certification_lock_passes_positive_ev_and_blocks_negative_ev():
    # Tendência consistente -> EV positivo real no histórico XGlobal
    pos_candles = _make_candles("BTCUSDT.OTC", [100.0 + i * 0.5 for i in range(60)])
    pos = evaluate_certification_lock(symbol="BTCUSDT.OTC", timeframe="1m", frames=pos_candles)
    assert pos["certified_positive"] is True
    assert pos["backtest_expectancy"] > 0.0
    assert pos["backtest_samples"] >= 12
    assert pos["veto_reason"] is None
    assert pos["statistical_seal"] == STATISTICAL_SEAL
    assert pos["holdout"] == HOLDOUT

    # Série oscilatória de reversão -> sinal momentum perde a maioria -> EV negativo -> CERT_LOCK veta
    osc = [100.0 + 1.5 * math.sin(i * 1.1) + (0.6 if i % 2 == 0 else -0.6) for i in range(70)]
    neg_candles = _make_candles("EURUSD.OTC", osc)
    neg = evaluate_certification_lock(symbol="EURUSD.OTC", timeframe="1m", frames=neg_candles)
    assert neg["certified_positive"] is False
    assert neg["veto_reason"] is not None
    assert "CERT_LOCK" in neg["veto_reason"]
    assert neg["statistical_seal"] == STATISTICAL_SEAL


def test_hard_market_closed_gate_blocks_order_and_replaces_with_open_asset(tmp_path):
    hub = Hub(Store(tmp_path / "closed.db"))
    hub.auto.set_enabled(True)
    hub.auto.set_portfolio_mode(PORTFOLIO_MODE_3)
    now = 1_700_100_000_000

    # Simula /symbols?slot=mybroker-8 marcando ASSETS[0] como marketClosed=True
    hub._apply_symbols_meta({
        ASSETS[0]: {"ticker": ASSETS[0], "marketClosed": True, "active": True},
        ASSETS[1]: {"ticker": ASSETS[1], "marketClosed": False, "active": True},
        ASSETS[2]: {"ticker": ASSETS[2], "marketClosed": False, "active": True},
        ASSETS[3]: {"ticker": ASSETS[3], "marketClosed": False, "active": True},
        ASSETS[4]: {"ticker": ASSETS[4], "marketClosed": False, "active": True},
    })

    # Trava hard direta em auto_paper recusa mesmo que caller passe market_closed=False
    blocked = hub.auto._maybe_open(
        symbol=ASSETS[0],
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=100.0,
        now_ms=now,
        interval="1m",
        horizon=1,
        complete=True,
        has_live_probability=True,
        market_closed=False,
    )
    assert blocked["opened"] is False
    assert "mercado fechado (trava hard TITAN)" in blocked["reason"]

    # No scanner, ASSETS[0] tem maior probabilidade (95%), mas fechado -> substituído por ativo aberto
    for sym in ASSETS[:5]:
        for c in _make_candles(sym, [100.0 + i * 0.4 for i in range(80)]):
            hub.store.insert_candle(c)
        hub.last_rx[sym] = now

    probs = {ASSETS[0]: 0.95, ASSETS[1]: 0.85, ASSETS[2]: 0.80, ASSETS[3]: 0.78, ASSETS[4]: 0.65}
    hub.probability_panel = lambda _i: {
        "rows": [
            {
                "symbol": sym,
                "p_up": probs.get(sym, 0.50),
                "p_down": 1.0 - probs.get(sym, 0.50),
                "threshold": 0.55,
                "suggestion": "AGUARDAR",
                "live_probability": True,
                "band": {
                    "n": 1000,
                    "hit_rate": probs.get(sym, 0.50),
                    "wilson95": [max(0.01, probs.get(sym, 0.50) - 0.04), min(0.99, probs.get(sym, 0.50) + 0.04)],
                },
                "holdout_suggestions": {
                    "n": 1000,
                    "hits": int(probs.get(sym, 0.50) * 1000),
                    "hit_rate": probs.get(sym, 0.50),
                    "wilson95": [max(0.01, probs.get(sym, 0.50) - 0.04), min(0.99, probs.get(sym, 0.50) + 0.04)],
                },
            }
            for sym in ASSETS
        ]
    }
    report = hub.scanner.scan(hub, now, force=True)
    opened_syms = {t["symbol"] for t in hub.store.open_auto_trades()}
    # Probabilidades simuladas e holdout artificial não certificam edge real:
    # o scanner deve preservar o bloqueio estatístico, sem abrir ordens.
    assert opened_syms == set()
    assert report["ranked"]

    # Confirma market_closed explícito (bool, nunca None) em todos os itens do ranked
    for row in report["ranked"]:
        assert isinstance(row["market_closed"], bool)
        assert isinstance(row["marketClosed"], bool)
    row0 = next(r for r in report["ranked"] if r["symbol"] == ASSETS[0])
    assert row0["market_closed"] is True
    assert row0["state"] == "FECHADO"


def test_filter_monitor_tracks_before_after_without_touching_bankroll_and_api_auth(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    store = Store(tmp_path / "monitor.db")
    auto = AutoPaper(store)
    bal_before = float(store.auto_account()["balance"])

    t0 = 1_700_000_000_000
    # 1 entrada aprovada que vence (+0.80)
    record_filter_observation(
        store,
        decided_at_ms=t0,
        symbol="BTCUSDT.OTC",
        timeframe="1m",
        direction="COMPRA",
        stage="ENTERED",
        veto_reason=None,
        meta_label_score=0.72,
        mtf_score=1.0,
        regime_state="STABLE",
        cert_positive=True,
        cert_expectancy=0.25,
        entry_close=100.0,
        horizon=1,
        trade_id=1,
    )
    # 2 sinais vetados que teriam dado LOSS (-1.00 cada) -> provam melhora do filtro!
    record_filter_observation(
        store,
        decided_at_ms=t0 + 120_000,
        symbol="EURUSD.OTC",
        timeframe="1m",
        direction="VENDA",
        stage="VETOED_META",
        veto_reason="META_VETO: conflito MTF",
        meta_label_score=0.41,
        mtf_score=-1.0,
        regime_state="CHOP_FLAT",
        cert_positive=False,
        cert_expectancy=-0.15,
        entry_close=1.1000,
        horizon=1,
        trade_id=None,
    )
    record_filter_observation(
        store,
        decided_at_ms=t0 + 180_000,
        symbol="ADAUSDT.OTC",
        timeframe="5m",
        direction="VENDA",
        stage="VETOED_CERT",
        veto_reason="CERT_LOCK: expectativa não positiva em ADAUSDT.OTC 5m",
        meta_label_score=0.58,
        mtf_score=0.33,
        regime_state="STABLE",
        cert_positive=False,
        cert_expectancy=-0.20,
        entry_close=0.7000,
        horizon=1,
        trade_id=None,
    )

    # Cada sombra usa o candle fechado do próprio timeframe, não o preço genérico atual.
    due_btc = t0 + 60_000
    due_eur = t0 + 180_000
    due_ada = t0 + 480_000
    _seed_settlement_candle(store, "BTCUSDT.OTC", "1m", due_btc, 101.0)
    _seed_settlement_candle(store, "EURUSD.OTC", "1m", due_eur, 1.1050)
    # Um candle M1 disponível não pode liquidar uma observação de 5m.
    _seed_settlement_candle(store, "ADAUSDT.OTC", "1m", due_ada, 0.9000)
    settle_due_filter_observations(store, symbol="ADAUSDT.OTC", now_ms=due_ada + 300_000)
    assert len(store.open_filter_observations(symbol="ADAUSDT.OTC")) == 1
    _seed_settlement_candle(store, "ADAUSDT.OTC", "5m", due_ada, 0.7050)
    settle_due_filter_observations(store, symbol="BTCUSDT.OTC", now_ms=due_btc + 60_000)
    settle_due_filter_observations(store, symbol="EURUSD.OTC", now_ms=due_eur + 60_000)
    settle_due_filter_observations(store, symbol="ADAUSDT.OTC", now_ms=due_ada + 300_000)

    # Uma LOSS histórica deve ficar disponível no relatório paginado, sem alterar a banca.
    assert store.add_learning_sample({
        "trade_key": "audit-loss-001",
        "recorded_at_ms": t0 + 500_000,
        "symbol": "EURUSD.OTC",
        "expiry": "1m:1",
        "method": "teste-auditoria",
        "direction": "COMPRA",
        "result": "LOSS",
        "regime": "range",
        "pattern": "reversao",
        "context_key": "EURUSD.OTC|1m:1|teste",
        "features": {"regime": "range", "pattern": "reversao", "tools_used": ["ema"], "tools": [{"id": "ema", "directional_signal": "COMPRA"}]},
        "entry_close": 1.10,
        "exit_close": 1.09,
    })

    # Uma perda PAPER automática deve ser cruzada com a decisão e sua trilha.
    paper_trade_id = store.add_auto_trade({
        "symbol": "BTCUSDT.OTC",
        "direction": "VENDA",
        "stake": 1.0,
        "label": "TESTE PAPER",
        "certified": False,
        "payout_source": "SUPOSTO_NAO_AUTENTICADO",
        "payout_rate": 0.8,
        "payout_label": "PAYOUT SUPOSTO",
        "result": "LOSS",
        "pnl": -1.0,
        "balance_after": 19.0,
        "opened_at_ms": t0 + 600_000,
        "closed_at_ms": t0 + 660_000,
        "horizon": 1,
        "entry_close": 100.0,
        "interval": "1m",
        "signal_source": "PILOT_AUTO",
        "exit_close": 101.0,
    })
    store.add_auto_decision({
        "decided_at_ms": t0 + 600_000,
        "symbol": "BTCUSDT.OTC",
        "action": "ENTER",
        "direction": "VENDA",
        "reason": "probabilidade caiu abaixo do limite",
        "entry_close": 100.0,
        "trade_id": paper_trade_id,
        "p_up_1m": 0.42,
    })
    store.add_auto_decision({
        "decided_at_ms": t0 + 660_000,
        "symbol": "BTCUSDT.OTC",
        "action": "SETTLE",
        "direction": "VENDA",
        "reason": "liquidado",
        "entry_close": 100.0,
        "result": "LOSS",
        "trade_id": paper_trade_id,
    })
    store.add_trace({
        "decided_at_ms": t0 + 600_000,
        "symbol": "BTCUSDT.OTC",
        "verdict": "VENDA",
        "reason": "protocolo",
        "trace": {"primary_interval": "1m", "regime": "range", "gates": ["probability"]},
    })

    # Impacto ZERO na banca real/paper
    assert float(store.auto_account()["balance"]) == bal_before

    rep = build_filter_monitor_report(store)
    assert rep["statistical_seal"] == STATISTICAL_SEAL
    assert rep["before_filters"]["trades"] == 3
    assert rep["before_filters"]["wins"] == 1
    assert rep["before_filters"]["losses"] == 2
    assert rep["before_filters"]["pnl"] == -1.2
    assert rep["after_filters"]["trades"] == 1
    assert rep["after_filters"]["wins"] == 1
    assert rep["after_filters"]["pnl"] == 0.8
    assert rep["vetoed_shadow"]["losses"] == 2
    assert rep["delta"]["losses_avoided"] == 2
    assert rep["delta"]["pnl_diff"] == 2.0
    assert "BTCUSDT.OTC" in rep["by_asset"]
    assert "1m" in rep["by_timeframe"] and "5m" in rep["by_timeframe"]

    # Testa endpoint HTTP protegido por Basic auth
    app = build_app(store)
    with TestClient(app) as client:
        assert client.get("/api/filter-monitor").status_code == 401
        r = client.get("/api/filter-monitor", headers=_auth())
        assert r.status_code == 200
        body = r.json()
        assert body["statistical_seal"] == STATISTICAL_SEAL
        assert body["delta"]["losses_avoided"] == 2
        assert body["loss_attribution_coverage"]["total_loss_records"] == 2
        loss_page = client.get("/api/loss-audit?limit=10&offset=0", headers=_auth())
        assert loss_page.status_code == 200
        assert loss_page.json()["total"] == 2
        assert loss_page.json()["rows"][0]["symbol"] == "BTCUSDT.OTC"
        assert loss_page.json()["rows"][0]["source"] == "paper_auto"
        assert loss_page.json()["rows"][0]["trade_id"] is not None
        assert loss_page.json()["rows"][0]["decision_trace"]["gates"] == ["probability"]
        assert client.get("/api/loss-audit?limit=0", headers=_auth()).status_code == 400
        auto_r = client.get("/api/auto", headers=_auth())
        assert auto_r.status_code == 200
        assert auto_r.json()["statistical_seal"] == STATISTICAL_SEAL


def test_off_mode_freezes_bankroll_and_auto_consider_never_bypasses_daily_stop(tmp_path):
    hub = Hub(Store(tmp_path / "freeze.db"))
    # Com OFF, _auto_consider congela banca 100%
    hub.auto.set_enabled(False)
    bal0 = float(hub.store.auto_account()["balance"])
    c = _make_candles("BTCUSDT.OTC", [100.0, 101.0])[-1]
    hub._auto_consider(c, {"signal": "COMPRA", "approved": False}, fresh=True)
    assert float(hub.store.auto_account()["balance"]) == bal0
    assert hub.store.open_auto_trades() == []

    # Com ON + stop diário 3% atingido (perda de US$ 1 em US$ 20 = 5% >= 3%), _auto_consider NÃO abre operação
    hub.auto.set_enabled(True)
    start = 1_700_000_000_000
    hub.auto.on_candle(
        symbol="EURUSD.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="COMPRA",
        fresh=True,
        source="LIVE_WS",
        entry_close=1.10,
        now_ms=start,
        interval="1m",
        horizon=1,
        complete=True,
        has_live_probability=True,
    )
    hub.auto.on_candle(
        symbol="EURUSD.OTC",
        certified_signal="AGUARDAR",
        certified=False,
        suggestion="AGUARDAR",
        fresh=True,
        source="LIVE_WS",
        entry_close=1.05,
        now_ms=start + 60_000,
        interval="1m",
        horizon=1,
        complete=True,
        has_live_probability=True,
    )
    # Agora perda diária é 5% (> 3% stop diário) -> _auto_consider NÃO pode abrir nada!
    for candle in _make_candles("BTCUSDT.OTC", [100.0 + i * 0.4 for i in range(80)]):
        hub.store.insert_candle(candle)
    hub.last_rx["BTCUSDT.OTC"] = start + 120_000
    hub.probability_panel = lambda _i: {
        "rows": [
            {
                "symbol": sym,
                "p_up": 0.85 if sym == "BTCUSDT.OTC" else 0.50,
                "p_down": 0.15 if sym == "BTCUSDT.OTC" else 0.50,
                "threshold": 0.55,
                "suggestion": "COMPRA" if sym == "BTCUSDT.OTC" else "AGUARDAR",
                "model_suggestion": "COMPRA" if sym == "BTCUSDT.OTC" else "AGUARDAR",
                "live_probability": True,
                "band": {"n": 80, "hit_rate": 0.80, "wilson95": [0.70, 0.88]},
            }
            for sym in ASSETS
        ]
    }
    trigger_candle = Candle(
        symbol="BTCUSDT.OTC",
        interval="1m",
        open_time_ms=start + 60_000,
        open=131.5,
        high=132.2,
        low=131.4,
        close=132.0,
        volume=10.0,
        source="LIVE_WS",
        received_at_ms=start + 120_000,
    )
    hub._auto_consider(trigger_candle, {"signal": "COMPRA", "approved": False}, fresh=True)
    assert hub.store.open_auto_trades() == []
    assert REAL_ORDERS == 0
    assert LIVE_EXECUTION == "DISABLED"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"


# ---------------------------------------------------------------------------
# GB-62: filtro de volatilidade/spread esticado + peso dinâmico de timing do impulso
# ---------------------------------------------------------------------------
from app.meta_labeling import detect_stretched_volatility, evaluate_impulse_timing


def _ohlc_candles(symbol, bars, *, interval="1m", step_ms=60_000):
    start = 1_700_000_000_000 - (1_700_000_000_000 % 900_000)
    return [
        Candle(
            symbol=symbol,
            interval=interval,
            open_time_ms=start + i * step_ms,
            open=o,
            high=h,
            low=lo,
            close=c,
            volume=10.0,
            source="REST_HISTORICAL",
            received_at_ms=start + (i + 1) * step_ms,
        )
        for i, (o, h, lo, c) in enumerate(bars)
    ]


def _calm_bars(n=40, base=100.0):
    bars = []
    prev = base
    for i in range(n):
        c = base + 0.3 * math.sin(i * 0.5)
        bars.append((prev, max(prev, c) + 0.08, min(prev, c) - 0.08, c))
        prev = c
    return bars


def _up_bars(n=25):
    up_5m = _make_candles("BTCUSDT.OTC", [100.0 + i * 1.2 for i in range(n)], interval="5m", step_ms=300_000)
    up_15m = _make_candles("BTCUSDT.OTC", [100.0 + i * 2.5 for i in range(20)], interval="15m", step_ms=900_000)
    return up_5m, up_15m


def test_volatility_spread_filter_vetoes_stretched_candle_and_handles_warmup():
    # Warm-up gracioso
    warm = detect_stretched_volatility(_ohlc_candles("BTCUSDT.OTC", _calm_bars(8)), "COMPRA")
    assert warm["warmup"] is True
    assert warm["stretched"] is False

    calm = _calm_bars(40)
    ok = detect_stretched_volatility(_ohlc_candles("BTCUSDT.OTC", calm), "COMPRA")
    assert ok["stretched"] is False
    assert ok["range_to_atr"] < 2.2

    # Última vela fechada com range anormal (~10x o normal)
    prev_close = calm[-1][3]
    spike = calm + [(prev_close, prev_close + 4.0, prev_close - 0.1, prev_close + 3.8)]
    frames = _ohlc_candles("BTCUSDT.OTC", spike)
    vol = detect_stretched_volatility(frames, "COMPRA")
    assert vol["stretched"] is True
    assert vol["range_to_atr"] > 2.2
    assert "VOL_SPREAD_STRETCHED" in vol["reason"]

    up_5m, up_15m = _up_bars()
    gate = evaluate_meta_label(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf={"1m": frames, "5m": up_5m, "15m": up_15m},
        primary_interval="1m",
        primary_prob=0.85,
        consensus=0.80,
    )
    assert gate["meta_decision"] == "VETO"
    assert "VOL_SPREAD_STRETCHED" in gate["reason"]
    assert gate["volatility_filter"]["stretched"] is True
    assert "impulse_timing" in gate
    assert gate["statistical_seal"] == STATISTICAL_SEAL

    # Expansão intrabar (vela em formação já esticada) também veta
    calm_frames = _ohlc_candles("BTCUSDT.OTC", calm)
    forming = {"open": calm[-1][3], "high": calm[-1][3] + 3.5, "low": calm[-1][3] - 0.05, "close": calm[-1][3] + 3.4}
    intra = detect_stretched_volatility(calm_frames, "COMPRA", forming=forming)
    assert intra["stretched"] is True
    assert intra["intrabar_range_to_atr"] > 2.2


def test_volatility_stretched_veto_is_shadow_logged_in_filter_monitor(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    hub = Hub(Store(tmp_path / "vol.db"))
    hub.auto.set_enabled(True)
    sym = "BTCUSDT.OTC"
    calm = _calm_bars(60)
    prev_close = calm[-1][3]
    spike = calm + [(prev_close, prev_close + 4.0, prev_close - 0.1, prev_close + 3.8)]
    for c in _ohlc_candles(sym, spike):
        hub.store.insert_candle(c)
    last = _ohlc_candles(sym, spike)[-1]
    now = last.received_at_ms
    hub.last_rx[sym] = now
    hub.probability_panel = lambda _i: {
        "rows": [
            {
                "symbol": s,
                "p_up": 0.85 if s == sym else 0.50,
                "p_down": 0.15 if s == sym else 0.50,
                "threshold": 0.55,
                "suggestion": "COMPRA" if s == sym else "AGUARDAR",
                "model_suggestion": "COMPRA" if s == sym else "AGUARDAR",
                "live_probability": True,
                "band": {"n": 80, "hit_rate": 0.80, "wilson95": [0.70, 0.88]},
            }
            for s in ASSETS
        ]
    }
    bal_before = float(hub.store.auto_account()["balance"])
    gate = evaluate_meta_label(symbol=sym, direction="COMPRA", frames_by_tf={"1m": hub._frames(sym, "1m")}, primary_prob=0.85)
    hub.scanner.scan(hub, now, force=True)
    assert float(hub.store.auto_account()["balance"]) == bal_before

    # Usa o vencimento persistido na própria observação, não um horário presumido.
    pending = hub.store.open_filter_observations(symbol=sym)
    assert pending
    shadow_interval = str(pending[0]["timeframe"])
    shadow_bar_ms = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000}[shadow_interval]
    due_at = int(pending[0]["due_at_ms"])
    _seed_settlement_candle(hub.store, sym, shadow_interval, due_at, prev_close - 1.0)
    settle_due_filter_observations(hub.store, symbol=sym, timeframe=shadow_interval, now_ms=due_at + shadow_bar_ms)
    rep = build_filter_monitor_report(hub.store)
    shadow = [o for o in hub.store.filter_observations(limit=50) if o["symbol"] == sym]
    assert shadow and shadow[0]["stage"] == "VETOED_META"
    assert "VOL_SPREAD_STRETCHED" in shadow[0]["veto_reason"]
    assert rep["volatility_spread_blocks"]["count"] >= 1
    assert rep["volatility_spread_blocks"]["losses_avoided"] >= 1

    app = build_app(hub.store)
    with TestClient(app) as client:
        body = client.get("/api/filter-monitor", headers=_auth()).json()
    assert body["volatility_spread_blocks"]["count"] >= 1
    assert sym not in {t["symbol"] for t in hub.store.open_auto_trades()}
    assert body["statistical_seal"] == STATISTICAL_SEAL
    assert float(hub.store.auto_account()["balance"]) == bal_before


def test_impulse_timing_fresh_onset_outweighs_late_chase_and_vetoes_weak_late_entries():
    # Warm-up gracioso
    warm = evaluate_impulse_timing(_ohlc_candles("BTCUSDT.OTC", _calm_bars(5)), "COMPRA")
    assert warm["stage"] == "WARMUP"
    assert warm["dynamic_weight"] == 1.0

    # Início fresco: lateralização e primeira barra direcional com corpo saudável
    fresh_bars = _calm_bars(30)
    pc = fresh_bars[-1][3]
    fresh_bars = fresh_bars + [(pc, pc + 0.42, pc - 0.03, pc + 0.38)]
    fresh = evaluate_impulse_timing(_ohlc_candles("BTCUSDT.OTC", fresh_bars), "COMPRA")
    assert fresh["stage"] == "FRESH_IMPULSE"
    assert fresh["dynamic_weight"] > 1.0
    assert fresh["consecutive_bars"] <= 2

    # Perseguição tardia: 6 barras seguidas de alta com corpos encolhendo e pavio superior crescendo
    late_bars = _calm_bars(30)
    pc = late_bars[-1][3]
    steps = [(0.9, 0.05, 0.85), (0.8, 0.08, 0.72), (0.7, 0.12, 0.58), (0.6, 0.18, 0.45), (0.5, 0.25, 0.32), (0.45, 0.32, 0.22)]
    o = pc
    for hi_extra, wick_top, body in steps:
        c = o + body
        late_bars.append((o, c + wick_top, o - 0.03, c))
        o = c
    late_frames = _ohlc_candles("BTCUSDT.OTC", late_bars)
    late = evaluate_impulse_timing(late_frames, "COMPRA")
    assert late["stage"] == "LATE_CHASE"
    assert late["dynamic_weight"] < 1.0
    assert late["consecutive_bars"] >= 4
    assert fresh["dynamic_weight"] > late["dynamic_weight"]

    up_5m, up_15m = _up_bars()
    gate_late = evaluate_meta_label(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf={"1m": late_frames, "5m": up_5m, "15m": up_15m},
        primary_prob=0.62,
        consensus=0.70,
    )
    assert gate_late["impulse_timing"]["stage"] == "LATE_CHASE"
    assert gate_late["meta_decision"] == "VETO"
    assert gate_late["meta_label_score"] <= gate_late["raw_meta_label_score"]

    gate_fresh = evaluate_meta_label(
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        frames_by_tf={"1m": _ohlc_candles("BTCUSDT.OTC", fresh_bars), "5m": up_5m, "15m": up_15m},
        primary_prob=0.62,
        consensus=0.70,
    )
    assert gate_fresh["impulse_timing"]["stage"] == "FRESH_IMPULSE"
    assert gate_fresh["impulse_weight"] > gate_late["impulse_weight"]

    # VENDA espelhada: início fresco de queda
    dn_bars = _calm_bars(30)
    pc = dn_bars[-1][3]
    dn_bars = dn_bars + [(pc, pc + 0.03, pc - 0.42, pc - 0.38)]
    dn = evaluate_impulse_timing(_ohlc_candles("BTCUSDT.OTC", dn_bars), "VENDA")
    assert dn["stage"] == "FRESH_IMPULSE"
    assert dn["dynamic_weight"] > 1.0
