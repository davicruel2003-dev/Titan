"""O protocolo tem uma ordem só. Veto não abre operação, e o resultado volta para todos."""

from app.auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE, FIXED_STAKE, UNCERTIFIED_LABEL
from app.decision_protocol import ORDER, _card_weight, record_feedback, role_cards, run_protocol
from app.safety import PAPER_ONLY, REAL_ORDERS
from app.store import Store


def _falling(n=40):
    rows = []
    for i in range(n):
        close = 120 - i * 0.4
        rows.append({"open": close + 0.2, "high": close + 0.3, "low": close - 0.5, "close": close, "volume": 1})
    return rows


def _rising(n=40):
    rows = []
    for i in range(n):
        close = 100 + i * 0.4
        rows.append({"open": close - 0.2, "high": close + 0.3, "low": close - 0.4, "close": close, "volume": 1})
    return rows


def _base(**extra):
    snapshot = {
        "symbol": "BTCUSDT.OTC",
        "rows": _rising(),
        "wilson_lb": 0.7,
        "p_up": 0.72,
        "threshold": 0.55,
        "probs": {"1m": 0.72, "5m": 0.6, "15m": 0.58, "30m": 0.57},
        "enabled": True,
        "fresh": True,
        "price": 120.0,
        "now_ms": 1_700_000_000_000,
        "settled": [],
        "open_trades": [],
        "balance": 20.0,
        "blocked_keys": set(),
        "loss_context_key": None,
    }
    snapshot.update(extra)
    return snapshot


def test_protocol_order_and_cards():
    cards = role_cards()
    assert [card["id"] for card in cards] == [
        "tendencia", "sr", "anatomia", "padroes", "momentum", "volatilidade", "regime", "expectativa", "risco", "rede",
    ]
    for card in cards:
        for field in ("mission", "tools", "inputs", "vote", "trusted_regimes", "muted_regimes", "default_weight"):
            assert field in card
    result = run_protocol(_base())
    assert [stage["id"] for stage in result["trace"]["stages"]] == list(ORDER)
    assert result["verdict"] in ("COMPRA", "VENDA", "AGUARDAR")
    assert result["expiry"] in ("1m", "5m", "15m", "30m")
    assert len(result["trace"]["votes"]) == 10


def test_any_stage_can_veto_and_none_can_force():
    blocked = run_protocol(_base(balance=19, settled=[{"symbol": "ETHUSDT.OTC", "result": "LOSS", "pnl": -1, "closed_at_ms": 1_700_000_000_000}]))
    assert blocked["verdict"] == "AGUARDAR"
    assert blocked["reason"] == "stop diário 3%"
    disagree = run_protocol(_base(rows=_falling(), p_up=0.8, wilson_lb=0.7))
    assert disagree["verdict"] == "AGUARDAR"
    assert disagree["reason"] == "rede e consenso discordam"
    no_edge = run_protocol(_base(wilson_lb=0.4))
    assert no_edge["verdict"] == "AGUARDAR"
    assert no_edge["reason"] == "E<=0"
    quiet = run_protocol(_base(rows=[]))
    assert quiet["verdict"] == "AGUARDAR"


def test_feedback_updates_every_component(tmp_path):
    store = Store(tmp_path / "loop.db")
    now = 1_700_000_000_000
    store.add_auto_trade(
        {
            "symbol": "BTCUSDT.OTC",
            "direction": "COMPRA",
            "stake": FIXED_STAKE,
            "label": UNCERTIFIED_LABEL,
            "certified": False,
            "payout_source": "SUPOSTO_NAO_AUTENTICADO",
            "payout_rate": ASSUMED_PAYOUT_RATE,
            "payout_label": ASSUMED_PAYOUT_LABEL,
            "result": "LOSS",
            "pnl": -1,
            "balance_after": 19,
            "opened_at_ms": now - 120_000,
            "closed_at_ms": now - 60_000,
            "horizon": 1,
            "entry_close": 100,
            "interval": "1m",
            "signal_source": "suggestion",
        }
    )
    key = "BTCUSDT.OTC|1m:1|protocolo|trend|corpo"
    report = record_feedback(store, {
        "trade_key": "BTCUSDT.OTC|loss|1",
        "recorded_at_ms": now - 60_000,
        "symbol": "BTCUSDT.OTC",
        "expiry": "1m:1",
        "method": "protocolo",
        "direction": "COMPRA",
        "result": "LOSS",
        "regime": "trend",
        "pattern": "corpo",
        "context_key": key,
        "reason": "perda",
        "features": {
            "regime": "trend",
            "tools_used": ["ema", "trendline"],
            "tools": [
                {"id": "ema", "directional_signal": "COMPRA"},
                {"id": "trendline", "directional_signal": "COMPRA"},
            ],
            "pattern": "corpo",
        },
        "entry_close": 100,
        "exit_close": 99,
    })
    assert report["samples"] == 1
    assert report["usefulness"]
    assert report["quarantine"][0]["status"] == "em análise"
    assert report["quarantine"][0]["context_key"] == key
    assert report["pause"]["paused"] is True
    assert report["pause"]["reason"].startswith("PAUSA:")
    assert PAPER_ONLY == "ACTIVE" and REAL_ORDERS == 0

def test_unlocked_mode_cannot_bypass_negative_expectancy():
    result = run_protocol(_base(wilson_lb=0.4, unlocked_paper=True))
    assert result["verdict"] == "AGUARDAR"
    expectancy_stage = next(stage for stage in result["trace"]["stages"] if stage["id"] == "h")
    assert expectancy_stage["pass"] is False
    assert expectancy_stage["detail"] == "E=-0.28"


def test_protocol_records_the_primary_timeframe():
    result = run_protocol(_base(primary_interval="15m"))
    assert result["trace"]["primary_interval"] == "15m"



def test_agent_card_weight_penalizes_recent_tool_drift_per_timeframe():
    card = {"tools": ["ema"], "default_weight": 1.0}
    stats = {
        ("ema", "trend", "1m"): {
            "n_oos": 30,
            "wilson_lb": 0.82,
            "drift_detected": True,
        },
        ("ema", "trend", "5m"): {
            "n_oos": 30,
            "wilson_lb": 0.82,
            "drift_detected": False,
        },
    }
    assert _card_weight(card, "trend", stats, "1m") == 0.5
    assert _card_weight(card, "trend", stats, "5m") == 0.82
