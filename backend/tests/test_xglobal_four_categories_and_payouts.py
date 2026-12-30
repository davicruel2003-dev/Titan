"""Testes rigorosos: catálogo das 4 categorias X Global, payouts via ponte,
expansão BCHUSDT, scanner dinâmico (>5 ativos) e prioridade/deduplicação X Global > Binance.

Guardrails: DECISION=AGUARDAR | REAL_ORDERS=0 | MARTINGALE=1.0x_HARD_BLOCKED | R$ 0 | ZERO dado sintético.
"""

from __future__ import annotations

import base64
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.all_assets_scanner import canonical_symbol
from app.bridge_routes import STATE
from app.main import build_app
from app.shadow_learning import (
    DOMAIN_CRYPTO_SPOT,
    PUBLIC_SPOT_SYMBOLS,
    _COINBASE_PRODUCT,
    _KRAKEN_PAIR,
    ShadowLearningEngine,
)
from app.xglobal_asset_catalog import (
    CATEGORY_CRYPTO,
    CATEGORY_FOREX,
    CATEGORY_STOCKS_OTC,
    CATEGORY_SYNTHETIC,
    DOMAIN_FX_SPOT,
    DOMAIN_SYNTHETIC,
    DOMAIN_XGLOBAL_OTC,
    PRIMARY_SOURCE,
    REFERENCE_SCREENSHOT_DATE,
    RESERVE_SOURCE,
    XGLOBAL_ASSET_CATALOG,
    lookup_catalog_asset,
)

PASSWORD = "titan-test-secret"


def _auth(password: str = PASSWORD) -> dict[str, str]:
    token = base64.b64encode(f"titan:{password}".encode()).decode()
    return {"Authorization": f"Basic {token}"}


def _make_candles(n: int = 40, base_ms: int = 1_760_000_040_000, base_price: float = 100.0) -> list[dict]:
    out = []
    for i in range(n):
        t0 = base_ms + i * 60_000
        o = round(base_price + i * 0.05, 5)
        c = round(o + (0.03 if i % 2 == 0 else -0.02), 5)
        h = round(max(o, c) + 0.02, 5)
        lo = round(min(o, c) - 0.02, 5)
        out.append({
            "open_time_ms": t0,
            "close_time_ms": t0 + 60_000,
            "open": o,
            "high": h,
            "low": lo,
            "close": c,
            "volume": 10.0,
        })
    return out


def _seed_learning_outcomes(store, symbol: str, wins: int, losses: int, *, regime: str = "TENDENCIA") -> None:
    now_ms = 1_760_010_000_000
    for i in range(wins + losses):
        assert store.add_learning_sample({
            "trade_key": f"gb175-{symbol}-{i}",
            "recorded_at_ms": now_ms + i * 60_000,
            "symbol": symbol,
            "expiry": "1m",
            "method": "chart_exhaustion_l1",
            "direction": "COMPRA",
            "result": "WIN" if i < wins else "LOSS",
            "regime": regime,
            "entry_close": 100.0,
            "exit_close": 101.0 if i < wins else 99.0,
        })


