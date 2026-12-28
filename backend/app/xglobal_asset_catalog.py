"""Catálogo estruturado das 4 categorias de ativos da X Global + ingestão de payouts ao vivo.

Guardrails inegociáveis:
- ZERO dados sintéticos: nunca inventa velas nem payouts ao vivo.
- Payouts observados nas fotos de 19/12/2026 ficam estritamente marcados como
  reference_screenshot_payout_pct / reference_screenshot_payout_range_pct
  (reference_is_live=False) e NUNCA são usados como payout ao vivo.
- Separação estrita de domínios: CRYPTO_SPOT, FX_SPOT, XGLOBAL_OTC, SYNTHETIC.
- Prioridade de fonte: X Global via ponte somente leitura (XGLOBAL_BRIDGE_PRIMARY)
  sempre prevalece; coleta pública de cripto (BINANCE_PUBLIC_RESERVE) atua apenas
  como reserva para pares de cripto de mercado aberto sem dados da ponte.
- DECISION=AGUARDAR | REAL_ORDERS=0 | MARTINGALE=1.0x_HARD_BLOCKED | custo R$ 0.
"""

from __future__ import annotations

import math
import re
import sqlite3
import time
from pathlib import Path
from typing import Any

DECISION = "AGUARDAR"
REAL_ORDERS = 0
MARTINGALE_POLICY = "1.0x_HARD_BLOCKED"
COST_BRL = 0.0

DOMAIN_CRYPTO_SPOT = "CRYPTO_SPOT"
DOMAIN_FX_SPOT = "FX_SPOT"
DOMAIN_XGLOBAL_OTC = "XGLOBAL_OTC"
DOMAIN_SYNTHETIC = "SYNTHETIC"

VALID_DOMAINS: tuple[str, ...] = (
    DOMAIN_CRYPTO_SPOT,
    DOMAIN_FX_SPOT,
    DOMAIN_XGLOBAL_OTC,
    DOMAIN_SYNTHETIC,
)

CATEGORY_CRYPTO = "CRYPTO"
CATEGORY_FOREX = "FOREX"
CATEGORY_STOCKS_OTC = "STOCKS_OTC"
CATEGORY_SYNTHETIC = "SYNTHETIC"

VALID_CATEGORIES: tuple[str, ...] = (
    CATEGORY_CRYPTO,
    CATEGORY_FOREX,
    CATEGORY_STOCKS_OTC,
    CATEGORY_SYNTHETIC,
)

CATEGORY_LABELS: dict[str, str] = {
    CATEGORY_CRYPTO: "Cripto",
    CATEGORY_FOREX: "Forex",
    CATEGORY_STOCKS_OTC: "Ações / OTC",
    CATEGORY_SYNTHETIC: "Sintético",
}

CATEGORY_TO_DOMAIN: dict[str, str] = {
    CATEGORY_CRYPTO: DOMAIN_CRYPTO_SPOT,
    CATEGORY_FOREX: DOMAIN_FX_SPOT,
    CATEGORY_STOCKS_OTC: DOMAIN_XGLOBAL_OTC,
    CATEGORY_SYNTHETIC: DOMAIN_SYNTHETIC,
}

DOMAIN_TO_CATEGORY: dict[str, str] = {v: k for k, v in CATEGORY_TO_DOMAIN.items()}

PRIMARY_SOURCE = "XGLOBAL_BRIDGE_PRIMARY"
RESERVE_SOURCE = "BINANCE_PUBLIC_RESERVE"
BRIDGE_OBSERVED_SOURCE = "BRIDGE_OBSERVED"

REFERENCE_SCREENSHOT_DATE = "2026-12-19"

_OTC_SUFFIX = re.compile(r"[\s._/\-]*\(?\s*OTC\s*\)?\s*$")
_ALLOWED_RAW = re.compile(r"^[A-Za-z0-9\s._/\-()']+$")
_BASE_OK = re.compile(r"^[A-Z0-9]{2,24}$")


