"""Cliente público da XGlobal. Só o host de candles e o WebSocket do spec."""

from __future__ import annotations

import asyncio
import json
import math
import time
from numbers import Integral
from typing import Any
from urllib.parse import urlencode, urlparse

from .collection_gate import SourceCategory, connect_websocket, get_gate

from .candles import Candle, check_integrity
from .protocol import INTERVAL_MS
from .safety import (
    AGGREGATOR_HOST,
    ASSETS,
    MARKET,
    SLOT,
    WS_URL,
    SafetyError,
)

CANDLES_URL = f"https://{AGGREGATOR_HOST}/candles"
SYMBOLS_URL = f"https://{AGGREGATOR_HOST}/symbols"


def guard_rest(url: str) -> None:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname != AGGREGATOR_HOST or parsed.path not in ("/candles", "/symbols"):
        raise SafetyError("pedido REST fora do agregador público de candles")


def _strict_timestamp_ms(value) -> int:
    if isinstance(value, bool):
        raise ValueError("timestamp booleano")
    if isinstance(value, Integral):
        timestamp = int(value)
    elif isinstance(value, str) and value.isdecimal():
        timestamp = int(value)
    else:
        raise ValueError("timestamp não inteiro")
    if timestamp < 0:
        raise ValueError("timestamp negativo")
    return timestamp


