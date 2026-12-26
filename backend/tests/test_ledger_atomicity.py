"""Regressões de atomicidade dos ledgers PAPER e experimental."""

import sqlite3

import pytest

from app.experimental import ExperimentalLedger, is_exact_due_candle
from app.paper import PaperEngine
from app.store import Store
from app.candles import Candle


def _paper_open(engine):
    return engine.try_open(
        decision_id=None,
        symbol="BTCUSDT.OTC",
        direction="COMPRA",
        approved=True,
        now_ms=1_700_000_040_000,
        horizon=1,
        entry_close=100.0,
        open_symbols=[],
        correlations={},
        day_key="2026-12-25",
    )


def _reject_audit(store, kind):
    with store._lock:
        store._conn.execute(
            f"""CREATE TRIGGER reject_{kind}
                BEFORE INSERT ON audit
                WHEN NEW.kind='{kind}'
                BEGIN SELECT RAISE(ABORT, 'audit unavailable'); END"""
        )
        store._conn.commit()


def test_paper_open_rolls_back_trade_and_account_when_audit_fails(tmp_path):
    store = Store(tmp_path / "paper-open.db")
    engine = PaperEngine(store)
    before = store.account()
    _reject_audit(store, "paper_open")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        _paper_open(engine)
    assert store.open_trades() == []
    after = store.account()
    assert after["balance"] == before["balance"]
    assert after["exposure"] == before["exposure"]
    assert after["stake"] == before["stake"]
    assert store.recent_audit("paper_open") == []
    store.close()


def test_paper_settlement_rolls_back_trade_and_account_when_audit_fails(tmp_path):
    store = Store(tmp_path / "paper-settle.db")
    engine = PaperEngine(store)
    assert _paper_open(engine)["opened"] is True
    trade = store.open_trades()[0]
    before = store.account()
    _reject_audit(store, "paper_settle")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        engine.settle(trade, 101.0, trade["opened_at_ms"] + 60_000, "2026-12-25")
    assert len(store.open_trades()) == 1
    after = store.account()
    assert after["balance"] == before["balance"]
    assert after["exposure"] == before["exposure"]
    assert after["wins"] == before["wins"]
    assert store.recent_audit("paper_settle") == []
    store.close()


def test_experimental_open_rolls_back_trade_and_account_when_audit_fails(tmp_path):
    store = Store(tmp_path / "experimental-open.db")
    ledger = ExperimentalLedger(store)
    before = store.experimental_account()
    _reject_audit(store, "experimental_open")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        ledger.try_open(
            symbol="BTCUSDT.OTC", direction="COMPRA", now_ms=1_700_000_040_000,
            horizon=1, entry_close=100.0, interval="1m",
            payout_profit_fraction=None, manual=True,
        )
    assert store.open_experimental() == []
    after = store.experimental_account()
    assert after["balance"] == before["balance"]
    assert after["stake"] == before["stake"]
    assert store.recent_audit("experimental_open") == []
    store.close()


def test_experimental_settlement_rolls_back_trade_and_account_when_audit_fails(tmp_path):
    store = Store(tmp_path / "experimental-settle.db")
    ledger = ExperimentalLedger(store)
    opened = ledger.try_open(
        symbol="BTCUSDT.OTC", direction="COMPRA", now_ms=1_700_000_040_000,
        horizon=1, entry_close=100.0, interval="1m",
        payout_profit_fraction=None, manual=True,
    )
    assert opened["opened"] is True
    trade = store.open_experimental()[0]
    before = store.experimental_account()
    _reject_audit(store, "experimental_settle")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        ledger.settle(trade, 101.0, trade["opened_at_ms"] + 60_000)
    assert len(store.open_experimental()) == 1
    after = store.experimental_account()
    assert after["balance"] == before["balance"]
    assert after["wins"] == before["wins"]
    assert store.recent_audit("experimental_settle") == []
    store.close()