def normalize_catalog_symbol(raw: Any) -> str | None:
    """Normaliza nome de ativo da X Global para símbolo canônico determinístico."""
    if not isinstance(raw, str):
        return None
    text = raw.strip().upper()
    if not text or len(text) > 64 or not _ALLOWED_RAW.match(text):
        return None
    if ".." in text or text.startswith("/") or "//" in text:
        return None
    is_otc = False
    m = _OTC_SUFFIX.search(text)
    if m and m.start() > 0:
        is_otc = True
        text = text[: m.start()]
    base = re.sub(r"[^A-Z0-9]", "", text)
    if not _BASE_OK.match(base):
        return None
    return f"{base}.OTC" if is_otc else base


def _entry(
    display_name: str,
    category: str,
    *,
    public_feed_symbol: str | None = None,
    reference_screenshot_payout_pct: int | None = None,
    reference_screenshot_payout_range_pct: tuple[int, int],
    xglobal_listed: bool = True,
) -> dict[str, Any]:
    sym = normalize_catalog_symbol(display_name)
    assert sym is not None, f"Invalid catalog symbol: {display_name}"
    domain = CATEGORY_TO_DOMAIN[category]
    reserve_allowed = domain == DOMAIN_CRYPTO_SPOT and public_feed_symbol is not None
    return {
        "display_name": display_name,
        "canonical_symbol": sym,
        "category": category,
        "category_label": CATEGORY_LABELS[category],
        "domain": domain,
        "xglobal_listed": xglobal_listed,
        "primary_source": PRIMARY_SOURCE,
        "reserve_fallback_allowed": reserve_allowed,
        "public_feed_symbol": public_feed_symbol,
        "data_source_policy": "XGLOBAL_BRIDGE_PRIMARY_WITH_PUBLIC_RESERVE" if reserve_allowed else "BRIDGE_OBSERVED_ONLY",
        "reference_screenshot_payout_pct": reference_screenshot_payout_pct,
        "reference_screenshot_payout_range_pct": list(reference_screenshot_payout_range_pct),
        "reference_screenshot_date": REFERENCE_SCREENSHOT_DATE,
        "reference_is_live": False,
    }


