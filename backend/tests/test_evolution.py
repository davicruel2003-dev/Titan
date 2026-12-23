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
    assert evo.review_with_deltas(rule_id, [-0.8] * 100, 0, 100, 3_000) == "EM TESTE"
    assert evo.active_version()["version"] == version
    reviewed = next(rule for rule in store.evolution_rules() if rule["id"] == rule_id)
    assert "SHADOW_ONLY" in reviewed["reason"]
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
        {
            "open_time_ms": 1_700_000_000_000 + index * 60_000,
            "open": 95.0, "high": 100.0, "low": 90.0, "close": 95.0,
            "complete": True, "integrity_ok": True,
        }
        for index in range(20)
    ] + [{
        "open_time_ms": 1_700_000_000_000 + 20 * 60_000,
        "open": 95.0, "high": 101.0, "low": 94.0, "close": 99.0,
        "complete": True, "integrity_ok": True,
    }]
    closes_1m = [95.0] * 20 + [99.0]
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

def _closed_candles(interval: str, opened_at_ms: int, count: int = 24, rising: bool = True):
    from app.protocol import INTERVAL_MS

    step = INTERVAL_MS[interval]
    rows = []
    for index in range(count):
        close = 100.0 + index if rising else 100.0 - index
        rows.append({
            "open_time_ms": opened_at_ms - (count - index) * step,
            "open": close - 0.2,
            "high": close + 0.2,
            "low": close - 0.4,
            "close": close,
            "volume": 10.0,
            "source": "LIVE_WS",
            "complete": True,
            "integrity_ok": True,
        })
    return rows


def _review_hub(trades, candles_by_symbol):
    class AutoStore:
        def settled_auto_trades(self):
            return trades

    class Auto:
        store = AutoStore()

    class HubStore:
        def candles(self, symbol, interval):
            return candles_by_symbol.get((symbol, interval), [])

    class Hub:
        auto = Auto()
        store = HubStore()

    return Hub()


