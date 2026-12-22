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
