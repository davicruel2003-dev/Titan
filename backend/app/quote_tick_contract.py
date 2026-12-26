"""Contrato estrito para quotes/ticks de microestrutura (Ciclos 36-42).

Este módulo NÃO conecta a corretoras nem transforma OHLCV em ticks.
Só aceita eventos de cotação com bid/ask explícitos, origem identificável,
sequência e timestamps do provedor e do recebimento local.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Mapping


@dataclass(frozen=True)
class QuoteTick:
    symbol: str
    event_time_ms: int
    received_at_ms: int
    bid: float
    ask: float
    sequence: int
    source_id: str

    @property
    def spread(self) -> float:
        return self.ask - self.bid

    @property
    def midpoint(self) -> float:
        return (self.bid + self.ask) / 2.0


def _strict_nonnegative_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"INVALID_{field.upper()}")
    return value


def parse_quote_tick(
    raw: Mapping[str, Any],
    *,
    expected_symbol: str | None = None,
    max_age_ms: int = 60_000,
    max_future_skew_ms: int = 2_000,
) -> QuoteTick:
    """Valida uma cotação individual; payload OHLC/volume não é tick válido."""
    if not isinstance(raw, Mapping):
        raise ValueError("INVALID_PAYLOAD")
    symbol = raw.get("symbol")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("INVALID_SYMBOL")
    symbol = symbol.strip()
    if expected_symbol is not None and symbol != expected_symbol:
        raise ValueError("SYMBOL_MISMATCH")

    event_time = _strict_nonnegative_int(raw.get("event_time_ms"), "event_time_ms")
    received_at = _strict_nonnegative_int(raw.get("received_at_ms"), "received_at_ms")
    sequence = _strict_nonnegative_int(raw.get("sequence"), "sequence")
    source_id = raw.get("source_id")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("MISSING_SOURCE_ID")

    if isinstance(max_age_ms, bool) or not isinstance(max_age_ms, int) or max_age_ms < 0:
        raise ValueError("INVALID_MAX_AGE")
    if isinstance(max_future_skew_ms, bool) or not isinstance(max_future_skew_ms, int) or max_future_skew_ms < 0:
        raise ValueError("INVALID_FUTURE_SKEW")
    age = received_at - event_time
    if age < -max_future_skew_ms:
        raise ValueError("FUTURE_EVENT")
    if age > max_age_ms:
        raise ValueError("STALE_EVENT")

    bid = raw.get("bid")
    ask = raw.get("ask")
    if isinstance(bid, bool) or isinstance(ask, bool):
        raise ValueError("INVALID_BID_ASK")
    try:
        bid_value = float(bid)
        ask_value = float(ask)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("INVALID_BID_ASK") from None
    if not math.isfinite(bid_value) or not math.isfinite(ask_value):
        raise ValueError("NON_FINITE_BID_ASK")
    if bid_value <= 0 or ask_value <= 0 or ask_value < bid_value:
        raise ValueError("INVALID_MARKET_QUOTE")

    return QuoteTick(
        symbol=symbol,
        event_time_ms=event_time,
        received_at_ms=received_at,
        bid=bid_value,
        ask=ask_value,
        sequence=sequence,
        source_id=source_id.strip(),
    )


def validate_quote_sequence(ticks: list[QuoteTick]) -> dict[str, Any]:
    """Audita ordem e duplicação sem reordenar nem reparar silenciosamente."""
    errors: list[dict[str, int | str]] = []
    for index in range(1, len(ticks)):
        previous = ticks[index - 1]
        current = ticks[index]
        if current.source_id != previous.source_id:
            errors.append({"index": index, "reason": "SOURCE_CHANGED"})
            continue
        if current.sequence <= previous.sequence:
            errors.append({"index": index, "reason": "SEQUENCE_NOT_INCREASING"})
        if current.event_time_ms < previous.event_time_ms:
            errors.append({"index": index, "reason": "EVENT_TIME_REGRESSION"})
    return {
        "count": len(ticks),
        "valid": not errors,
        "errors": errors,
        "first_event_time_ms": ticks[0].event_time_ms if ticks else None,
        "last_event_time_ms": ticks[-1].event_time_ms if ticks else None,
        "source_ids": sorted({tick.source_id for tick in ticks}),
    }
