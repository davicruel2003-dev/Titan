"""Frente X — Expansão de BookTicker L1, Reconstrução de Microestrutura e Validação de Custos.

Módulo de engenharia de dados, auditoria econômica de custos e validação causal para o TITAN VISION AI.
Reutiliza integralmente o parser determinístico corrigido da Frente W
(app.front_w_bookticker_integrity.aggregate_bookticker_events_to_bars), sem duplicar parser,
ampliando a cobertura histórica offline de bookTicker L1 (Binance Vision UM Futures) em
CRYPTO_FUTURES (< DEV_CUTOFF_MS).

Preserva integralmente todas as travas invioláveis:
  - DECISION = "AGUARDAR"
  - Zero acesso ao holdout congelado
  - Zero coleta ao vivo, zero WebSocket, zero corretora, zero XGlobal, zero ordens reais
  - Zero dados sintéticos como evidência de mercado
  - Slippage, latência sub-barra e market impact permanecem UNKNOWN (nunca zero).
"""

from __future__ import annotations

import csv
import datetime as dt
import io
import math
import zipfile
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from app.front_h_microstructure_orderflow import (
    DATA_CLASS_ORDER_BOOK,
    DATA_PROVENANCE_REAL_PUBLIC,
    MARKET_CRYPTO_FUTURES,
    normalize_timestamp_ms,
    validate_market_isolation,
)
from app.front_t_incremental_predictive_audit import (
    BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    DEV_CUTOFF_MS,
    moving_block_bootstrap_ci,
)
from app.front_u_economic_opportunity_horizon_audit import (
    BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
    HORIZONS_MINUTES,
    compute_horizon_magnitude_and_excursion,
)
from app.front_w_bookticker_integrity import (
    COST_TAXONOMY_FRONT_W,
    DEFAULT_BAR_STEP_MS,
    DEFAULT_MAX_STALENESS_MS,
    EPS,
    VALID_BOOK_QUALITY_STATUSES,
    _iter_bookticker_zip_rows,
    aggregate_bookticker_events_to_bars,
    sha256_file,
    verify_protected_files_integrity,
)

