import httpx
import pytest

from research import download


@pytest.mark.asyncio
async def test_fetch_window_retries_transient_transport_errors(monkeypatch):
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

    result = await download._fetch_window(object(), "BTCUSDT.OTC", 0, 60_000)

    assert result == ["candle"]
    assert calls == 3


@pytest.mark.asyncio
async def test_fetch_window_does_not_retry_non_transient_errors(monkeypatch):
    calls = 0

    async def rejected(*_args):
        nonlocal calls
        calls += 1
        raise ValueError("invalid response")

    monkeypatch.setattr(download, "fetch_candles", rejected)

    with pytest.raises(ValueError, match="invalid response"):
        await download._fetch_window(object(), "BTCUSDT.OTC", 0, 60_000)

    assert calls == 1


@pytest.mark.asyncio
async def test_fetch_window_fails_instead_of_skipping_after_retry_exhaustion(monkeypatch):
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
        await download._fetch_window(object(), "BTCUSDT.OTC", 0, 60_000)

    assert calls == 3
