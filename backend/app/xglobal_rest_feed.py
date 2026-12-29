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

import httpx

from .safety import ASSETS
from .xglobal import fetch_candles

log = logging.getLogger("titan.xglobal_rest_feed")

POLL_INTERVAL_S = 60.0
INITIAL_LOOKBACK_MS = 12 * 60 * 60 * 1000
REFRESH_LOOKBACK_MS = 3 * 60 * 60 * 1000
REST_FRESH_MS = 150_000

# Último recebimento REST bem-sucedido por símbolo. Em memória, some no restart.
LAST_REST_RX: dict[str, int] = {}


def xglobal_rest_feed_enabled() -> bool:
    """Ligado fora de pytest. Pode ser desligado com TITAN_XGLOBAL_REST_FEED=0."""
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    flag = os.environ.get("TITAN_XGLOBAL_REST_FEED", "1").strip().lower()
    return flag not in {"0", "off", "false", "no"}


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
    headers = {"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}
    async with httpx.AsyncClient(headers=headers) as client:
        for symbol in ASSETS:
            count, _tip = store.candle_tip(symbol, "1m")
            window = lookback_ms if lookback_ms is not None else (
                INITIAL_LOOKBACK_MS if int(count or 0) < 320 else REFRESH_LOOKBACK_MS
            )
            start_ms = now_ms - int(window)
            try:
                candles = await fetch_candles(client, symbol, "1m", start_ms, now_ms)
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
                inserted += int(bool(store.insert_candle(candle)))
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
