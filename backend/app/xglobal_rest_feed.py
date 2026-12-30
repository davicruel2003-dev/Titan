"""Coleta REST somente leitura de candles fechados da X Global para sombra/scanner.

Não usa credenciais, não abre WebSocket e não liga a coleta pública de cripto spot.
Os candles ficam no store principal com símbolo .OTC, domínio XGLOBAL_OTC.
Nunca inventa velas nem preenche lacunas.
"""

from __future__ import annotations

import asyncio
import logging
import os
import time
from typing import Any

from .collection_gate import IngestionType, SourceCategory, create_async_http_client, get_gate

from .safety import ASSETS

log = logging.getLogger("titan.xglobal_rest_feed")

POLL_INTERVAL_S = 60.0
INITIAL_LOOKBACK_MS = 12 * 60 * 60 * 1000
REFRESH_LOOKBACK_MS = 3 * 60 * 60 * 1000
REST_FRESH_MS = 150_000

# Último recebimento REST bem-sucedido por símbolo. Em memória, some no restart.
LAST_REST_RX: dict[str, int] = {}


def xglobal_rest_feed_enabled() -> bool:
    """Fail-closed: depende de autorização explícita do gate central para MARKET_DATA."""
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    decision = get_gate().authorize(
        SourceCategory.MARKET_DATA,
        "xglobal_rest_feed",
        "check_enabled",
        "xglobal_rest_feed.xglobal_rest_feed_enabled",
    )
    if not decision.allowed:
        return False
    flag = os.environ.get("TITAN_XGLOBAL_REST_FEED", "0").strip().lower()
    return flag in {"1", "on", "true", "yes"}


def rest_feed_fresh(symbol: str, now_ms: int) -> bool:
    ts = LAST_REST_RX.get(symbol)
    if ts is None:
        return False
    return 0 <= int(now_ms) - int(ts) <= REST_FRESH_MS


async def poll_xglobal_rest_candles(store: Any, *, now_ms: int | None = None, lookback_ms: int | None = None) -> dict[str, Any]:
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    report: dict[str, Any] = {
        "enabled": True,
        "source": "XGLOBAL_REST_HISTORICAL",
        "domain": "XGLOBAL_OTC",
        "label": "Candles fechados X Global (REST somente leitura)",
        "symbols": {},
        "inserted": 0,
    }
    decision = get_gate().authorize(
        SourceCategory.MARKET_DATA,
        "xglobal_rest_feed",
        "poll_xglobal_rest_candles",
        "xglobal_rest_feed.poll_xglobal_rest_candles",
    )
    if not decision.allowed:
        report["enabled"] = False
        report["blocked"] = True
        report["reason"] = decision.reason
        report["authorization_id"] = decision.authorization_id
        return report
    headers = {"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}
    async with create_async_http_client(
        category=SourceCategory.MARKET_DATA,
        source="xglobal_rest_feed",
        caller="xglobal_rest_feed.poll_xglobal_rest_candles",
        headers=headers,
    ) as client:
        for symbol in ASSETS:
            window = INITIAL_LOOKBACK_MS if lookback_ms is None else lookback_ms
            start_ms = now_ms - int(window)
            try:
                from .service import fetch_candles_windowed
                candles = await fetch_candles_windowed(client, symbol, "1m", start_ms, now_ms)
            except Exception as exc:
                report["symbols"][symbol] = {"ok": False, "error": type(exc).__name__}
                log.info("xglobal rest %s falhou: %s", symbol, type(exc).__name__)
                continue
            inserted = 0
            closed = 0
            for candle in candles:
                if candle.source != "REST_HISTORICAL" or not candle.complete or not candle.integrity_ok:
                    continue
                if not str(candle.symbol).upper().endswith(".OTC"):
                    continue
                closed += 1
                inserted += int(bool(store.insert_candle(candle, authorization_id=decision.authorization_id, ingest_path="xglobal_rest_feed", ingestion_type=IngestionType.TITAN_COLLECTION)))
            if closed:
                LAST_REST_RX[symbol] = int(time.time() * 1000)
            report["symbols"][symbol] = {
                "ok": True,
                "closed_candles_received": closed,
                "inserted": inserted,
            }
            report["inserted"] += inserted
    return report


def poll_xglobal_rest_candles_sync(store: Any) -> dict[str, Any]:
    return asyncio.run(poll_xglobal_rest_candles(store))
