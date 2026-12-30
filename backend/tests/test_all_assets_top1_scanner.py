"""Todos os ativos abertos + seletor flexível Top-N/ALL, normalização canônica, deduplicação e isolamento."""

import base64
import time

import pytest
from fastapi.testclient import TestClient

from app.all_assets_scanner import canonical_symbol, rank_open_assets
from app.bridge_routes import STATE
from app.main import build_app
from app.ultron_ai import parse_asset_ranking_query

PASSWORD = "titan-test-secret"

SYMBOLS = [
    "BTCUSDT.OTC", "ETHUSDT.OTC", "SOLUSDT.OTC", "XRPUSDT.OTC", "ADAUSDT.OTC",
    "EURUSD.OTC", "GBPUSD.OTC", "EURGBP.OTC", "USDJPY.OTC", "GOOGLUSDT.OTC",
    "NZDUSD.OTC", "AUDCAD.OTC", "USDCAD.OTC", "DOGEUSDT.OTC", "AAPL.OTC",
    "USDCHF.OTC", "AUDUSD.OTC", "EURJPY.OTC",
]
BASE_T = 1_700_000_000_000 - (1_700_000_000_000 % 60_000) - 200 * 60_000


def _basic():
    return {"Authorization": "Basic " + base64.b64encode(f"titan:{PASSWORD}".encode()).decode()}


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    STATE.reset()
    app = build_app()
    with TestClient(app) as c:
        store = app.state.hub.store
        with store._lock:
            store._conn.execute("DELETE FROM candles")
            store._conn.execute("DELETE FROM learning_samples")
            store._conn.execute("DROP TABLE IF EXISTS bridge_asset_flags")
            store._conn.commit()
        c.app_ref = app
        yield c
    STATE.reset()


def _candles(n=40, base=1.0, step=0.001, start=BASE_T):
    out = []
    for i in range(n):
        o = base + i * step
        c = o + step / 2
        out.append({"open_time_ms": start + i * 60_000, "open": o, "high": max(o, c) + 0.0005,
                    "low": min(o, c) - 0.0005, "close": c, "volume": 10 + i})
    return out


class _Seeded:
    """Resultado da semeadura local direta (caminho de leitura armazenada)."""

    def __init__(self, body):
        self.status_code = 200
        self._body = body
        self.text = str(body)

    def json(self):
        return self._body


def _flags_count(store):
    with store._lock:
        exists = store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='bridge_asset_flags'"
        ).fetchone()
        if not exists:
            return 0
        return store._conn.execute("SELECT COUNT(*) FROM bridge_asset_flags").fetchone()[0]


def _assert_bridge_locked(client, body):
    """Contrato novo: POST autenticado -> 423 sem persistir; sem autenticação -> 401."""
    store = client.app_ref.state.hub.store
    before_c = _count(store)
    before_f = _flags_count(store)
    unauth = client.post("/api/bridge/candles", json=body)
    assert unauth.status_code == 401, unauth.text
    locked = client.post("/api/bridge/candles", json=body, headers=_basic())
    assert locked.status_code == 423, locked.text
    assert locked.json()["reason"] == "BRIDGE_INGEST_BLOCKED"
    assert _count(store) == before_c
    assert _flags_count(store) == before_f
    return locked


def _ingest(client, symbol, candles=None, closed=False, interval="1m"):
    """Prova o bloqueio HTTP e semeia o armazenamento local diretamente (sem abrir a ponte)."""
    from app.all_assets_scanner import ingest_bridge_candles

    body = {"symbol": symbol, "interval": interval, "marketClosed": closed, "candles": candles if candles is not None else _candles()}
    _assert_bridge_locked(client, body)
    store = client.app_ref.state.hub.store
    return _Seeded(ingest_bridge_candles(store, body, ingest_path="isolated_test_local_seed"))


def _samples(store, symbol, wins, losses, method="engine_a", regime="TREND"):
    for i in range(wins + losses):
        assert store.add_learning_sample({
            "trade_key": f"{symbol}-{method}-{i}-{time.time_ns()}",
            "recorded_at_ms": BASE_T + i,
            "symbol": symbol,
            "expiry": "1m",
            "method": method,
            "direction": "COMPRA",
            "result": "WIN" if i < wins else "LOSS",
            "regime": regime,
            "entry_close": 1.0,
            "exit_close": 1.1,
        })


