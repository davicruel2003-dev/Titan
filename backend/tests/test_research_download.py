import asyncio

import httpx
import pytest

from research import download


def test_fetch_window_retries_transient_transport_errors(monkeypatch):
    calls = 0

    async def flaky(*_args):
        nonlocal calls
        calls += 1
        if calls < 3:
            raise httpx.ReadTimeout("temporary timeout")
        return ["candle"]

    async def no_wait(_delay):
        return None

    monkeypatch.setattr(download, "fetch_candles", flaky)
    monkeypatch.setattr(download.asyncio, "sleep", no_wait)

    result = asyncio.run(download._fetch_window(object(), "BTCUSDT.OTC", 0, 60_000))

    assert result == ["candle"]
    assert calls == 3


def test_fetch_window_does_not_retry_non_transient_errors(monkeypatch):
    calls = 0

    async def rejected(*_args):
        nonlocal calls
        calls += 1
        raise ValueError("invalid response")

    monkeypatch.setattr(download, "fetch_candles", rejected)

    with pytest.raises(ValueError, match="invalid response"):
        asyncio.run(download._fetch_window(object(), "BTCUSDT.OTC", 0, 60_000))

    assert calls == 1


def test_fetch_window_fails_instead_of_skipping_after_retry_exhaustion(monkeypatch):
    calls = 0

    async def unavailable(*_args):
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("temporary network failure")

    async def no_wait(_delay):
        return None

    monkeypatch.setattr(download, "fetch_candles", unavailable)
    monkeypatch.setattr(download.asyncio, "sleep", no_wait)

    with pytest.raises(httpx.ConnectError):
        asyncio.run(download._fetch_window(object(), "BTCUSDT.OTC", 0, 60_000))

    assert calls == 3


def test_requested_history_days_defaults_to_30(monkeypatch):
    monkeypatch.delenv("TITAN_RESEARCH_DAYS", raising=False)
    assert download.requested_history_days() == 30


@pytest.mark.parametrize("days", ["30", "40", "60", "90"])
def test_requested_history_days_accepts_only_supported_windows(monkeypatch, days):
    monkeypatch.setenv("TITAN_RESEARCH_DAYS", days)
    assert download.requested_history_days() == int(days)


@pytest.mark.parametrize("days", ["120", "invalid", ""])
def test_requested_history_days_rejects_unsupported_windows(monkeypatch, days):
    monkeypatch.setenv("TITAN_RESEARCH_DAYS", days)
    with pytest.raises(ValueError, match="30, 40, 60 ou 90"):
        download.requested_history_days()


@pytest.mark.parametrize("ratio", [0.10, 0.50, 0.90])
def test_history_coverage_rejects_truncated_source(ratio):
    start = (1_000_000 // 60_000) * 60_000
    end = start + 60 * 86_400_000
    last = start + (int((end - start) * ratio) // 60_000) * 60_000
    with pytest.raises(ValueError, match="histórico truncado|cobertura histórica insuficiente"):
        download.validate_history_coverage([start, last], start, end)



def test_history_window_ends_at_last_closed_minute():
    now = 1_000_000_000_000 + 37_000
    start, end = download.history_window(now, 30)

    assert end == (now // 60_000) * 60_000
    assert end <= now < end + 60_000
    assert start == end - 30 * 86_400_000
    assert start % 60_000 == 0
    assert end % 60_000 == 0


def test_history_window_rejects_unsupported_days():
    with pytest.raises(ValueError, match="30, 40, 60 ou 90"):
        download.history_window(1_000_000_000_000, 31)

def test_history_coverage_accepts_requested_window():
    start = (1_000_000 // 60_000) * 60_000
    end = start + 60 * 86_400_000
    # Dataset quase completo: omite somente o primeiro e o último minuto.
    timestamps = list(range(start + 60_000, end - 60_000, 60_000))
    ratio = download.validate_history_coverage(timestamps, start, end)
    assert ratio >= 0.95


def test_history_coverage_rejects_empty_or_single_candle():
    with pytest.raises(ValueError, match="menos de dois"):
        download.validate_history_coverage([1_000_000], 0, 60_000)


def test_history_coverage_rejects_large_internal_gap_even_when_edges_match():
    start = 1_000_000 // 60_000 * 60_000
    end = start + 24 * 60 * 60_000
    timestamps = [start + i * 60_000 for i in range(24 * 60)]
    timestamps = [t for t in timestamps if not (6 * 60 <= (t - start) // 60_000 < 8 * 60)]
    with pytest.raises(ValueError, match="lacuna interna excessiva"):
        download.validate_history_coverage(timestamps, start, end)


def test_history_coverage_uses_candle_count_not_only_elapsed_span():
    start = 1_000_000 // 60_000 * 60_000
    end = start + 10_000 * 60_000
    timestamps = [start + i * 60_000 for i in range(10_000)]
    timestamps = timestamps[::2]
    with pytest.raises(ValueError, match="lacuna interna excessiva|cobertura por candles insuficiente"):
        download.validate_history_coverage(timestamps, start, end)


def test_history_coverage_rejects_unaligned_timestamps():
    start = 1_000_000 // 60_000 * 60_000
    with pytest.raises(ValueError, match="desalinhados"):
        download.validate_history_coverage([start + 1, start + 60_001], start, start + 120_000)
