"""Fase 3: Gate Unificado de Qualidade de Candles e Consistencia Multi-Timeframe.

Implementa e audita de forma deterministica e fail-closed as 10 verificacoes
obrigatorias de integridade de candles (M1, M5, M15, M30, H1):
  1. Sequencia temporal monotonica.
  2. Deteccao de candles incompletos.
  3. Deteccao de duplicidades.
  4. Deteccao de gaps.
  5. Identificacao de dados atrasados.
  6. Proveniencia por candle (fonte permitida + content_sha256).
  7. Integridade OHLCV (finitos, positivos, high >= max(o,c,l), low <= min(o,c,h)).
  8. Consistencia entre agregacoes M1/M5/M15/M30/H1.
  9. Sincronizacao entre fechamento do candle e expiracao do contrato.
 10. Bloqueio de decisoes em candles invalidos ou insuficientes -> retorno AGUARDAR.

Travas absolutas preservadas: REAL_ORDERS=0, LIVE_EXECUTION=DISABLED,
SYNTHETIC_DATA=PROHIBITED, HOLDOUT=FROZEN_AND_UNTOUCHED.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Mapping, Sequence

from .candles import Candle, aggregate, check_integrity
from .protocol import INTERVAL_MS
from .safety import (
    CANDLE_SOURCES,
    LIVE_EXECUTION,
    MARTINGALE,
    REAL_ORDERS,
    SYNTHETIC_DATA,
)

SUPPORTED_TIMEFRAMES: tuple[str, ...] = ("1m", "5m", "15m", "30m", "1h")
DEFAULT_MAX_DELAY_MS = 10_000
DEFAULT_EXPIRY_SYNC_TOL_MS = 500
DEFAULT_MIN_BARS = 30


@dataclass(frozen=True)
class CandleQualityReport:
    symbol: str
    interval: str
    total_candles: int
    allowed: bool
    decision: str
    reasons: tuple[str, ...]
    checks: dict[str, bool]
    metrics: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "symbol": self.symbol,
            "interval": self.interval,
            "total_candles": self.total_candles,
            "allowed": self.allowed,
            "decision": self.decision,
            "reasons": list(self.reasons),
            "checks": dict(self.checks),
            "metrics": dict(self.metrics),
            "guardrails": {
                "REAL_ORDERS": REAL_ORDERS,
                "LIVE_EXECUTION": LIVE_EXECUTION,
                "SYNTHETIC_DATA": SYNTHETIC_DATA,
                "MARTINGALE": MARTINGALE,
                "HOLDOUT": "FROZEN_AND_UNTOUCHED",
            },
        }


def _is_valid_ohlcv(candle: Candle) -> bool:
    vals = (candle.open, candle.high, candle.low, candle.close, candle.volume)
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) for v in vals):
        return False
    if min(candle.open, candle.high, candle.low, candle.close) <= 0.0:
        return False
    if candle.volume < 0.0:
        return False
    if candle.high < max(candle.open, candle.close, candle.low):
        return False
    if candle.low > min(candle.open, candle.close, candle.high):
        return False
    return True


def verify_expiration_sync(
    last_candle: Candle,
    *,
    horizon: int = 1,
    decided_at_ms: int | None = None,
    due_at_ms: int | None = None,
    tolerance_ms: int = DEFAULT_EXPIRY_SYNC_TOL_MS,
) -> tuple[bool, dict[str, Any]]:
    """Verifica sincronizacao entre fechamento do candle e expiracao do contrato."""
    bar_ms = INTERVAL_MS.get(last_candle.interval)
    if bar_ms is None or isinstance(horizon, bool) or not isinstance(horizon, int) or horizon <= 0:
        return False, {"error": "INVALID_INTERVAL_OR_HORIZON"}
    close_time_ms = int(last_candle.open_time_ms) + bar_ms
    expected_due_ms = close_time_ms + horizon * bar_ms
    details: dict[str, Any] = {
        "close_time_ms": close_time_ms,
        "expected_due_ms": expected_due_ms,
        "horizon": horizon,
        "bar_ms": bar_ms,
    }
    if decided_at_ms is not None:
        entry_offset = int(decided_at_ms) - close_time_ms
        details["entry_offset_ms"] = entry_offset
        if entry_offset < 0 or entry_offset > tolerance_ms:
            return False, details
    if due_at_ms is not None:
        due_offset = abs(int(due_at_ms) - expected_due_ms)
        details["due_offset_ms"] = due_offset
        if due_offset > tolerance_ms:
            return False, details
    return True, details


def validate_mtf_consistency(
    m1_candles: Sequence[Candle],
    *,
    target_timeframes: Sequence[str] = ("5m", "15m", "30m", "1h"),
    rel_tol: float = 1e-9,
) -> dict[str, Any]:
    """Verifica consistencia exata entre velas M1 e agregacoes M5/M15/M30/H1."""
    m1_list = list(m1_candles)
    by_ts = {
        int(c.open_time_ms): c
        for c in m1_list
        if c.interval == "1m" and c.complete and c.integrity_ok and _is_valid_ohlcv(c)
    }
    per_tf: dict[str, dict[str, Any]] = {}
    all_ok = True
    for tf in target_timeframes:
        if tf not in INTERVAL_MS or tf == "1m":
            per_tf[tf] = {"ok": False, "reason": "UNSUPPORTED_TIMEFRAME", "bars": 0}
            all_ok = False
            continue
        bar_ms = INTERVAL_MS[tf]
        need = bar_ms // INTERVAL_MS["1m"]
        agg_bars = aggregate(m1_list, tf)
        mismatches = 0
        for bar in agg_bars:
            parts = [by_ts.get(bar.open_time_ms + i * INTERVAL_MS["1m"]) for i in range(need)]
            if any(p is None for p in parts):
                mismatches += 1
                continue
            exp_o = parts[0].open  # type: ignore[union-attr]
            exp_h = max(p.high for p in parts)  # type: ignore[union-attr]
            exp_l = min(p.low for p in parts)  # type: ignore[union-attr]
            exp_c = parts[-1].close  # type: ignore[union-attr]
            exp_v = sum(p.volume for p in parts)  # type: ignore[union-attr]
            if not (
                math.isclose(bar.open, exp_o, rel_tol=rel_tol, abs_tol=1e-12)
                and math.isclose(bar.high, exp_h, rel_tol=rel_tol, abs_tol=1e-12)
                and math.isclose(bar.low, exp_l, rel_tol=rel_tol, abs_tol=1e-12)
                and math.isclose(bar.close, exp_c, rel_tol=rel_tol, abs_tol=1e-12)
                and math.isclose(bar.volume, exp_v, rel_tol=rel_tol, abs_tol=1e-9)
            ):
                mismatches += 1
        tf_ok = mismatches == 0
        if not tf_ok:
            all_ok = False
        per_tf[tf] = {"ok": tf_ok, "bars": len(agg_bars), "mismatches": mismatches}
    return {"all_consistent": all_ok, "timeframes": per_tf}


def evaluate_candle_quality_gate(
    candles: Sequence[Candle],
    *,
    symbol: str,
    interval: str = "1m",
    min_bars: int = DEFAULT_MIN_BARS,
    now_ms: int | None = None,
    max_delay_ms: int = DEFAULT_MAX_DELAY_MS,
    horizon: int = 1,
    decided_at_ms: int | None = None,
    due_at_ms: int | None = None,
    expiry_tol_ms: int = DEFAULT_EXPIRY_SYNC_TOL_MS,
    check_mtf: bool = False,
) -> CandleQualityReport:
    """Executa todas as 10 verificacoes de qualidade e bloqueia com AGUARDAR se falhar."""
    reasons: list[str] = []
    items = list(candles)
    bar_ms = INTERVAL_MS.get(interval)

    if bar_ms is None:
        return CandleQualityReport(
            symbol=symbol,
            interval=interval,
            total_candles=len(items),
            allowed=False,
            decision="AGUARDAR",
            reasons=("UNSUPPORTED_INTERVAL",),
            checks={"supported_interval": False},
        )

    sufficient = len(items) >= min_bars
    if not sufficient:
        reasons.append("INSUFFICIENT_CANDLES")

    non_monotonic = 0
    duplicates = 0
    gaps = 0
    incomplete = 0
    bad_ohlcv = 0
    bad_provenance = 0
    late_candles = 0
    seen_ts: set[int] = set()
    prev_ts: int | None = None

    for idx, c in enumerate(items):
        # 6. Proveniencia por candle
        has_prov = (
            c.symbol == symbol
            and c.interval == interval
            and c.source in CANDLE_SOURCES
            and len(c.content_sha256()) == 64
        )
        if not has_prov:
            bad_provenance += 1

        # 7. Integridade OHLCV
        if not _is_valid_ohlcv(c):
            bad_ohlcv += 1

        # 2. Candles incompletos
        checked = check_integrity(c, now_ms=c.received_at_ms if c.complete else now_ms)
        if not c.complete or not checked.complete or not c.integrity_ok or not checked.integrity_ok:
            incomplete += 1

        # 1, 3, 4. Sequencia temporal, duplicidades e gaps
        ts = int(c.open_time_ms)
        if ts in seen_ts:
            duplicates += 1
        seen_ts.add(ts)
        if prev_ts is not None:
            dt = ts - prev_ts
            if dt < 0:
                non_monotonic += 1
            elif dt == 0:
                pass
            elif dt != bar_ms:
                gaps += 1
        prev_ts = ts

        # 5. Dados atrasados (no fechamento do candle mais recente ou arrival vs close)
        close_ms = ts + bar_ms
        if idx == len(items) - 1:
            ref_now = now_ms if now_ms is not None else int(c.received_at_ms)
            delay = int(ref_now) - close_ms
            if delay > max_delay_ms:
                late_candles += 1

    if non_monotonic > 0:
        reasons.append("NON_MONOTONIC_SEQUENCE")
    if incomplete > 0:
        reasons.append("INCOMPLETE_CANDLE")
    if duplicates > 0:
        reasons.append("DUPLICATE_TIMESTAMP")
    if gaps > 0:
        reasons.append("TEMPORAL_GAP")
    if late_candles > 0:
        reasons.append("LATE_CANDLE_DATA")
    if bad_provenance > 0:
        reasons.append("MISSING_OR_INVALID_PROVENANCE")
    if bad_ohlcv > 0:
        reasons.append("INVALID_OHLCV")

    # 8. Consistencia MTF (quando solicitado em serie M1)
    mtf_ok = True
    mtf_details: dict[str, Any] = {}
    if check_mtf and interval == "1m" and items:
        mtf_details = validate_mtf_consistency(items)
        mtf_ok = bool(mtf_details.get("all_consistent", False))
        if not mtf_ok:
            reasons.append("MTF_AGGREGATION_INCONSISTENCY")

    # 9. Sincronizacao fechamento vs expiracao
    exp_ok = True
    exp_details: dict[str, Any] = {}
    if items:
        exp_ok, exp_details = verify_expiration_sync(
            items[-1],
            horizon=horizon,
            decided_at_ms=decided_at_ms,
            due_at_ms=due_at_ms,
            tolerance_ms=expiry_tol_ms,
        )
        if not exp_ok:
            reasons.append("EXPIRATION_SYNC_MISMATCH")

    checks = {
        "1_monotonic_sequence": non_monotonic == 0,
        "2_no_incomplete_candles": incomplete == 0,
        "3_no_duplicates": duplicates == 0,
        "4_no_gaps": gaps == 0,
        "5_no_late_data": late_candles == 0,
        "6_valid_provenance": bad_provenance == 0,
        "7_valid_ohlcv": bad_ohlcv == 0,
        "8_mtf_consistency": mtf_ok,
        "9_expiration_sync": exp_ok,
        "10_sufficient_bars_and_fail_closed": sufficient and len(reasons) == 0,
    }
    allowed = len(reasons) == 0
    return CandleQualityReport(
        symbol=symbol,
        interval=interval,
        total_candles=len(items),
        allowed=allowed,
        decision="ALLOW_EVALUATION" if allowed else "AGUARDAR",
        reasons=tuple(reasons),
        checks=checks,
        metrics={
            "non_monotonic": non_monotonic,
            "incomplete": incomplete,
            "duplicates": duplicates,
            "gaps": gaps,
            "late_candles": late_candles,
            "bad_provenance": bad_provenance,
            "bad_ohlcv": bad_ohlcv,
            "mtf": mtf_details,
            "expiration_sync": exp_details,
        },
    )


def classify_multi_asset_gaps(
    series_by_asset: dict[str, Sequence[int]],
    *,
    bar_ms: int = 60_000,
) -> dict[str, Any]:
    """Classifica lacunas temporais multiativo (somente leitura; nunca sintetiza candles).

    Distingue indisponibilidade global sincronizada (todos os ativos param e retomam no
    mesmo intervalo) de quedas isoladas por ativo (possível falha local de ingestão).
    """
    assets = sorted(series_by_asset.keys())
    n_assets = len(assets)
    by_window: dict[tuple[int, int], list[str]] = {}
    total_gaps = 0

    for asset in assets:
        ts_list = list(series_by_asset[asset])
        for idx in range(1, len(ts_list)):
            dt = int(ts_list[idx]) - int(ts_list[idx - 1])
            if dt > bar_ms:
                total_gaps += 1
                key = (int(ts_list[idx - 1]), int(ts_list[idx]))
                by_window.setdefault(key, []).append(asset)

    windows = []
    global_count = 0
    multi_count = 0
    isolated_count = 0

    for (t0, t1), affected in sorted(by_window.items()):
        aff_sorted = sorted(affected)
        k = len(aff_sorted)
        if n_assets > 0 and k == n_assets:
            kind = "GLOBAL_SYNCHRONIZED_OUTAGE"
            global_count += 1
        elif k >= 2:
            kind = "MULTI_ASSET_SYNCHRONIZED_OUTAGE"
            multi_count += 1
        else:
            kind = "ISOLATED_SINGLE_ASSET_DROP"
            isolated_count += 1
        windows.append({
            "ts_before": t0,
            "ts_after": t1,
            "gap_ms": t1 - t0,
            "missing_bars": int((t1 - t0) // bar_ms - 1),
            "affected_count": k,
            "affected_assets": aff_sorted,
            "classification": kind,
        })

    return {
        "assets_checked": n_assets,
        "total_gaps": total_gaps,
        "unique_windows": len(windows),
        "global_synchronized_windows": global_count,
        "multi_asset_windows": multi_count,
        "isolated_single_asset_windows": isolated_count,
        "synthetic_fill_applied": False,
        "decision_on_gap": "AGUARDAR",
        "windows": windows,
    }