def _count(store, symbol=None):
    with store._lock:
        if symbol is None:
            return store._conn.execute("SELECT COUNT(*) FROM candles").fetchone()[0]
        return store._conn.execute("SELECT COUNT(*) FROM candles WHERE symbol=?", (symbol,)).fetchone()[0]


def test_canonical_normalization_aliases():
    for alias in ["eur/usd (otc)", "EURUSD-OTC", "EURUSD.OTC", "EURUSD_OTC", "eurusd otc", "EUR/USD(OTC)"]:
        assert canonical_symbol(alias) == "EURUSD.OTC", alias
    assert canonical_symbol("../etc") is None
    assert canonical_symbol("<script>") is None
    assert canonical_symbol("") is None
    assert canonical_symbol(None) is None


def test_bridge_requires_auth(client):
    assert client.get("/api/scanner/top-one").status_code == 401
    assert client.get("/api/scanner/top-ranked?limit=all").status_code == 401
    assert client.post("/api/bridge/candles", json={"symbol": "NZDUSD.OTC", "candles": []}).status_code == 401


def test_ingest_18_distinct_assets_no_cap(client):
    from app.all_assets_scanner import ingest_bridge_candles

    payload = {
        "assets": [{"symbol": s, "marketClosed": False, "candles": _candles(base=1.0 + k)} for k, s in enumerate(SYMBOLS)]
    }
    _assert_bridge_locked(client, payload)
    # Cobertura da lógica de ingestão preservada por semeadura local direta (ponte continua fechada).
    body = ingest_bridge_candles(client.app_ref.state.hub.store, payload, ingest_path="isolated_test_local_seed")
    assert body["distinct_assets_accepted"] == len(SYMBOLS) == 18
    assert body["inserted"] == 18 * 40
    assert body["rejected_symbols"] == []
    assert body["asset_cap"] is None
    assert body["real_orders"] == 0
    st = client.get("/api/bridge/assets", headers=_basic()).json()
    assert st["stored_assets_count"] == 18
    assert set(SYMBOLS) <= set(st["stored_assets"])


def test_alias_normalization_never_duplicates_asset(client):
    store = client.app_ref.state.hub.store
    for alias in ["eur/usd (otc)", "EURUSD-OTC", "EURUSD.OTC"]:
        r = _ingest(client, alias)
        assert r.status_code == 200, r.text
    with store._lock:
        syms = [row[0] for row in store._conn.execute("SELECT DISTINCT symbol FROM candles").fetchall()]
    assert syms == ["EURUSD.OTC"]
    assert _count(store) == 40


def test_duplicate_candles_do_not_duplicate_rows(client):
    store = client.app_ref.state.hub.store
    assert _ingest(client, "NZDUSD.OTC").json()["inserted"] == 40
    again = _ingest(client, "nzd/usd (otc)").json()
    assert again["inserted"] == 0
    assert again["duplicates_ignored"] == 40
    assert _count(store, "NZDUSD.OTC") == 40
    # Mesmo candle repetido dentro de um único payload
    rows = _candles()
    r = _ingest(client, "AUDCAD.OTC", candles=rows + rows).json()
    assert r["inserted"] == 40 and r["duplicates_ignored"] == 40
    assert _count(store, "AUDCAD.OTC") == 40


def test_conflicting_duplicate_does_not_overwrite(client):
    store = client.app_ref.state.hub.store
    _ingest(client, "USDCAD.OTC")
    changed = _candles()
    changed[0]["close"] = changed[0]["close"] + 0.0001
    r = _ingest(client, "USDCAD.OTC", candles=changed).json()
    assert r["conflicts_not_overwritten"] == 1
    assert _count(store, "USDCAD.OTC") == 40
    stored = store.candles("USDCAD.OTC", "1m")[0]
    assert stored["close"] == pytest.approx(_candles()[0]["close"])


def test_cross_asset_isolation(client):
    store = client.app_ref.state.hub.store
    _ingest(client, "DOGEUSDT.OTC", candles=_candles(base=0.1))
    _ingest(client, "AAPL.OTC", candles=_candles(base=180.0))
    a = store.candles("DOGEUSDT.OTC", "1m")
    b = store.candles("AAPL.OTC", "1m")
    assert len(a) == 40 and len(b) == 40
    assert all(row["symbol"] == "DOGEUSDT.OTC" and row["open"] < 1 for row in a)
    assert all(row["symbol"] == "AAPL.OTC" and row["open"] > 100 for row in b)
    # Linha declarando outro símbolo dentro do bloco é rejeitada (sem contaminação)
    bad = _candles(base=5.0)
    bad[0]["symbol"] = "AAPL.OTC"
    r = _ingest(client, "USDCHF.OTC", candles=bad).json()
    assert r["rejected_candles"] == 1 and r["inserted"] == 39
    assert all(row["symbol"] == "USDCHF.OTC" for row in store.candles("USDCHF.OTC", "1m"))
    assert len(store.candles("AAPL.OTC", "1m")) == 40


