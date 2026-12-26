from __future__ import annotations

import pytest

from app.quote_tick_contract import parse_quote_tick, validate_quote_sequence


def quote(**overrides):
    payload = {
        "symbol": "EURUSD",
        "event_time_ms": 1_000_000,
        "received_at_ms": 1_000_050,
        "bid": 1.1000,
        "ask": 1.1002,
        "sequence": 10,
        "source_id": "provider-demo",
    }
    payload.update(overrides)
    return payload


def test_accepts_explicit_bid_ask_quote():
    tick = parse_quote_tick(quote(), expected_symbol="EURUSD")
    assert tick.spread == pytest.approx(0.0002)
    assert tick.midpoint == pytest.approx(1.1001)


@pytest.mark.parametrize("payload,reason", [
    ({"symbol": "EURUSD", "open": 1, "high": 2, "low": 1, "close": 2, "volume": 5}, "INVALID_EVENT_TIME_MS"),
    (quote(bid=float("nan")), "NON_FINITE_BID_ASK"),
    (quote(bid=1.2, ask=1.1), "INVALID_MARKET_QUOTE"),
    (quote(sequence=True), "INVALID_SEQUENCE"),
    (quote(received_at_ms=1_100_000), "STALE_EVENT"),
    (quote(event_time_ms=1_010_000), "FUTURE_EVENT"),
    (quote(source_id=""), "MISSING_SOURCE_ID"),
])
def test_rejects_invalid_or_non_tick_payloads(payload, reason):
    with pytest.raises(ValueError, match=reason):
        parse_quote_tick(payload)


def test_rejects_symbol_mismatch():
    with pytest.raises(ValueError, match="SYMBOL_MISMATCH"):
        parse_quote_tick(quote(), expected_symbol="GBPUSD")


def test_sequence_audit_does_not_reorder_or_repair():
    first = parse_quote_tick(quote(sequence=10, event_time_ms=1_000_000))
    second = parse_quote_tick(quote(sequence=9, event_time_ms=999_000))
    report = validate_quote_sequence([first, second])
    assert report["valid"] is False
    assert [item["reason"] for item in report["errors"]] == [
        "SEQUENCE_NOT_INCREASING", "EVENT_TIME_REGRESSION"
    ]


def test_empty_sequence_is_valid_but_explicitly_empty():
    report = validate_quote_sequence([])
    assert report == {
        "count": 0,
        "valid": True,
        "errors": [],
        "first_event_time_ms": None,
        "last_event_time_ms": None,
        "source_ids": [],
    }
