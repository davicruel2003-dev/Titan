"""Portões do desk: E, risco e consenso em shadow. Nada disso força compra."""

from pathlib import Path

from app.desk import AGENTS, adaptive_pause, expectancy, risk_block, wilson_lower
from app.evolution import Evolution
from app.safety import KELLY, MARTINGALE, PAPER_ONLY, REAL_ORDERS
from app.store import Store


def test_expectancy_uses_the_wilson_lower_bound():
    assert expectancy(None) is None
    assert expectancy(0.50, 0.80) == 0.50 * 0.80 - 0.50
    assert expectancy(0.50, 0.80) <= 0
    assert expectancy(0.70, 0.80) > 0


def test_expectancy_uses_directional_independent_holdout_only():
    row = {
        "band": {"n": 500, "wilson95": [0.61, 0.67]},
        "walkforward_suggestions": {"n": 400, "wilson95": [0.60, 0.66]},
        "holdout_suggestions": {"n": 80, "wilson95": [0.49, 0.68]},
    }
    assert wilson_lower(row) == 0.49
    assert wilson_lower({"band": row["band"], "walkforward_suggestions": row["walkforward_suggestions"]}) is None
    assert wilson_lower({"holdout_suggestions": {"n": 0, "wilson95": None}}) is None


def test_risk_gates_block_without_inventing_a_price():
    now = 1_700_000_000_000
    assert risk_block("BTCUSDT.OTC", now, 20, [], []) is None
    stopped = risk_block("BTCUSDT.OTC", now, 19, [{"symbol": "ETHUSDT.OTC", "result": "LOSS", "pnl": -1, "closed_at_ms": now}], [])
    assert stopped == "stop diário 3%"
    crowded = risk_block(
        "BTCUSDT.OTC",
        now,
        20,
        [],
        [{"symbol": "ETHUSDT.OTC"}, {"symbol": "SOLUSDT.OTC"}, {"symbol": "XRPUSDT.OTC"}],
    )
    assert crowded == "limite de operações abertas"


def test_adaptive_pause_waits_for_edge_context_and_one_candle():
    now = 1_700_000_000_000
    loss = {"symbol": "BTCUSDT.OTC", "result": "LOSS", "pnl": -0.2, "closed_at_ms": now - 10_000, "interval": "1m", "horizon": 1}
    early = adaptive_pause(symbol="BTCUSDT.OTC", now_ms=now, settled=[loss], wilson_lb=0.8, context_key="novo", blocked_keys=set(), loss_context_key="velho")
    assert early["paused"] is True
    assert early["reason"] == "PAUSA: loss em BTCUSDT.OTC"
    assert early["remaining_ms"] > 0
    later = now + 60_000
    weak = adaptive_pause(symbol="BTCUSDT.OTC", now_ms=later, settled=[loss], wilson_lb=0.5, context_key="novo", blocked_keys=set(), loss_context_key="velho")
    assert weak["paused"] is True
    ready = adaptive_pause(symbol="BTCUSDT.OTC", now_ms=later, settled=[loss], wilson_lb=0.8, context_key="novo", blocked_keys=set(), loss_context_key="velho")
    assert ready["resumed"] is True
    assert ready["reason"].startswith("RETORNO: chance alta (p_lb=0.80, E=")
    blocked = adaptive_pause(
        symbol="BTCUSDT.OTC", now_ms=later, settled=[loss], wilson_lb=0.8,
        context_key="mesmo", blocked_keys={"mesmo"}, loss_context_key="mesmo",
    )
    assert blocked["paused"] is True
    changed = adaptive_pause(
        symbol="BTCUSDT.OTC", now_ms=later, settled=[loss], wilson_lb=0.8,
        context_key="outro", blocked_keys={"mesmo"}, loss_context_key="mesmo",
    )
    assert changed["resumed"] is True
    two = [loss, {**loss, "closed_at_ms": later}]
    tight = adaptive_pause(symbol="BTCUSDT.OTC", now_ms=later + 60_000, settled=two, wilson_lb=0.56, context_key="outro", blocked_keys=set(), loss_context_key="mesmo", payout=0.8)
    assert tight["paused"] is True
    assert tight["margin"] == 0.02
    won = two + [{"symbol": "BTCUSDT.OTC", "result": "WIN", "pnl": 0.8, "closed_at_ms": later + 120_000, "interval": "1m"}]
    clear = adaptive_pause(symbol="BTCUSDT.OTC", now_ms=later + 180_000, settled=won, wilson_lb=0.5, context_key="outro", blocked_keys=set(), loss_context_key="mesmo")
    assert clear["paused"] is False
    assert clear["resumed"] is False


def test_consensus_method_stays_in_shadow(tmp_path):
    store = Store(tmp_path / "desk.db")
    evo = Evolution(store)
    evo.ensure_base()
    evo.ensure_consensus_shadow()
    rule = next(item for item in store.evolution_rules() if item["rule_key"] == "consenso_n_de_10")
    assert rule["status"] == "EM TESTE"
    assert evo.blocks("COMPRA", [1, 2, 3], [1, 2, 3], True, 10) is None
    assert len(AGENTS) == 10
    assert PAPER_ONLY == "ACTIVE" and REAL_ORDERS == 0
    assert KELLY == "LOCKED_PENDING_80PCT_CERTIFICATION"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"


def test_desk_screen_is_black_and_names_the_wheel():
    root = Path(__file__).resolve().parents[2] / "frontend"
    html = (root / "index.html").read_text(encoding="utf-8")
    css = (root / "app.css").read_text(encoding="utf-8")
    script = (root / "app.js").read_text(encoding="utf-8")
    assert "OPERAR" in html and "SIMULAR" in html and "Auto Evolução" in html
    assert "#000000" in css and "#1a1a1a" in css and "#1E6BFF" in css
    assert "TITAN WHEEL" in script and "E<=0" in script and ">Simular<" in script