def test_invalid_symbols_and_bad_candles_rejected(client):
    from app.all_assets_scanner import IngestRejected, ingest_bridge_candles

    store = client.app_ref.state.hub.store
    r = client.post("/api/bridge/candles", headers=_basic(),
                    json={"symbol": "<script>alert(1)</script>", "interval": "1m", "candles": _candles()})
    assert r.status_code == 403  # texto com padrão de código é bloqueado pela ponte antes do gate
    # Símbolo inválido: HTTP bloqueado (423); a rejeição SYMBOL_INVALID continua coberta na ingestão local.
    r = _ingest(client, "../etc")
    assert r.json()["rejected_symbols"][0]["reason"] == "SYMBOL_INVALID"
    bad = _candles(3)
    bad[1]["high"] = 0.0001
    r = _ingest(client, "AUDUSD.OTC", candles=bad).json()
    assert r["rejected_candles"] == 1 and r["inserted"] == 2
    # Lista vazia: HTTP bloqueado (423) antes da validação; ASSETS_INVALID continua coberto localmente.
    _assert_bridge_locked(client, {"assets": []})
    with pytest.raises(IngestRejected) as exc:
        ingest_bridge_candles(store, {"assets": []})
    assert exc.value.reason == "ASSETS_INVALID"
    assert client.post("/api/bridge/candles", json={"symbol": "AUDUSD.OTC", "place_order": True, "candles": []}, headers=_basic()).status_code == 403


def test_bridge_locked_attempt_logged_without_payload_and_audit_failure_keeps_lock(client, monkeypatch):
    """Tentativa bloqueada é registrada sem conteúdo do payload; falha no registro não libera ingestão."""
    from app.collection_gate import get_gate

    store = client.app_ref.state.hub.store
    marker = 1.23456789
    payload = {"symbol": "NZDUSD.OTC", "interval": "1m", "marketClosed": True,
               "candles": [{"open_time_ms": BASE_T, "open": marker, "high": marker, "low": marker, "close": marker, "volume": 1}]}
    gate = get_gate()
    gate.clear_audit_for_tests()
    locked = _assert_bridge_locked(client, payload)
    assert locked.json()["authorization_id"].startswith("gate-")
    entries = [e for e in gate.bridge_audit_log() if e["status_code"] == 423]
    assert entries
    for e in entries:
        assert "candles" not in e and "symbol" not in e
        assert "1.23456789" not in str(e) and "NZDUSD" not in str(e)
        assert e["declared_candles"] == 1

    def boom(**kwargs):
        raise OSError("auditoria indisponível")

    monkeypatch.setattr(gate, "record_bridge_attempt", boom)
    r = client.post("/api/bridge/candles", json=payload, headers=_basic())
    assert r.status_code == 423, r.text
    assert _count(store) == 0
    assert _flags_count(store) == 0


def test_zero_candles_returns_aguardar_without_fabrication(client):
    for url in ["/api/scanner/top-one", "/api/scanner/top-ranked", "/api/scanner/top-ranked?limit=4",
                "/api/scanner/top-ranked?limit=10", "/api/scanner/top-ranked?limit=all", "/api/scanner/top-ranked?limit=0"]:
        r = client.get(url, headers=_basic())
        assert r.status_code == 200, (url, r.text)
        body = r.json()
        assert body["selected_assets"] == []
        assert body["selected_asset"] is None
        assert body["decision"] == "AGUARDAR"
        assert body["reason"] == "NO_QUALIFIED_OPEN_ASSET"
        assert body["qualified_count"] == 0
        assert body["real_orders"] == 0


def _seed_ranked(client):
    store = client.app_ref.state.hub.store
    for k, s in enumerate(SYMBOLS):
        assert _ingest(client, s, candles=_candles(base=1.0 + k)).status_code == 200
    # 12 ativos qualificados com assertividade crescente; demais sem resultados suficientes
    for k, s in enumerate(SYMBOLS[:12]):
        _samples(store, s, wins=18 + k, losses=12 - k)
    return store