def test_experimental_due_requires_exact_complete_integrity_checked_m1_close():
    trade = {"symbol": "BTCUSDT.OTC", "opened_at_ms": 1_700_000_040_000, "horizon": 1, "interval": "5m"}
    due_open = trade["opened_at_ms"] + 300_000 - 60_000
    valid = Candle("BTCUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, "LIVE_WS", due_open + 60_000)
    assert is_exact_due_candle(trade, valid) is True
    padded_source = Candle("BTCUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, " LIVE_WS ", due_open + 60_000)
    assert is_exact_due_candle(trade, padded_source) is True
    wrong_symbol = Candle("ETHUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, "LIVE_WS", due_open + 60_000)
    assert is_exact_due_candle(trade, wrong_symbol) is False
    late = Candle("BTCUSDT.OTC", "1m", due_open + 60_000, 100, 101, 99, 101, 1, "LIVE_WS", due_open + 120_000)
    assert is_exact_due_candle(trade, late) is False
    incomplete = Candle("BTCUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, "LIVE_WS", due_open + 60_000, complete=False)
    assert is_exact_due_candle(trade, incomplete) is False
    invalid = Candle("BTCUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, "LIVE_WS", due_open + 60_000, integrity_ok=False)
    assert is_exact_due_candle(trade, invalid) is False
    historical = Candle("BTCUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, "BACKFILL", due_open + 60_000)
    assert is_exact_due_candle(trade, historical) is False
    delayed = Candle("BTCUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, "LIVE_WS", due_open + 60_000 + 120_001)
    assert is_exact_due_candle(trade, delayed) is False
    premature = Candle("BTCUSDT.OTC", "1m", due_open, 100, 101, 99, 101, 1, "LIVE_WS", due_open + 60_000 - 5_001)
    assert is_exact_due_candle(trade, premature) is False


def test_open_audit_records_the_committed_trade_id(tmp_path):
    paper_store = Store(tmp_path / "paper-audit-id.db")
    paper_engine = PaperEngine(paper_store)
    paper_opened = _paper_open(paper_engine)
    paper_audit = paper_store.recent_audit("paper_open", limit=1)[0]
    assert paper_audit["payload"]["trade_id"] == paper_opened["trade_id"]
    paper_store.close()

    experimental_store = Store(tmp_path / "experimental-audit-id.db")
    ledger = ExperimentalLedger(experimental_store)
    opened = ledger.try_open(
        symbol="BTCUSDT.OTC", direction="COMPRA", now_ms=1_700_000_040_000,
        horizon=1, entry_close=100.0, interval="1m",
        payout_profit_fraction=None, manual=True,
    )
    audit = experimental_store.recent_audit("experimental_open", limit=1)[0]
    assert audit["payload"]["trade_id"] == opened["trade_id"]
    experimental_store.close()


def test_experimental_atomic_open_rejects_duplicate_symbol(tmp_path):
    store = Store(tmp_path / "experimental-duplicate.db")
    ledger = ExperimentalLedger(store)
    opened = ledger.try_open(
        symbol="BTCUSDT.OTC", direction="COMPRA", now_ms=1_700_000_040_000,
        horizon=1, entry_close=100.0, interval="1m",
        payout_profit_fraction=None, manual=True,
    )
    assert opened["opened"] is True
    expected = store.experimental_account()
    with pytest.raises(RuntimeError, match="já existe sugestão experimental aberta"):
        store.open_experimental_trade_atomic(
            {
                "symbol": "BTCUSDT.OTC", "direction": "VENDA", "stake": 0.4,
                "payout_source": "MANUAL", "payout_rate": None, "result": None,
                "pnl": None, "balance_after": None, "opened_at_ms": 1_700_000_100_000,
                "closed_at_ms": None, "horizon": 1, "entry_close": 101.0, "interval": "1m",
            },
            dict(expected),
            {"symbol": "BTCUSDT.OTC", "direction": "VENDA"},
            expected_account=expected,
        )
    assert len(store.open_experimental()) == 1
    assert len(store.recent_audit("experimental_open")) == 1
    store.close()


def _reject_account_update(store, table):
    with store._lock:
        store._conn.execute(
            f"""CREATE TRIGGER reject_{table}_update
                BEFORE UPDATE ON {table}
                BEGIN SELECT RAISE(ABORT, 'account update unavailable'); END"""
        )
        store._conn.commit()


def test_paper_open_rolls_back_when_account_update_fails(tmp_path):
    store = Store(tmp_path / "paper-account-open.db")
    engine = PaperEngine(store)
    before = store.account()
    _reject_account_update(store, "paper_account")
    with pytest.raises(sqlite3.IntegrityError, match="account update unavailable"):
        _paper_open(engine)
    assert store.open_trades() == []
    after = store.account()
    assert after["balance"] == before["balance"]
    assert after["exposure"] == before["exposure"]
    assert store.recent_audit("paper_open") == []
    store.close()


def test_experimental_open_rolls_back_when_account_update_fails(tmp_path):
    store = Store(tmp_path / "experimental-account-open.db")
    ledger = ExperimentalLedger(store)
    before = store.experimental_account()
    _reject_account_update(store, "experimental_account")
    with pytest.raises(sqlite3.IntegrityError, match="account update unavailable"):
        ledger.try_open(
            symbol="BTCUSDT.OTC", direction="COMPRA", now_ms=1_700_000_040_000,
            horizon=1, entry_close=100.0, interval="1m",
            payout_profit_fraction=None, manual=True,
        )
    assert store.open_experimental() == []
    after = store.experimental_account()
    assert after["balance"] == before["balance"]
    assert store.recent_audit("experimental_open") == []
    store.close()

def test_paper_open_rejects_stale_account_snapshot(tmp_path):
    store = Store(tmp_path / "paper-stale-open.db")
    expected = store.account()
    changed = dict(expected)
    changed["day_pnl"] = float(changed["day_pnl"]) + 1.0
    store.save_account(changed)
    account_fields = dict(expected)
    account_fields["exposure"] = float(account_fields["exposure"]) + 0.4
    with pytest.raises(RuntimeError, match="conta PAPER mudou"):
        store.open_paper_trade_atomic(
            {
                "decision_id": None, "symbol": "BTCUSDT.OTC", "direction": "COMPRA",
                "stake": 0.4, "payout_source": "HIPOTETICO", "payout_rate": 0.8,
                "result": None, "pnl": None, "balance_after": None,
                "opened_at_ms": 1_700_000_040_000, "closed_at_ms": None,
                "horizon": 1, "entry_close": 100.0,
            },
            account_fields, {"symbol": "BTCUSDT.OTC"}, expected_account=expected,
        )
    assert store.open_trades() == []
    assert store.account()["day_pnl"] == changed["day_pnl"]
    store.close()


def test_paper_settlement_rejects_stale_account_snapshot(tmp_path):
    store = Store(tmp_path / "paper-stale-settle.db")
    engine = PaperEngine(store)
    assert _paper_open(engine)["opened"] is True
    trade = store.open_trades()[0]
    expected = store.account()
    changed = dict(expected)
    changed["day_pnl"] = float(changed["day_pnl"]) + 1.0
    store.save_account(changed)
    with pytest.raises(RuntimeError, match="conta PAPER mudou"):
        store.settle_paper_trade_atomic(
            trade["id"], "WIN", 0.32, float(changed["balance"]) + 0.32,
            trade["opened_at_ms"] + 60_000, dict(expected),
            {"trade_id": trade["id"], "result": "WIN"}, expected_account=expected,
        )
    assert len(store.open_trades()) == 1
    store.close()


def test_experimental_open_rejects_stale_account_snapshot(tmp_path):
    store = Store(tmp_path / "experimental-stale-open.db")
    expected = store.experimental_account()
    changed = dict(expected)
    changed["balance"] = float(changed["balance"]) + 1.0
    store.save_experimental_account(changed)
    with pytest.raises(RuntimeError, match="conta experimental mudou"):
        store.open_experimental_trade_atomic(
            {
                "symbol": "BTCUSDT.OTC", "direction": "COMPRA", "stake": 0.4,
                "payout_source": "HIPOTETICO", "payout_rate": 0.8, "result": None,
                "pnl": None, "balance_after": None, "opened_at_ms": 1_700_000_040_000,
                "closed_at_ms": None, "horizon": 1, "entry_close": 100.0, "interval": "1m",
            },
            dict(expected), {"symbol": "BTCUSDT.OTC"}, expected_account=expected,
        )
    assert store.open_experimental() == []
    assert store.experimental_account()["balance"] == changed["balance"]
    store.close()


def test_experimental_settlement_rejects_stale_account_snapshot(tmp_path):
    store = Store(tmp_path / "experimental-stale-settle.db")
    ledger = ExperimentalLedger(store)
    opened = ledger.try_open(
        symbol="BTCUSDT.OTC", direction="COMPRA", now_ms=1_700_000_040_000,
        horizon=1, entry_close=100.0, interval="1m",
        payout_profit_fraction=None, manual=True,
    )
    trade = store.open_experimental()[0]
    expected = store.experimental_account()
    changed = dict(expected)
    changed["balance"] = float(changed["balance"]) + 1.0
    store.save_experimental_account(changed)
    with pytest.raises(RuntimeError, match="conta experimental mudou"):
        store.settle_experimental_trade_atomic(
            trade["id"], "WIN", 0.0, float(expected["balance"]),
            trade["opened_at_ms"] + 60_000, dict(expected),
            {"trade_id": trade["id"], "result": "WIN"}, expected_account=expected,
        )
    assert len(store.open_experimental()) == 1
    assert opened["opened"] is True
    store.close()




def test_atomic_paper_and_experimental_open_are_attached_to_active_session(tmp_path):
    store = Store(tmp_path / "atomic-session-link.db")
    session = store.archive_and_open_session(1_800_000_000_000)
    session_id = session["session_id"]

    paper_engine = PaperEngine(store)
    paper = _paper_open(paper_engine)
    assert paper["opened"] is True
    paper_open = store.open_trades()
    assert len(paper_open) == 1
    assert paper_open[0]["session_id"] == session_id

    experimental = ExperimentalLedger(store)
    opened = experimental.try_open(
        symbol="ETHUSDT.OTC", direction="COMPRA", now_ms=1_800_000_040_000,
        horizon=1, entry_close=100.0, interval="1m",
        payout_profit_fraction=None, manual=True,
    )
    assert opened["opened"] is True
    experimental_open = store.open_experimental()
    assert len(experimental_open) == 1
    assert experimental_open[0]["session_id"] == session_id

    # Os dois ledgers permanecem visíveis ao mecanismo de liquidação da sessão atual.
    paper_engine.settle(paper_open[0], 101.0, paper_open[0]["opened_at_ms"] + 60_000, "2027-01-15")
    experimental.settle(
        experimental_open[0], 101.0, experimental_open[0]["opened_at_ms"] + 60_000
    )
    assert store.open_trades() == []
    assert store.open_experimental() == []
    assert store.trades(limit=1)[0]["session_id"] == session_id
    assert store.experimental_trades(limit=1)[0]["session_id"] == session_id
    store.close()



def test_session_reset_cancels_open_paper_and_experimental_trades_atomically(tmp_path):
    store = Store(tmp_path / "session-reset-cancels-ledgers.db")
    first = store.archive_and_open_session(1_800_000_000_000)
    session_id = first["session_id"]

    paper_engine = PaperEngine(store)
    paper = _paper_open(paper_engine)
    assert paper["opened"] is True

    experimental = ExperimentalLedger(store)
    exp = experimental.try_open(
        symbol="ETHUSDT.OTC", direction="COMPRA", now_ms=1_800_000_040_000,
        horizon=1, entry_close=100.0, interval="1m",
        payout_profit_fraction=None, manual=True,
    )
    assert exp["opened"] is True
    assert len(store.open_trades()) == 1
    assert len(store.open_experimental()) == 1

    reset_at = 1_800_000_120_000
    second = store.archive_and_open_session(reset_at)
    assert second["archived_session_id"] == session_id
    assert store.open_trades() == []
    assert store.open_experimental() == []

    paper_row = store.trades(limit=1)[0]
    experimental_row = store.experimental_trades(limit=1)[0]
    assert paper_row["result"] == "CANCELED"
    assert paper_row["pnl"] == 0.0
    assert paper_row["closed_at_ms"] == reset_at
    assert paper_row["session_id"] == session_id
    assert experimental_row["result"] == "CANCELED"
    assert experimental_row["pnl"] == 0.0
    assert experimental_row["closed_at_ms"] == reset_at
    assert experimental_row["session_id"] == session_id

    audit = store.recent_audit("paper_ledgers_cancel_on_session_reset", limit=1)[0]
    assert audit["payload"]["paper_canceled_open_trades"] == 1
    assert audit["payload"]["experimental_canceled_open_trades"] == 1
    assert store.account()["balance"] == 20.0
    assert store.account()["exposure"] == 0.0
    assert store.experimental_account()["balance"] == 20.0
    store.close()



def test_session_reset_rolls_back_all_ledger_cancellations_when_audit_fails(tmp_path):
    store = Store(tmp_path / "session-reset-rollback.db")
    first = store.archive_and_open_session(1_800_000_000_000)
    session_id = first["session_id"]

    paper_engine = PaperEngine(store)
    assert _paper_open(paper_engine)["opened"] is True
    experimental = ExperimentalLedger(store)
    assert experimental.try_open(
        symbol="ETHUSDT.OTC", direction="COMPRA", now_ms=1_800_000_040_000,
        horizon=1, entry_close=100.0, interval="1m",
        payout_profit_fraction=None, manual=True,
    )["opened"] is True

    paper_before = store.account()
    experimental_before = store.experimental_account()
    _reject_audit(store, "paper_ledgers_cancel_on_session_reset")

    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        store.archive_and_open_session(1_800_000_120_000)

    # A falha de auditoria não pode deixar sessão parcialmente resetada.
    assert store.current_session_id() == session_id
    assert len(store.open_trades()) == 1
    assert len(store.open_experimental()) == 1
    assert store.trades(limit=1)[0]["result"] is None
    assert store.experimental_trades(limit=1)[0]["result"] is None
    assert store.account()["balance"] == paper_before["balance"]
    assert store.account()["exposure"] == paper_before["exposure"]
    assert store.experimental_account()["balance"] == experimental_before["balance"]
    store.close()



def test_paper_settlement_requires_fresh_complete_integrity_checked_live_m1():
    from app.service import is_valid_paper_settlement_candle

    opened = 1_800_000_000_000
    close_at = opened + 60_000
    valid = Candle("BTCUSDT.OTC", "1m", opened, 100, 101, 99, 101, 1, "LIVE_WS", close_at)
    assert is_valid_paper_settlement_candle(valid) is True
    padded_source = Candle("BTCUSDT.OTC", "1m", opened, 100, 101, 99, 101, 1, " LIVE_WS ", close_at)
    assert is_valid_paper_settlement_candle(padded_source) is True

    historical = Candle("BTCUSDT.OTC", "1m", opened, 100, 101, 99, 101, 1, "BACKFILL", close_at)
    assert is_valid_paper_settlement_candle(historical) is False
    wrong_interval = Candle("BTCUSDT.OTC", "5m", opened, 100, 101, 99, 101, 1, "LIVE_WS", close_at)
    assert is_valid_paper_settlement_candle(wrong_interval) is False
    incomplete = Candle("BTCUSDT.OTC", "1m", opened, 100, 101, 99, 101, 1, "LIVE_WS", close_at, complete=False)
    assert is_valid_paper_settlement_candle(incomplete) is False
    invalid = Candle("BTCUSDT.OTC", "1m", opened, 100, 101, 99, 101, 1, "LIVE_WS", close_at, integrity_ok=False)
    assert is_valid_paper_settlement_candle(invalid) is False
    too_late = Candle("BTCUSDT.OTC", "1m", opened, 100, 101, 99, 101, 1, "LIVE_WS", close_at + 120_001)
    assert is_valid_paper_settlement_candle(too_late) is False
    too_early = Candle("BTCUSDT.OTC", "1m", opened, 100, 101, 99, 101, 1, "LIVE_WS", close_at - 5_001)
    assert is_valid_paper_settlement_candle(too_early) is False


def test_hypothetical_payout_update_rolls_back_account_when_audit_fails(tmp_path):
    store = Store(tmp_path / "paper-payout-rollback.db")
    engine = PaperEngine(store)
    before = store.account()
    _reject_audit(store, "hypothetical_payout")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        engine.set_hypothetical_payout(80.0)
    after = store.account()
    assert after["hypothetical_payout"] == before["hypothetical_payout"]
    assert store.recent_audit("hypothetical_payout") == []
    store.close()


def test_experimental_capital_pause_rolls_back_account_when_audit_fails(tmp_path):
    store = Store(tmp_path / "experimental-pause-rollback.db")
    ledger = ExperimentalLedger(store)
    before = store.experimental_account()
    depleted = dict(before)
    depleted["balance"] = 0.0
    store.save_experimental_account(depleted)
    _reject_audit(store, "experimental_capital_pause")
    with pytest.raises(sqlite3.IntegrityError, match="audit unavailable"):
        ledger.try_open(
            symbol="BTCUSDT.OTC", direction="COMPRA", now_ms=1_700_000_040_000,
            horizon=1, entry_close=100.0, interval="1m",
            payout_profit_fraction=None, manual=True,
        )
    after = store.experimental_account()
    assert after["status"] == depleted["status"]
    assert after["balance"] == depleted["balance"]
    assert store.recent_audit("experimental_capital_pause") == []
    store.close()


def test_paper_account_atomic_update_rejects_stale_snapshot(tmp_path):
    store = Store(tmp_path / "paper-account-stale.db")
    expected = store.account()
    changed = dict(expected)
    changed["balance"] = float(changed["balance"]) + 1.0
    store.save_account(changed)
    update = dict(expected)
    update["hypothetical_payout"] = 0.8
    with pytest.raises(RuntimeError, match="conta PAPER mudou"):
        store.set_paper_account_atomic(
            update, "hypothetical_payout",
            {"payout_profit_fraction": 0.8}, expected_account=expected,
        )
    assert store.account()["balance"] == changed["balance"]
    assert store.account()["hypothetical_payout"] == expected["hypothetical_payout"]
    assert store.recent_audit("hypothetical_payout") == []
    store.close()


def test_experimental_account_atomic_update_rejects_stale_snapshot(tmp_path):
    store = Store(tmp_path / "experimental-account-stale.db")
    expected = store.experimental_account()
    changed = dict(expected)
    changed["balance"] = float(changed["balance"]) + 1.0
    store.save_experimental_account(changed)
    update = dict(expected)
    update["status"] = "PAUSA_CAPITAL"
    with pytest.raises(RuntimeError, match="conta experimental mudou"):
        store.set_experimental_account_atomic(
            update, "experimental_capital_pause",
            {"reason": "stale snapshot"}, expected_account=expected,
        )
    assert store.experimental_account()["balance"] == changed["balance"]
    assert store.experimental_account()["status"] == expected["status"]
    assert store.recent_audit("experimental_capital_pause") == []
    store.close()


def test_atomic_auxiliary_account_updates_commit_account_and_audit_together(tmp_path):
    store = Store(tmp_path / "auxiliary-account-commit.db")
    paper_before = store.account()
    paper_update = dict(paper_before)
    paper_update["hypothetical_payout"] = 0.8
    store.set_paper_account_atomic(
        paper_update, "hypothetical_payout",
        {"payout_profit_fraction": 0.8}, expected_account=paper_before,
    )
    assert store.account()["hypothetical_payout"] == 0.8
    assert store.recent_audit("hypothetical_payout", limit=1)[0]["payload"]["payout_profit_fraction"] == 0.8

    experimental_before = store.experimental_account()
    experimental_update = dict(experimental_before)
    experimental_update["status"] = "PAUSA_CAPITAL"
    store.set_experimental_account_atomic(
        experimental_update, "experimental_capital_pause",
        {"reason": "balance below fixed stake"}, expected_account=experimental_before,
    )
    assert store.experimental_account()["status"] == "PAUSA_CAPITAL"
    assert store.recent_audit("experimental_capital_pause", limit=1)[0]["payload"]["reason"] == "balance below fixed stake"
    store.close()