def parse_ws_message(raw: str) -> dict | None:
    try:
        message = json.loads(raw)
    except json.JSONDecodeError:
        return {"kind": "error", "message": "payload não-JSON"}
    if not isinstance(message, dict):
        return {"kind": "error", "message": "payload inválido"}
    if message.get("type") == "subscribed":
        return {"kind": "subscribed", "slot": message.get("slot"), "ticker": message.get("ticker")}
    if message.get("type") == "unsubscribed":
        return {"kind": "unsubscribed", "slot": message.get("slot"), "ticker": message.get("ticker")}
    if message.get("type") == "error":
        return {"kind": "error", "message": str(message.get("message") or "erro")}
    if message.get("event") == "symbol.price.update":
        payload = message.get("payload")
        if not isinstance(payload, dict):
            return {"kind": "error", "message": "payload de preço inválido"}
        pair = payload.get("pair")
        if pair not in ASSETS:
            return {"kind": "ignored", "reason": "ativo não autorizado", "pair": pair}
        if payload.get("slot") != SLOT or payload.get("type") != MARKET:
            return {"kind": "ignored", "reason": "slot ou tipo divergente"}
        try:
            event_time_ms = _strict_timestamp_ms(payload["time"])
            micro = {
                "kind": "price",
                "symbol": pair,
                "time_ms": event_time_ms,
                "open": float(payload["openPrice"]),
                "high": float(payload["highPrice"]),
                "low": float(payload["lowPrice"]),
                "close": float(payload["closePrice"]),
                "volume": (float(payload["volume"]) if payload.get("volume") is not None and payload.get("volume") != "" else None),
                "volume_present": payload.get("volume") is not None and payload.get("volume") != "",
                "processed_at": payload.get("processedAt"),
                "provider": payload.get("provider"),
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            return {"kind": "error", "message": "microbarra incompleta"}
        prices = (micro["open"], micro["high"], micro["low"], micro["close"])
        if not all(math.isfinite(value) and value > 0 for value in prices):
            return {"kind": "error", "message": "microbarra com preço inválido"}
        if (
            micro["high"] < max(micro["open"], micro["close"], micro["low"])
            or micro["low"] > min(micro["open"], micro["close"], micro["high"])
        ):
            return {"kind": "error", "message": "microbarra OHLC inconsistente"}
        if not micro["volume_present"]:
            return {"kind": "error", "message": "microbarra sem volume; candle OHLCV incompleto"}
        if (
            micro["volume"] is None
            or not math.isfinite(micro["volume"])
            or micro["volume"] < 0
        ):
            return {"kind": "error", "message": "microbarra com volume inválido"}
        return micro
    return {"kind": "other"}


def subscribe_payload(symbol: str) -> str:
    if symbol not in ASSETS:
        raise SafetyError("assinatura recusada para ativo não autorizado")
    return json.dumps(
        {"action": "subscribe", "pair": symbol, "slot": SLOT, "market": MARKET},
        separators=(",", ":"),
    )


def rest_candle(row: dict, symbol: str, interval: str, received_at_ms: int) -> Candle:
    if not isinstance(row, dict):
        raise ValueError("linha histórica inválida")
    candle = Candle(
        symbol=symbol,
        interval=interval,
        open_time_ms=_strict_timestamp_ms(row["time"]),
        open=float(row["openPrice"]),
        high=float(row["highPrice"]),
        low=float(row["lowPrice"]),
        close=float(row["closePrice"]),
        volume=(
            float(row["volume"])
            if row.get("volume") is not None and row.get("volume") != ""
            else float("nan")
        ),
        source="REST_HISTORICAL",
        received_at_ms=received_at_ms,
    )
    return check_integrity(candle, now_ms=received_at_ms)


async def fetch_candles(
    client: Any,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
) -> list[Candle]:
    if symbol not in ASSETS:
        raise SafetyError("símbolo não autorizado")
    if interval not in INTERVAL_MS:
        raise SafetyError("intervalo não autorizado")
    params = {
        "symbol": symbol,
        "slot": SLOT,
        "type": MARKET,
        "interval": interval,
        "startTime": int(start_ms),
        "endTime": int(end_ms),
    }
    guard_rest(CANDLES_URL)
    get_gate().require_operation(
        SourceCategory.MARKET_DATA,
        "xglobal_rest",
        "fetch_candles",
        "xglobal.fetch_candles",
        url=CANDLES_URL,
    )
    response = await client.get(CANDLES_URL, params=params, timeout=30)
    received = int(time.time() * 1000)
    if response.status_code == 401:
        raise SafetyError("401 no agregador — sem tentativa de contorno")
    response.raise_for_status()
    body = response.json()
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise SafetyError("resposta de candles sem lista data")
    candles = []
    for row in rows:
        try:
            candle = rest_candle(row, symbol, interval, received)
        except (KeyError, TypeError, ValueError, OverflowError):
            # Uma linha corrompida não deve derrubar todo o backfill;
            # a linha é descartada e a lacuna permanece visível na série.
            continue
        if candle.integrity_ok and candle.complete:
            candles.append(candle)
    candles.sort(key=lambda c: c.open_time_ms)
    return candles


async def fetch_symbols_metadata(client: Any) -> dict[str, dict]:
    """Busca metadados públicos dos ativos na XGlobal (/symbols?slot=mybroker-8), incluindo marketClosed."""
    guard_rest(SYMBOLS_URL)
    get_gate().require_operation(
        SourceCategory.MARKET_DATA,
        "xglobal_symbols",
        "fetch_symbols_metadata",
        "xglobal.fetch_symbols_metadata",
        url=SYMBOLS_URL,
    )
    response = await client.get(SYMBOLS_URL, params={"slot": SLOT}, timeout=15)
    if response.status_code == 401:
        raise SafetyError("401 no agregador — sem tentativa de contorno")
    response.raise_for_status()
    body = response.json()
    rows = body if isinstance(body, list) else (body.get("data") if isinstance(body, dict) else None)
    if not isinstance(rows, list):
        raise SafetyError("resposta de /symbols sem lista de ativos")
    meta: dict[str, dict] = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        ticker = str(row.get("ticker") or row.get("symbol") or "").strip()
        if not ticker:
            continue
        meta[ticker] = {
            "ticker": ticker,
            "name": str(row.get("name") or ticker),
            "marketClosed": bool(row.get("marketClosed", False)),
            "active": bool(row.get("active", True)),
            "type": row.get("type"),
            "subType": row.get("subType"),
        }
    return meta


class XGlobalSocket:
    """Keepalive de 20s (ping de protocolo) e watchdog de 45s sem preço."""

    def __init__(self, on_price, on_status, url: str = WS_URL, enforce_host: bool = True):
        if enforce_host and url.split("?")[0] != WS_URL.split("?")[0]:
            raise SafetyError("WebSocket fora do endpoint autorizado")
        self.url = url
        self.on_price = on_price
        self.on_status = on_status
        self.symbols = list(ASSETS)
        self._stop = asyncio.Event()
        self.connected = False
        self.last_price_monotonic = 0.0
        self.last_error = ""

    def stop(self) -> None:
        self._stop.set()

    async def run(self) -> None:
        gate = get_gate()
        gate.register_revocation_event(self._stop)
        delay = 1.0
        try:
            while not self._stop.is_set():
                decision = gate.authorize(
                    SourceCategory.MARKET_DATA,
                    "xglobal_ws",
                    "ws_connect_or_reconnect",
                    "xglobal.XGlobalSocket.run",
                    url=self.url,
                )
                if not decision.allowed:
                    self.connected = False
                    self.last_error = decision.reason
                    self.on_status("BLOQUEADO")
                    return
                epoch = decision.epoch
                try:
                    self.on_status("CONECTANDO")
                    async with connect_websocket(
                        self.url,
                        category=SourceCategory.MARKET_DATA,
                        source="xglobal_ws",
                        caller="xglobal.XGlobalSocket.run",
                        gate=gate,
                        epoch=epoch,
                        open_timeout=15,
                        ping_interval=20,
                        ping_timeout=20,
                        max_size=2**20,
                    ) as ws:
                        self.connected = True
                        delay = 1.0
                        self.on_status("CONECTADO")
                        for symbol in self.symbols:
                            gate.require_operation(
                                SourceCategory.MARKET_DATA,
                                "xglobal_ws",
                                "ws_subscribe",
                                "xglobal.XGlobalSocket.run",
                                epoch=epoch,
                                url=self.url,
                            )
                            await ws.send(subscribe_payload(symbol))
                        self.last_price_monotonic = time.monotonic()
                        while not self._stop.is_set() and gate.is_epoch_valid(epoch):
                            try:
                                raw = await asyncio.wait_for(ws.recv(), timeout=5)
                            except asyncio.TimeoutError:
                                if time.monotonic() - self.last_price_monotonic > 45:
                                    raise TimeoutError("watchdog 45s sem preço")
                                continue
                            if not gate.is_epoch_valid(epoch):
                                break
                            parsed = parse_ws_message(raw if isinstance(raw, str) else raw.decode())
                            if not parsed:
                                continue
                            if parsed["kind"] == "price":
                                self.last_price_monotonic = time.monotonic()
                                self.on_price(parsed, int(time.time() * 1000))
                            elif parsed["kind"] == "error":
                                self.last_error = parsed.get("message") or ""
                except asyncio.CancelledError:
                    raise
                except Exception as exc:
                    self.connected = False
                    self.last_error = type(exc).__name__
                    if not gate.authorize(
                        SourceCategory.MARKET_DATA,
                        "xglobal_ws",
                        "ws_reconnect_check",
                        "xglobal.XGlobalSocket.run",
                        url=self.url,
                    ).allowed:
                        self.on_status("BLOQUEADO")
                        return
                    self.on_status("RECONECTANDO")
                    try:
                        await asyncio.wait_for(self._stop.wait(), timeout=delay)
                        return
                    except asyncio.TimeoutError:
                        delay = min(delay * 2, 30)
        finally:
            gate.unregister_revocation_event(self._stop)
            self.connected = False
            self.on_status("PARADO")
