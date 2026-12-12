"""A meta de US$ 1.000 na tela é só projeção. A execução continua bloqueada."""

import base64
import math

from fastapi.testclient import TestClient

from app.auto_paper import FIXED_STAKE, AutoPaper
from app.goal import INVIABLE, build_goal, log_growth, project_goal, trades_from_start, trades_to_certify
from app.main import build_app
from app.safety import KELLY, MARTINGALE, MISSION_1000_UNLOCKED, PAPER_ONLY, REAL_ORDERS, safety_snapshot
from app.stats import wilson_interval
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _settle(store, result, trade_id):
    store.add_auto_decision(
        {
            "decided_at_ms": trade_id,
            "symbol": "BTCUSDT.OTC",
            "action": "SETTLE",
            "direction": "COMPRA",
            "reason": "TESTE — NÃO CERTIFICADO",
            "result": result,
            "trade_id": trade_id,
        }
    )


def test_log_growth_and_stake_match_the_formula():
    payout = 0.85
    fraction = 0.02
    report = project_goal(60, 100, payout, fraction, 20)
    growth = 0.60 * math.log(1 + fraction * payout) + 0.40 * math.log(1 - fraction)
    assert report["point"]["g"] == growth
    assert report["point"]["trades"] == math.log(50) / growth
    assert report["breakeven"] == 1 / 1.85
    assert report["stake"] == 0.40
    assert report["payout_label"] == "informado manualmente"
    assert report["payout_autenticado"] == "NÃO AUTENTICADO"
    lower = wilson_interval(60, 100)[0]
    assert report["lower"]["win_rate"] == lower
    assert report["lower"]["g"] == log_growth(lower, payout, fraction)
    assert report["n"] == 100
    assert report["wins"] == 60
    assert lower < report["breakeven"]
    assert report["message"] == INVIABLE
    assert report["point"]["trades"] == trades_from_start(growth)
    assert report["goal_1000_locked"] is True
    assert report["mission_1000_unlocked"] is MISSION_1000_UNLOCKED is False
    assert report["martingale"] == MARTINGALE
    assert report["kelly"] == KELLY
    assert report["real_orders"] == REAL_ORDERS == 0


def test_lower_bound_below_breakeven_counts_the_trades_still_required():
    more = trades_to_certify(60, 100, 1 / 1.85)
    assert more and more > 0
    assert project_goal(60, 100, 0.85, 0.02, 20)["trades_to_certify"] == more
    total = 100 + more
    added = int(round(0.60 * more))
    assert wilson_interval(60 + added, total)[0] > 1 / 1.85
    if more > 1:
        earlier = more - 1
        added_earlier = int(round(0.60 * earlier))
        assert wilson_interval(60 + added_earlier, 100 + earlier)[0] <= 1 / 1.85


def test_rate_at_or_below_breakeven_never_certifies():
    report = project_goal(50, 100, 0.85, 0.02, 40)
    assert report["win_rate"] == 0.50
    assert report["win_rate"] < report["breakeven"]
    assert report["message"] == INVIABLE
    assert report["point"]["g"] <= 0
    assert report["point"]["trades"] is None
    assert report["trades_to_certify"] is None
    assert "por mais operações" in report["certify_note"]
    assert report["stake"] == 0.80


def test_empty_decision_log_does_not_invent_a_win_rate(tmp_path):
    store = Store(tmp_path / "goal.db")
    store.add_auto_decision(
        {
            "decided_at_ms": 1,
            "symbol": "ETHUSDT.OTC",
            "action": "SKIP",
            "direction": "AGUARDAR",
            "reason": "sem entrada",
            "result": None,
            "trade_id": None,
        }
    )
    report = build_goal(store)
    assert report["n"] == 0
    assert report["win_rate"] is None
    assert report["wilson95"] is None
    assert report["point"] is None
    assert report["message"] is None
    assert "ainda não tem operações forward" in report["certify_note"]
    assert report["payout_percent"] == 85
    assert report["fraction_percent"] == 2
    assert report["stake"] == 0.40


def test_goal_reads_settled_forward_decisions_and_leaves_execution_locked(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    flags = safety_snapshot()
    store = Store(tmp_path / "goal-api.db")
    for index in range(60):
        _settle(store, "WIN", index + 1)
    for index in range(40):
        _settle(store, "LOSS", 100 + index)
    _settle(store, "EMPATE", 200)
    app = build_app(store)
    with TestClient(app) as client:
        assert client.get("/api/goal").status_code == 401
        body = client.get("/api/goal", headers=_auth()).json()
        assert body["n"] == 100
        assert body["wins"] == 60
        assert body["losses"] == 40
        assert body["message"] == INVIABLE
        assert body["goal_1000_locked"] is True
        assert body["kelly"] == KELLY
        assert body["martingale"] == MARTINGALE
        custom = client.get("/api/goal?payout_percent=85&fraction_percent=5", headers=_auth()).json()
        assert custom["fraction"] == 0.05
        assert custom["stake"] == 1.0
        clamped = client.get("/api/goal?fraction_percent=9", headers=_auth()).json()
        assert clamped["fraction_percent"] == 5
        auto = AutoPaper(store).state()
        assert auto["stake"] == FIXED_STAKE == 1.0
        assert auto["goal_1000_locked"] is True
        assert auto["mission_1000_unlocked"] is False
        assert client.get("/api/safety", headers=_auth()).json() == flags
        assert PAPER_ONLY == "ACTIVE"
        script = client.get("/static/app.js", headers=_auth()).text
        assert "Meta $1000" in script
        assert "Meta inviável com o acerto atual" in script
        assert "/api/goal" in script
        assert "informado manualmente" in script
        assert "NÃO AUTENTICADO" in script
