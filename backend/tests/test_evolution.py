"""Diagnóstico de perdas e o portão que não ativa regra sem evidência."""

import base64
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.candles import Candle
from app.evolution import Evolution, diagnose_loss, promotion_gate
from app.safety import EXTERNAL_FALLBACKS_DISABLED, safety_snapshot
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def test_loss_against_the_15m_trend_is_tagged():
    rising = [float(value) for value in range(100, 160)]
    found = diagnose_loss(
        direction="VENDA",
        fresh=True,
        closes_15m=rising,
        closes_1m=rising,
        entry_ms=1_700_000_000_000,
    )
    assert found["name"] == "Contra a tendência do 15m"
    assert found["rule_text"] == "não entrar contra EMA21 do 15m"
    stale = diagnose_loss(direction="COMPRA", fresh=False, closes_15m=rising, closes_1m=rising, entry_ms=1_700_000_000_000)
    assert stale["name"] == "Feed atrasado na entrada"


def test_promotion_gate_needs_a_positive_lower_bound():
    short, _bound, reason = promotion_gate([1.0] * 99)
    assert short is False
    assert "100" in reason
    negative, lower, rejected = promotion_gate([-0.8] * 100)
    assert negative is False
    assert lower is not None and lower <= 0
    assert "não é positivo" in rejected
    approved, bound, accepted = promotion_gate([1.0] * 100)
    assert approved is True
    assert bound is not None and bound > 0
    assert "positivo" in accepted


def test_unproven_rule_is_not_activated(tmp_path):
    store = Store(tmp_path / "evo.db")
    evo = Evolution(store)
    version = evo.active_version()["version"]
    rule_id = store.add_evolution_rule(
        {
            "rule_key": "contra_15m",
            "name": "Contra a tendência do 15m",
            "cause": "Contra a tendência do 15m",
            "rule_text": "não entrar contra EMA21 do 15m",
            "status": "EM TESTE",
            "proposed_at_ms": 1_000,
            "symbol": "BTCUSDT.OTC",
            "expiry": "1m",
            "trade_id": 1,
            "what_happened": "Contra a tendência do 15m",
            "reason": "ainda sem evidência",
        }
    )
    assert evo.review_with_deltas(rule_id, [1.0] * 99, 99, 0, 2_000) == "EM TESTE"
    assert evo.active_version()["version"] == version
    assert evo.blocks("COMPRA", list(range(100, 140)), list(range(100, 140)), True, 2_000) is None
    assert evo.review_with_deltas(rule_id, [-0.8] * 100, 0, 100, 3_000) == "REJEITADO"
    assert evo.active_version()["version"] == version
    assert all(rule["status"] != "APROVADO" for rule in store.evolution_rules())


def test_evolution_endpoints_require_auth_and_keep_fallbacks_off(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    flags = safety_snapshot()
    from app.main import build_app

    app = build_app(Store(tmp_path / "api.db"))
    with TestClient(app) as client:
        assert client.get("/api/evolution").status_code == 401
        assert client.get("/api/evolution/export.json").status_code == 401
        body = client.get("/api/evolution", headers=_auth()).json()
        exported = client.get("/api/evolution/export.json", headers=_auth()).json()
        assert body["model_version"] == "overlay-scanner-v1"
        assert body["model_version"] == exported["model_version"]
        assert "efêmero" in body["disk_notice"]
        assert "não é forçado" in body["signal_note"]
        assert isinstance(exported["decisions"], list)
        assert body["forward"]["payout_label"].endswith("NÃO AUTENTICADO")
        assert client.get("/api/safety", headers=_auth()).json() == flags
        assert EXTERNAL_FALLBACKS_DISABLED is True
        script = client.get("/static/app.js", headers=_auth()).text
        assert "Bollinger" in script and "MACD" in script and "RSI" in script
        assert "Análise da rede — não é sinal certificado" in script
        assert "titan.chart.tools" in script
        page = client.get("/", headers=_auth()).text
        assert "Auto Evolução" in page
        assert "Avançado" not in page
        assert "Mesa avançada" not in script
        assert "Análise com IA" not in script
        assert "localSuggestion" in script


def test_ingest_settled_uses_closed_history_and_unique_trade_identity(tmp_path):
    store = Store(tmp_path / "ingest.db")
    evo = Evolution(store)
    symbol = "BTCUSDT.OTC"
    opened = 1_700_000_000_000 - (1_700_000_000_000 % 300_000)
    for interval, bar_ms in (("1m", 60_000), ("5m", 300_000)):
        for offset, close in ((-bar_ms, 99.0), (0, 105.0)):
            candle = Candle(
                symbol=symbol,
                interval=interval,
                open_time_ms=opened + offset,
                open=close,
                high=close,
                low=close,
                close=close,
                volume=10.0,
                source="REST_HISTORICAL",
                received_at_ms=opened + offset + bar_ms,
            )
            assert store.insert_candle(candle)

    trade_ids = []
    for interval, horizon, closed_at in (("1m", 1, opened + 120_000), ("5m", 1, opened + 600_000)):
        trade_id = store.add_auto_trade({
            "symbol": symbol,
            "direction": "VENDA",
            "stake": 1.0,
            "label": "TESTE PAPER",
            "certified": False,
            "payout_source": "SUPOSTO_NAO_AUTENTICADO",
            "payout_rate": 0.8,
            "payout_label": "PAYOUT SUPOSTO",
            "result": None,
            "pnl": None,
            "balance_after": None,
            "opened_at_ms": opened,
            "closed_at_ms": closed_at,
            "horizon": horizon,
            "entry_close": 100.0,
            "interval": interval,
            "signal_source": "PILOT_AUTO",
            "exit_close": 101.0,
        })
        store.settle_auto_trade(
            trade_id,
            result="LOSS",
            pnl=-1.0,
            balance_after=19.0,
            closed_at_ms=closed_at,
            exit_close=101.0,
        )
        trade_ids.append(trade_id)
        store.add_auto_decision({
            "decided_at_ms": opened,
            "symbol": symbol,
            "action": "ENTER",
            "direction": "VENDA",
            "reason": f"entrada {interval}",
            "trade_id": trade_id,
            "p_up_1m": 0.4,
        })
    store.add_trace({
        "decided_at_ms": opened,
        "symbol": symbol,
        "verdict": "VENDA",
        "reason": "protocolo",
        "trace": {"primary_interval": "1m", "gates": ["freshness", "expectancy"]},
    })
    hub = SimpleNamespace(store=store, auto=SimpleNamespace(store=store))
    assert evo.ingest_settled(hub, opened + 700_000) == 2
    samples = store.learning_samples()
    assert len(samples) == 2
    assert len({sample["trade_key"] for sample in samples}) == 2
    assert {sample["features"]["trade_id"] for sample in samples} == set(trade_ids)
    assert all(sample["features"]["n"] == 1 for sample in samples)
    assert all(sample["features"]["decision_trace"]["gates"] == ["freshness", "expectancy"] for sample in samples)
    assert evo.ingest_settled(hub, opened + 800_000) == 0
