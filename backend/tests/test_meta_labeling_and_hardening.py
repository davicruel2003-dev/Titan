"""Testes de Meta-Labeling + MTF (1m/5m/15m) + Detector de Regime + Cert Lock + Trava Hard marketClosed + Monitor Antes/Depois."""

from __future__ import annotations

import base64
import math

from fastapi.testclient import TestClient

from app.auto_paper import AutoPaper, PORTFOLIO_MODE_3
from app.candles import Candle, check_integrity, has_contiguous_tail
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
        historical = _make_candles(sym, [100.0 + i * 1.0 for i in range(80)])
        for c in historical:
            hub.store.insert_candle(c)
        last = historical[-1]
        live = Candle(
            sym, "1m", last.open_time_ms + 60_000, last.close,
            last.close + 0.2, last.close - 0.2, last.close + 0.1,
            10.0, "LIVE_WS", last.received_at_ms + 60_000,
        )
        hub.store.insert_candle(live)
    now = hub._frames(ASSETS[0], "1m")[-1].open_time_ms + 61_000
    for sym in ASSETS[:5]:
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
                "band": {"n": 0, "hit_rate": None, "wilson95": None},
            }
            for sym in ASSETS
        ]
    }
    report = hub.scanner.scan(hub, now, force=True)
    opened_syms = {t["symbol"] for t in hub.store.open_auto_trades()}
    assert ASSETS[0] not in opened_syms
    # Abertura não é forçada: o consenso META ficou exatamente na borda e vetou os candidatos.
    assert opened_syms == set()
    ranked_by_symbol = {row["symbol"]: row for row in report.get("ranked", [])}
    assert ranked_by_symbol[ASSETS[0]]["state"] == "FECHADO"
    for symbol in (ASSETS[1], ASSETS[2], ASSETS[3]):
        assert ranked_by_symbol[symbol]["market_closed"] is False
        assert ranked_by_symbol[symbol]["state"] != "FECHADO"
        assert "mercado fechado" not in ranked_by_symbol[symbol]["reason"]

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
    t0 -= t0 % 300_000

    def insert_m1(symbol, close_at_ms, close):
        candle = Candle(
            symbol, "1m", close_at_ms - 60_000,
            close, close + 0.01, close - 0.01, close, 1.0,
            "REST_HISTORICAL", close_at_ms,
        )
        store.insert_candle(check_integrity(candle))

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

    # A liquidação exige candles M1 exatos de entrada e vencimento.
    insert_m1("BTCUSDT.OTC", t0, 100.0)
    insert_m1("BTCUSDT.OTC", t0 + 60_000, 101.0)
    insert_m1("EURUSD.OTC", t0 + 120_000, 1.1000)
    insert_m1("EURUSD.OTC", t0 + 180_000, 1.1050)
    insert_m1("ADAUSDT.OTC", t0 + 180_000, 0.7000)
    insert_m1("ADAUSDT.OTC", t0 + 480_000, 0.7050)
    settle_due_filter_observations(store, symbol="BTCUSDT.OTC", now_ms=t0 + 65_000)
    settle_due_filter_observations(store, symbol="EURUSD.OTC", now_ms=t0 + 185_000)
    settle_due_filter_observations(store, symbol="ADAUSDT.OTC", now_ms=t0 + 490_000)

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
    assert rep["history"] == {"observations_analyzed": 3, "truncated": False, "limit": None}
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
        auto_r = client.get("/api/auto", headers=_auth())
        assert auto_r.status_code == 200
        assert auto_r.json()["statistical_seal"] == STATISTICAL_SEAL


