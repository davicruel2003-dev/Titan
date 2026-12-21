"""Baixa candles M1 públicos da XGlobal. Não preenche buracos."""

from __future__ import annotations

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
            return await fetch_candles(client, symbol, "1m", start, end)

    batches = await asyncio.gather(
        *(fetch_window(start, end) for start, end in windows)
    )
    return [candle for batch in batches for candle in batch]

async def download(days: int = 40) -> Path:
    DATA.mkdir(parents=True, exist_ok=True)
    now = int(time.time() * 1000)
    start = now - days * 86_400_000
    arrays = {}
    async with httpx.AsyncClient(headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}) as client:
        for symbol in ASSETS:
            print(f"baixando {symbol}", flush=True)
            candles = await _pages(client, symbol, start, now)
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
    np.savez_compressed(OUT, **arrays)
    print(f"salvo {OUT}", flush=True)
    return OUT


if __name__ == "__main__":
    asyncio.run(download())