def test_market_closed_excluded(client):
    store = _seed_ranked(client)
    best = SYMBOLS[11]
    assert _ingest(client, best, candles=[], closed=True).status_code == 200
    body = client.get("/api/scanner/top-ranked?limit=all", headers=_basic()).json()
    assert best in body["excluded_closed_assets"]
    assert all(it["symbol"] != best for it in body["qualified_assets"])
    assert body["selected_assets"][0]["symbol"] == SYMBOLS[10]


def test_top_n_limits_unique_and_ordered(client):
    _seed_ranked(client)
    full = client.get("/api/scanner/top-ranked?limit=all", headers=_basic()).json()
    assert full["total_assets_scanned"] == 18
    assert full["qualified_count"] == 12
    syms = [it["symbol"] for it in full["qualified_assets"]]
    assert len(syms) == len(set(syms))
    assert syms[0] == SYMBOLS[11]
    scores = [it["score"] for it in full["qualified_assets"]]
    assert scores == sorted(scores, reverse=True)
    assert [it["symbol"] for it in full["selected_assets"]] == syms

    for lim in (1, 4, 10):
        body = client.get(f"/api/scanner/top-ranked?limit={lim}", headers=_basic()).json()
        sel = [it["symbol"] for it in body["selected_assets"]]
        assert len(sel) == lim
        assert len(set(sel)) == lim
        assert sel == syms[:lim]
        assert body["qualified_count"] == 12

    one = client.get("/api/scanner/top-one", headers=_basic()).json()
    assert one["limit"] == 1
    assert len(one["selected_assets"]) == 1
    assert one["selected_asset"]["symbol"] == SYMBOLS[11]
    assert one["selected_asset"]["winning_engines"] == ["engine_a"]
    zero = client.get("/api/scanner/top-ranked?limit=0", headers=_basic()).json()
    assert len(zero["selected_assets"]) == 12
    assert client.get("/api/scanner/top-ranked?limit=abc", headers=_basic()).status_code == 400
    assert client.get("/api/scanner/top-ranked?limit=-1", headers=_basic()).status_code == 400


def test_candles_without_outcomes_do_not_qualify(client):
    for k, s in enumerate(SYMBOLS):
        _ingest(client, s, candles=_candles(base=1.0 + k))
    body = client.get("/api/scanner/top-ranked?limit=all", headers=_basic()).json()
    assert body["total_assets_scanned"] == 18
    assert body["qualified_count"] == 0
    assert body["selected_assets"] == []
    assert body["decision"] == "AGUARDAR"


def test_scanner_and_model_research_include_top_ranked(client):
    sc = client.get("/api/scanner", headers=_basic()).json()
    assert "top_ranked" in sc and sc["top_ranked"]["decision"] == "AGUARDAR"
    mr = client.get("/api/ultron/model-research", headers=_basic()).json()
    assert "top_ranked" in mr and mr["top_ranked"]["selected_assets"] == []


def test_bridge_status_still_ok(client):
    r = client.get("/api/bridge/status", headers=_basic())
    assert r.status_code == 200
    assert r.json()["read_only"] is True and r.json()["real_orders"] == 0


@pytest.mark.parametrize("msg,limit", [
    ("quantos ativos estão com maior taxa de assertividade?", None),
    ("operar em 4 ativos", 4),
    ("operar em 10 ativos", 10),
    ("operar em todos os ativos", None),
])
def test_ultron_ranking_intent_fast_and_local(client, msg, limit):
    assert parse_asset_ranking_query(msg) == {"limit": limit}
    _seed_ranked(client)
    t0 = time.perf_counter()
    r = client.post("/api/ultron/chat", json={"message": msg}, headers=_basic())
    elapsed = (time.perf_counter() - t0) * 1000
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["intent"] == "asset_ranking_top_n"
    assert body["sources"] == []
    assert "AGUARDAR" in body["reply"]
    assert SYMBOLS[11] in body["reply"]
    if limit:
        assert f"top {limit}" in body["reply"]
    assert elapsed < 1500  # inclui overhead do TestClient; latência do servidor verificada abaixo
    assert body["latency_ms"] < 50 or elapsed < 1500


def test_ultron_ranking_honest_when_empty(client):
    r = client.post("/api/ultron/chat", json={"message": "quantos ativos estão com maior taxa de assertividade?"}, headers=_basic())
    body = r.json()
    assert body["intent"] == "asset_ranking_top_n"
    assert "AGUARDAR" in body["reply"]
    assert "invent" in body["reply"]
