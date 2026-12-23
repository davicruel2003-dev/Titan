"""Baixa candles M1 públicos da XGlobal. Não preenche buracos."""

from __future__ import annotations

import asyncio
import json
import os
import time
from pathlib import Path

import httpx
import numpy as np

from app.safety import ASSETS
from app.xglobal import fetch_candles

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "backend" / "data"
OUT = DATA / "m1.npz"

RETRYABLE_HTTP_STATUS = {408, 425, 429, 500, 502, 503, 504}
ALLOWED_HISTORY_DAYS = (30, 40, 60, 90)


def requested_history_days() -> int:
    """Lê a janela da pesquisa sem permitir valores arbitrários no workflow."""
    raw = os.environ.get("TITAN_RESEARCH_DAYS", "30").strip()
    try:
        days = int(raw)
    except ValueError as exc:
        raise ValueError("TITAN_RESEARCH_DAYS deve ser 30, 40, 60 ou 90") from exc
    if days not in ALLOWED_HISTORY_DAYS:
        raise ValueError("TITAN_RESEARCH_DAYS deve ser 30, 40, 60 ou 90")
    return days


async def _fetch_window(client: httpx.AsyncClient, symbol: str, start_ms: int, end_ms: int) -> list:
    """Retry limitado para falhas transitórias; nunca pula silenciosamente uma janela."""
    for attempt in range(3):
        try:
            return await fetch_candles(client, symbol, "1m", start_ms, end_ms)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code not in RETRYABLE_HTTP_STATUS:
                raise
            error = exc
        except httpx.TransportError as exc:
            error = exc
        if attempt == 2:
            raise error
        await asyncio.sleep(0.5 * (2 ** attempt))
    raise RuntimeError("janela de candles não consultada")


async def _pages(client: httpx.AsyncClient, symbol: str, start_ms: int, end_ms: int) -> list:
    bar = 60_000
    cursor = start_ms
    rows = []
    while cursor < end_ms:
        page_end = min(cursor + 500 * bar, end_ms)
        candles = await _fetch_window(client, symbol, cursor, page_end)
        if not candles:
            cursor = page_end
            continue
        rows.extend(candles)
        nxt = candles[-1].open_time_ms + bar
        cursor = nxt if nxt > cursor else page_end
        if len(candles) < 500 and candles[-1].open_time_ms + bar >= page_end:
            cursor = page_end
    return rows