# ---------------------------------------------------------------------------
# Travas obrigatórias da Frente X
# ---------------------------------------------------------------------------
FRONT_X_LOCK_STATE: dict[str, Any] = {
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

FRONT_X_FIELD_CLASSIFICATIONS: dict[str, str] = {
    "symbol": "OBSERVED",
    "open_ts": "OBSERVED",
    "close_ts": "OBSERVED",
    "tx_ts": "OBSERVED",
    "ev_ts": "OBSERVED",
    "update_id": "OBSERVED",
    "bid": "OBSERVED",
    "ask": "OBSERVED",
    "mid": "DERIVED",
    "spread_bps": "DERIVED",
    "book_bar_tick_count": "OBSERVED",
    "book_missing": "DERIVED",
    "book_stale": "DERIVED",
    "book_quality_status": "DERIVED",
    "observation_age_ms": "DERIVED",
    "funding_rate_bps": "OBSERVED",
    "documented_exchange_fees_bps": "KNOWN",
    "min_observable_cost_bps": "DERIVED",
    "slippage_bps": "UNKNOWN",
    "sub_bar_latency_ms": "UNKNOWN",
    "market_impact_bps": "UNKNOWN",
    "l2_depth_levels": "UNAVAILABLE",
    "real_fills_execution_log": "UNAVAILABLE",
}

COST_TAXONOMY_FRONT_X: dict[str, dict[str, str]] = {
    **COST_TAXONOMY_FRONT_W,
    "min_observable_cost_bps": {
        "classification": "DERIVED",
        "detail": (
            "Limite inferior observável = taxa documentada (KNOWN) + spread L1 válido (OBSERVED) "
            "+ componente de funding oficial quando aplicável (OBSERVED). "
            "NÃO representa custo completo de execução pois slippage, latência e market impact são UNKNOWN."
        ),
    },
}

VALID_FIELD_CLASSIFICATIONS: tuple[str, ...] = (
    "OBSERVED",
    "DERIVED",
    "ESTIMATED",
    "UNKNOWN",
    "UNAVAILABLE",
    "KNOWN",
)

MIN_SAMPLE_REGIME: int = 30
BINANCE_VISION_DAILY_BOOKTICKER_BASE = (
    "https://data.binance.vision/data/futures/um/daily/bookTicker"
)


# ---------------------------------------------------------------------------
# 1. Validação de integridade de arquivos diários de bookTicker (Seções 3, 4 e 9)
# ---------------------------------------------------------------------------
def inspect_daily_bookticker_zip(
    zip_path: str | Path,
    *,
    expected_symbol: str,
    expected_date: str,
    expected_sha256: str | None = None,
    cutoff_ms: int = DEV_CUTOFF_MS,
    sample_check_rows: int = 200,
) -> dict[str, Any]:
    """Valida existência, integridade ZIP/CSV, SHA-256, símbolo, data declarada e truncamento.

    Não modifica o arquivo bruto. Retorna status auditável para todos os cenários adversariais
    da Seção 9 (ausente, corrompido, data incorreta, CSV truncado, checksum divergente).
    """
    p = Path(zip_path)
    day_dt = dt.datetime.strptime(expected_date, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc)
    day_start_ms = int(day_dt.timestamp() * 1000)
    day_end_ms = day_start_ms + 86_400_000 - 1

    result: dict[str, Any] = {
        "path": str(p),
        "expected_symbol": expected_symbol,
        "expected_date": expected_date,
        "exists": p.exists(),
        "valid": False,
        "status": "UNKNOWN",
        "errors": [],
        "size_bytes": 0,
        "sha256": None,
        "official_sha256": expected_sha256.lower() if expected_sha256 else None,
        "checksum_match": None,
        "member_name": None,
        "sampled_valid_rows": 0,
        "sampled_truncated_rows": 0,
        "sampled_wrong_date_rows": 0,
        "sampled_post_cutoff_rows": 0,
    }

    if not p.exists():
        result["status"] = "MISSING_FILE"
        result["errors"].append(f"Daily bookTicker file missing: {p}")
        return result

    result["size_bytes"] = p.stat().st_size
    if result["size_bytes"] == 0:
        result["status"] = "CORRUPT_EMPTY_FILE"
        result["errors"].append("Zero-byte archive")
        return result

    actual_sha = sha256_file(p)
    result["sha256"] = actual_sha
    if expected_sha256:
        match = actual_sha.lower() == expected_sha256.lower()
        result["checksum_match"] = match
        if not match:
            result["status"] = "CHECKSUM_MISMATCH"
            result["errors"].append(
                f"SHA-256 mismatch: expected={expected_sha256.lower()} actual={actual_sha.lower()}"
            )
            return result

    if expected_symbol.upper() not in p.name.upper():
        result["status"] = "SYMBOL_MISMATCH"
        result["errors"].append(
            f"Archive filename {p.name} does not match expected symbol {expected_symbol}"
        )
        return result

    try:
        with zipfile.ZipFile(p, "r") as zf:
            bad_member = zf.testzip()
            if bad_member is not None:
                result["status"] = "CORRUPT_ZIP_CRC"
                result["errors"].append(f"Corrupt CRC in member: {bad_member}")
                return result
            names = zf.namelist()
            if not names:
                result["status"] = "CORRUPT_EMPTY_ZIP"
                result["errors"].append("ZIP archive contains no members")
                return result
            member = names[0]
            result["member_name"] = member
            if expected_symbol.upper() not in member.upper():
                result["status"] = "SYMBOL_MISMATCH_MEMBER"
                result["errors"].append(
                    f"ZIP member {member} does not match expected symbol {expected_symbol}"
                )
                return result

            with zf.open(member, "r") as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace"))
                checked = 0
                for row in reader:
                    if not row:
                        continue
                    first_cell = row[0].strip()
                    is_num = bool(
                        first_cell
                        and (
                            first_cell[0].isdigit()
                            or (first_cell[0] == "-" and len(first_cell) > 1 and first_cell[1].isdigit())
                        )
                    )
                    if not is_num:
                        continue
                    checked += 1
                    if len(row) < 7:
                        result["sampled_truncated_rows"] += 1
                        if checked >= sample_check_rows:
                            break
                        continue
                    try:
                        _uid = int(row[0])
                        bp = float(row[1])
                        bq = float(row[2])
                        ap = float(row[3])
                        aq = float(row[4])
                        tx_ts = normalize_timestamp_ms(int(row[5]))
                        ev_ts = normalize_timestamp_ms(int(row[6]))
                    except Exception:
                        result["sampled_truncated_rows"] += 1
                        if checked >= sample_check_rows:
                            break
                        continue

                    if not (math.isfinite(bp) and math.isfinite(ap) and math.isfinite(bq) and math.isfinite(aq)):
                        result["sampled_truncated_rows"] += 1
                    else:
                        result["sampled_valid_rows"] += 1

                    if tx_ts >= cutoff_ms or ev_ts >= cutoff_ms:
                        result["sampled_post_cutoff_rows"] += 1
                    if not (day_start_ms <= tx_ts <= day_end_ms):
                        result["sampled_wrong_date_rows"] += 1

                    if checked >= sample_check_rows:
                        break
    except zipfile.BadZipFile as exc:
        result["status"] = "CORRUPT_ZIP"
        result["errors"].append(f"BadZipFile: {exc}")
        return result
    except Exception as exc:
        result["status"] = "CORRUPT_READ_ERROR"
        result["errors"].append(f"Read error: {exc}")
        return result

    if result["sampled_valid_rows"] == 0:
        result["status"] = "TRUNCATED_OR_EMPTY_CSV"
        result["errors"].append("No valid bookTicker rows found in sampled CSV content")
        return result

    if result["sampled_truncated_rows"] > 0 and result["sampled_truncated_rows"] >= result["sampled_valid_rows"]:
        result["status"] = "TRUNCATED_CSV"
        result["errors"].append(
            f"Truncated/malformed CSV rows detected: {result['sampled_truncated_rows']}"
        )
        return result

    if result["sampled_wrong_date_rows"] > result["sampled_valid_rows"] * 0.5:
        result["status"] = "WRONG_DATE_CONTENT"
        result["errors"].append(
            f"CSV timestamps do not match declared date {expected_date}: "
            f"{result['sampled_wrong_date_rows']}/{result['sampled_valid_rows']} outside UTC day"
        )
        return result

    if result["sampled_post_cutoff_rows"] > 0:
        result["status"] = "POST_CUTOFF_CONTENT"
        result["errors"].append(
            f"Post-cutoff rows detected (>= {cutoff_ms}): {result['sampled_post_cutoff_rows']}"
        )
        return result

    result["valid"] = True
    result["status"] = "VALID"
    return result


def detect_duplicate_inventory_files(
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Detecta arquivos duplicados por (symbol, date) ou por conteúdo (sha256)."""
    seen_sym_date: dict[tuple[str, str], list[str]] = {}
    seen_sha: dict[str, list[str]] = {}

    for rec in records:
        sym = str(rec.get("symbol", "")).upper()
        date = str(rec.get("date", ""))
        path = str(rec.get("path") or rec.get("filename") or "")
        sha = rec.get("sha256") or rec.get("official_sha256")

        seen_sym_date.setdefault((sym, date), []).append(path)
        if sha:
            seen_sha.setdefault(str(sha).lower(), []).append(f"{sym}:{date}:{path}")

    dup_dates = {f"{k[0]}:{k[1]}": v for k, v in seen_sym_date.items() if len(v) > 1}
    dup_shas = {k: v for k, v in seen_sha.items() if len(v) > 1}
    return {
        "has_duplicates": bool(dup_dates or dup_shas),
        "duplicate_symbol_dates": dup_dates,
        "duplicate_sha256": dup_shas,
        "total_records": len(records),
    }


def ingest_daily_bookticker_with_front_w_parser(
    zip_path: str | Path,
    *,
    symbol: str,
    date: str,
    open_ts: np.ndarray,
    close_ts: np.ndarray,
    market: str = MARKET_CRYPTO_FUTURES,
    expected_sha256: str | None = None,
    max_staleness_ms: int = DEFAULT_MAX_STALENESS_MS,
    cutoff_ms: int = DEV_CUTOFF_MS,
    prior_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Ingere 1 arquivo diário de bookTicker reutilizando o parser determinístico da Frente W."""
    if market != MARKET_CRYPTO_FUTURES:
        raise ValueError(
            f"Domain isolation violation: Binance Vision UM Futures bookTicker is restricted to {MARKET_CRYPTO_FUTURES}, got {market}"
        )
    validate_market_isolation(market, market, DATA_CLASS_ORDER_BOOK, DATA_PROVENANCE_REAL_PUBLIC)
    inspection = inspect_daily_bookticker_zip(
        zip_path,
        expected_symbol=symbol,
        expected_date=date,
        expected_sha256=expected_sha256,
        cutoff_ms=cutoff_ms,
    )
    if not inspection["valid"]:
        raise ValueError(
            f"Daily bookTicker validation failed [{inspection['status']}]: {inspection['errors']}"
        )

    p = Path(zip_path)
    agg = aggregate_bookticker_events_to_bars(
        open_ts,
        close_ts,
        _iter_bookticker_zip_rows([p]),
        bar_step_ms=DEFAULT_BAR_STEP_MS,
        max_staleness_ms=max_staleness_ms,
        cutoff_ms=cutoff_ms,
        prior_state=prior_state,
    )

    arrays = dict(agg["arrays"])
    arrays["open_ts"] = np.asarray(open_ts, dtype=np.int64)
    arrays["close_ts"] = np.asarray(close_ts, dtype=np.int64)
    arrays["tx_ts"] = arrays["last_book_tx_ts"].copy()
    arrays["source_file"] = np.full(len(open_ts), p.name, dtype="U96")

    return {
        "symbol": symbol.upper(),
        "market": market,
        "date": date,
        "source_file": str(p),
        "source_filename": p.name,
        "source_sha256": inspection["sha256"],
        "official_sha256": inspection["official_sha256"],
        "checksum_match": inspection["checksum_match"],
        "size_bytes": inspection["size_bytes"],
        "field_classifications": dict(FRONT_X_FIELD_CLASSIFICATIONS),
        "arrays": arrays,
        "summary": agg["summary"],
        "final_state": agg["final_state"],
    }


# ---------------------------------------------------------------------------
# 2. Métricas de sincronização OHLCV × L1 (Seção 5)
# ---------------------------------------------------------------------------
def compute_ohlcv_l1_sync_metrics(
    arrays: Mapping[str, np.ndarray],
    *,
    symbol: str,
    ingested_days: int,
    target_l1_days: int = 90,
    klines_total_days: int = 182,
    raw_event_totals: Mapping[str, int] | None = None,
) -> dict[str, Any]:
    """Calcula métricas detalhadas de sincronização OHLCV × L1 e cobertura comparada a 182d."""
    status = np.asarray(arrays["book_quality_status"])
    tick_cnt = np.asarray(arrays["book_bar_tick_count"], dtype=np.int64)
    obs_age = np.asarray(arrays["observation_age_ms"], dtype=np.float64)
    n = len(status)
    if n == 0:
        raise ValueError("Empty arrays in compute_ohlcv_l1_sync_metrics")

    mask_obs = status == "OBSERVED"
    mask_stale = status == "STALE"
    mask_missing = status == "MISSING"
    mask_invalid = status == "INVALID"

    n_obs = int(np.sum(mask_obs))
    n_stale = int(np.sum(mask_stale))
    n_missing = int(np.sum(mask_missing))
    n_invalid = int(np.sum(mask_invalid))

    streaks: list[int] = []
    cur = 0
    for is_ok in mask_obs:
        if not bool(is_ok):
            cur += 1
        elif cur > 0:
            streaks.append(cur)
            cur = 0
    if cur > 0:
        streaks.append(cur)

    valid_age = obs_age[np.isfinite(obs_age) & (obs_age >= 0)]
    obs_ticks = tick_cnt[mask_obs]

    ev = dict(raw_event_totals or {})
    return {
        "symbol": symbol,
        "n_bars": n,
        "bars_observed": n_obs,
        "bars_stale": n_stale,
        "bars_missing": n_missing,
        "bars_invalid": n_invalid,
        "pct_observed": round(100.0 * n_obs / n, 4),
        "pct_stale": round(100.0 * n_stale / n, 4),
        "pct_missing": round(100.0 * n_missing / n, 4),
        "pct_invalid": round(100.0 * n_invalid / n, 4),
        "events_per_bar_all": {
            "mean": round(float(np.mean(tick_cnt)), 2),
            "median": round(float(np.median(tick_cnt)), 2),
            "p95": round(float(np.percentile(tick_cnt, 95)), 2),
            "max": int(np.max(tick_cnt)),
        },
        "events_per_bar_observed": {
            "mean": round(float(np.mean(obs_ticks)), 2) if obs_ticks.size else None,
            "median": round(float(np.median(obs_ticks)), 2) if obs_ticks.size else None,
            "p95": round(float(np.percentile(obs_ticks, 95)), 2) if obs_ticks.size else None,
            "max": int(np.max(obs_ticks)) if obs_ticks.size else None,
        },
        "observation_age_ms": {
            "n_finite": int(valid_age.size),
            "mean": round(float(np.mean(valid_age)), 2) if valid_age.size else None,
            "median": round(float(np.median(valid_age)), 2) if valid_age.size else None,
            "p95": round(float(np.percentile(valid_age, 95)), 2) if valid_age.size else None,
            "p99": round(float(np.percentile(valid_age, 99)), 2) if valid_age.size else None,
            "max": round(float(np.max(valid_age)), 2) if valid_age.size else None,
        },
        "no_update_gap_streaks": {
            "num_streaks": len(streaks),
            "total_non_observed_bars": int(sum(streaks)),
            "max_streak_bars": max(streaks) if streaks else 0,
            "mean_streak_bars": round(float(np.mean(streaks)), 2) if streaks else 0.0,
            "streaks_ge_5_bars": sum(1 for s in streaks if s >= 5),
        },
        "raw_event_audit": {
            "raw_row_count": int(ev.get("raw_row_count", 0)),
            "sorted_event_count": int(ev.get("sorted_event_count", 0)),
            "out_of_order_input_rows": int(ev.get("out_of_order_input_rows", 0)),
            "duplicate_exact_count": int(ev.get("duplicate_exact_count", 0)),
            "invalid_count": int(ev.get("invalid_count", 0)),
            "future_rejected_count": int(ev.get("future_rejected_count", 0)),
            "post_cutoff_rejected_count": int(ev.get("post_cutoff_rejected_count", 0)),
        },
        "coverage_comparison": {
            "l1_ingested_days": int(ingested_days),
            "l1_target_window_days": int(target_l1_days),
            "klines_h1_2024_days": int(klines_total_days),
            "l1_vs_target_90d_pct": round(100.0 * ingested_days / max(target_l1_days, 1), 2),
            "l1_vs_klines_182d_pct": round(100.0 * ingested_days / max(klines_total_days, 1), 2),
            "full_182d_l1_available": False,
        },
    }


# ---------------------------------------------------------------------------
# 3. Auditoria econômica de spread e custos (Seção 6)
# ---------------------------------------------------------------------------
def summarize_spread_distribution(
    spread_vals: np.ndarray,
    total_bars_in_slice: int,
) -> dict[str, Any]:
    """Calcula distribuição completa de spread (média, mediana, P75, P90, P95, P99, máx, n_obs, cobertura)."""
    arr = np.asarray(spread_vals, dtype=np.float64)
    finite = arr[np.isfinite(arr) & (arr >= 0.0)]
    n_obs = int(finite.size)
    cov_pct = round(100.0 * n_obs / max(int(total_bars_in_slice), 1), 4)
    if n_obs == 0:
        return {
            "n_obs": 0,
            "total_bars": int(total_bars_in_slice),
            "valid_coverage_pct": cov_pct,
            "mean": None,
            "median": None,
            "p75": None,
            "p90": None,
            "p95": None,
            "p99": None,
            "max": None,
        }
    return {
        "n_obs": n_obs,
        "total_bars": int(total_bars_in_slice),
        "valid_coverage_pct": cov_pct,
        "mean": round(float(np.mean(finite)), 5),
        "median": round(float(np.median(finite)), 5),
        "p75": round(float(np.percentile(finite, 75)), 5),
        "p90": round(float(np.percentile(finite, 90)), 5),
        "p95": round(float(np.percentile(finite, 95)), 5),
        "p99": round(float(np.percentile(finite, 99)), 5),
        "max": round(float(np.max(finite)), 5),
    }


def compute_causal_volatility_regimes(
    close: np.ndarray,
    window: int = 60,
    min_history: int = 120,
) -> tuple[np.ndarray, np.ndarray]:
    """Classifica cada barra em regime de volatilidade estritamente causal (usando apenas <= t)."""
    c = np.asarray(close, dtype=np.float64)
    n = len(c)
    ret_bps = np.full(n, np.nan, dtype=np.float64)
    if n > 1:
        valid = (c[:-1] > 0) & (c[1:] > 0)
        ret_bps[1:] = np.where(
            valid,
            np.log(np.maximum(c[1:], EPS) / np.maximum(c[:-1], EPS)) * 10_000.0,
            np.nan,
        )

    vol = np.full(n, np.nan, dtype=np.float64)
    labels = np.full(n, "INSUFFICIENT_WARMUP", dtype="U24")

    r_clean = np.where(np.isfinite(ret_bps), ret_bps, 0.0)
    r_ok = np.isfinite(ret_bps).astype(np.int64)
    cs_cnt = np.concatenate([[0], np.cumsum(r_ok)])
    cs_sum = np.concatenate([[0.0], np.cumsum(r_clean)])
    cs_sq = np.concatenate([[0.0], np.cumsum(r_clean * r_clean)])

    for i in range(window, n):
        cnt = int(cs_cnt[i + 1] - cs_cnt[i + 1 - window])
        if cnt >= max(window // 2, 10):
            s1 = float(cs_sum[i + 1] - cs_sum[i + 1 - window])
            s2 = float(cs_sq[i + 1] - cs_sq[i + 1 - window])
            mean = s1 / cnt
            var = max(0.0, (s2 / cnt) - mean * mean)
            vol[i] = math.sqrt(var)

    hist_window = 1440
    for i in range(min_history, n):
        v = vol[i]
        if not math.isfinite(v):
            continue
        lo = max(window, i - hist_window + 1)
        past = vol[lo : i + 1]
        past_fin = past[np.isfinite(past)]
        if past_fin.size < 30:
            continue
        q25 = float(np.percentile(past_fin, 25))
        q75 = float(np.percentile(past_fin, 75))
        if v <= q25:
            labels[i] = "LOW_VOL"
        elif v >= q75:
            labels[i] = "HIGH_VOL"
        else:
            labels[i] = "MID_VOL"

    return vol, labels


def compute_spread_and_cost_audit(
    arrays: Mapping[str, np.ndarray],
    *,
    symbol: str,
    fee_rt_bps: float = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    fee_sensitivity_rt_bps: float = BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
) -> dict[str, Any]:
    """Auditoria econômica completa de spreads L1 e custos observáveis vs desconhecidos (Seção 6)."""
    open_ts = np.asarray(arrays["open_ts"], dtype=np.int64)
    close = np.asarray(arrays["close"], dtype=np.float64)
    spread = np.asarray(arrays["spread_bps"], dtype=np.float64)
    status = np.asarray(arrays["book_quality_status"])
    usable = (status == "OBSERVED") & np.isfinite(spread) & (spread >= 0.0)
    n = len(open_ts)

    days = []
    weeks = []
    hours = np.empty(n, dtype=np.int32)
    for idx, ts in enumerate(open_ts):
        d = dt.datetime.fromtimestamp(int(ts) / 1000.0, tz=dt.timezone.utc)
        days.append(d.strftime("%Y-%m-%d"))
        iso = d.isocalendar()
        weeks.append(f"{iso.year}-W{iso.week:02d}")
        hours[idx] = d.hour
    days_arr = np.array(days, dtype="U10")
    weeks_arr = np.array(weeks, dtype="U8")

    overall = summarize_spread_distribution(spread[usable], n)

    by_day: dict[str, Any] = {}
    for d_key in sorted(set(days)):
        m = days_arr == d_key
        by_day[d_key] = summarize_spread_distribution(spread[m & usable], int(np.sum(m)))

    by_week: dict[str, Any] = {}
    for w_key in sorted(set(weeks)):
        m = weeks_arr == w_key
        by_week[w_key] = summarize_spread_distribution(spread[m & usable], int(np.sum(m)))

    by_hour_utc: dict[str, Any] = {}
    for h in range(24):
        m = hours == h
        by_hour_utc[f"{h:02d}"] = summarize_spread_distribution(spread[m & usable], int(np.sum(m)))

    _vol, vol_labels = compute_causal_volatility_regimes(close)
    by_vol_regime: dict[str, Any] = {}
    for reg in ("LOW_VOL", "MID_VOL", "HIGH_VOL", "INSUFFICIENT_WARMUP"):
        m = vol_labels == reg
        by_vol_regime[reg] = summarize_spread_distribution(spread[m & usable], int(np.sum(m)))

    by_quality: dict[str, Any] = {}
    for q in VALID_BOOK_QUALITY_STATUSES:
        m = status == q
        if q == "OBSERVED":
            by_quality[q] = summarize_spread_distribution(spread[m & usable], int(np.sum(m)))
        else:
            by_quality[q] = summarize_spread_distribution(np.array([], dtype=np.float64), int(np.sum(m)))

    funding_arr = arrays.get("funding_rate_bps")
    funding_obs_mean: float | None = None
    if funding_arr is not None:
        fa = np.asarray(funding_arr, dtype=np.float64)
        ff = fa[np.isfinite(fa)]
        if ff.size > 0:
            funding_obs_mean = round(float(np.mean(np.abs(ff))), 5)

    min_obs_cost_2024: float | None = None
    min_obs_cost_sens: float | None = None
    if overall["mean"] is not None:
        min_obs_cost_2024 = round(float(fee_rt_bps) + float(overall["mean"]), 5)
        min_obs_cost_sens = round(float(fee_sensitivity_rt_bps) + float(overall["mean"]), 5)

    return {
        "symbol": symbol,
        "overall": overall,
        "by_day": by_day,
        "by_week": by_week,
        "by_hour_utc": by_hour_utc,
        "by_volatility_regime": by_vol_regime,
        "by_l1_quality_status": by_quality,
        "cost_breakdown": {
            "documented_fee_rt_2024_bps": {"value": float(fee_rt_bps), "classification": "KNOWN"},
            "documented_fee_rt_sensitivity_bps": {"value": float(fee_sensitivity_rt_bps), "classification": "KNOWN"},
            "observed_l1_spread_mean_bps": {"value": overall["mean"], "classification": "OBSERVED"},
            "observed_l1_spread_median_bps": {"value": overall["median"], "classification": "OBSERVED"},
            "observed_l1_spread_p95_bps": {"value": overall["p95"], "classification": "OBSERVED"},
            "official_funding_abs_mean_bps": {
                "value": funding_obs_mean,
                "classification": "OBSERVED" if funding_obs_mean is not None else "UNAVAILABLE",
            },
            "min_observable_roundtrip_cost_2024_bps": {
                "value": min_obs_cost_2024,
                "classification": "DERIVED" if min_obs_cost_2024 is not None else "UNAVAILABLE",
            },
            "min_observable_roundtrip_cost_sensitivity_bps": {
                "value": min_obs_cost_sens,
                "classification": "DERIVED" if min_obs_cost_sens is not None else "UNAVAILABLE",
            },
            "slippage_bps": {"value": None, "classification": "UNKNOWN"},
            "sub_bar_latency_ms": {"value": None, "classification": "UNKNOWN"},
            "market_impact_bps": {"value": None, "classification": "UNKNOWN"},
            "spread_is_full_execution_cost": False,
        },
    }


# ---------------------------------------------------------------------------
# 4. Reavaliação estatística (M1..H1), Purged Walk-Forward, BH/FDR, Bonferroni
#    e Robustez Temporal (Seções 7 e 8)
# ---------------------------------------------------------------------------
def benjamini_hochberg_adjust(p_values: Sequence[float]) -> list[float]:
    """Ajuste Benjamini-Hochberg (FDR) determinístico."""
    m = len(p_values)
    if m == 0:
        return []
    indexed = sorted(enumerate(p_values), key=lambda x: x[1])
    q_vals = [1.0] * m
    prev = 1.0
    for rank_rev in range(m, 0, -1):
        orig_idx, p = indexed[rank_rev - 1]
        val = min(prev, (p * m) / rank_rev)
        val = max(0.0, min(1.0, val))
        q_vals[orig_idx] = val
        prev = val
    return q_vals


def _one_sided_positive_p_value(samples: np.ndarray) -> float:
    """P-valor aproximado normal (one-sided H1: mean > 0) com ajuste de autocorrelação lag-1."""
    x = np.asarray(samples, dtype=np.float64)
    x = x[np.isfinite(x)]
    n = x.size
    if n < 10:
        return 1.0
    mean = float(np.mean(x))
    sd = float(np.std(x, ddof=1))
    if sd <= EPS:
        return 0.0 if mean > 0.0 else 1.0
    if n > 2:
        x0 = x[:-1] - mean
        x1 = x[1:] - mean
        denom = float(np.dot(x0, x0))
        rho1 = float(np.dot(x0, x1) / denom) if denom > EPS else 0.0
        rho1 = max(0.0, min(0.95, rho1))
    else:
        rho1 = 0.0
    n_eff = max(2.0, n * (1.0 - rho1) / (1.0 + rho1))
    z = mean / (sd / math.sqrt(n_eff))
    return float(0.5 * math.erfc(z / math.sqrt(2.0)))


def _evaluate_signal_slice(
    raw_dir_ret_bps: np.ndarray,
    spread_bps: np.ndarray,
    mfe_bps: np.ndarray,
    mae_bps: np.ndarray,
    valid_mask: np.ndarray,
    *,
    fee_rt_bps: float,
    fee_sens_bps: float,
    block_len: int = 20,
    n_boot: int = 400,
    seed: int = 42,
) -> dict[str, Any]:
    """Avalia EV líquido, WR bruto, MFE/MAE e IC 95% (MBB) apenas em barras válidas."""
    idx = np.where(valid_mask)[0]
    n_obs = int(idx.size)
    n_total = int(len(valid_mask))
    n_discarded = n_total - n_obs

    if n_obs == 0:
        return {
            "n_obs": 0,
            "n_discarded": n_discarded,
            "status": "INCONCLUSIVE_NO_DATA",
            "wr_raw": None,
            "ev_gross_bps": None,
            "ev_net_bps": None,
            "ev_net_ci95_low": None,
            "ev_net_ci95_high": None,
            "ev_net_sens_bps": None,
            "mfe_mean_bps": None,
            "mae_mean_bps": None,
            "cost_mean_bps": None,
            "p_value_positive": 1.0,
            "positive_edge_lcb95": False,
        }

    r_raw = raw_dir_ret_bps[idx]
    sp = spread_bps[idx]
    mfe = mfe_bps[idx]
    mae = mae_bps[idx]

    cost_2024 = fee_rt_bps + sp
    cost_sens = fee_sens_bps + sp
    net_2024 = r_raw - cost_2024
    net_sens = r_raw - cost_sens

    wr_raw = float(np.mean(r_raw > 0.0))
    ev_gross = float(np.mean(r_raw))
    ev_net = float(np.mean(net_2024))
    ev_sens = float(np.mean(net_sens))

    if n_obs >= 20:
        bl = max(2, min(block_len, n_obs // 4))
        mbb = moving_block_bootstrap_ci(net_2024, block_len=bl, n_boot=n_boot, seed=seed)
        ci_lo = float(mbb["lcb_95"])
        ci_hi = float(mbb["ucb_95"])
        p_val = _one_sided_positive_p_value(net_2024)
    else:
        ci_lo, ci_hi = float("nan"), float("nan")
        p_val = 1.0

    lcb_ok = bool(math.isfinite(ci_lo) and ci_lo > 0.0)
    status = (
        "INCONCLUSIVE_SMALL_SAMPLE"
        if n_obs < MIN_SAMPLE_REGIME
        else ("POSITIVE_LCB95" if lcb_ok else "NO_ECONOMIC_EDGE")
    )

    return {
        "n_obs": n_obs,
        "n_discarded": n_discarded,
        "status": status,
        "wr_raw": round(wr_raw, 5),
        "ev_gross_bps": round(ev_gross, 4),
        "ev_net_bps": round(ev_net, 4),
        "ev_net_ci95_low": round(float(ci_lo), 4) if math.isfinite(ci_lo) else None,
        "ev_net_ci95_high": round(float(ci_hi), 4) if math.isfinite(ci_hi) else None,
        "ev_net_sens_bps": round(ev_sens, 4),
        "mfe_mean_bps": round(float(np.nanmean(mfe)), 4) if np.any(np.isfinite(mfe)) else None,
        "mae_mean_bps": round(float(np.nanmean(mae)), 4) if np.any(np.isfinite(mae)) else None,
        "cost_mean_bps": round(float(np.mean(cost_2024)), 4),
        "p_value_positive": round(float(p_val), 6),
        "positive_edge_lcb95": lcb_ok,
    }


def _compute_forward_ret_and_excursion(
    high: np.ndarray,
    low: np.ndarray,
    close: np.ndarray,
    h: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Calcula retorno direcional futuro (bps), up_mfe_bps e down_mfe_bps para horizonte h."""
    n = len(close)
    fwd_ret = np.full(n, np.nan, dtype=np.float64)
    up_mfe = np.full(n, np.nan, dtype=np.float64)
    dn_mfe = np.full(n, np.nan, dtype=np.float64)
    if h <= 0 or h >= n:
        return fwd_ret, up_mfe, dn_mfe

    entry = close[: n - h]
    exit_p = close[h:]
    ok = (entry > 0.0) & (exit_p > 0.0) & np.isfinite(entry) & np.isfinite(exit_p)
    fwd_ret[: n - h] = np.where(ok, ((exit_p - entry) / np.maximum(entry, EPS)) * 10_000.0, np.nan)

    # Sliding window max(high[t+1..t+h]) and min(low[t+1..t+h]) via numpy stride_tricks
    from numpy.lib.stride_tricks import sliding_window_view
    hi_win = sliding_window_view(high[1:], h)  # shape (n - h, h)
    lo_win = sliding_window_view(low[1:], h)   # shape (n - h, h)
    max_hi = np.nanmax(hi_win, axis=1)
    min_lo = np.nanmin(lo_win, axis=1)
    up_mfe[: n - h] = np.where(ok, np.maximum(0.0, ((max_hi - entry) / np.maximum(entry, EPS)) * 10_000.0), np.nan)
    dn_mfe[: n - h] = np.where(ok, np.maximum(0.0, ((entry - min_lo) / np.maximum(entry, EPS)) * 10_000.0), np.nan)
    return fwd_ret, up_mfe, dn_mfe


def evaluate_front_x_horizons_and_robustness(
    arrays: Mapping[str, np.ndarray],
    *,
    symbol: str,
    period_label: str,
    horizons: Sequence[int] = HORIZONS_MINUTES,
    fee_rt_bps: float = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    fee_sens_bps: float = BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
    n_wf_folds: int = 5,
    embargo_bars: int = 60,
    n_boot: int = 400,
) -> dict[str, Any]:
    """Reavalia horizontes M1..H1 com Purged Walk-Forward, atraso d=0,1,2, BH/FDR, Bonferroni e robustez temporal."""
    open_ts = np.asarray(arrays["open_ts"], dtype=np.int64)
    high = np.asarray(arrays["high"], dtype=np.float64)
    low = np.asarray(arrays["low"], dtype=np.float64)
    close = np.asarray(arrays["close"], dtype=np.float64)
    spread = np.asarray(arrays["spread_bps"], dtype=np.float64)
    status = np.asarray(arrays["book_quality_status"])
    n = len(open_ts)

    obs_mask = (
        (status == "OBSERVED")
        & np.isfinite(spread)
        & (spread >= 0.0)
        & np.isfinite(close)
        & (close > 0.0)
    )

    sig_dir = np.zeros(n, dtype=np.float64)
    if n > 1:
        diff = close[1:] - close[:-1]
        sig_dir[1:] = np.where(diff > 0.0, 1.0, np.where(diff < 0.0, -1.0, 0.0))

    bar_gap_next = np.zeros(n, dtype=bool)
    if n > 1:
        bar_gap_next[:-1] = (open_ts[1:] - open_ts[:-1]) != DEFAULT_BAR_STEP_MS

    horizon_results: dict[str, Any] = {}
    p_vals_list: list[tuple[str, float]] = []

    for h_item in horizons:
        if isinstance(h_item, tuple):
            h_name, h = str(h_item[0]), int(h_item[1])
        else:
            h = int(h_item)
            h_name = f"M{h}" if h < 60 else f"H{h // 60}"
        cont_ok = np.ones(n, dtype=bool)
        if h >= n:
            cont_ok[:] = False
        else:
            cont_ok[n - h :] = False
            if np.any(bar_gap_next):
                gap_cs = np.concatenate([[0], np.cumsum(bar_gap_next.astype(np.int64))])
                gaps_in_h = gap_cs[h:n] - gap_cs[0 : n - h]
                cont_ok[: n - h] &= gaps_in_h == 0

        fwd_ret_bps, mfe_up, mfe_dn = _compute_forward_ret_and_excursion(high, low, close, h)
        mfe_dir = np.where(sig_dir >= 0.0, mfe_up, mfe_dn)
        mae_dir = np.where(sig_dir >= 0.0, mfe_dn, mfe_up)

        raw_dir_ret = sig_dir * fwd_ret_bps
        valid_base = obs_mask & cont_ok & (sig_dir != 0.0) & np.isfinite(raw_dir_ret)

        base_eval = _evaluate_signal_slice(
            raw_dir_ret,
            spread,
            mfe_dir,
            mae_dir,
            valid_base,
            fee_rt_bps=fee_rt_bps,
            fee_sens_bps=fee_sens_bps,
            block_len=max(10, min(60, h * 3)),
            n_boot=n_boot,
            seed=100 + h,
        )

        delay_sens: dict[str, Any] = {"d0_ev_net_bps": base_eval["ev_net_bps"]}
        for d in (1, 2):
            if d + h < n:
                shifted_ret = np.full(n, np.nan, dtype=np.float64)
                shifted_sp = np.full(n, np.nan, dtype=np.float64)
                shifted_obs = np.zeros(n, dtype=bool)
                shifted_ret[: n - d] = sig_dir[: n - d] * fwd_ret_bps[d:]
                shifted_sp[: n - d] = spread[d:]
                shifted_obs[: n - d] = obs_mask[d:] & cont_ok[d:] & (sig_dir[: n - d] != 0.0)
                if np.any(bar_gap_next):
                    gap_cs = np.concatenate([[0], np.cumsum(bar_gap_next.astype(np.int64))])
                    gaps_in_d = gap_cs[d:n] - gap_cs[: n - d]
                    shifted_obs[: n - d] &= gaps_in_d == 0
                d_mask = shifted_obs & np.isfinite(shifted_ret) & np.isfinite(shifted_sp)
                if np.any(d_mask):
                    d_net = shifted_ret[d_mask] - (fee_rt_bps + shifted_sp[d_mask])
                    delay_sens[f"d{d}_ev_net_bps"] = round(float(np.mean(d_net)), 4)
                    delay_sens[f"d{d}_n_obs"] = int(np.sum(d_mask))
                else:
                    delay_sens[f"d{d}_ev_net_bps"] = None
                    delay_sens[f"d{d}_n_obs"] = 0
            else:
                delay_sens[f"d{d}_ev_net_bps"] = None
                delay_sens[f"d{d}_n_obs"] = 0

        wf_folds: list[dict[str, Any]] = []
        fold_size = n // max(n_wf_folds, 1)
        if fold_size > embargo_bars + h + 10:
            for k in range(n_wf_folds):
                f_start = k * fold_size
                f_end = (k + 1) * fold_size if k < n_wf_folds - 1 else n
                eval_start = f_start + (embargo_bars if k > 0 else 0)
                eval_end = f_end - h
                if eval_end <= eval_start:
                    continue
                fm = np.zeros(n, dtype=bool)
                fm[eval_start:eval_end] = valid_base[eval_start:eval_end]
                f_n = int(np.sum(fm))
                if f_n >= 10:
                    f_net = raw_dir_ret[fm] - (fee_rt_bps + spread[fm])
                    wf_folds.append({
                        "fold": k + 1,
                        "n_obs": f_n,
                        "ev_net_bps": round(float(np.mean(f_net)), 4),
                    })
                else:
                    wf_folds.append({"fold": k + 1, "n_obs": f_n, "ev_net_bps": None})

        wf_evs = [f["ev_net_bps"] for f in wf_folds if f["ev_net_bps"] is not None]
        base_eval["delay_sensitivity"] = delay_sens
        base_eval["purged_walk_forward"] = {
            "n_folds": len(wf_folds),
            "embargo_bars": embargo_bars,
            "folds": wf_folds,
            "positive_folds": sum(1 for v in wf_evs if v > 0.0),
            "mean_fold_ev_net_bps": round(float(np.mean(wf_evs)), 4) if wf_evs else None,
        }
        horizon_results[h_name] = base_eval
        p_vals_list.append((h_name, base_eval["p_value_positive"]))

    m_hyp = len(p_vals_list)
    q_bh = benjamini_hochberg_adjust([p for _, p in p_vals_list])
    for idx_h, (h_name, p_raw) in enumerate(p_vals_list):
        bonf = min(1.0, p_raw * max(m_hyp, 1))
        horizon_results[h_name]["bh_fdr_q"] = round(q_bh[idx_h], 6)
        horizon_results[h_name]["bonferroni_p"] = round(bonf, 6)
        horizon_results[h_name]["significant_after_fdr_05"] = bool(
            q_bh[idx_h] < 0.05 and horizon_results[h_name]["positive_edge_lcb95"]
        )

    # Robustez temporal (Seção 8) no horizonte de referência M5
    ref_h = 5
    fwd_ref, mfe_up_r, mfe_dn_r = _compute_forward_ret_and_excursion(high, low, close, ref_h)
    mfe_ref = np.where(sig_dir >= 0.0, mfe_up_r, mfe_dn_r)
    mae_ref = np.where(sig_dir >= 0.0, mfe_dn_r, mfe_up_r)
    raw_ref = sig_dir * fwd_ref

    cont_ref = np.ones(n, dtype=bool)
    if ref_h < n:
        cont_ref[n - ref_h :] = False
        if np.any(bar_gap_next):
            gap_cs = np.concatenate([[0], np.cumsum(bar_gap_next.astype(np.int64))])
            cont_ref[: n - ref_h] &= (gap_cs[ref_h:n] - gap_cs[: n - ref_h]) == 0
    else:
        cont_ref[:] = False

    base_ref_mask = obs_mask & cont_ref & (sig_dir != 0.0) & np.isfinite(raw_ref)

    weekdays_idx = np.empty(n, dtype=np.int32)
    for i, ts in enumerate(open_ts):
        weekdays_idx[i] = dt.datetime.fromtimestamp(int(ts) / 1000.0, tz=dt.timezone.utc).weekday()

    _vol, vol_labels = compute_causal_volatility_regimes(close)

    high_sp_mask = np.zeros(n, dtype=bool)
    low_sp_mask = np.zeros(n, dtype=bool)
    for i in range(60, n):
        if not obs_mask[i]:
            continue
        lo = max(0, i - 1440 + 1)
        past_sp = spread[lo : i + 1]
        past_sp = past_sp[np.isfinite(past_sp)]
        if past_sp.size < 30:
            continue
        med = float(np.median(past_sp))
        if spread[i] > med:
            high_sp_mask[i] = True
        else:
            low_sp_mask[i] = True

    non_obs = ~obs_mask
    discont = np.zeros(n, dtype=bool)
    bad_indices = np.where(non_obs | bar_gap_next)[0]
    for bi in bad_indices:
        lo = max(0, int(bi) - 5)
        hi = min(n, int(bi) + 6)
        discont[lo:hi] = True

    regime_masks: dict[str, np.ndarray] = {
        "weekdays_mon_fri": base_ref_mask & (weekdays_idx < 5),
        "weekends_sat_sun": base_ref_mask & (weekdays_idx >= 5),
        "thursdays": base_ref_mask & (weekdays_idx == 3),
        "sundays": base_ref_mask & (weekdays_idx == 6),
        "high_volatility": base_ref_mask & (vol_labels == "HIGH_VOL"),
        "low_volatility": base_ref_mask & (vol_labels == "LOW_VOL"),
        "high_spread": base_ref_mask & high_sp_mask,
        "low_spread": base_ref_mask & low_sp_mask,
        "discontinuity_periods": base_ref_mask & discont,
    }

    robustness: dict[str, Any] = {}
    for reg_name, r_mask in regime_masks.items():
        robustness[reg_name] = _evaluate_signal_slice(
            raw_ref,
            spread,
            mfe_ref,
            mae_ref,
            r_mask,
            fee_rt_bps=fee_rt_bps,
            fee_sens_bps=fee_sens_bps,
            block_len=15,
            n_boot=n_boot,
            seed=200 + len(robustness),
        )

    return {
        "symbol": symbol,
        "period": period_label,
        "reference_robustness_horizon": "M5",
        "horizons": horizon_results,
        "temporal_robustness": robustness,
        "any_positive_lcb95_horizon": any(
            v["positive_edge_lcb95"] for v in horizon_results.values()
        ),
        "any_significant_after_fdr": any(
            v["significant_after_fdr_05"] for v in horizon_results.values()
        ),
    }


# ---------------------------------------------------------------------------
# 5. Verificação de causalidade (perturbação futura -> MAX_ABS_DIFF == 0.0)
# ---------------------------------------------------------------------------
def verify_front_x_causality(
    open_ts: np.ndarray,
    close_ts: np.ndarray,
    close_prices: np.ndarray,
    rows: Sequence[Sequence[Any]],
    *,
    split_bar: int,
    cutoff_ms: int = DEV_CUTOFF_MS,
) -> dict[str, Any]:
    """Perturba eventos e preços futuros (> split_bar) e exige MAX_ABS_DIFF == 0.0 no passado."""
    if split_bar <= 1 or split_bar >= len(open_ts) - 1:
        raise ValueError("split_bar must be strictly inside (1, n - 1)")

    base_agg = aggregate_bookticker_events_to_bars(
        open_ts, close_ts, rows, cutoff_ms=cutoff_ms
    )
    _, base_vol_labels = compute_causal_volatility_regimes(close_prices)

    split_close_ts = int(close_ts[split_bar])
    pert_rows = []
    for r in rows:
        try:
            tx = normalize_timestamp_ms(int(r[5]))
        except Exception:
            pert_rows.append(r)
            continue
        if tx > split_close_ts:
            new_r = list(r)
            new_r[1] = str(float(r[1]) * 1.35)
            new_r[3] = str(float(r[3]) * 1.40)
            pert_rows.append(new_r)
        else:
            pert_rows.append(r)

    pert_agg = aggregate_bookticker_events_to_bars(
        open_ts, close_ts, pert_rows, cutoff_ms=cutoff_ms
    )
    pert_close = np.asarray(close_prices, dtype=np.float64).copy()
    pert_close[split_bar + 1 :] *= 1.50
    _, pert_vol_labels = compute_causal_volatility_regimes(pert_close)

    trunc_rows = [
        r for r in rows
        if not (
            len(r) >= 7
            and str(r[5]).lstrip("-").isdigit()
            and normalize_timestamp_ms(int(r[5])) > split_close_ts
        )
    ]
    trunc_agg = aggregate_bookticker_events_to_bars(
        open_ts, close_ts, trunc_rows, cutoff_ms=cutoff_ms
    )

    numeric_keys = (
        "bid",
        "ask",
        "mid",
        "spread_bps",
        "book_bar_tick_count",
        "observation_age_ms",
    )
    max_abs_diff = 0.0
    for comp_agg in (pert_agg, trunc_agg):
        for k in numeric_keys:
            a = np.asarray(base_agg["arrays"][k][: split_bar + 1], dtype=np.float64)
            b = np.asarray(comp_agg["arrays"][k][: split_bar + 1], dtype=np.float64)
            both_nan = np.isnan(a) & np.isnan(b)
            if not np.all(both_nan | (~np.isnan(a) & ~np.isnan(b))):
                max_abs_diff = float("inf")
            else:
                fin = ~both_nan
                if np.any(fin):
                    diff = float(np.max(np.abs(a[fin] - b[fin])))
                    max_abs_diff = max(max_abs_diff, diff)

    vol_label_mismatch = int(
        np.sum(base_vol_labels[: split_bar + 1] != pert_vol_labels[: split_bar + 1])
    )
    status_mismatch = int(
        np.sum(
            base_agg["arrays"]["book_quality_status"][: split_bar + 1]
            != pert_agg["arrays"]["book_quality_status"][: split_bar + 1]
        )
    )
    if vol_label_mismatch > 0 or status_mismatch > 0:
        max_abs_diff = max(max_abs_diff, 1.0)

    return {
        "split_bar": split_bar,
        "max_abs_diff": max_abs_diff,
        "vol_label_mismatch": vol_label_mismatch,
        "status_mismatch": status_mismatch,
        "causal_ok": (max_abs_diff == 0.0),
    }


__all__ = [
    "BINANCE_VISION_DAILY_BOOKTICKER_BASE",
    "COST_TAXONOMY_FRONT_X",
    "FRONT_X_FIELD_CLASSIFICATIONS",
    "FRONT_X_LOCK_STATE",
    "MIN_SAMPLE_REGIME",
    "VALID_FIELD_CLASSIFICATIONS",
    "benjamini_hochberg_adjust",
    "compute_causal_volatility_regimes",
    "compute_ohlcv_l1_sync_metrics",
    "compute_spread_and_cost_audit",
    "detect_duplicate_inventory_files",
    "evaluate_front_x_horizons_and_robustness",
    "ingest_daily_bookticker_with_front_w_parser",
    "inspect_daily_bookticker_zip",
    "summarize_spread_distribution",
    "verify_front_x_causality",
    "verify_protected_files_integrity",
]
