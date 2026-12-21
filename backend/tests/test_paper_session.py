"""Simular arquiva a sessão, liquida no fechamento real e quarentena a recorrência."""

import base64

from fastapi.testclient import TestClient

from app.candles import Candle
from app.chart_tools import describe, registry, select_tools, tool_attribution_report, usefulness
from app.evolution import MIN_SHADOW, Evolution
from app.main import build_app
from app.paper_session import start_session
from app.quarantine import quarantine_rows, release_decision
from app.safety import KELLY, MARTINGALE, PAPER_ONLY, REAL_ORDERS, safety_snapshot
from app.store import Store

PASSWORD = "titan-test-secret"


def _auth():
    token = base64.b64encode(f"titan:{PASSWORD}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _hub(store):
    class Hub:
        pass

    hub = Hub()
    hub.store = store
    hub.evolution = Evolution(store)
    return hub


def _candle(symbol, open_ms, close, open_=None):
    price = close if open_ is None else open_
    return Candle(
        symbol=symbol,
        interval="1m",
        open_time_ms=open_ms,
        open=price,
        high=max(price, close) + 0.2,
        low=min(price, close) - 0.1,
        close=close,
        volume=1,
        source="REST_HISTORICAL",
        received_at_ms=open_ms + 60_000,
        complete=True,
        integrity_ok=True,
    )


def _decision(store, symbol, when, signal):
    return store.add_decision(
        {
            "decided_at_ms": when,
            "symbol": symbol,
            "interval": "1m",
            "horizon": 1,
            "signal": signal,
            "p_up": 0.6,
            "p_down": 0.4,
            "features": {"close": 10},
            "votes": [],
            "provenance": "REST_HISTORICAL",
            "close_at_decision": 10,
        }
    )


def test_one_loss_stays_under_review_and_the_repeat_is_quarantined():
    key = "BTCUSDT.OTC|1m:1|replay-fechamento-real|range|martelo"
    base = {
        "context_key": key,
        "symbol": "BTCUSDT.OTC",
        "expiry": "1m:1",
        "method": "replay-fechamento-real",
        "regime": "range",
        "pattern": "martelo",
    }
    one = [{**base, "result": "LOSS", "recorded_at_ms": 1}]
    assert quarantine_rows(one)[0]["status"] == "em análise"
    assert quarantine_rows(one)[0]["context_key"] not in {row["context_key"] for row in quarantine_rows(one) if row["status"] == "bloqueado"}
    two = one + [{**base, "result": "LOSS", "recorded_at_ms": 2}]
    assert quarantine_rows(two)[0]["status"] == "bloqueado"
    assert release_decision(["WIN"] * (MIN_SHADOW - 1))[0] == "bloqueado"
    assert release_decision(["LOSS"] * MIN_SHADOW)[0] == "bloqueado"
    freed, evidence = release_decision(["WIN"] * MIN_SHADOW)
    assert freed == "liberado"
    assert "portão" in evidence or "break-even" in evidence


def test_rsi_is_set_aside_in_a_trend_and_the_registry_covers_the_chart():
    ids = {tool["id"] for tool in registry()}
    for required in ("sr", "trendline", "channel", "fibonacci", "pivots", "ema", "sma", "bollinger", "keltner", "atr", "rsi", "stoch", "macd", "adx", "donchian", "vwap", "volume", "regime", "anatomy", "engulfing", "pin_bar", "doji", "hammer", "shooting_star", "inside_bar", "outside_bar", "three_soldiers", "three_crows"):
        assert required in ids
    for tool in registry():
        for field in ("name", "measures", "inputs", "parameters", "outputs", "helps_in", "ignore_in", "failure_modes"):
            assert field in tool
    rsi = next(tool for tool in select_tools("trend", {"vwap_available": True, "volume": 1, "body_range": 0.4}) if tool["id"] == "rsi")
    assert rsi["state"] == "ignorada"
    rows = []
    for i in range(20):
        rows.append({"open": 10, "high": 10.2, "low": 9.8, "close": 10.05, "volume": 1})
    rows.append({"open": 10.0, "high": 10.15, "low": 8.5, "close": 10.1, "volume": 1})
    described = describe(rows, symbol="BTCUSDT.OTC", expiry="1m:1", method="scanner", direction="COMPRA")
    assert described["pattern"] == "martelo"
    assert described["context_key"].endswith("|martelo")
    assert "body_range" in described["features"]
    assert all("directional_signal" in tool for tool in described["tools"])


def test_simulate_archives_and_settles_real_closes(tmp_path):
    store = Store(tmp_path / "sim.db")
    store.add_auto_trade(
        {
            "symbol": "BTCUSDT.OTC",
            "direction": "COMPRA",
            "stake": 1,
            "label": "TESTE — NÃO CERTIFICADO",
            "certified": False,
            "payout_source": "SUPOSTO_NAO_AUTENTICADO",
            "payout_rate": 0.8,
            "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
            "result": "WIN",
            "pnl": 0.8,
            "balance_after": 20.8,
            "opened_at_ms": 10,
            "closed_at_ms": 20,
            "horizon": 1,
            "entry_close": 10,
            "interval": "1m",
            "signal_source": "suggestion",
        }
    )
    kept = len(store.all_decisions())
    start = 1_700_000_000_000 - (1_700_000_000_000 % 60_000)
    store.insert_candle(_candle("BTCUSDT.OTC", start - 60_000, 9.8))
    store.insert_candle(_candle("BTCUSDT.OTC", start, 10))
    store.insert_candle(_candle("BTCUSDT.OTC", start + 60_000, 11))
    _decision(store, "BTCUSDT.OTC", start + 1_000, "COMPRA")
    _decision(store, "BTCUSDT.OTC", start + 1_000, "VENDA")
    _decision(store, "BTCUSDT.OTC", start + 1_000, "AGUARDAR")
    hub = _hub(store)
    report = start_session(hub, start + 120_000)
    assert report["deleted"] is False
    assert report["wins"] == 1
    assert report["losses"] == 1
    assert len(store.settled_auto_trades()) == 3
    assert len(store.all_decisions()) == kept + 3
    samples = store.learning_samples()
    assert {sample["result"] for sample in samples} == {"WIN", "LOSS"}
    assert all(sample["features"].get("tools") for sample in samples)
    loss = next(sample for sample in samples if sample["result"] == "LOSS")
    assert loss["regime"] and loss["pattern"] and loss["context_key"]
    view = hub.evolution.snapshot()
    assert view["samples_learned"] == 2
    assert view["samples_wins"] == 1 and view["samples_losses"] == 1
    assert view["quarantine"][0]["status"] == "em análise"
    assert hub.evolution.blocked_keys() == set()
    again = dict(loss)
    again["trade_key"] = loss["trade_key"] + "|outra"
    again["recorded_at_ms"] = int(loss["recorded_at_ms"]) + 1
    assert store.add_learning_sample(again) is True
    hub.evolution.invalidate_holds()
    assert loss["context_key"] in hub.evolution.blocked_keys()
    blocked = next(row for row in quarantine_rows(store.learning_samples()) if row["context_key"] == loss["context_key"])
    assert blocked["status"] == "bloqueado"
    assert store.evolution_rules() == []
    assert REAL_ORDERS == 0 and PAPER_ONLY == "ACTIVE"
    assert KELLY == "LOCKED_PENDING_80PCT_CERTIFICATION"
    assert MARTINGALE == "1.0x_HARD_BLOCKED"


def test_simulate_endpoint_keeps_auth_and_renames_the_button(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_CONNECT", "0")
    flags = safety_snapshot()
    app = build_app(Store(tmp_path / "api.db"))
    with TestClient(app) as client:
        assert client.post("/api/paper/simulate").status_code == 401
        body = client.post("/api/paper/simulate", headers=_auth()).json()
        assert body["deleted"] is False
        assert body["balance"] == 20
        assert "apagado" in body["note"] or "arquivado" in body["note"] or "US$ 20" in body["note"]
        assert client.get("/api/safety", headers=_auth()).json() == flags
        script = client.get("/static/app.js", headers=_auth()).text
        page = client.get("/", headers=_auth()).text
        assert "Resetar paper" not in script and "Resetar paper" not in page
        assert "Confirmar reset" not in page
        assert ">Simular<" in script
        assert "/api/paper/simulate" in script
        assert "em análise" in script and "bloqueado" in script and "AGUARDAR" in script
        assert "O modelo leu" in script
        csv_response = client.get("/api/auto/decisions.csv", headers=_auth())
        assert csv_response.text.splitlines()[0].startswith("decided_at_ms,symbol,")


def test_replay_uses_decision_price_and_post_expiry_closed_candle_only(tmp_path):
    store = Store(tmp_path / "no-lookahead.db")
    start = 1_700_000_000_000 - (1_700_000_000_000 % 60_000)
    # A decisão ocorre 10s após a abertura. O fechamento da vela atual é futuro
    # em relação à decisão e não pode ser usado como preço de entrada.
    store.insert_candle(_candle("BTCUSDT.OTC", start, 11.0, open_=10.0))
    store.insert_candle(_candle("BTCUSDT.OTC", start + 60_000, 11.2, open_=11.0))
    store.insert_candle(_candle("BTCUSDT.OTC", start + 120_000, 11.0, open_=11.2))
    decision_id = store.add_decision(
        {
            "decided_at_ms": start + 10_000,
            "symbol": "BTCUSDT.OTC",
            "interval": "1m",
            "horizon": 1,
            "signal": "COMPRA",
            "p_up": 0.7,
            "p_down": 0.3,
            "features": {},
            "votes": [],
            "provenance": "REST_HISTORICAL",
            "close_at_decision": 11.5,
        }
    )
    report = start_session(_hub(store), start + 200_000)
    assert report["trades"] == 1
    assert report["losses"] == 1
    sample = store.learning_samples()[0]
    assert sample["entry_close"] == 11.5
    assert sample["exit_close"] == 11.2
    assert sample["features"]["n"] == 0  # a vela ainda aberta não entra nas features históricas
    assert sample["features"]["decision_id"] == decision_id
    assert sample["features"]["exit_close_at_ms"] == start + 120_000
    assert sample["trade_key"].startswith(f"decision:{decision_id}|")


def test_tool_attribution_measures_individual_direction_not_causality():
    samples = [
        {
            "recorded_at_ms": 100,
            "symbol": "BTCUSDT.OTC",
            "expiry": "1m:1",
            "direction": "COMPRA",
            "result": "WIN",
            "regime": "trend",
            "pattern": "impulso",
            "context_key": "ctx-a",
            "entry_close": 100.0,
            "exit_close": 101.0,
            "features": {
                "regime": "trend",
                "tools": [
                    {"id": "ema", "directional_signal": "COMPRA"},
                    {"id": "rsi", "directional_signal": "VENDA"},
                ],
            },
        },
        {
            "recorded_at_ms": 200,
            "symbol": "BTCUSDT.OTC",
            "expiry": "1m:1",
            "direction": "COMPRA",
            "result": "LOSS",
            "regime": "trend",
            "pattern": "impulso",
            "context_key": "ctx-a",
            "entry_close": 100.0,
            "exit_close": 99.0,
            "features": {
                "regime": "trend",
                "tools": [
                    {"id": "ema", "directional_signal": "COMPRA"},
                    {"id": "rsi", "directional_signal": "VENDA"},
                ],
            },
        },
    ]
    report = tool_attribution_report(samples)
    ema = next(row for row in report["by_tool"] if row["tool"] == "ema")
    rsi = next(row for row in report["by_tool"] if row["tool"] == "rsi")
    assert ema["samples"] == 2 and ema["wins"] == 1 and ema["losses"] == 1
    assert rsi["samples"] == 2 and rsi["wins"] == 1 and rsi["losses"] == 1
    loss = report["loss_audit"][0]
    assert loss["aligned_tools"] == ["ema"]
    assert loss["opposing_tools"] == ["rsi"]
    assert loss["causal_claim"] is False
    assert "associação observacional" in report["causality"]
    first_page = tool_attribution_report(samples, loss_limit=1, loss_offset=0)
    next_page = tool_attribution_report(samples, loss_limit=1, loss_offset=1)
    assert first_page["loss_audit_total"] == 1
    assert len(first_page["loss_audit"]) == 1
    assert next_page["loss_audit"] == []


def test_replay_does_not_deduplicate_distinct_decisions_on_same_bar(tmp_path):
    store = Store(tmp_path / "distinct-decisions.db")
    start = 1_700_000_000_000 - (1_700_000_000_000 % 60_000)
    for offset, close in ((0, 10.5), (60_000, 10.7), (120_000, 10.9), (180_000, 11.0)):
        store.insert_candle(_candle("BTCUSDT.OTC", start + offset, close))
    first_id = store.add_decision(
        {
            "decided_at_ms": start,
            "symbol": "BTCUSDT.OTC",
            "interval": "1m",
            "horizon": 1,
            "signal": "COMPRA",
            "features": {},
            "votes": [],
            "provenance": "REST_HISTORICAL",
            "close_at_decision": 10.0,
        }
    )
    second_id = store.add_decision(
        {
            "decided_at_ms": start,
            "symbol": "BTCUSDT.OTC",
            "interval": "1m",
            "horizon": 2,
            "signal": "COMPRA",
            "features": {},
            "votes": [],
            "provenance": "REST_HISTORICAL",
            "close_at_decision": 10.0,
        }
    )
    report = start_session(_hub(store), start + 240_000)
    assert report["trades"] == 2
    keys = {sample["trade_key"] for sample in store.learning_samples()}
    assert f"decision:{first_id}|BTCUSDT.OTC|1m|1" in keys
    assert f"decision:{second_id}|BTCUSDT.OTC|1m|2" in keys


def test_tool_usefulness_is_independent_time_split_and_detects_drift():
    samples = []
    for i in range(100):
        samples.append({
            "recorded_at_ms": i + 1,
            "symbol": "BTCUSDT.OTC",
            "expiry": "1m:1",
            "direction": "COMPRA",
            "result": "WIN" if i < 70 else "LOSS",
            "regime": "trend",
            "features": {"regime": "trend", "tools": [{"id": "ema", "directional_signal": "COMPRA"}]},
        })
    for i in range(100):
        samples.append({
            "recorded_at_ms": 101 + i,
            "symbol": "BTCUSDT.OTC",
            "expiry": "5m:1",
            "direction": "COMPRA",
            "result": "WIN",
            "regime": "trend",
            "features": {"regime": "trend", "tools": [{"id": "ema", "directional_signal": "COMPRA"}]},
        })
    stats = usefulness(samples)
    one_minute = stats[("ema", "trend", "1m")]
    five_minute = stats[("ema", "trend", "5m")]
    assert one_minute["n_train"] == 70 and one_minute["n_oos"] == 30
    assert one_minute["drift_detected"] is True
    assert five_minute["drift_detected"] is False
    features = {"ema_spread": 0.2}
    one_minute_tools = select_tools("trend", features, stats, expiry="1m")
    five_minute_tools = select_tools("trend", features, stats, expiry="5m")
    ema_1m = next(tool for tool in one_minute_tools if tool["id"] == "ema")
    ema_5m = next(tool for tool in five_minute_tools if tool["id"] == "ema")
    assert ema_1m["state"] == "ignorada"
    assert "degradação" in ema_1m["why"]
    assert ema_5m["state"] == "usada"


def test_usefulness_ignores_legacy_agreement_only_samples():
    legacy = [{
        "recorded_at_ms": 1,
        "direction": "COMPRA",
        "result": "WIN",
        "features": {"regime": "trend", "tools_used": ["ema"]},
    }]
    assert usefulness(legacy) == {}