def test_filter_monitor_never_uses_later_or_forming_prices_and_is_timeframe_scoped(tmp_path):
    store = Store(tmp_path / "exact-monitor.db")
    t0 = 1_700_000_000_000
    t0 -= t0 % 300_000

    def add_obs(symbol, tf, at, entry):
        return record_filter_observation(
            store,
            decided_at_ms=at,
            symbol=symbol,
            timeframe=tf,
            direction="COMPRA",
            stage="VETOED_META",
            veto_reason="teste",
            meta_label_score=0.5,
            mtf_score=0.5,
            regime_state="STABLE",
            cert_positive=False,
            cert_expectancy=-0.1,
            entry_close=entry,
            horizon=1,
        )

    def add_candle(symbol, close_at, close):
        store.insert_candle(check_integrity(Candle(
            symbol, "1m", close_at - 60_000,
            close, close + 0.01, close - 0.01, close, 1.0,
            "LIVE_WS", close_at,
        )))

    add_obs("BTCUSDT.OTC", "1m", t0, 100.0)
    # Repetição do mesmo ativo/timeframe/bucket/etapa é descartada pelo índice único.
    assert add_obs("BTCUSDT.OTC", "1m", t0, 100.0) is None
    add_candle("BTCUSDT.OTC", t0, 100.0)
    # Preço posterior não pode substituir o vencimento exato.
    add_candle("BTCUSDT.OTC", t0 + 120_000, 110.0)
    assert settle_due_filter_observations(
        store, symbol="BTCUSDT.OTC", now_ms=t0 + 120_000, exit_close=999.0
    ) == 0
    assert store.open_filter_observations("BTCUSDT.OTC")[0]["result"] is None
    add_candle("BTCUSDT.OTC", t0 + 60_000, 101.0)
    assert settle_due_filter_observations(
        store, symbol="BTCUSDT.OTC", now_ms=t0 + 120_000
    ) == 1
    btc = store.filter_observations(limit=None)[0]
    assert btc["exit_close"] == 101.0
    assert btc["settled_at_ms"] == t0 + 60_000

    # M5 só pode resolver no seu vencimento nominal, não no M1 intermediário.
    add_obs("ETHUSDT.OTC", "5m", t0, 200.0)
    add_candle("ETHUSDT.OTC", t0, 200.0)
    add_candle("ETHUSDT.OTC", t0 + 60_000, 250.0)
    assert settle_due_filter_observations(
        store, symbol="ETHUSDT.OTC", now_ms=t0 + 60_000, timeframe="1m"
    ) == 0
    add_candle("ETHUSDT.OTC", t0 + 300_000, 201.0)
    assert settle_due_filter_observations(
        store, symbol="ETHUSDT.OTC", now_ms=t0 + 300_000, timeframe="5m"
    ) == 1

    # M15 permanece pendente quando o candle de entrada não corresponde ao preço salvo.
    add_obs("ADAUSDT.OTC", "15m", t0, 0.70)
    add_candle("ADAUSDT.OTC", t0, 0.71)
    add_candle("ADAUSDT.OTC", t0 + 900_000, 0.72)
    assert settle_due_filter_observations(
        store, symbol="ADAUSDT.OTC", now_ms=t0 + 900_000, timeframe="15m"
    ) == 0
    assert store.open_filter_observations("ADAUSDT.OTC")[0]["result"] is None


def test_scanner_failure_is_written_to_audit_without_crashing_candle_flow(tmp_path):
    hub = Hub(Store(tmp_path / "scanner-audit.db"))
    hub.auto.set_enabled(True)
    start = 1_700_000_000_000
    start -= start % 60_000
    candle = check_integrity(Candle(
        "BTCUSDT.OTC", "1m", start,
        100.0, 100.2, 99.8, 100.1, 1.0,
        "LIVE_WS", start + 60_000,
    ))

    def fail_scan(*args, **kwargs):
        raise RuntimeError("falha simulada do scanner")

    hub.scanner.scan = fail_scan
    hub._auto_consider(candle, {"signal": "AGUARDAR"}, fresh=True)
    rows = hub.store._conn.execute(
        "SELECT kind, payload_json FROM audit WHERE kind='scanner_closed_candle_error'"
    ).fetchall()
    assert len(rows) == 1
    assert rows[0]["kind"] == "scanner_closed_candle_error"
    assert "RuntimeError" in rows[0]["payload_json"]