# Catálogo oficial das 4 categorias observadas nas fotos reais de 19/12/2026:
# - Cripto: 7 pares abertos da X Global + ADAUSDT já monitorada (8 entradas, domínio CRYPTO_SPOT)
# - Forex: 5 pares (domínio FX_SPOT)
# - Ações / OTC: 31 ativos (domínio XGLOBAL_OTC)
# - Sintético: 2 ativos (domínio SYNTHETIC)
XGLOBAL_ASSET_CATALOG: tuple[dict[str, Any], ...] = (
    # 1. Cripto (7 pares abertos X Global + ADAUSDT já monitorada) — faixa vista nas fotos: 76%..81%
    _entry("BCH/USD", CATEGORY_CRYPTO, public_feed_symbol="BCHUSDT", reference_screenshot_payout_range_pct=(76, 81)),
    _entry("BTC/USD", CATEGORY_CRYPTO, public_feed_symbol="BTCUSDT", reference_screenshot_payout_range_pct=(76, 81)),
    _entry("BTC/USDT", CATEGORY_CRYPTO, public_feed_symbol="BTCUSDT", reference_screenshot_payout_range_pct=(76, 81)),
    _entry("ETH/USDT", CATEGORY_CRYPTO, public_feed_symbol="ETHUSDT", reference_screenshot_payout_range_pct=(76, 81)),
    _entry("SOL/USDT", CATEGORY_CRYPTO, public_feed_symbol="SOLUSDT", reference_screenshot_payout_range_pct=(76, 81)),
    _entry("XRP/USD", CATEGORY_CRYPTO, public_feed_symbol="XRPUSDT", reference_screenshot_payout_range_pct=(76, 81)),
    _entry("XRP/USDT", CATEGORY_CRYPTO, public_feed_symbol="XRPUSDT", reference_screenshot_payout_range_pct=(76, 81)),
    _entry("ADA/USDT", CATEGORY_CRYPTO, public_feed_symbol="ADAUSDT", reference_screenshot_payout_range_pct=(76, 81), xglobal_listed=False),
    # 2. Forex (5 pares) — faixa vista nas fotos: 80%..81%
    _entry("AUD/USD", CATEGORY_FOREX, reference_screenshot_payout_range_pct=(80, 81)),
    _entry("EUR/GBP", CATEGORY_FOREX, reference_screenshot_payout_range_pct=(80, 81)),
    _entry("EUR/USD", CATEGORY_FOREX, reference_screenshot_payout_range_pct=(80, 81)),
    _entry("USD/CHF", CATEGORY_FOREX, reference_screenshot_payout_range_pct=(80, 81)),
    _entry("USD/JPY", CATEGORY_FOREX, reference_screenshot_payout_range_pct=(80, 81)),
    # 3. Ações / OTC (31 ativos) — faixa vista nas fotos: 93%..97%
    _entry("Cardano (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Apple (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("AMEX (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Bitcoin (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Coca-Cola (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Disney (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("DYDX (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Ethereum (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("EUR/GBP (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("EUR/USD (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Facebook (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Ford (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("GBP/USD (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Google (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("IBM (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Intel (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Mastercard (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("McDonald's (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Microsoft (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Netflix (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("NIKE (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Paypal (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Solana (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Spotify (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Starbucks (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("UKOIL (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("JPY/USD (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Visa (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Volatility 10", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("Volatility 25", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    _entry("XRP (OTC)", CATEGORY_STOCKS_OTC, reference_screenshot_payout_range_pct=(93, 97)),
    # 4. Sintético (2 ativos) — payout confirmado nas fotos: 97%
    _entry("Bear Market", CATEGORY_SYNTHETIC, reference_screenshot_payout_pct=97, reference_screenshot_payout_range_pct=(97, 97)),
    _entry("Bull Market", CATEGORY_SYNTHETIC, reference_screenshot_payout_pct=97, reference_screenshot_payout_range_pct=(97, 97)),
)

_BY_CANONICAL: dict[str, dict[str, Any]] = {a["canonical_symbol"]: a for a in XGLOBAL_ASSET_CATALOG}
_BY_DISPLAY_UPPER: dict[str, dict[str, Any]] = {a["display_name"].upper(): a for a in XGLOBAL_ASSET_CATALOG}

_CATEGORY_ALIASES: dict[str, str] = {
    "CRYPTO": CATEGORY_CRYPTO,
    "CRIPTO": CATEGORY_CRYPTO,
    "CRYPTO_SPOT": CATEGORY_CRYPTO,
    "FOREX": CATEGORY_FOREX,
    "FX": CATEGORY_FOREX,
    "FX_SPOT": CATEGORY_FOREX,
    "STOCKS_OTC": CATEGORY_STOCKS_OTC,
    "STOCKS": CATEGORY_STOCKS_OTC,
    "ACOES": CATEGORY_STOCKS_OTC,
    "AÇÕES": CATEGORY_STOCKS_OTC,
    "ACOES_OTC": CATEGORY_STOCKS_OTC,
    "OTC": CATEGORY_STOCKS_OTC,
    "XGLOBAL_OTC": CATEGORY_STOCKS_OTC,
    "SYNTHETIC": CATEGORY_SYNTHETIC,
    "SINTETICO": CATEGORY_SYNTHETIC,
    "SINTÉTICO": CATEGORY_SYNTHETIC,
}


def normalize_category(raw: Any) -> str | None:
    if not isinstance(raw, str):
        return None
    key = raw.strip().upper().replace("-", "_").replace(" ", "_")
    return _CATEGORY_ALIASES.get(key)


def lookup_catalog_asset(raw_symbol: Any) -> dict[str, Any] | None:
    if not isinstance(raw_symbol, str):
        return None
    direct = _BY_DISPLAY_UPPER.get(raw_symbol.strip().upper())
    if direct is not None:
        return dict(direct)
    sym = normalize_catalog_symbol(raw_symbol)
    if sym is None:
        return None
    hit = _BY_CANONICAL.get(sym)
    return dict(hit) if hit is not None else None


def resolve_asset_classification(
    raw_symbol: str,
    requested_category: Any = None,
) -> tuple[str, str, str]:
    """Retorna (canonical_symbol, category, domain) aplicando isolamento estrito de domínio.

    Levanta ValueError se o símbolo for inválido ou se a categoria informada
    conflitar com o domínio de um ativo já catalogado.
    """
    sym = normalize_catalog_symbol(raw_symbol)
    if sym is None:
        raise ValueError("SYMBOL_INVALID")

    norm_req_cat: str | None = None
    if requested_category is not None:
        norm_req_cat = normalize_category(requested_category)
        if norm_req_cat is None:
            raise ValueError("CATEGORY_INVALID")

    entry = _BY_CANONICAL.get(sym)
    if entry is not None:
        cat = entry["category"]
        if norm_req_cat is not None and norm_req_cat != cat:
            raise ValueError("DOMAIN_MISMATCH")
        return sym, cat, entry["domain"]

    if sym.endswith(".OTC"):
        if norm_req_cat is not None and norm_req_cat != CATEGORY_STOCKS_OTC:
            raise ValueError("DOMAIN_MISMATCH")
        return sym, CATEGORY_STOCKS_OTC, DOMAIN_XGLOBAL_OTC

    if norm_req_cat is not None:
        return sym, norm_req_cat, CATEGORY_TO_DOMAIN[norm_req_cat]

    # Símbolo desconhecido sem sufixo OTC e sem categoria explícita: classifica sem misturar com CRYPTO_SPOT
    return sym, CATEGORY_STOCKS_OTC, DOMAIN_XGLOBAL_OTC


def ensure_bridge_payouts_table(store) -> None:
    store._conn.execute(
        """CREATE TABLE IF NOT EXISTS bridge_observed_payouts (
             symbol TEXT PRIMARY KEY,
             raw_symbol TEXT NOT NULL,
             category TEXT NOT NULL,
             domain TEXT NOT NULL,
             payout_pct REAL NOT NULL,
             market_open INTEGER NOT NULL,
             source TEXT NOT NULL,
             observed_at_ms INTEGER NOT NULL,
             updated_at_ms INTEGER NOT NULL
           )"""
    )


def validate_payout_pct(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("PAYOUT_INVALID")
    out = float(value)
    if not math.isfinite(out) or out <= 0.0 or out > 100.0:
        raise ValueError("PAYOUT_OUT_OF_RANGE")
    return round(out, 4)


def upsert_bridge_payout(
    store,
    *,
    raw_symbol: str,
    payout_pct: Any,
    category: Any = None,
    market_open: Any = True,
    observed_at_ms: Any = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Valida e persiste um payout observado ao vivo pela ponte somente leitura."""
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    sym, cat, domain = resolve_asset_classification(raw_symbol, category)
    pct = validate_payout_pct(payout_pct)
    if not isinstance(market_open, bool):
        raise ValueError("MARKET_OPEN_INVALID")
    obs_ms = now
    if observed_at_ms is not None:
        if isinstance(observed_at_ms, bool) or not isinstance(observed_at_ms, int) or observed_at_ms < 0:
            raise ValueError("OBSERVED_AT_INVALID")
        obs_ms = observed_at_ms

    with store._lock:
        ensure_bridge_payouts_table(store)
        store._conn.execute(
            """INSERT INTO bridge_observed_payouts
                 (symbol, raw_symbol, category, domain, payout_pct, market_open, source, observed_at_ms, updated_at_ms)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(symbol) DO UPDATE SET
                 raw_symbol=excluded.raw_symbol,
                 category=excluded.category,
                 domain=excluded.domain,
                 payout_pct=excluded.payout_pct,
                 market_open=excluded.market_open,
                 source=excluded.source,
                 observed_at_ms=excluded.observed_at_ms,
                 updated_at_ms=excluded.updated_at_ms""",
            (
                sym,
                str(raw_symbol).strip()[:64],
                cat,
                domain,
                pct,
                1 if market_open else 0,
                BRIDGE_OBSERVED_SOURCE,
                obs_ms,
                now,
            ),
        )
        # Mantém bridge_asset_flags coerente com market_open
        store._conn.execute(
            """CREATE TABLE IF NOT EXISTS bridge_asset_flags (
                 symbol TEXT PRIMARY KEY,
                 market_closed INTEGER NOT NULL,
                 updated_at_ms INTEGER NOT NULL
               )"""
        )
        store._conn.execute(
            """INSERT INTO bridge_asset_flags (symbol, market_closed, updated_at_ms) VALUES (?,?,?)
               ON CONFLICT(symbol) DO UPDATE SET market_closed=excluded.market_closed,
               updated_at_ms=excluded.updated_at_ms""",
            (sym, 0 if market_open else 1, now),
        )
        store._conn.commit()

    return {
        "symbol": sym,
        "raw_symbol": str(raw_symbol).strip()[:64],
        "category": cat,
        "domain": domain,
        "live_observed_payout_pct": pct,
        "market_open": market_open,
        "source": BRIDGE_OBSERVED_SOURCE,
        "observed_at_ms": obs_ms,
        "updated_at_ms": now,
    }


def ingest_bridge_payouts(store, body: Any, *, now_ms: int | None = None) -> dict[str, Any]:
    """Ingere 1 ou N payouts observados ao vivo enviados pela ponte (/api/bridge/payouts)."""
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    if not isinstance(body, dict):
        raise ValueError("PAYLOAD_INVALID")
    if "payouts" in body:
        rows = body.get("payouts")
    elif "assets" in body:
        rows = body.get("assets")
    else:
        rows = [body]

    if not isinstance(rows, list) or not rows:
        raise ValueError("PAYOUTS_EMPTY")
    if len(rows) > 500:
        raise ValueError("TOO_MANY_PAYOUTS")

    ingested: list[dict[str, Any]] = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("PAYOUT_ITEM_INVALID")
        raw_sym = row.get("symbol")
        pct = row.get("payout_pct", row.get("payout"))
        cat = row.get("category")
        if "market_open" in row:
            m_open = row.get("market_open")
        elif "marketOpen" in row:
            m_open = row.get("marketOpen")
        elif "market_closed" in row:
            mc = row.get("market_closed")
            if not isinstance(mc, bool):
                raise ValueError("MARKET_OPEN_INVALID")
            m_open = not mc
        elif "marketClosed" in row:
            mc = row.get("marketClosed")
            if not isinstance(mc, bool):
                raise ValueError("MARKET_OPEN_INVALID")
            m_open = not mc
        else:
            m_open = True
        obs_ms = row.get("observed_at_ms")
        item = upsert_bridge_payout(
            store,
            raw_symbol=raw_sym,
            payout_pct=pct,
            category=cat,
            market_open=m_open,
            observed_at_ms=obs_ms,
            now_ms=now,
        )
        ingested.append(item)

    return {
        "ok": True,
        "source": BRIDGE_OBSERVED_SOURCE,
        "ingested_count": len(ingested),
        "items": ingested,
        "decision": DECISION,
        "real_orders": REAL_ORDERS,
        "martingale": MARTINGALE_POLICY,
        "cost_brl": COST_BRL,
        "synthetic_data": False,
    }


def load_bridge_observed_payouts(store) -> dict[str, dict[str, Any]]:
    """Lê todos os payouts ao vivo observados pela ponte (nunca devolve referência de foto)."""
    out: dict[str, dict[str, Any]] = {}
    with store._lock:
        row = store._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bridge_observed_payouts'"
        ).fetchone()
        if row is None:
            return out
        rows = store._conn.execute(
            """SELECT symbol, raw_symbol, category, domain, payout_pct, market_open, source, observed_at_ms, updated_at_ms
               FROM bridge_observed_payouts"""
        ).fetchall()
    for r in rows:
        sym = str(r[0])
        out[sym] = {
            "symbol": sym,
            "raw_symbol": str(r[1]),
            "category": str(r[2]),
            "domain": str(r[3]),
            "live_observed_payout_pct": float(r[4]),
            "market_open": bool(r[5]),
            "source": str(r[6]),
            "observed_at_ms": int(r[7]),
            "updated_at_ms": int(r[8]),
        }
    return out


def _load_shadow_public_candle_counts(shadow_db_path: str | Path | None) -> dict[str, int]:
    if shadow_db_path is None:
        return {}
    p = Path(shadow_db_path)
    if not p.is_file():
        return {}
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=2.0)
        exists = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='public_spot_candles'"
        ).fetchone()
        if exists is None:
            return {}
        rows = conn.execute(
            "SELECT symbol, COUNT(*) FROM public_spot_candles WHERE domain=? GROUP BY symbol",
            (DOMAIN_CRYPTO_SPOT,),
        ).fetchall()
        return {str(r[0]): int(r[1]) for r in rows}
    except sqlite3.Error:
        return {}
    finally:
        if conn is not None:
            conn.close()


def build_bridge_catalog_status(
    hub,
    *,
    shadow_db_path: str | Path | None = None,
) -> dict[str, Any]:
    """Constrói o status completo das 4 categorias da X Global com isolamento estrito de domínios."""
    store = hub.store
    bridge_candles: dict[str, int] = {}
    closed_flags: dict[str, bool] = {}

    with store._lock:
        for r in store._conn.execute(
            "SELECT symbol, COUNT(*) FROM candles WHERE interval='1m' GROUP BY symbol"
        ).fetchall():
            sym = normalize_catalog_symbol(r[0]) or str(r[0])
            bridge_candles[sym] = bridge_candles.get(sym, 0) + int(r[1])
        has_flags = store._conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='bridge_asset_flags'"
        ).fetchone()
        if has_flags is not None:
            for r in store._conn.execute("SELECT symbol, market_closed FROM bridge_asset_flags").fetchall():
                sym = normalize_catalog_symbol(r[0]) or str(r[0])
                closed_flags[sym] = bool(r[1])

    live_payouts = load_bridge_observed_payouts(store)
    resolved_shadow = shadow_db_path
    if resolved_shadow is None and getattr(store, "path", None) is not None:
        cand = Path(store.path).parent / "shadow_learning.db"
        if cand.is_file():
            resolved_shadow = cand
    shadow_counts = _load_shadow_public_candle_counts(resolved_shadow)

    categories_payload: dict[str, dict[str, Any]] = {}
    for cat in VALID_CATEGORIES:
        categories_payload[cat] = {
            "category": cat,
            "label": CATEGORY_LABELS[cat],
            "domain": CATEGORY_TO_DOMAIN[cat],
            "total_assets": 0,
            "with_live_bridge_candles": 0,
            "with_reserve_public_candles": 0,
            "with_live_payout": 0,
            "awaiting_bridge_candles": 0,
            "awaiting_bridge_payout": 0,
            "assets": [],
        }

    for entry in XGLOBAL_ASSET_CATALOG:
        sym = entry["canonical_symbol"]
        cat = entry["category"]
        b_cnt = bridge_candles.get(sym, 0)
        pub_sym = entry["public_feed_symbol"]
        r_cnt = shadow_counts.get(pub_sym, 0) if (entry["reserve_fallback_allowed"] and pub_sym) else 0
        payout_rec = live_payouts.get(sym)
        live_pct = payout_rec["live_observed_payout_pct"] if payout_rec else None
        market_open = payout_rec["market_open"] if payout_rec else (not closed_flags.get(sym, False))

        if b_cnt > 0:
            active_source = PRIMARY_SOURCE
            deduplicated = r_cnt > 0
        elif r_cnt > 0:
            active_source = RESERVE_SOURCE
            deduplicated = False
        else:
            active_source = "AWAITING_BRIDGE_DATA"
            deduplicated = False

        if b_cnt > 0 and live_pct is not None:
            status = "LIVE_BRIDGE_READY"
        elif b_cnt > 0:
            status = "AWAITING_BRIDGE_PAYOUT"
        elif r_cnt > 0 and live_pct is not None:
            status = "RESERVE_CANDLES_WITH_LIVE_PAYOUT"
        elif r_cnt > 0:
            status = "RESERVE_CRYPTO_ONLY_AWAITING_BRIDGE"
        elif live_pct is not None:
            status = "AWAITING_BRIDGE_CANDLES"
        else:
            status = "AWAITING_BRIDGE_DATA"

        asset_item = {
            **entry,
            "live_bridge_candles": b_cnt,
            "reserve_public_candles": r_cnt,
            "active_data_source": active_source,
            "deduplicated_against_reserve": deduplicated,
            "live_observed_payout_pct": live_pct,
            "live_payout_source": payout_rec["source"] if payout_rec else None,
            "live_payout_observed_at_ms": payout_rec["observed_at_ms"] if payout_rec else None,
            "market_open": market_open,
            "status": status,
        }

        bucket = categories_payload[cat]
        bucket["total_assets"] += 1
        if b_cnt > 0:
            bucket["with_live_bridge_candles"] += 1
        elif r_cnt > 0:
            bucket["with_reserve_public_candles"] += 1
        else:
            bucket["awaiting_bridge_candles"] += 1
        if live_pct is not None:
            bucket["with_live_payout"] += 1
        else:
            bucket["awaiting_bridge_payout"] += 1
        bucket["assets"].append(asset_item)

    return {
        "catalog_version": "xglobal.four_categories.v1",
        "reference_screenshot_date": REFERENCE_SCREENSHOT_DATE,
        "reference_payout_disclaimer": (
            "reference_screenshot_payout_pct é apenas referência histórica das fotos de 19/12/2026 "
            "e NUNCA é usado como payout ao vivo; cálculos ao vivo exigem live_observed_payout_pct da ponte."
        ),
        "source_priority": {
            "primary": PRIMARY_SOURCE,
            "reserve_fallback": RESERVE_SOURCE,
            "deduplication": "STRICT_XGLOBAL_WINS_ZERO_DUPLICATES",
        },
        "domain_isolation_enforced": True,
        "domains": list(VALID_DOMAINS),
        "total_catalog_assets": len(XGLOBAL_ASSET_CATALOG),
        "summary": {
            cat: {
                "label": v["label"],
                "domain": v["domain"],
                "total_assets": v["total_assets"],
                "with_live_bridge_candles": v["with_live_bridge_candles"],
                "with_reserve_public_candles": v["with_reserve_public_candles"],
                "with_live_payout": v["with_live_payout"],
                "awaiting_bridge_candles": v["awaiting_bridge_candles"],
                "awaiting_bridge_payout": v["awaiting_bridge_payout"],
            }
            for cat, v in categories_payload.items()
        },
        "categories": categories_payload,
        "decision": DECISION,
        "real_orders": REAL_ORDERS,
        "martingale": MARTINGALE_POLICY,
        "cost_brl": COST_BRL,
        "synthetic_data": False,
    }
