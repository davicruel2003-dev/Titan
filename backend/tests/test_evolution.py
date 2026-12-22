"""Diagnóstico de perdas e o portão que não ativa regra sem evidência."""

import base64

from fastapi.testclient import TestClient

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



def test_evolution_features_exclude_candle_not_closed_at_trade_entry():
    from app.evolution import _feature_candles_at

    candles = [
        {
            "open_time_ms": 1_700_000_040_000 - 60_000,
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
            "volume": 10.0, "source": "LIVE_WS", "complete": True, "integrity_ok": True,
        },
        {
            "open_time_ms": 1_700_000_000_000,
            "open": 100.5, "high": 105.0, "low": 100.0, "close": 104.0,
            "volume": 20.0, "source": "LIVE_WS", "complete": True, "integrity_ok": True,
        },
    ]
    selected = _feature_candles_at(candles, 1_700_000_040_000, "1m")
    assert len(selected) == 1
    assert selected[0]["close"] == 100.5


def test_evolution_features_require_exact_interval_and_integrity():
    from app.evolution import _feature_candles_at

    candles = [
        {
            "open_time_ms": 1_700_000_040_000 - 60_000,
            "open": 100.0, "high": 101.0, "low": 99.0, "close": 100.5,
            "volume": 10.0, "source": "LIVE_WS", "complete": True, "integrity_ok": False,
        },
    ]
    assert _feature_candles_at(candles, 1_700_000_040_000, "1m") == []
    assert _feature_candles_at(candles, 1_700_000_040_000, "unknown") == []



def test_rule_blocks_detects_false_breakout_using_entry_time_candles():
    from app.evolution import rule_blocks

    candles = [
        {"high": 100.0, "low": 90.0, "close": 95.0}
        for _ in range(20)
    ] + [{"high": 101.0, "low": 94.0, "close": 99.0}]
    assert rule_blocks("falso_rompimento", "COMPRA", [], [], True, 1_700_000_000_000, candles)


def test_rule_blocks_detects_volatility_spike_using_entry_time_candles():
    from app.evolution import rule_blocks

    candles = [
        {"high": 101.0, "low": 100.0, "close": 100.5}
        for _ in range(20)
    ] + [{"high": 104.0, "low": 100.0, "close": 102.0}]
    assert rule_blocks("vol_spike", "COMPRA", [], [], True, 1_700_000_000_000, candles)


def test_rule_blocks_does_not_infer_feed_freshness_from_current_state():
    from app.evolution import rule_blocks

    # A função pode avaliar o sinal informado, mas a auditoria histórica deve
    # pular este critério enquanto o ledger não armazenar freshness no instante de entrada.
    assert rule_blocks("feed_atrasado", "COMPRA", [], [], False, 1_700_000_000_000)



def test_evolution_features_use_only_contiguous_recent_suffix():
    from app.evolution import _feature_candles_at

    start = 1_700_000_040_000
    candles = [
        {"open_time_ms": start - 240_000, "open": 98, "high": 99, "low": 97, "close": 98, "volume": 1, "source": "LIVE_WS", "complete": True, "integrity_ok": True},
        {"open_time_ms": start - 60_000, "open": 100, "high": 101, "low": 99, "close": 100.5, "volume": 1, "source": "LIVE_WS", "complete": True, "integrity_ok": True},
        {"open_time_ms": start - 120_000, "open": 99, "high": 100, "low": 98, "close": 99.5, "volume": 1, "source": "LIVE_WS", "complete": True, "integrity_ok": True},
    ]
    selected = _feature_candles_at(candles, start, "1m")
    assert [row["close"] for row in selected] == [99.5, 100.5]


def test_evolution_features_reject_duplicate_timestamps_and_invalid_ohlcv():
    from app.evolution import _feature_candles_at

    start = 1_700_000_040_000
    valid = {"open_time_ms": start - 60_000, "open": 100, "high": 101, "low": 99, "close": 100, "volume": 1, "source": "LIVE_WS", "complete": True, "integrity_ok": True}
    assert _feature_candles_at([valid, dict(valid)], start, "1m") == []
    invalid = dict(valid, high=98)
    assert _feature_candles_at([invalid], start, "1m") == []
    invalid_volume = dict(valid, volume=float("nan"))
    assert _feature_candles_at([invalid_volume], start, "1m") == []


def test_loss_diagnosis_does_not_invent_stale_feed_when_freshness_is_unknown():
    found = diagnose_loss(
        direction="COMPRA",
        fresh=None,
        closes_15m=[],
        closes_1m=[],
        entry_ms=1_700_000_000_000,
        candles_1m=[],
    )
    assert found["rule_key"] != "feed_atrasado"
    assert found["rule_key"] == "dados_insuficientes"