def _seed_shadow_predictions(shadow_db: Path, symbol: str, wins: int, losses: int, *, interval: str = "1m") -> None:
    eng = ShadowLearningEngine(shadow_db, None, fetch_enabled=False)
    eng.close()
    conn = sqlite3.connect(shadow_db)
    now_ms = 1_760_020_000_000
    try:
        for i in range(wins + losses):
            hit = 1 if i < wins else 0
            open_ms = now_ms + i * 60_000
            conn.execute(
                """INSERT INTO shadow_predictions (
                     symbol, domain, interval, basis_open_time_ms, target_open_time_ms,
                     basis_close, prediction, raw_prediction, p_up, created_at_ms,
                     outcome, target_close, hit, scored_at_ms
                   ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    symbol, DOMAIN_CRYPTO_SPOT, interval, open_ms, open_ms + 60_000,
                    100.0, "SHADOW_UP", "SHADOW_UP", 0.72, open_ms + 60_000,
                    "UP" if hit else "DOWN", 101.0 if hit else 99.0, hit, open_ms + 120_000,
                ),
            )
        conn.commit()
    finally:
        conn.close()


@pytest.fixture()
def app_client(tmp_path, monkeypatch):
    monkeypatch.setenv("APP_PASSWORD", PASSWORD)
    monkeypatch.setenv("TITAN_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("TITAN_SHADOW_DB", str(tmp_path / "shadow_learning.db"))
    monkeypatch.setenv("TITAN_SHADOW_PUBLIC_FETCH", "0")
    monkeypatch.setenv("TITAN_CONNECT", "0")
    STATE.reset()
    app = build_app()
    with TestClient(app) as client:
        store = app.state.hub.store
        with store._lock:
            store._conn.execute("DELETE FROM candles")
            store._conn.execute("DELETE FROM learning_samples")
            store._conn.execute("DROP TABLE IF EXISTS bridge_asset_flags")
            store._conn.execute("DROP TABLE IF EXISTS bridge_observed_payouts")
            store._conn.commit()
        yield app, client, tmp_path
    STATE.reset()


def _table_count(store, table):
    with store._lock:
        exists = store._conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        if not exists:
            return 0
        return store._conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def _assert_payouts_locked(app, client, body):
    store = app.state.hub.store
    before = {tb: _table_count(store, tb) for tb in ("candles", "bridge_asset_flags", "bridge_observed_payouts")}
    locked = client.post("/api/bridge/payouts", headers=_auth(), json=body)
    assert locked.status_code == 423, locked.text
    assert locked.json()["reason"] == "BRIDGE_INGEST_BLOCKED"
    after = {tb: _table_count(store, tb) for tb in before}
    assert after == before


def _seed_candles_locally(app, body):
    """Semeadura local direta da lógica de ingestão; a ponte HTTP permanece fechada."""
    from app.all_assets_scanner import ingest_bridge_candles

    return ingest_bridge_candles(app.state.hub.store, body, ingest_path="isolated_test_local_seed")


def test_catalog_contains_all_four_categories_and_strict_domains():
    by_cat: dict[str, list[dict]] = {}
    for item in XGLOBAL_ASSET_CATALOG:
        by_cat.setdefault(item["category"], []).append(item)

    assert set(by_cat) == {CATEGORY_CRYPTO, CATEGORY_FOREX, CATEGORY_STOCKS_OTC, CATEGORY_SYNTHETIC}

    # Cripto: 7 pares abertos da X Global + ADAUSDT já monitorada = 8
    crypto_names = {a["display_name"] for a in by_cat[CATEGORY_CRYPTO]}
    for expected in ("BCH/USD", "BTC/USD", "BTC/USDT", "ETH/USDT", "SOL/USDT", "XRP/USD", "XRP/USDT", "ADA/USDT"):
        assert expected in crypto_names
    assert all(a["domain"] == DOMAIN_CRYPTO_SPOT for a in by_cat[CATEGORY_CRYPTO])

    # Forex: 5 pares
    forex_names = {a["display_name"] for a in by_cat[CATEGORY_FOREX]}
    assert forex_names == {"AUD/USD", "EUR/GBP", "EUR/USD", "USD/CHF", "USD/JPY"}
    assert all(a["domain"] == DOMAIN_FX_SPOT for a in by_cat[CATEGORY_FOREX])

    # Ações / OTC: >= 30 ativos (31 catalogados), incluindo McDonald's (OTC) e Volatility 10/25
    assert len(by_cat[CATEGORY_STOCKS_OTC]) >= 30
    assert lookup_catalog_asset("McDonald's (OTC)")["canonical_symbol"] == "MCDONALDS.OTC"
    assert canonical_symbol("McDonald's (OTC)") == "MCDONALDS.OTC"
    assert lookup_catalog_asset("Apple (OTC)")["domain"] == DOMAIN_XGLOBAL_OTC
    assert lookup_catalog_asset("Volatility 10")["domain"] == DOMAIN_XGLOBAL_OTC
    assert all(a["domain"] == DOMAIN_XGLOBAL_OTC for a in by_cat[CATEGORY_STOCKS_OTC])

    # Sintético: Bear Market e Bull Market
    synth_names = {a["display_name"] for a in by_cat[CATEGORY_SYNTHETIC]}
    assert synth_names == {"Bear Market", "Bull Market"}
    assert all(a["domain"] == DOMAIN_SYNTHETIC for a in by_cat[CATEGORY_SYNTHETIC])
    assert all(a["reference_screenshot_payout_pct"] == 97 for a in by_cat[CATEGORY_SYNTHETIC])

    # Referência histórica de 19/12/2026 NUNCA marcada como ao vivo
    assert all(a["reference_screenshot_date"] == REFERENCE_SCREENSHOT_DATE for a in XGLOBAL_ASSET_CATALOG)
    assert all(a["reference_is_live"] is False for a in XGLOBAL_ASSET_CATALOG)

    # Expansão gratuita de cripto inclui BCHUSDT com failover Kraken/Coinbase
    assert "BCHUSDT" in PUBLIC_SPOT_SYMBOLS
    assert _KRAKEN_PAIR["BCHUSDT"] == "BCHUSD"
    assert _COINBASE_PRODUCT["BCHUSDT"] == "BCH-USD"


def test_bridge_payouts_and_catalog_auth_domain_isolation_and_live_vs_reference(app_client):
    app_client_app, client, _ = app_client

    # 401 sem senha
    assert client.get("/api/bridge/catalog").status_code == 401
    assert client.post("/api/bridge/payouts", json={"symbol": "Bear Market", "payout_pct": 97}).status_code == 401

    # 200 autenticado — antes de receber ponte, live_observed_payout_pct deve ser None (nunca usa referência de foto!)
    r0 = client.get("/api/bridge/catalog", headers=_auth())
    assert r0.status_code == 200
    body0 = r0.json()
    assert body0["ok"] is True
    assert body0["domain_isolation_enforced"] is True
    assert body0["decision"] == "AGUARDAR"
    assert body0["real_orders"] == 0
    assert body0["martingale"] == "1.0x_HARD_BLOCKED"
    assert body0["cost_brl"] == 0.0
    assert body0["synthetic_data"] is False

    bear0 = [a for a in body0["categories"]["SYNTHETIC"]["assets"] if a["display_name"] == "Bear Market"][0]
    assert bear0["reference_screenshot_payout_pct"] == 97
    assert bear0["reference_is_live"] is False
    assert bear0["live_observed_payout_pct"] is None
    assert bear0["status"] == "AWAITING_BRIDGE_DATA"

    # Rejeita conflito de domínio (isolamento estrito)
    from app.xglobal_asset_catalog import ingest_bridge_payouts

    app_ = app_client_app
    # Ponte de payouts fechada: conflito de domínio chega bloqueado (423) sem persistir.
    _assert_payouts_locked(app_, client, {"symbol": "EUR/USD", "category": "STOCKS_OTC", "payout_pct": 81})
    # Isolamento estrito de domínio continua coberto na função local de ingestão.
    with pytest.raises(ValueError) as dom_exc:
        ingest_bridge_payouts(app_.state.hub.store, {"symbol": "EUR/USD", "category": "STOCKS_OTC", "payout_pct": 81})
    assert str(dom_exc.value) == "DOMAIN_MISMATCH"

    # Rejeita payload perigoso (ordens reais / martingale)
    bad_exec = client.post(
        "/api/bridge/payouts",
        headers=_auth(),
        json={"symbol": "Apple (OTC)", "payout_pct": 95, "place_order": True},
    )
    assert bad_exec.status_code == 403

    # Rejeita payout fora de faixa ou booleano
    for bad_pct in (0, 105, True):
        _assert_payouts_locked(app_client_app, client, {"symbol": "Apple (OTC)", "payout_pct": bad_pct})
        with pytest.raises(ValueError):
            ingest_bridge_payouts(app_client_app.state.hub.store, {"symbol": "Apple (OTC)", "payout_pct": bad_pct})

    # Ingestão válida nas 4 categorias via POST /api/bridge/payouts
    payout_body = {
        "payouts": [
            {"symbol": "BCH/USD", "category": "CRYPTO", "payout_pct": 79, "market_open": True},
            {"symbol": "EUR/USD", "category": "FOREX", "payout_pct": 81, "market_open": True},
            {"symbol": "McDonald's (OTC)", "category": "STOCKS_OTC", "payout_pct": 95, "market_open": True},
            {"symbol": "Bear Market", "category": "SYNTHETIC", "payout_pct": 97, "market_open": True},
        ]
    }
    _assert_payouts_locked(app_client_app, client, payout_body)
    # Semântica de ingestão das 4 categorias preservada por chamada local direta.
    in_body = ingest_bridge_payouts(app_client_app.state.hub.store, payout_body)
    assert in_body["ok"] is True
    assert in_body["ingested_count"] == 4
    assert in_body["real_orders"] == 0
    assert in_body["decision"] == "AGUARDAR"

    # Também aceita payout_pct embutido em POST /api/bridge/candles
    candle_body = {
        "symbol": "Bear Market",
        "category": "SYNTHETIC",
        "payout_pct": 96,
        "market_open": True,
        "candles": _make_candles(35),
    }
    assert client.post("/api/bridge/candles", json=candle_body).status_code == 401
    locked_c = client.post("/api/bridge/candles", headers=_auth(), json=candle_body)
    assert locked_c.status_code == 423 and locked_c.json()["reason"] == "BRIDGE_INGEST_BLOCKED"
    seeded_c = _seed_candles_locally(app_client_app, candle_body)
    assert seeded_c["ok"] is True
    assert seeded_c["inserted"] == 35

    # Confere GET /api/bridge/catalog atualizado
    r1 = client.get("/api/bridge/catalog", headers=_auth())
    assert r1.status_code == 200
    body1 = r1.json()
    bear1 = [a for a in body1["categories"]["SYNTHETIC"]["assets"] if a["display_name"] == "Bear Market"][0]
    assert bear1["live_observed_payout_pct"] == 96.0
    assert bear1["live_bridge_candles"] == 35
    assert bear1["active_data_source"] == PRIMARY_SOURCE
    assert bear1["status"] == "LIVE_BRIDGE_READY"
    assert body1["summary"]["FOREX"]["with_live_payout"] == 1
    assert body1["summary"]["STOCKS_OTC"]["with_live_payout"] == 1
    assert body1["summary"]["CRYPTO"]["with_live_payout"] == 1


def test_scanner_ranks_beyond_five_cryptos_and_prioritizes_champion_first(app_client):
    app, client, _ = app_client

    # Envia 8 ativos reais cobrindo todas as 4 categorias (além dos 5 criptos originais)
    assets_spec = [
        ("BTC/USDT", "CRYPTO", 80, 21, 14),          # 60.0%
        ("ETH/USDT", "CRYPTO", 80, 22, 13),          # 62.9%
        ("SOL/USDT", "CRYPTO", 80, 20, 15),          # 57.1%
        ("BCH/USD", "CRYPTO", 78, 23, 12),           # 65.7%
        ("EUR/USD", "FOREX", 81, 24, 11),            # 68.6%
        ("Apple (OTC)", "STOCKS_OTC", 95, 25, 10),   # 71.4%
        ("McDonald's (OTC)", "STOCKS_OTC", 94, 22, 13),  # 62.9%
        ("Bear Market", "SYNTHETIC", 97, 29, 6),     # 82.9% -> CAMPEÃO #1!
    ]
    blocks = [
        {
            "symbol": sym,
            "category": cat,
            "payout_pct": pct,
            "market_open": True,
            "candles": _make_candles(35, base_price=10.0 + idx),
        }
        for idx, (sym, cat, pct, _, _) in enumerate(assets_spec)
    ]
    assert client.post("/api/bridge/candles", json={"assets": blocks}).status_code == 401
    locked_ing = client.post("/api/bridge/candles", headers=_auth(), json={"assets": blocks})
    assert locked_ing.status_code == 423 and locked_ing.json()["reason"] == "BRIDGE_INGEST_BLOCKED"
    seeded_ing = _seed_candles_locally(app, {"assets": blocks})
    assert seeded_ing["ok"] is True, seeded_ing

    for sym, _, _, w, lo in assets_spec:
        _seed_learning_outcomes(app.state.hub.store, canonical_symbol(sym), w, lo)

    r_rank = client.get("/api/scanner/top-ranked?limit=all", headers=_auth())
    assert r_rank.status_code == 200
    body = r_rank.json()
    assert body["decision"] == "AGUARDAR"
    assert body["real_orders"] == 0
    assert body["total_assets_scanned"] == 8
    assert body["qualified_count"] == 8

    ranked_syms = [a["symbol"] for a in body["selected_assets"]]
    assert len(ranked_syms) == len(set(ranked_syms)) == 8
    assert "BEARMARKET" in ranked_syms
    assert "EURUSD" in ranked_syms
    assert "MCDONALDS.OTC" in ranked_syms
    assert "BCHUSD" in ranked_syms

    # Campeão #1 prioritário é Bear Market (maior assertividade + payout real observado de 97%)
    champ = body["selected_asset"]
    assert champ["symbol"] == "BEARMARKET"
    assert champ["rank"] == 1
    assert champ["domain"] == DOMAIN_SYNTHETIC
    assert champ["live_observed_payout_pct"] == 97.0
    assert champ["payout_source"] == "BRIDGE_OBSERVED"
    assert champ["data_source"] == PRIMARY_SOURCE

    # /api/scanner/top-one devolve exatamente o campeão #1
    r_one = client.get("/api/scanner/top-one", headers=_auth())
    assert r_one.status_code == 200
    one = r_one.json()
    assert one["selected_count"] == 1
    assert one["selected_asset"]["symbol"] == "BEARMARKET"


def test_scanner_xglobal_only_no_binance_reserve_fallback(app_client):
    app, client, tmp_path = app_client
    shadow_db = Path(app.state.shadow_learning.path)

    # 1) Quando a ponte X Global está vazia, Binance/public spot NÃO entra mais como reserva
    _seed_shadow_predictions(shadow_db, "BTCUSDT", wins=24, losses=6)
    _seed_shadow_predictions(shadow_db, "SOLUSDT", wins=22, losses=8)

    r_empty = client.get("/api/scanner/top-ranked?limit=all", headers=_auth())
    assert r_empty.status_code == 200
    fb = r_empty.json()
    assert fb["xglobal_only_mode"] is True
    assert fb["binance_enabled"] is False
    assert fb["shadow_fallback_active"] is False
    assert fb["selection_status"] == "NO_QUALIFIED_OPEN_ASSET"
    assert fb["selected_assets"] == []

    # 2) Quando chega BTC/USDT real pela ponte X Global (única fonte ativa), apenas X Global aparece
    bridge_body = {
        "symbol": "BTC/USDT",
        "category": "CRYPTO",
        "payout_pct": 81,
        "market_open": True,
        "candles": _make_candles(35, base_price=95000.0),
    }
    assert client.post("/api/bridge/candles", json=bridge_body).status_code == 401
    locked_bridge = client.post("/api/bridge/candles", headers=_auth(), json=bridge_body)
    assert locked_bridge.status_code == 423 and locked_bridge.json()["reason"] == "BRIDGE_INGEST_BLOCKED"
    assert _seed_candles_locally(app, bridge_body)["ok"] is True
    _seed_learning_outcomes(app.state.hub.store, "BTCUSDT", wins=23, losses=12)

    r_merged = client.get("/api/scanner/top-ranked?limit=all", headers=_auth())
    assert r_merged.status_code == 200
    merged = r_merged.json()
    assert merged["decision"] == "AGUARDAR"
    assert merged["real_orders"] == 0
    assert merged["xglobal_only_mode"] is True
    assert merged["binance_enabled"] is False

    syms = [a["symbol"] for a in merged["selected_assets"]]
    assert syms == ["BTCUSDT"]

    by_sym = {a["symbol"]: a for a in merged["selected_assets"]}
    assert by_sym["BTCUSDT"]["data_source"] == PRIMARY_SOURCE
    assert by_sym["BTCUSDT"]["source_priority"] == 1
    assert by_sym["BTCUSDT"]["live_observed_payout_pct"] == 81.0
    assert by_sym["BTCUSDT"]["settled_outcomes"] == 35

    assert merged["source_policy"]["primary"] == PRIMARY_SOURCE
    assert merged["source_policy"]["reserve_fallback"] is None
    assert merged["source_policy"]["binance_enabled"] is False
    assert merged["source_policy"]["xglobal_only_mode"] is True
