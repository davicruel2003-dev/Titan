"""Baixa candles M1 públicos da XGlobal. Não preenche buracos."""

from __future__ import annotations

import argparse
import asyncio
import time
from pathlib import Path

import httpx
import numpy as np

from app.safety import ASSETS
from app.xglobal import fetch_candles

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "backend" / "data"
OUT = DATA / "m1.npz"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_ATTEMPTS = 4


async def _fetch_window(client: httpx.AsyncClient, symbol: str, start: int, end: int) -> list:
    """Retry limitado para falhas transitórias; erros permanentes continuam fail-closed."""
    for attempt in range(MAX_ATTEMPTS):
        try:
            return await fetch_candles(client, symbol, "1m", start, end)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in RETRYABLE_STATUS or attempt + 1 >= MAX_ATTEMPTS:
                raise
            retry_after = exc.response.headers.get("Retry-After")
            try:
                delay = float(retry_after) if retry_after else 2 ** attempt
            except ValueError:
                delay = 2 ** attempt
            await asyncio.sleep(min(max(delay, 0.5), 30.0))
        except (httpx.TimeoutException, httpx.NetworkError, httpx.RemoteProtocolError):
            if attempt + 1 >= MAX_ATTEMPTS:
                raise
            await asyncio.sleep(min(2 ** attempt, 20))
    raise RuntimeError("tentativas de coleta esgotadas")


async def _pages(client: httpx.AsyncClient, symbol: str, start_ms: int, end_ms: int) -> list:
    bar = 60_000
    windows = []
    cursor = start_ms
    while cursor < end_ms:
        page_end = min(cursor + 500 * bar, end_ms)
        windows.append((cursor, page_end))
        cursor = page_end

    # Limita concorrência para acelerar o histórico sem pressionar o agregador.
    semaphore = asyncio.Semaphore(4)

    async def fetch_window(start: int, end: int) -> list:
        async with semaphore:
            return await _fetch_window(client, symbol, start, end)

    batches = await asyncio.gather(
        *(fetch_window(start, end) for start, end in windows)
    )
    return [candle for batch in batches for candle in batch]


async def download(days: int = 60) -> Path:
    if not 10 <= int(days) <= 180:
        raise ValueError("days deve estar entre 10 e 180")
    DATA.mkdir(parents=True, exist_ok=True)
    requested_at_ms = int(time.time() * 1000)
    start = requested_at_ms - int(days) * 86_400_000
    arrays = {}
    async with httpx.AsyncClient(headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}) as client:
        for symbol in ASSETS:
            print(f"baixando {symbol}", flush=True)
            candles = await _pages(client, symbol, start, requested_at_ms)
            if not candles:
                print(f"{symbol} sem candles", flush=True)
                continue
            # Preserva timestamps duplicados para que a auditoria os detecte.
            # Deduplicar aqui esconderia defeitos da origem ou sobreposição de páginas.
            ordered = sorted(candles, key=lambda candle: candle.open_time_ms)
            arrays[f"{symbol}_t"] = np.array([c.open_time_ms for c in ordered], dtype=np.int64)
            arrays[f"{symbol}_o"] = np.array([c.open for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_h"] = np.array([c.high for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_l"] = np.array([c.low for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_c"] = np.array([c.close for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_v"] = np.array([c.volume for c in ordered], dtype=np.float64)
            print(f"{symbol} n={len(ordered)}", flush=True)
    arrays["__requested_history_days"] = np.array([int(days)], dtype=np.int64)
    arrays["__requested_start_ms"] = np.array([start], dtype=np.int64)
    arrays["__requested_end_ms"] = np.array([requested_at_ms], dtype=np.int64)
    arrays["__download_finished_ms"] = np.array([int(time.time() * 1000)], dtype=np.int64)
    np.savez_compressed(OUT, **arrays)
    print(f"salvo {OUT}", flush=True)
    return OUT


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Coleta histórica M1 auditável")
    parser.add_argument("--days", type=int, default=60, help="dias solicitados (10 a 180)")
    args = parser.parse_args()
    asyncio.run(download(args.days))