def validate_history_coverage(
    timestamps,
    start_ms: int,
    end_ms: int,
    minimum_ratio: float = 0.95,
    maximum_gap_minutes: int = 60,
) -> float:
    """Valida cobertura por candle, não apenas a distância entre primeiro e último."""
    bar = 60_000
    if end_ms <= start_ms:
        raise ValueError("janela histórica inválida")
    values = sorted({int(value) for value in timestamps})
    if len(values) < 2:
        raise ValueError("cobertura histórica insuficiente: menos de dois candles únicos")
    first_expected = ((start_ms + bar - 1) // bar) * bar
    expected_count = max(0, (end_ms - 1 - first_expected) // bar + 1)
    in_window = [value for value in values if first_expected <= value < end_ms]
    if not in_window or expected_count <= 0:
        raise ValueError("nenhum candle dentro da janela histórica solicitada")
    if any(value % bar for value in in_window):
        raise ValueError("timestamps M1 desalinhados com o minuto")
    ratio = len(in_window) / expected_count
    if in_window[0] - first_expected > bar:
        raise ValueError(
            f"histórico truncado na origem: primeiro candle {in_window[0]}; "
            f"primeiro esperado {first_expected}"
        )
    last_expected = first_expected + (expected_count - 1) * bar
    if last_expected - in_window[-1] > bar:
        raise ValueError(
            f"histórico truncado no fim: último candle {in_window[-1]}; "
            f"último esperado {last_expected}"
        )
    gaps = [right - left for left, right in zip(in_window, in_window[1:])]
    max_gap = max(gaps, default=bar)
    if max_gap > maximum_gap_minutes * bar:
        raise ValueError(f"lacuna interna excessiva: {max_gap // bar} minutos")
    if ratio < minimum_ratio:
        raise ValueError(
            f"cobertura por candles insuficiente: {ratio:.3%}; "
            f"{len(in_window)}/{expected_count}, mínimo {minimum_ratio:.0%}"
        )
    return ratio


def history_window(now_ms: int, days: int) -> tuple[int, int]:
    """Retorna uma janela alinhada que termina no último minuto já fechado."""
    if days not in ALLOWED_HISTORY_DAYS:
        raise ValueError("days deve ser 30, 40, 60 ou 90")
    bar = 60_000
    end_ms = (int(now_ms) // bar) * bar
    start_ms = end_ms - int(days) * 86_400_000
    return start_ms, end_ms


async def download(days: int | None = None) -> Path:
    days = requested_history_days() if days is None else int(days)
    if days not in ALLOWED_HISTORY_DAYS:
        raise ValueError("days deve ser 30, 40, 60 ou 90")
    DATA.mkdir(parents=True, exist_ok=True)
    now = int(time.time() * 1000)
    start, end = history_window(now, days)
    print(f"janela solicitada={days} dias start_ms={start} end_ms={end}", flush=True)
    arrays = {}
    async with httpx.AsyncClient(headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}) as client:
        for symbol in ASSETS:
            print(f"baixando {symbol}", flush=True)
            candles = await _pages(client, symbol, start, end)
            if not candles:
                print(f"{symbol} sem candles", flush=True)
                continue
            uniq = {c.open_time_ms: c for c in candles}
            ordered = [uniq[k] for k in sorted(uniq)]
            arrays[f"{symbol}_t"] = np.array([c.open_time_ms for c in ordered], dtype=np.int64)
            arrays[f"{symbol}_o"] = np.array([c.open for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_h"] = np.array([c.high for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_l"] = np.array([c.low for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_c"] = np.array([c.close for c in ordered], dtype=np.float64)
            arrays[f"{symbol}_v"] = np.array([c.volume for c in ordered], dtype=np.float64)
            print(f"{symbol} n={len(ordered)}", flush=True)
    # Preserva o dataset bruto como evidência mesmo quando a origem truncou a janela.
    np.savez_compressed(OUT, **arrays)
    coverage_errors = []
    coverage_report = {
        "requested_days": days,
        "start_ms": start,
        "end_ms": end,
        "bar_ms": 60_000,
        "minimum_coverage": 0.95,
        "maximum_internal_gap_minutes": 60,
        "assets": {},
    }
    for symbol in ASSETS:
        key = f"{symbol}_t"
        if key not in arrays:
            coverage_errors.append(f"{symbol}: sem candles")
            coverage_report["assets"][symbol] = {"valid": False, "count": 0, "error": "sem candles"}
            continue
        timestamps = arrays[key]
        unique = sorted({int(value) for value in timestamps})
        first = unique[0] if unique else None
        last = unique[-1] if unique else None
        first_expected = ((start + 59_999) // 60_000) * 60_000
        expected_count = max(0, (end - 1 - first_expected) // 60_000 + 1)
        in_window = [value for value in unique if first_expected <= value < end]
        raw_ratio = len(in_window) / expected_count if expected_count else 0.0
        item = {
            "count_downloaded": len(timestamps),
            "count_unique": len(unique),
            "count_in_window": len(in_window),
            "expected_count": expected_count,
            "raw_coverage": round(raw_ratio, 6),
            "first_candle_ms": first,
            "last_candle_ms": last,
            "observed_span_days": round((last - first) / 86_400_000, 3) if first is not None and last is not None else 0.0,
            "valid": False,
        }
        try:
            ratio = validate_history_coverage(timestamps, start, end)
            item["valid"] = True
            item["validated_coverage"] = round(ratio, 6)
            print(f"cobertura {symbol}={ratio:.1%}", flush=True)
        except ValueError as exc:
            item["error"] = str(exc)
            coverage_errors.append(f"{symbol}: {exc}")
            print(
                f"cobertura_rejeitada {symbol} candles={len(unique)} "
                f"span_dias={item['observed_span_days']} cobertura_bruta={raw_ratio:.2%}: {exc}",
                flush=True,
            )
        coverage_report["assets"][symbol] = item
    report_path = ROOT / "backend" / "artifacts" / "history-coverage.json"
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(coverage_report, ensure_ascii=False, indent=2))
    print(f"diagnostico de cobertura salvo {report_path}", flush=True)
    print(f"salvo {OUT}", flush=True)
    if coverage_errors:
        raise RuntimeError("pesquisa bloqueada por cobertura histórica insuficiente: " + " | ".join(coverage_errors))
    return OUT


if __name__ == "__main__":
    asyncio.run(download(requested_history_days()))