def test_shadow_review_uses_open_time_and_isolates_symbol_and_expiry(tmp_path):
    from app.protocol import INTERVAL_MS

    store = Store(tmp_path / "shadow-scope.db")
    evo = Evolution(store)
    opened = ((1_700_000_000_000 // INTERVAL_MS["15m"]) + 1) * INTERVAL_MS["15m"]
    proposed = opened - 1_000
    rule_id = store.add_evolution_rule({
        "rule_key": "contra_15m",
        "name": "Contra 15m",
        "cause": "auditoria",
        "rule_text": "não operar contra 15m",
        "status": "EM TESTE",
        "proposed_at_ms": proposed,
        "symbol": "EURUSD",
        "expiry": "1m:1",
        "trade_id": 999,
    })
    trades = [
        # Fechou depois da proposta, mas abriu antes: não é forward.
        {"id": 1, "symbol": "EURUSD", "interval": "1m", "horizon": 1,
         "opened_at_ms": proposed - 1, "closed_at_ms": opened + 60_000,
         "direction": "VENDA", "result": "LOSS"},
        # Mesmo ativo e expiração: única observação elegível.
        {"id": 2, "symbol": "EURUSD", "interval": "1m", "horizon": 1,
         "opened_at_ms": opened, "closed_at_ms": opened + 60_000,
         "direction": "VENDA", "result": "LOSS"},
        # Ativo diferente: excluído.
        {"id": 3, "symbol": "GBPUSD", "interval": "1m", "horizon": 1,
         "opened_at_ms": opened, "closed_at_ms": opened + 60_000,
         "direction": "VENDA", "result": "LOSS"},
        # Expiração diferente: excluída.
        {"id": 4, "symbol": "EURUSD", "interval": "1m", "horizon": 3,
         "opened_at_ms": opened, "closed_at_ms": opened + 60_000,
         "direction": "VENDA", "result": "LOSS"},
    ]
    candles = {
        ("EURUSD", "15m"): _closed_candles("15m", opened, rising=True),
        ("EURUSD", "1m"): _closed_candles("1m", opened, rising=True),
        ("GBPUSD", "15m"): _closed_candles("15m", opened, rising=True),
        ("GBPUSD", "1m"): _closed_candles("1m", opened, rising=True),
    }
    evo._review_rules(_review_hub(trades, candles), opened + 120_000)
    rule = next(row for row in store.evolution_rules() if row["id"] == rule_id)
    assert rule["status"] == "EM TESTE"
    assert rule["shadow_n"] == 1
    assert rule["blocked_losses"] == 1
    assert rule["blocked_wins"] == 0


def test_shadow_review_excludes_unmeasurable_rows_from_sample(tmp_path):
    from app.protocol import INTERVAL_MS

    store = Store(tmp_path / "shadow-missing.db")
    evo = Evolution(store)
    opened = ((1_700_000_000_000 // INTERVAL_MS["15m"]) + 1) * INTERVAL_MS["15m"]
    rule_id = store.add_evolution_rule({
        "rule_key": "contra_15m",
        "name": "Contra 15m",
        "cause": "auditoria",
        "rule_text": "não operar contra 15m",
        "status": "EM TESTE",
        "proposed_at_ms": opened - 60_000,
        "symbol": "EURUSD",
        "expiry": "1m:1",
        "trade_id": None,
    })
    trade = {
        "id": 7, "symbol": "EURUSD", "interval": "1m", "horizon": 1,
        "opened_at_ms": opened, "closed_at_ms": opened + 60_000,
        "direction": "VENDA", "result": "LOSS",
    }
    evo._review_rules(_review_hub([trade], {}), opened + 120_000)
    rule = next(row for row in store.evolution_rules() if row["id"] == rule_id)
    assert rule["status"] == "EM TESTE"
    assert rule["shadow_n"] == 0
    assert rule["blocked_losses"] == 0
    assert rule["blocked_wins"] == 0


def test_approved_rule_blocking_receives_candles_and_respects_scope(tmp_path):
    store = Store(tmp_path / "approved-scope.db")
    evo = Evolution(store)
    store.add_evolution_rule({
        "rule_key": "falso_rompimento",
        "name": "Falso rompimento",
        "cause": "auditoria",
        "rule_text": "bloquear falso rompimento",
        "status": "APROVADO",
        "proposed_at_ms": 1,
        "symbol": "EURUSD",
        "expiry": "1m:1",
        "trade_id": None,
    })
    base_ms = 1_700_000_040_000
    entry_ms = base_ms + 21 * 60_000
    candles = [
        {
            "open_time_ms": base_ms + index * 60_000,
            "open": 95.0, "high": 100.0, "low": 90.0, "close": 95.0,
            "complete": True, "integrity_ok": True,
        }
        for index in range(20)
    ] + [{
        "open_time_ms": base_ms + 20 * 60_000,
        "open": 95.0, "high": 101.0, "low": 94.0, "close": 99.0,
        "complete": True, "integrity_ok": True,
    }]
    closes_1m = [95.0] * 20 + [99.0]
    assert evo.blocks(
        "COMPRA", [], closes_1m, True, entry_ms,
        candles_1m=candles, symbol="EURUSD", expiry="1m:1",
    ) == "bloquear falso rompimento"
    assert evo.blocks(
        "COMPRA", [], closes_1m, True, entry_ms,
        candles_1m=candles, symbol="GBPUSD", expiry="1m:1",
    ) is None
    assert evo.blocks(
        "COMPRA", [], closes_1m, True, entry_ms,
        candles_1m=candles, symbol="EURUSD", expiry="1m:3",
    ) is None
    assert evo.blocks(
        "COMPRA", [], closes_1m, True, entry_ms,
        candles_1m=candles, symbol="EURUSD",
    ) is None

def test_approved_rule_fails_closed_when_required_candles_are_missing(tmp_path):
    store = Store(tmp_path / "approved-insufficient.db")
    evo = Evolution(store)
    store.add_evolution_rule({
        "rule_key": "falso_rompimento",
        "name": "Falso rompimento",
        "cause": "auditoria",
        "rule_text": "bloquear falso rompimento",
        "status": "APROVADO",
        "proposed_at_ms": 1,
        "symbol": "EURUSD",
        "expiry": "1m:1",
        "trade_id": None,
    })
    result = evo.blocks(
        "COMPRA", [], [], True, 1_700_000_000_000,
        candles_1m=[], symbol="EURUSD", expiry="1m:1",
    )
    assert result is not None
    assert result.startswith("EVOLUTION_DATA_INSUFFICIENT")

def test_shadow_review_records_evidence_without_promoting_rule(tmp_path):
    from app.protocol import INTERVAL_MS

    store = Store(tmp_path / "shadow-no-promotion.db")
    evo = Evolution(store)
    base_version = evo.active_version()["version"]
    opened = ((1_700_000_000_000 // INTERVAL_MS["15m"]) + 1) * INTERVAL_MS["15m"]
    rule_id = store.add_evolution_rule({
        "rule_key": "contra_15m",
        "name": "Contra 15m",
        "cause": "auditoria",
        "rule_text": "não operar contra 15m",
        "status": "EM TESTE",
        "proposed_at_ms": opened - 60_000,
        "symbol": "EURUSD",
        "expiry": "1m:1",
        "trade_id": None,
    })
    trades = [
        {
            "id": index + 1, "symbol": "EURUSD", "interval": "1m", "horizon": 1,
            "opened_at_ms": opened, "closed_at_ms": opened + 60_000 + index,
            "direction": "VENDA", "result": "LOSS",
        }
        for index in range(100)
    ]
    candles = {
        ("EURUSD", "15m"): _closed_candles("15m", opened, rising=True),
        ("EURUSD", "1m"): _closed_candles("1m", opened, rising=True),
    }
    evo._review_rules(_review_hub(trades, candles), opened + 120_000)
    rule = next(row for row in store.evolution_rules() if row["id"] == rule_id)
    assert rule["shadow_n"] == 100
    assert rule["status"] == "EM TESTE"
    assert "SHADOW_ONLY" in rule["reason"]
    assert evo.active_version()["version"] == base_version
    assert not any(event["kind"] == "PROMOCAO" for event in store.evolution_events())

def test_legacy_apply_gate_is_shadow_only_and_never_promotes(tmp_path):
    store = Store(tmp_path / "shadow-gate-guard.db")
    evo = Evolution(store)
    version = evo.active_version()["version"]
    rule_id = store.add_evolution_rule({
        "rule_key": "contra_15m",
        "name": "Contra 15m",
        "cause": "teste",
        "rule_text": "não operar contra 15m",
        "status": "EM TESTE",
        "proposed_at_ms": 1,
        "symbol": "EURUSD",
        "expiry": "1m:1",
        "trade_id": None,
    })
    rule = next(row for row in store.evolution_rules() if row["id"] == rule_id)
    evo._apply_gate(rule, [1.0] * 120, 120, 0, 9_999)
    reviewed = next(row for row in store.evolution_rules() if row["id"] == rule_id)
    assert reviewed["status"] == "EM TESTE"
    assert reviewed["shadow_n"] == 120
    assert "SHADOW_ONLY" in reviewed["reason"]
    assert evo.active_version()["version"] == version
    assert not any(event["kind"] == "PROMOCAO" for event in store.evolution_events())




def test_tick_retries_after_shadow_review_failure(tmp_path):
    store = Store(tmp_path / "tick-retry-review.db")
    evo = Evolution(store)
    calls = {"review": 0, "retrain": 0}
    evo.ensure_base = lambda: None
    evo.ingest_settled = lambda hub, now_ms: 0

    def review(hub, now_ms):
        calls["review"] += 1
        if calls["review"] == 1:
            raise RuntimeError("shadow review unavailable")

    def retrain(hub, now_ms):
        calls["retrain"] += 1
        return {"promoted": False}

    evo._review_rules = review
    evo.consider_retrain = retrain
    try:
        evo.tick(object(), 10_000)
        assert False, "the first review must fail"
    except RuntimeError as exc:
        assert str(exc) == "shadow review unavailable"
    assert getattr(evo, "_last_tick", 0) == 0
    assert evo._last_retrain_ms == 0

    evo.tick(object(), 10_000)
    assert calls == {"review": 2, "retrain": 1}
    assert evo._last_tick == 10_000
    assert evo._last_retrain_ms == 10_000


def test_tick_retries_retrain_after_failure(tmp_path):
    store = Store(tmp_path / "tick-retry-retrain.db")
    evo = Evolution(store)
    calls = {"retrain": 0}
    evo.ensure_base = lambda: None
    evo.ingest_settled = lambda hub, now_ms: 0
    evo._review_rules = lambda hub, now_ms: None

    def retrain(hub, now_ms):
        calls["retrain"] += 1
        if calls["retrain"] == 1:
            raise RuntimeError("retrain unavailable")
        return {"promoted": False}

    evo.consider_retrain = retrain
    try:
        evo.tick(object(), 20_000)
        assert False, "the first retrain must fail"
    except RuntimeError as exc:
        assert str(exc) == "retrain unavailable"
    assert getattr(evo, "_last_tick", 0) == 0
    assert evo._last_retrain_ms == 0

    evo.tick(object(), 20_000)
    assert calls["retrain"] == 2
    assert evo._last_tick == 20_000
    assert evo._last_retrain_ms == 20_000
