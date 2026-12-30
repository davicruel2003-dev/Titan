"""Contexto externo opcional. Nunca vira candle nem preenche gráfico."""

from __future__ import annotations

import time

from typing import Any
from .collection_gate import SourceCategory, create_async_http_client, get_gate

SOURCES = {
    "fear_greed": {
        "label": "Alternative.me Fear & Greed — sentimento diário de cripto, não é preço",
        "url": "https://api.alternative.me/fng/",
    },
    "ecb": {
        "label": "Frankfurter / BCE — taxa de referência diária, não é o candle OTC",
        "url": "https://api.frankfurter.dev/v2/providers/ecb/rates",
    },
    "kraken_spot": {
        "label": "Kraken público — referência spot atrasada, não substitui a XGlobal",
        "url": "https://api.kraken.com/0/public/OHLC",
    },
}

KRAKEN_PAIRS = {
    "BTCUSDT.OTC": "XBTUSDT",
    "ETHUSDT.OTC": "ETHUSDT",
    "SOLUSDT.OTC": "SOLUSDT",
    "XRPUSDT.OTC": "XRPUSDT",
    "ADAUSDT.OTC": "ADAUSDT",
}


async def fetch_context(client: Any | None = None) -> dict:
    """Busca séries atrasáveis somente quando autorizado pelo gate central."""
    own = client is None
    if own:
        client = create_async_http_client(
            category=SourceCategory.EXTERNAL_AUXILIARY,
            source="context_sources",
            caller="context_sources.fetch_context",
            timeout=20,
        )
    assert client is not None
    out = {"fetched_at_ms": int(time.time() * 1000), "sources": {}, "errors": {}}
    try:
        try:
            response = await client.get(SOURCES["fear_greed"]["url"], params={"limit": 0, "format": "json"})
            response.raise_for_status()
            rows = []
            for item in response.json().get("data") or []:
                rows.append({"ts": int(item["timestamp"]) * 1000, "value": float(item["value"]), "label": item.get("value_classification")})
            rows.sort(key=lambda r: r["ts"])
            out["sources"]["fear_greed"] = {"label": SOURCES["fear_greed"]["label"], "rows": rows}
        except Exception as exc:
            out["errors"]["fear_greed"] = type(exc).__name__
        try:
            response = await client.get(
                SOURCES["ecb"]["url"],
                params={"from": "2026-10-01", "to": "2026-12-31", "quotes": "USD,GBP,JPY"},
            )
            response.raise_for_status()
            payload = response.json()
            out["sources"]["ecb"] = {"label": SOURCES["ecb"]["label"], "payload_type": type(payload).__name__, "payload": payload}
        except Exception as exc:
            out["errors"]["ecb"] = type(exc).__name__
        spots = {}
        kraken_allowed = get_gate().authorize(
            SourceCategory.MARKET_DATA,
            "kraken_context",
            "fetch_context_kraken",
            "context_sources.fetch_context",
            url=SOURCES["kraken_spot"]["url"],
        ).allowed
        for symbol, pair in KRAKEN_PAIRS.items():
            if not kraken_allowed:
                out["errors"][f"kraken:{symbol}"] = "CollectionBlockedError"
                continue
            try:
                response = await client.get(SOURCES["kraken_spot"]["url"], params={"pair": pair, "interval": 60})
                response.raise_for_status()
                body = response.json()
                result = body.get("result") or {}
                series = None
                for key, value in result.items():
                    if key != "last" and isinstance(value, list):
                        series = value
                        break
                if not series:
                    raise RuntimeError("sem série")
                spots[symbol] = [
                    {"open_time_ms": int(row[0]) * 1000, "close": float(row[4])}
                    for row in series
                    if isinstance(row, list) and len(row) >= 5
                ]
            except Exception as exc:
                out["errors"][f"kraken:{symbol}"] = type(exc).__name__
        out["sources"]["kraken_spot"] = {"label": SOURCES["kraken_spot"]["label"], "series": spots}
    finally:
        if own:
            await client.aclose()
    return out


def lagged_fng(rows: list[dict], open_time_ms: int) -> float | None:
    """Usa somente o índice do dia anterior, já publicado."""
    prior = [row for row in rows if row["ts"] + 86_400_000 <= open_time_ms]
    if not prior:
        return None
    return float(prior[-1]["value"])


def lagged_spot(points: list[dict], open_time_ms: int) -> float | None:
    """Só a hora spot já fechada antes da barra OTC."""
    prior = [row for row in points if row["open_time_ms"] + 3_600_000 <= open_time_ms]
    if not prior:
        return None
    return float(prior[-1]["close"])