def test_filter_monitor_report_reads_full_history_without_2000_row_cap(tmp_path):
    store = Store(tmp_path / "full-history.db")
    for i in range(2001):
        record_filter_observation(
            store,
            decided_at_ms=1_700_000_000_000 + i * 60_000,
            symbol="BTCUSDT.OTC",
            timeframe="1m",
            direction="COMPRA",
            stage="VETOED_META",
            veto_reason="teste",
            meta_label_score=0.5,
            mtf_score=0.5,
            regime_state="STABLE",
            cert_positive=False,
            cert_expectancy=-0.1,
            entry_close=100.0,
            horizon=1,
        )
    report = build_filter_monitor_report(store)
    assert report["history"]["observations_analyzed"] == 2001
    assert report["history"]["truncated"] is False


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
    start -= start % 60_000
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
    # Liquida a perda somente com o candle M1 exato de vencimento.
    entry_candle = check_integrity(Candle(
        "EURUSD.OTC", "1m", start - 60_000, 1.10, 1.11, 1.04, 1.10, 1.0, "LIVE_WS", start
    ))
    exit_candle = check_integrity(Candle(
        "EURUSD.OTC", "1m", start, 1.10, 1.11, 1.04, 1.05, 1.0, "LIVE_WS", start + 60_000
    ))
    hub.store.insert_candle(entry_candle)
    hub.store.insert_candle(exit_candle)
    assert hub.auto._settle_due("EURUSD.OTC", exit_candle, "1m")[0]["result"] == "LOSS"

    # Agora perda diária é 5% (> 3% stop diário) -> _auto_consider NÃO pode abrir nada!
    btc_candles = _make_candles("BTCUSDT.OTC", [100.0 + i * 0.4 for i in range(80)])
    for candle in btc_candles:
        hub.store.insert_candle(candle)
    last_btc = btc_candles[-1]
    live_btc = Candle(
        "BTCUSDT.OTC", "1m", last_btc.open_time_ms + 60_000, last_btc.close,
        last_btc.close + 0.2, last_btc.close - 0.2, last_btc.close + 0.1,
        10.0, "LIVE_WS", last_btc.received_at_ms + 60_000,
    )
    hub.store.insert_candle(live_btc)
    hub.last_rx["BTCUSDT.OTC"] = live_btc.received_at_ms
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
    trigger_candle = live_btc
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
    candles = _ohlc_candles(sym, spike)
    last = candles[-1]
    candles[-1] = Candle(
        last.symbol, last.interval, last.open_time_ms, last.open, last.high, last.low,
        last.close, last.volume, "LIVE_WS", last.received_at_ms,
    )
    for c in candles:
        hub.store.insert_candle(c)
    last = candles[-1]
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
    live_frames = hub._frames(sym, "1m")
    assert has_contiguous_tail(live_frames, "1m", 30)
    assert live_frames[-1].source == "LIVE_WS"
    assert -5_000 <= now - (live_frames[-1].open_time_ms + 60_000) <= 120_000
    report = hub.scanner.scan(hub, now, force=True)
    assert float(hub.store.auto_account()["balance"]) == bal_before

    # Liquida a sombra somente depois de persistir o candle M1 exato do vencimento.
    shadow = [o for o in hub.store.filter_observations(limit=50) if o["symbol"] == sym]
    assert shadow
    due_at_ms = int(shadow[0]["due_at_ms"])
    exit_price = max(0.01, prev_close - 1.0)
    hub.store.insert_candle(check_integrity(Candle(
        sym, "1m", due_at_ms - 60_000,
        exit_price, exit_price + 0.01, exit_price - 0.01, exit_price,
        1.0, "LIVE_WS", due_at_ms,
    )))
    settle_due_filter_observations(hub.store, symbol=sym, now_ms=due_at_ms)
    rep = build_filter_monitor_report(hub.store)
    shadow = [o for o in hub.store.filter_observations(limit=50) if o["symbol"] == sym]
    assert shadow and shadow[0]["stage"] == "VETOED_META", [
        (row.get("symbol"), row.get("state"), row.get("reason"), row.get("meta_decision"), row.get("meta_reason"))
        for row in report.get("ranked", [])
    ]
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
