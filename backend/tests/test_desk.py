"""Portões do desk: E, risco e consenso em shadow. Nada disso força compra."""

from pathlib import Path

from app.desk import AGENTS, expectancy, risk_block
from app.evolution import Evolution
from app.safety import KELLY, MARTINGALE, PAPER_ONLY, REAL_ORDERS
from app.store import Store


def test_expectancy_uses_the_wilson_lower_bound():
    assert expectancy(None) is None
    assert expectancy(0.50, 0.80) == 0.50 * 0.80 - 0.50
    assert expectancy(0.50, 0.80) <= 0
    assert expectancy(0.70, 0.80) > 0


def test_risk_gates_block_without_inventing_a_price():
    now = 1_700_000_000_000
    assert risk_block("BTCUSDT.OTC", now, 20, [], []) is None
    stopped = risk_block("BTCUSDT.OTC", now, 19, [{"symbol": "ETHUSDT.OTC", "result": "LOSS", "pnl": -1, "closed_at_ms": now}], [])
    assert stopped == "stop diário 3%"
    cooling = risk_block(
        "BTCUSDT.OTC",
        now,
        20,
        [{"symbol": "BTCUSDT.OTC", "result": "LOSS", "pnl": -0.1, "closed_at_ms": now - 60_000}],
        [],
    )
    assert cooling == "cooldown após loss"
    crowded = risk_block(
        "BTCUSDT.OTC",
        now,
        20,
        [],
        [{"symbol": "ETHUSDT.OTC"}, {"symbol": "SOLUSDT.OTC"}, {"symbol": "XRPUSDT.OTC"}],
    )
    assert crowded == "limite de operações abertas"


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
