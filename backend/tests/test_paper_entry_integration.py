from app.paper import PaperEngine
from app.service import _paper_entry_allowed
from app.store import Store


def test_unlocked_decision_opens_and_settles_paper_trade_without_money_pnl(tmp_path):
    store = Store(tmp_path / "paper-integration.db")
    try:
        engine = PaperEngine(store)
        decision = {"approved": False, "unlocked_paper_mode": True}

        opened = engine.try_open(
            decision_id=None,
            symbol="BTCUSDT.OTC",
            direction="COMPRA",
            approved=_paper_entry_allowed(decision),
            now_ms=1_800_000_000_000,
            horizon=1,
            entry_close=100.0,
            open_symbols=[],
            correlations={},
            day_key="2026-12-22",
        )

        assert opened["opened"] is True
        trades = store.open_trades()
        assert len(trades) == 1
        trade = trades[0]
        assert trade["payout_source"] == "BLOQUEADO_SEM_PAYOUT"

        account_after_open = store.account()
        assert account_after_open["exposure"] == trade["stake"]
        assert account_after_open["balance"] == 20.0

        settled = engine.settle(
            trade,
            exit_close=101.0,
            now_ms=1_800_000_060_000,
            day_key="2026-12-22",
        )

        assert settled["result"] == "WIN_DIRECAO"
        assert settled["pnl"] is None
        assert store.open_trades() == []
        assert store.trades(1)[0]["result"] == "WIN_DIRECAO"
        account_after_settle = store.account()
        assert account_after_settle["exposure"] == 0.0
        assert account_after_settle["balance"] == 20.0
    finally:
        store.close()


def test_hub_runs_decision_and_opens_unlocked_paper_entry_end_to_end(monkeypatch, tmp_path):
    import time

    from app import service as service_module
    from app.candles import Candle

    symbol = "BTCUSDT.OTC"
    now = (int(time.time() * 1000) // 60_000) * 60_000
    store = Store(tmp_path / "hub-paper-flow.sqlite3")
    try:
        monkeypatch.setattr(
            service_module,
            "load_artifact",
            lambda: {
                "assets": {symbol: {"approved": False, "timeframe": "1m", "horizon": 1}},
                "approved": [],
                "correlations": {},
            },
        )
        hub = service_module.Hub(store)
        hub.status = "CONECTADO"
        hub.last_rx[symbol] = int(time.time() * 1000)
        hub._settle_due = lambda candle: None
        hub._touch_experimental = lambda candle: None
        hub._auto_consider = lambda candle, decision, fresh: None

        candles = []
        for index in range(30):
            opened = now - (30 - index) * 60_000
            candle = Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=opened,
                open=100.0 + index,
                high=101.0 + index,
                low=99.0 + index,
                close=100.5 + index,
                volume=1.0,
                source="REST_HISTORICAL",
                received_at_ms=opened + 60_000,
                complete=True,
                integrity_ok=True,
            )
            assert store.insert_candle(candle) is True
            candles.append(candle)

        def fake_decide(*args, **kwargs):
            assert kwargs["allow_unlocked_paper"] is True
            return {
                "signal": "COMPRA",
                "approved": False,
                "unlocked_paper_mode": True,
                "horizon": 1,
                "p_up": 0.70,
                "p_down": 0.30,
                "confidence": 0.40,
                "consensus": 0.80,
                "regime": "TENDENCIA_ALTA",
                "justification": "teste controlado do fluxo Paper desbloqueado",
                "votes": [],
            }

        monkeypatch.setattr(service_module, "decide", fake_decide)
        hub._on_closed_m1(candles[-1])

        decisions = store._conn.execute(
            "SELECT signal, provenance FROM decisions WHERE symbol=?", (symbol,)
        ).fetchall()
        assert len(decisions) == 1
        assert decisions[0]["signal"] == "COMPRA"
        assert decisions[0]["provenance"] == "LIVE_WS"

        open_trades = store.open_trades()
        assert len(open_trades) == 1
        assert open_trades[0]["symbol"] == symbol
        assert open_trades[0]["direction"] == "COMPRA"
        assert open_trades[0]["payout_source"] == "BLOQUEADO_SEM_PAYOUT"
        assert store.account()["balance"] == 20.0
        assert store.account()["exposure"] == open_trades[0]["stake"]
    finally:
        store.close()


def test_hub_does_not_open_unlocked_paper_when_engine_withholds_unlock(monkeypatch, tmp_path):
    import time

    from app import service as service_module
    from app.candles import Candle

    symbol = "BTCUSDT.OTC"
    now = (int(time.time() * 1000) // 60_000) * 60_000
    store = Store(tmp_path / "hub-paper-blocked.sqlite3")
    try:
        monkeypatch.setattr(
            service_module,
            "load_artifact",
            lambda: {
                "assets": {symbol: {"approved": False, "timeframe": "1m", "horizon": 1}},
                "approved": [],
                "correlations": {},
            },
        )
        hub = service_module.Hub(store)
        hub.status = "CONECTADO"
        hub.last_rx[symbol] = int(time.time() * 1000)
        hub._settle_due = lambda candle: None
        hub._touch_experimental = lambda candle: None
        hub._auto_consider = lambda candle, decision, fresh: None

        candles = []
        for index in range(30):
            opened = now - (30 - index) * 60_000
            candle = Candle(
                symbol=symbol,
                interval="1m",
                open_time_ms=opened,
                open=100.0 + index,
                high=101.0 + index,
                low=99.0 + index,
                close=100.5 + index,
                volume=1.0,
                source="REST_HISTORICAL",
                received_at_ms=opened + 60_000,
                complete=True,
                integrity_ok=True,
            )
            assert store.insert_candle(candle) is True
            candles.append(candle)

        monkeypatch.setattr(
            service_module,
            "decide",
            lambda *args, **kwargs: {
                "signal": "COMPRA",
                "approved": False,
                "unlocked_paper_mode": False,
                "horizon": 1,
                "p_up": 0.70,
                "p_down": 0.30,
                "confidence": 0.40,
                "consensus": 0.80,
                "regime": "TENDENCIA_ALTA",
                "justification": "teste de bloqueio sem autorização Paper",
                "votes": [],
            },
        )
        hub._on_closed_m1(candles[-1])

        assert store.open_trades() == []
        assert store.account()["exposure"] == 0.0
        assert store.account()["balance"] == 20.0
    finally:
        store.close()
