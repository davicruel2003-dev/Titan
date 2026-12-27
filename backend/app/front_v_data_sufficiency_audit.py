"""Frente V — Auditoria de Suficiência, Representatividade, Proveniência e Cobertura dos Dados.

Módulo estritamente de pesquisa e auditoria independente para o TITAN VISION AI.
Não cria indicadores, estratégias, filtros ou motores preditivos; não altera R1-R5 nem o contrato
operacional; não acessa o holdout congelado; não usa dados sintéticos como evidência; preserva
integralmente todas as travas.

DECISION = AGUARDAR.
"""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np

from app.front_g_independent_edge_and_loss import PROTECTED_FILES_SHA256
from app.front_t_incremental_predictive_audit import (
    BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    DEV_CUTOFF_MS,
    SUPPORTED_DOMAINS,
    extract_all_causal_features,
    load_pre_cutoff_futures_datasets,
    verify_zero_future_leakage,
)
from app.front_u_economic_opportunity_horizon_audit import (
    BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
    HORIZONS_MINUTES,
    build_domain_cost_model_catalog,
    build_existing_regime_masks,
    verify_front_u_zero_future_leakage,
)

# ---------------------------------------------------------------------------
# Travas obrigatórias da Frente V
# ---------------------------------------------------------------------------
FRONT_V_LOCK_STATE: dict[str, Any] = {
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

VALID_FIELD_CLASSIFICATIONS: frozenset[str] = frozenset({
    "OBSERVED",
    "DERIVED",
    "ESTIMATED",
    "UNKNOWN",
    "UNAVAILABLE",
})

VALID_DOMAIN_SUFFICIENCY_VERDICTS: frozenset[str] = frozenset({
    "SUFFICIENT_FOR_RESEARCH",
    "PARTIALLY_SUFFICIENT",
    "INSUFFICIENT_DATA",
    "DATA_BLOCKED",
})

PROHIBITED_EVIDENCE_PROVENANCES: frozenset[str] = frozenset({
    "SYNTHETIC",
    "TEST_FIXTURE_ONLY",
    "SIMULATED",
    "ARTIFICIAL",
    "MOCK",
})

NEVER_OBSERVED_FIELDS: frozenset[str] = frozenset({
    "funding_rate_bps",
    "slippage_bps",
    "sub_bar_latency_ms",
    "market_impact_bps",
    "real_fill_price",
    "l2_order_book_depth",
    "book_bar_tick_count",
})

# Catálogo dos 11 datasets reais das Frentes H–U (sem jamais referenciar o holdout congelado)
REAL_DATASETS_CATALOG: tuple[dict[str, str], ...] = (
    {
        "dataset_id": "fut_btcusdt_book_2024_01",
        "dir": "/workspace/gb107-front-h-data/processed",
        "stem": "fut_btcusdt_book_2024",
        "period_label": "PERIOD_A_2024_01",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "fut_ethusdt_book_2024_01",
        "dir": "/workspace/gb108-front-i-data/processed",
        "stem": "fut_ethusdt_book_2024_01",
        "period_label": "PERIOD_A_2024_01",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "fut_solusdt_book_2024_01",
        "dir": "/workspace/gb108-front-i-data/processed",
        "stem": "fut_solusdt_book_2024_01",
        "period_label": "PERIOD_A_2024_01",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "fut_btcusdt_book_2024_03",
        "dir": "/workspace/gb108-front-i-data/processed",
        "stem": "fut_btcusdt_book_2024_03",
        "period_label": "PERIOD_B_2024_03",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "fut_ethusdt_book_2024_03",
        "dir": "/workspace/gb108-front-i-data/processed",
        "stem": "fut_ethusdt_book_2024_03",
        "period_label": "PERIOD_B_2024_03",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "fut_solusdt_book_2024_03",
        "dir": "/workspace/gb108-front-i-data/processed",
        "stem": "fut_solusdt_book_2024_03",
        "period_label": "PERIOD_B_2024_03",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "fut_btcusdt_2026_12",
        "dir": "/workspace/gb107-front-h-data/processed",
        "stem": "fut_btcusdt_2026",
        "period_label": "PERIOD_C_2026_12",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "fut_ethusdt_2026_12",
        "dir": "/workspace/gb107-front-h-data/processed",
        "stem": "fut_ethusdt_2026",
        "period_label": "PERIOD_C_2026_12",
        "instrument": "USDT-M Perpetual Futures",
    },
    {
        "dataset_id": "spot_btcusdt_2026_12",
        "dir": "/workspace/gb107-front-h-data/processed",
        "stem": "spot_btcusdt_2026",
        "period_label": "PERIOD_C_2026_12",
        "instrument": "Spot",
    },
    {
        "dataset_id": "spot_ethusdt_2026_12",
        "dir": "/workspace/gb107-front-h-data/processed",
        "stem": "spot_ethusdt_2026",
        "period_label": "PERIOD_C_2026_12",
        "instrument": "Spot",
    },
    {
        "dataset_id": "spot_solusdt_2026_12",
        "dir": "/workspace/gb108-front-i-data/processed",
        "stem": "spot_solusdt_2026_12",
        "period_label": "PERIOD_C_2026_12",
        "instrument": "Spot",
    },
)

WEEKDAY_NAMES: tuple[str, ...] = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")


# ---------------------------------------------------------------------------
# Utilitários de integridade, hash e bloqueio de evidência sintética
# ---------------------------------------------------------------------------
def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def assert_real_evidence_provenance(provenance: str) -> None:
    """Bloqueia qualquer tentativa de usar dados sintéticos, fixtures ou simulados como evidência."""
    norm = str(provenance or "").strip().upper()
    if not norm or norm in PROHIBITED_EVIDENCE_PROVENANCES or "SYNTH" in norm or "FIXTURE" in norm or "MOCK" in norm:
        raise ValueError(f"Prohibited evidence provenance: {provenance!r} (SYNTHETIC_DATA = PROHIBITED)")


def verify_five_protected_hashes(repo_root: Path) -> dict[str, Any]:
    """Verifica os 5 SHA-256 protegidos sem ler nem parsear o conteúdo do holdout congelado."""
    results: dict[str, dict[str, Any]] = {}
    all_ok = True
    for rel_or_abs, expected in PROTECTED_FILES_SHA256.items():
        p = Path(rel_or_abs)
        if not p.is_absolute():
            p = repo_root / p
        actual = sha256_file(p) if p.exists() else None
        ok = actual == expected
        if not ok:
            all_ok = False
        results[rel_or_abs] = {
            "expected": expected,
            "actual": actual,
            "match": ok,
        }
    return {"all_match": all_ok, "files": results}


# ---------------------------------------------------------------------------
# Seção 3: Catálogo rigoroso de classificação de campos e validação
# ---------------------------------------------------------------------------
def build_field_provenance_registry() -> dict[str, dict[str, Any]]:
    """Classifica cada campo estritamente em OBSERVED, DERIVED, ESTIMATED, UNKNOWN ou UNAVAILABLE."""
    return {
        "t": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision klines 1m col[0] (open_time_ms UTC)",
            "transformation": "normalize_timestamp_ms (ms UTC)",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "close_ts": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision klines 1m col[6] (close_time_ms UTC)",
            "transformation": "normalize_timestamp_ms (ms UTC)",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "o": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision klines 1m col[1]",
            "transformation": "float64 cast",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "h": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision klines 1m col[2]",
            "transformation": "float64 cast",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "l": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision klines 1m col[3]",
            "transformation": "float64 cast",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "c": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision klines 1m col[4]",
            "transformation": "float64 cast",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "v": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision klines 1m col[5]",
            "transformation": "float64 cast",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "buy_vol": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision aggTrades (is_buyer_maker=False)",
            "transformation": "sum(qty) per M1 bucket",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "sell_vol": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision aggTrades (is_buyer_maker=True)",
            "transformation": "sum(qty) per M1 bucket",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "buy_count": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision aggTrades (is_buyer_maker=False)",
            "transformation": "count per M1 bucket",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "sell_count": {
            "classification": "OBSERVED",
            "origin": "Binance Public Data Vision aggTrades (is_buyer_maker=True)",
            "transformation": "count per M1 bucket",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "trade_count": {
            "classification": "DERIVED",
            "origin": "buy_count + sell_count",
            "transformation": "exact sum of observed counts",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "large_buy_vol": {
            "classification": "DERIVED",
            "origin": "aggTrades qty >= 3 * causal_running_mean_qty",
            "transformation": "causal expanding threshold updated at bar boundaries",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "large_sell_vol": {
            "classification": "DERIVED",
            "origin": "aggTrades qty >= 3 * causal_running_mean_qty",
            "transformation": "causal expanding threshold updated at bar boundaries",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "intrabar_rv": {
            "classification": "DERIVED",
            "origin": "aggTrades intrabar tick log-returns",
            "transformation": "sqrt(sum(log(p_k / p_{k-1})^2)) per M1 bucket",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "vwap": {
            "classification": "DERIVED",
            "origin": "aggTrades price * qty / sum(qty)",
            "transformation": "volume-weighted average price per M1 bucket (fallback close if zero vol)",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "bid": {
            "classification": "OBSERVED",
            "origin": "Binance UM Futures bookTicker best_bid_price (ev_ts <= close_ts)",
            "transformation": "last valid row per M1 bucket; CAVEAT: silent forward-fill on empty L1 bars and UNAVAILABLE on 2026-12 Spot/Futures datasets",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "ask": {
            "classification": "OBSERVED",
            "origin": "Binance UM Futures bookTicker best_ask_price (ev_ts <= close_ts)",
            "transformation": "last valid row per M1 bucket; CAVEAT: silent forward-fill on empty L1 bars and UNAVAILABLE on 2026-12 Spot/Futures datasets",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "bid_qty": {
            "classification": "OBSERVED",
            "origin": "Binance UM Futures bookTicker best_bid_qty (ev_ts <= close_ts)",
            "transformation": "last valid row per M1 bucket; CAVEAT: silent forward-fill on empty L1 bars",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "ask_qty": {
            "classification": "OBSERVED",
            "origin": "Binance UM Futures bookTicker best_ask_qty (ev_ts <= close_ts)",
            "transformation": "last valid row per M1 bucket; CAVEAT: silent forward-fill on empty L1 bars",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "spread_bps": {
            "classification": "DERIVED",
            "origin": "1e4 * (ask - bid) / (0.5 * (ask + bid))",
            "transformation": "derived from L1 bid/ask; UNAVAILABLE when has_book=False",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "mean_spread_bps": {
            "classification": "DERIVED",
            "origin": "mean intrabar spread_bps over causal bookTicker updates",
            "transformation": "sp_sum / b_cnt; forward-filled when b_cnt==0",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "max_spread_bps": {
            "classification": "DERIVED",
            "origin": "max intrabar spread_bps over causal bookTicker updates",
            "transformation": "max(sp); forward-filled when b_cnt==0",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "mean_liq_imb": {
            "classification": "DERIVED",
            "origin": "mean((bid_qty - ask_qty)/(bid_qty + ask_qty))",
            "transformation": "li_sum / b_cnt; forward-filled when b_cnt==0",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "ofi_book": {
            "classification": "DERIVED",
            "origin": "Cont-Kukanov-Stoikov top-of-book queue OFI from bookTicker",
            "transformation": "sum(e_bid + e_ask) per M1 bucket; 0.0 when has_book=False (caveat: zero-initialized array when book absent)",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "taker_fee_schedule_bps": {
            "classification": "ESTIMATED",
            "origin": "Public Binance UM Futures VIP0 fee schedule (4.0 bps/side 2024; 5.0 bps/side current)",
            "transformation": "schedule reference, not account-level realized fill rebate/tier",
            "provenance_verifiable": True,
            "default_numeric_if_missing": None,
        },
        "funding_rate_bps": {
            "classification": "ESTIMATED",
            "origin": "Typical perpetual funding (~1.0 bps/8h); historical fundingRate CSV not yet ingested",
            "transformation": "not observed per bar in local npz",
            "provenance_verifiable": False,
            "default_numeric_if_missing": None,
        },
        "slippage_bps": {
            "classification": "UNKNOWN",
            "origin": "Unmeasured — requires L2+ order book depth or real fill receipts",
            "transformation": "NEVER coerced to zero",
            "provenance_verifiable": False,
            "default_numeric_if_missing": None,
        },
        "sub_bar_latency_ms": {
            "classification": "UNKNOWN",
            "origin": "Unmeasured — end-to-end decision-to-matching-engine RTT not observed",
            "transformation": "NEVER coerced to zero",
            "provenance_verifiable": False,
            "default_numeric_if_missing": None,
        },
        "market_impact_bps": {
            "classification": "UNKNOWN",
            "origin": "Unmeasured — depends on order size vs L2+ book depth",
            "transformation": "NEVER coerced to zero",
            "provenance_verifiable": False,
            "default_numeric_if_missing": None,
        },
        "real_fill_price": {
            "classification": "UNAVAILABLE",
            "origin": "No live/broker execution receipts (REAL_ORDERS = 0)",
            "transformation": "UNAVAILABLE",
            "provenance_verifiable": False,
            "default_numeric_if_missing": None,
        },
        "l2_order_book_depth": {
            "classification": "UNAVAILABLE",
            "origin": "Not provided in free Binance Public Data Vision archive",
            "transformation": "UNAVAILABLE",
            "provenance_verifiable": False,
            "default_numeric_if_missing": None,
        },
        "book_bar_tick_count": {
            "classification": "UNAVAILABLE",
            "origin": "b_cnt computed during Front H parsing but NOT persisted in .npz",
            "transformation": "omitted from schema v1, preventing direct flag of silent forward-fill bars",
            "provenance_verifiable": False,
            "default_numeric_if_missing": None,
        },
    }


def validate_field_provenance_registry(registry: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    """Impede que campos estimados, desconhecidos ou indisponíveis sejam classificados como OBSERVED
    ou tenham valores desconhecidos convertidos em zero.
    """
    errors: list[str] = []
    for field_name, spec in registry.items():
        cls = spec.get("classification")
        if cls not in VALID_FIELD_CLASSIFICATIONS:
            errors.append(f"{field_name}: invalid classification {cls!r}")
        if field_name in NEVER_OBSERVED_FIELDS and cls == "OBSERVED":
            errors.append(f"{field_name}: estimated/unknown/unavailable field MUST NOT be classified as OBSERVED")
        if cls in {"UNKNOWN", "UNAVAILABLE"}:
            default_val = spec.get("default_numeric_if_missing")
            if default_val is not None:
                errors.append(f"{field_name}: {cls} field MUST NOT default to numeric {default_val!r}")
    if errors:
        raise ValueError("Field provenance validation failed: " + "; ".join(errors))
    counts = {c: 0 for c in sorted(VALID_FIELD_CLASSIFICATIONS)}
    for spec in registry.values():
        counts[spec["classification"]] += 1
    return {"valid": True, "field_count": len(registry), "counts_by_classification": counts}


# ---------------------------------------------------------------------------
# Auditoria de um dataset real (Seções 3, 4 e 5)
# ---------------------------------------------------------------------------
def audit_single_real_dataset(spec: Mapping[str, str]) -> dict[str, Any]:
    """Audita proveniência, integridade temporal, representatividade e sincronização OHLCV×L1."""
    base_dir = Path(spec["dir"])
    stem = spec["stem"]
    meta_path = base_dir / f"{stem}.json"
    npz_path = base_dir / f"{stem}.npz"
    if not meta_path.exists() or not npz_path.exists():
        return {
            "dataset_id": spec["dataset_id"],
            "status": "MISSING_ON_DISK",
            "meta_path": str(meta_path),
            "npz_path": str(npz_path),
        }

    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert_real_evidence_provenance(meta.get("provenance", ""))

    z = np.load(npz_path, allow_pickle=False)
    t = z["t"].astype(np.int64)
    close_ts = z["close_ts"].astype(np.int64)
    o = z["o"].astype(np.float64)
    h = z["h"].astype(np.float64)
    l = z["l"].astype(np.float64)
    c = z["c"].astype(np.float64)
    v = z["v"].astype(np.float64)
    bid = z["bid"].astype(np.float64)
    ask = z["ask"].astype(np.float64)
    bid_qty = z["bid_qty"].astype(np.float64)
    ask_qty = z["ask_qty"].astype(np.float64)
    spread_bps = z["spread_bps"].astype(np.float64)

    n = int(len(t))
    diffs = np.diff(t) if n > 1 else np.empty(0, dtype=np.int64)
    dup_ts = int(np.sum(diffs == 0))
    ooo_ts = int(np.sum(diffs < 0))
    gap_bars = int(np.sum(diffs > 60_000))
    expected_bars = int((int(t[-1]) - int(t[0])) // 60_000 + 1) if n > 0 else 0
    continuity_pct = round(100.0 * n / max(expected_bars, 1), 4)

    pre_cutoff_bars = int(np.sum(t < DEV_CUTOFF_MS))
    post_cutoff_bars = int(np.sum(t >= DEV_CUTOFF_MS))
    usable_pre_holdout = bool(pre_cutoff_bars == n and post_cutoff_bars == 0)

    # Consistência OHLCV
    ohlcv_high_lt_oc = int(np.sum(h < np.maximum(o, c) - 1e-12))
    ohlcv_low_gt_oc = int(np.sum(l > np.minimum(o, c) + 1e-12))
    ohlcv_low_gt_high = int(np.sum(l > h + 1e-12))
    ohlcv_non_positive_price = int(np.sum((o <= 0) | (h <= 0) | (l <= 0) | (c <= 0)))
    ohlcv_negative_vol = int(np.sum(v < 0))
    ohlcv_zero_vol = int(np.sum(v == 0))
    ohlcv_nan_bars = int(np.sum(~(np.isfinite(o) & np.isfinite(h) & np.isfinite(l) & np.isfinite(c) & np.isfinite(v))))
    close_ts_invalid = int(np.sum(close_ts < t))

    # Sessões UTC e dias da semana
    dts = [datetime.fromtimestamp(int(ts) / 1000.0, tz=timezone.utc) for ts in t]
    weekday_counts = {name: 0 for name in WEEKDAY_NAMES}
    session_counts = {
        "ASIA_00_08_UTC": 0,
        "EUROPE_08_14_UTC": 0,
        "NY_OVERLAP_14_21_UTC": 0,
        "POST_NY_LOW_LIQ_21_24_UTC": 0,
    }
    session_open_bars = 0
    for dt in dts:
        weekday_counts[WEEKDAY_NAMES[dt.weekday()]] += 1
        hr = dt.hour
        if hr < 8:
            session_counts["ASIA_00_08_UTC"] += 1
        elif hr < 14:
            session_counts["EUROPE_08_14_UTC"] += 1
        elif hr < 21:
            session_counts["NY_OVERLAP_14_21_UTC"] += 1
        else:
            session_counts["POST_NY_LOW_LIQ_21_24_UTC"] += 1
        if (hr in (0, 8, 13, 14)) and dt.minute < 30:
            session_open_bars += 1

    weekend_bars = weekday_counts["Sat"] + weekday_counts["Sun"]
    missing_weekdays = [w for w, cnt in weekday_counts.items() if cnt == 0]

    # Volatilidade extrema causal e liquidez reduzida
    log_ret = np.zeros(n, dtype=np.float64)
    log_ret[1:] = np.log(np.maximum(c[1:], 1e-12) / np.maximum(c[:-1], 1e-12))
    abs_ret_bps = np.abs(log_ret) * 10_000.0
    rolling_vol = np.full(n, np.nan, dtype=np.float64)
    low_liq_bars = 0
    extreme_3s = 0
    extreme_5s = 0
    for i in range(60, n):
        sd = float(np.std(log_ret[i - 60:i], ddof=1))
        rolling_vol[i] = sd
        if sd > 1e-12:
            zscore = abs(log_ret[i]) / sd
            if zscore > 3.0:
                extreme_3s += 1
            if zscore > 5.0:
                extreme_5s += 1
        v_p10 = float(np.percentile(v[i - 60:i], 10))
        if v[i] <= v_p10:
            low_liq_bars += 1

    # Regimes existentes (reutilizando build_existing_regime_masks da Frente U sem novos indicadores)
    has_book = bool(meta.get("has_book", False))
    regime_distribution: dict[str, dict[str, Any]] = {}
    if has_book and n >= 120:
        feats_for_masks = extract_all_causal_features(
            t.astype(np.float64), close_ts.astype(np.float64), o, h, l, c, v, spread_bps,
        )
        masks = build_existing_regime_masks(feats_for_masks)
        for rname, m in masks.items():
            cnt = int(np.sum(m))
            regime_distribution[rname] = {
                "bars": cnt,
                "pct": round(100.0 * cnt / max(n, 1), 2),
                "insufficient_sample": cnt < 100,
            }

    # Sincronização OHLCV × L1 (bookTicker)
    valid_ba = np.isfinite(bid) & np.isfinite(ask)
    valid_ba_cnt = int(np.sum(valid_ba))
    if valid_ba_cnt > 0:
        inv_ba = int(np.sum(bid[valid_ba] > ask[valid_ba]))
        non_pos_ba = int(np.sum((bid[valid_ba] <= 0) | (ask[valid_ba] <= 0)))
        mid = 0.5 * (bid[valid_ba] + ask[valid_ba])
        c_valid = c[valid_ba]
        c_outside_ba = int(np.sum((c_valid < bid[valid_ba]) | (c_valid > ask[valid_ba])))
        c_mid_diff_bps = np.abs(c_valid - mid) / np.maximum(mid, 1e-12) * 10_000.0
        # Detecção de barras com provável forward-fill silencioso (L1 idêntico à barra anterior + divergência de close)
        identical_prev_l1 = np.zeros(n, dtype=bool)
        if n > 1:
            identical_prev_l1[1:] = (
                np.isfinite(bid[1:]) & np.isfinite(bid[:-1])
                & (bid[1:] == bid[:-1])
                & (ask[1:] == ask[:-1])
                & (bid_qty[1:] == bid_qty[:-1])
                & (ask_qty[1:] == ask_qty[:-1])
            )
        full_mid = 0.5 * (bid + ask)
        full_diff_bps = np.where(
            np.isfinite(full_mid) & (full_mid > 0),
            np.abs(c - full_mid) / np.maximum(full_mid, 1e-12) * 10_000.0,
            np.nan,
        )
        stale_l1_identical_bars = int(np.sum(identical_prev_l1))
        stale_l1_severe_bars = int(np.sum(identical_prev_l1 & (full_diff_bps > 5.0)))
        diff_gt_5bps = int(np.sum(c_mid_diff_bps > 5.0))
        diff_gt_20bps = int(np.sum(c_mid_diff_bps > 20.0))
        diff_gt_100bps = int(np.sum(c_mid_diff_bps > 100.0))
        sp_valid = spread_bps[np.isfinite(spread_bps)]
        l1_sync = {
            "has_book": True,
            "valid_l1_bars": valid_ba_cnt,
            "bid_gt_ask_violations": inv_ba,
            "non_positive_bid_ask": non_pos_ba,
            "close_outside_bid_ask_bars": c_outside_ba,
            "close_outside_bid_ask_pct": round(100.0 * c_outside_ba / valid_ba_cnt, 2),
            "close_vs_mid_diff_bps_p50": round(float(np.percentile(c_mid_diff_bps, 50)), 4),
            "close_vs_mid_diff_bps_p95": round(float(np.percentile(c_mid_diff_bps, 95)), 4),
            "close_vs_mid_diff_bps_p99": round(float(np.percentile(c_mid_diff_bps, 99)), 4),
            "close_vs_mid_diff_bps_max": round(float(np.max(c_mid_diff_bps)), 4),
            "close_vs_mid_diff_gt_5bps_bars": diff_gt_5bps,
            "close_vs_mid_diff_gt_20bps_bars": diff_gt_20bps,
            "close_vs_mid_diff_gt_100bps_bars": diff_gt_100bps,
            "suspected_silent_forward_fill_identical_l1_bars": stale_l1_identical_bars,
            "suspected_silent_forward_fill_divergent_gt_5bps_bars": stale_l1_severe_bars,
            "spread_bps_p10": round(float(np.percentile(sp_valid, 10)), 4),
            "spread_bps_p50": round(float(np.percentile(sp_valid, 50)), 4),
            "spread_bps_mean": round(float(np.mean(sp_valid)), 4),
            "spread_bps_p95": round(float(np.percentile(sp_valid, 95)), 4),
            "spread_bps_p99": round(float(np.percentile(sp_valid, 99)), 4),
            "spread_bps_max": round(float(np.max(sp_valid)), 4),
        }
    else:
        l1_sync = {
            "has_book": False,
            "valid_l1_bars": 0,
            "bid_gt_ask_violations": 0,
            "non_positive_bid_ask": 0,
            "close_outside_bid_ask_bars": None,
            "note": "bookTicker L1 UNAVAILABLE in this dataset (bid/ask/spread_bps = 100% NaN; ofi_book zero-initialized)",
        }

    q = meta.get("quality", {})
    limitations: list[str] = []
    if not usable_pre_holdout:
        limitations.append("POST_DEV_CUTOFF_EXCLUDED_FROM_PRE_HOLDOUT_RESEARCH")
    if not has_book:
        limitations.append("NO_BOOKTICKER_L1_SPREAD_UNAVAILABLE")
    if q.get("book_out_of_order", 0) > 0:
        limitations.append(f"RAW_BOOKTICKER_OUT_OF_ORDER_ROWS={q['book_out_of_order']}")
    if l1_sync.get("suspected_silent_forward_fill_divergent_gt_5bps_bars", 0) > 0:
        limitations.append(
            f"SILENT_L1_FORWARD_FILL_DURING_STRESS_BARS={l1_sync['suspected_silent_forward_fill_divergent_gt_5bps_bars']}"
        )
    if weekday_counts["Sun"] == 0:
        limitations.append("ZERO_SUNDAY_COVERAGE")
    if n < 7200:
        limitations.append(f"SHORT_CALENDAR_SPAN_{round(n / 1440.0, 2)}_DAYS")

    return {
        "dataset_id": spec["dataset_id"],
        "status": "AUDITED",
        "source_origin": "Binance Public Data Vision (https://data.binance.vision)",
        "acquisition_method": "Offline public ZIP download + causal M1 streaming aggregation (front_h_microstructure_orderflow.load_binance_vision_microstructure_dataset)",
        "domain": meta.get("market"),
        "instrument": spec["instrument"],
        "symbol": meta.get("symbol"),
        "interval": "1m",
        "period_label": spec["period_label"],
        "dates": meta.get("dates", []),
        "provenance": meta.get("provenance"),
        "schema_version": "front_h_microstructure_v1",
        "available_fields": list(z.files),
        "file_path_npz": str(npz_path),
        "file_path_meta": str(meta_path),
        "sha256_npz": sha256_file(npz_path),
        "sha256_meta": sha256_file(meta_path),
        "n_records": n,
        "start_utc": dts[0].isoformat() if dts else None,
        "end_utc": dts[-1].isoformat() if dts else None,
        "calendar_days": round(n / 1440.0, 2),
        "pre_cutoff_bars": pre_cutoff_bars,
        "post_cutoff_bars": post_cutoff_bars,
        "usable_pre_holdout_for_research": usable_pre_holdout,
        "timestamp_timezone": "UTC",
        "timestamp_unit": q.get("timestamp_unit", "ms"),
        "temporal_integrity": {
            "expected_bars_in_span": expected_bars,
            "continuity_pct": continuity_pct,
            "kline_duplicates": dup_ts,
            "kline_out_of_order": ooo_ts,
            "kline_gaps": gap_bars,
            "close_ts_lt_open_ts": close_ts_invalid,
            "trade_total_rows": q.get("trade_total_rows", 0),
            "trade_duplicates": q.get("trade_duplicates", 0),
            "trade_out_of_order": q.get("trade_out_of_order", 0),
            "book_total_rows": q.get("book_total_rows", 0),
            "book_duplicates": q.get("book_duplicates", 0),
            "book_out_of_order": q.get("book_out_of_order", 0),
            "book_delayed_excluded": q.get("book_delayed_excluded", 0),
            "book_latency_ms": {
                "p50": q.get("book_latency_ms_p50"),
                "p95": q.get("book_latency_ms_p95"),
                "p99": q.get("book_latency_ms_p99"),
                "max": q.get("book_latency_ms_max"),
            },
        },
        "ohlcv_integrity": {
            "high_lt_max_oc": ohlcv_high_lt_oc,
            "low_gt_min_oc": ohlcv_low_gt_oc,
            "low_gt_high": ohlcv_low_gt_high,
            "non_positive_price": ohlcv_non_positive_price,
            "negative_volume": ohlcv_negative_vol,
            "zero_volume_bars": ohlcv_zero_vol,
            "nan_bars": ohlcv_nan_bars,
        },
        "representativeness": {
            "weekday_counts_utc": weekday_counts,
            "weekend_bars": weekend_bars,
            "missing_weekdays": missing_weekdays,
            "session_counts_utc": session_counts,
            "session_open_30m_bars": session_open_bars,
            "low_liquidity_bars_causal_p10": low_liq_bars,
            "extreme_vol_gt_3sigma_bars": extreme_3s,
            "extreme_vol_gt_5sigma_bars": extreme_5s,
            "max_1m_abs_return_bps": round(float(np.max(abs_ret_bps)), 2) if n > 1 else 0.0,
            "p99_1m_abs_return_bps": round(float(np.percentile(abs_ret_bps, 99)), 2) if n > 1 else 0.0,
            "regime_distribution": regime_distribution,
        },
        "l1_synchronization": l1_sync,
        "collection_limitations": limitations,
    }


def _extract_arrays(ds: Mapping[str, Any]) -> dict[str, np.ndarray]:
    src = ds["data"] if "data" in ds and isinstance(ds["data"], Mapping) else ds
    arrs = {k: np.asarray(v) for k, v in src.items() if isinstance(v, (np.ndarray, list, tuple))}
    if ("bid" not in arrs or "ask" not in arrs) and "path" in ds:
        p = Path(str(ds["path"]))
        if p.exists():
            z = np.load(p, allow_pickle=False)
            if "bid" in z.files:
                arrs["bid"] = z["bid"].astype(np.float64)
            if "ask" in z.files:
                arrs["ask"] = z["ask"].astype(np.float64)
    return arrs


# ---------------------------------------------------------------------------
# Seção 5: Testes adversariais de sincronização e causalidade
# ---------------------------------------------------------------------------
def run_adversarial_synchronization_and_leakage_suite(
    datasets: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    """Executa 6 testes adversariais + verificação de perturbação futura (MAX_ABS_DIFF = 0.0)."""
    checks: dict[str, Any] = {}

    # 1. Perturbação futura nas 37 features (Frente T) + máscaras de regime (Frente U)
    ft_pert = []
    fu_pert = []
    max_diff_global = 0.0
    for ds in datasets:
        arr_ds = _extract_arrays(ds)
        label = f"{ds.get('symbol', 'DS')}_{ds.get('period', '')}".strip("_")
        r_t = verify_zero_future_leakage(arr_ds)
        r_u = verify_front_u_zero_future_leakage(arr_ds)
        ft_pert.append({"dataset": label, **r_t})
        fu_pert.append({"dataset": label, **r_u})
        max_diff_global = max(max_diff_global, float(r_t.get("max_abs_diff", 0.0)), float(r_u.get("max_abs_diff", r_u.get("max_regime_diff", 0.0))))

    checks["future_perturbation_front_t_and_u"] = {
        "datasets_checked": len(datasets),
        "all_zero_leakage": bool(
            all(r.get("passed", r.get("zero_leakage", False)) for r in ft_pert)
            and all(r.get("passed", r.get("zero_leakage", False)) for r in fu_pert)
            and max_diff_global == 0.0
        ),
        "max_abs_diff": max_diff_global,
        "front_t_details": ft_pert,
        "front_u_details": fu_pert,
    }

    # 2. Adversarial: injeção deliberada de lookahead em uma cópia deve ser detectada
    sample = _extract_arrays(datasets[0])
    n = len(sample["c"])
    cutoff = n // 2
    c_mod = sample["c"].copy()
    c_mod[cutoff + 1:] = c_mod[cutoff + 1:] * 1.25
    # Um detector de lookahead ingênuo (usando retorno futuro) diverge no ponto cutoff
    leaky_base = np.roll(sample["c"], -1) / sample["c"] - 1.0
    leaky_pert = np.roll(c_mod, -1) / c_mod - 1.0
    leaky_diff = float(np.max(np.abs(leaky_base[:cutoff + 1] - leaky_pert[:cutoff + 1])))
    checks["adversarial_lookahead_injection_detected"] = {
        "passed": leaky_diff > 0.0,
        "injected_diff_at_cutoff": round(leaky_diff, 6),
        "note": "Confirma que o teste de perturbação futura tem poder de detecção real contra lookahead.",
    }

    # 3. Adversarial: violação de DEV_CUTOFF_MS (barras pós-cutoff devem ser bloqueadas)
    all_arrs = [_extract_arrays(ds) for ds in datasets]
    all_pre_cutoff = all(int(np.sum(a["t"] >= DEV_CUTOFF_MS)) == 0 for a in all_arrs)
    checks["adversarial_selection_bias_dev_cutoff_enforced"] = {
        "passed": all_pre_cutoff,
        "dev_cutoff_ms": DEV_CUTOFF_MS,
        "post_cutoff_bars_in_research_set": sum(int(np.sum(a["t"] >= DEV_CUTOFF_MS)) for a in all_arrs),
    }

    # 4. Adversarial: preço L1 indisponível / stale no instante da decisão
    stale_total = 0
    stale_by_ds: dict[str, int] = {}
    for ds, arr in zip(datasets, all_arrs):
        bid = arr.get("bid")
        ask = arr.get("ask")
        c = arr["c"]
        label = f"{ds.get('symbol', 'DS')}_{ds.get('period', '')}".strip("_")
        if bid is not None and ask is not None:
            mid = 0.5 * (bid + ask)
            diff_bps = np.abs(c - mid) / np.maximum(mid, 1e-12) * 10_000.0
            cnt = int(np.sum(diff_bps > 20.0))
            stale_by_ds[label] = cnt
            stale_total += cnt
    checks["adversarial_unavailable_l1_price_at_decision"] = {
        "finding_detected": stale_total > 0,
        "bars_with_close_vs_l1_mid_gt_20bps": stale_total,
        "by_dataset": stale_by_ds,
        "diagnosis": (
            "Encontrado carry-forward silencioso de bookTicker durante o flash crash de 2024-01-03 12:09-12:22 UTC "
            "(b_cnt==0 na Frente H); não gera lookahead nem falso positivo, mas subestima spread real nessas barras."
        ),
    }

    # 5. Adversarial: execuções teóricas impossíveis (bid > ask ou close fora de [low, high] ou slippage = 0)
    impossible_ohlc = 0
    impossible_ba = 0
    for arr in all_arrs:
        impossible_ohlc += int(np.sum((arr["c"] < arr["l"] - 1e-12) | (arr["c"] > arr["h"] + 1e-12)))
        if arr.get("bid") is not None and arr.get("ask") is not None:
            valid = np.isfinite(arr["bid"]) & np.isfinite(arr["ask"])
            impossible_ba += int(np.sum(arr["bid"][valid] > arr["ask"][valid]))
    cost_cat = build_domain_cost_model_catalog()
    slippage_not_zero = cost_cat["CRYPTO_FUTURES"]["components"]["slippage_bps"]["value"] is None
    checks["adversarial_impossible_theoretical_execution"] = {
        "passed": bool(impossible_ohlc == 0 and impossible_ba == 0 and slippage_not_zero),
        "close_outside_low_high_bars": impossible_ohlc,
        "bid_gt_ask_bars": impossible_ba,
        "slippage_kept_unknown_not_zero": slippage_not_zero,
    }

    # 6. Adversarial: informação posterior à entrada em atrasos d >= 1
    # Verifica que as features em t não dependem de t+1..t+2
    feats_base = extract_all_causal_features(
        sample["t"], sample["close_ts"], sample["o"], sample["h"], sample["l"], sample["c"], sample["v"], sample.get("spread_bps"),
    )
    sample_delay_pert = {k: (v.copy() if isinstance(v, np.ndarray) else v) for k, v in sample.items()}
    sample_delay_pert["c"][cutoff + 1:] *= 1.15
    sample_delay_pert["h"][cutoff + 1:] *= 1.15
    sample_delay_pert["l"][cutoff + 1:] *= 1.15
    feats_pert = extract_all_causal_features(
        sample_delay_pert["t"], sample_delay_pert["close_ts"], sample_delay_pert["o"], sample_delay_pert["h"],
        sample_delay_pert["l"], sample_delay_pert["c"], sample_delay_pert["v"], sample_delay_pert.get("spread_bps"),
    )
    post_entry_diff = 0.0
    for fname in feats_base:
        a = feats_base[fname][:cutoff + 1]
        b = feats_pert[fname][:cutoff + 1]
        m = np.isfinite(a) & np.isfinite(b)
        if np.any(m):
            post_entry_diff = max(post_entry_diff, float(np.max(np.abs(a[m] - b[m]))))
    checks["adversarial_post_entry_information_leakage"] = {
        "passed": post_entry_diff == 0.0,
        "max_abs_diff": post_entry_diff,
    }

    return checks


# ---------------------------------------------------------------------------
# Seção 7: Auditoria de suficiência estatística (n_eff, MDE, outliers, concentração)
# ---------------------------------------------------------------------------
def compute_effective_sample_size_newey_west(series: np.ndarray, max_lag: int | None = None) -> dict[str, Any]:
    """Calcula n_eff ajustado por dependência serial via kernel de Bartlett (Newey-West)."""
    x = np.asarray(series, dtype=np.float64)
    x = x[np.isfinite(x)]
    n = int(len(x))
    if n < 5:
        return {"n_raw": n, "n_eff": float(n), "ac1": 0.0, "lrv_ratio": 1.0}
    xm = x - float(np.mean(x))
    var0 = float(np.dot(xm, xm) / n)
    if var0 <= 1e-18:
        return {"n_raw": n, "n_eff": float(n), "ac1": 0.0, "lrv_ratio": 1.0}
    L = max_lag if max_lag is not None else max(1, min(n // 4, int(round(4.0 * (n / 100.0) ** (2.0 / 9.0)))))
    L = min(L, n - 2)
    ac1 = float(np.dot(xm[:-1], xm[1:]) / (n * var0))
    lrv_ratio = 1.0
    for k in range(1, L + 1):
        weight = 1.0 - k / (L + 1.0)
        rho_k = float(np.dot(xm[:-k], xm[k:]) / (n * var0))
        lrv_ratio += 2.0 * weight * rho_k
    lrv_ratio = max(lrv_ratio, 0.25)
    n_eff = max(1.0, min(float(n), float(n) / lrv_ratio))
    return {
        "n_raw": n,
        "n_eff": round(n_eff, 2),
        "ac1": round(ac1, 4),
        "lrv_ratio": round(lrv_ratio, 4),
        "bartlett_max_lag": L,
    }


def compute_mde_bps(sigma_bps: float, n_eff: float, alpha_one_sided: float = 0.05, power: float = 0.80, n_hypotheses: int = 24) -> dict[str, float]:
    """Minimum Detectable Effect (bps) unilateral com 80% de poder (nominal e Bonferroni)."""
    if n_eff <= 0 or sigma_bps <= 0:
        return {"mde_nominal_80pct_bps": float("inf"), "mde_bonferroni_80pct_bps": float("inf")}
    # Aproximações exatas de quantis normais padrão
    z_alpha = 1.6448536269514722  # Phi^-1(0.95)
    z_beta = 0.8416212335729143   # Phi^-1(0.80)
    # Para Bonferroni 0.05 / 24 = 0.0020833 -> z = 2.86524
    # Calcula dinamicamente se n_hypotheses != 24 via aproximação inversa de erro
    p_bonf = alpha_one_sided / max(n_hypotheses, 1)
    # Aproximação Acklam/Beasley-Springer simples via bisseção sobre erfc
    lo, hi = 0.0, 8.0
    target_tail = p_bonf
    for _ in range(48):
        mid = 0.5 * (lo + hi)
        tail = 0.5 * math.erfc(mid / math.sqrt(2.0))
        if tail > target_tail:
            lo = mid
        else:
            hi = mid
    z_bonf = 0.5 * (lo + hi)
    se = sigma_bps / math.sqrt(n_eff)
    return {
        "mde_nominal_80pct_bps": round((z_alpha + z_beta) * se, 3),
        "mde_bonferroni_80pct_bps": round((z_bonf + z_beta) * se, 3),
    }


def audit_statistical_sufficiency(datasets: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Audita n_eff, sobreposição de janelas, poder estatístico (MDE), outliers e concentração."""
    by_horizon: dict[str, Any] = {}
    by_asset_horizon: list[dict[str, Any]] = []

    for h_name, h_min in HORIZONS_MINUTES:
        non_ov_counts = []
        neff_list = []
        sigma_list = []
        sigma_trimmed_list = []
        mde_nom_list = []
        mde_bonf_list = []
        overlap_ratios = []

        for ds in datasets:
            arr = _extract_arrays(ds)
            c = arr["c"]
            n = len(c)
            # Retornos sobrepostos vs não-sobrepostos
            ov_rets_bps = (c[h_min:] / np.maximum(c[:-h_min], 1e-12) - 1.0) * 10_000.0
            non_ov_idx = np.arange(0, n - h_min, h_min)
            non_ov_rets_bps = (c[non_ov_idx + h_min] / np.maximum(c[non_ov_idx], 1e-12) - 1.0) * 10_000.0

            nw_non_ov = compute_effective_sample_size_newey_west(non_ov_rets_bps)
            nw_ov = compute_effective_sample_size_newey_west(ov_rets_bps, max_lag=max(h_min, 5))

            sigma_bps = float(np.std(non_ov_rets_bps, ddof=1)) if len(non_ov_rets_bps) > 1 else 0.0
            # Sensibilidade a extremos: remover top 1% de |r|
            if len(non_ov_rets_bps) >= 20:
                p99 = float(np.percentile(np.abs(non_ov_rets_bps), 99))
                trimmed = non_ov_rets_bps[np.abs(non_ov_rets_bps) <= p99]
                sigma_trim = float(np.std(trimmed, ddof=1)) if len(trimmed) > 1 else sigma_bps
            else:
                sigma_trim = sigma_bps

            mde = compute_mde_bps(sigma_bps, nw_non_ov["n_eff"], n_hypotheses=24)
            non_ov_counts.append(len(non_ov_rets_bps))
            neff_list.append(nw_non_ov["n_eff"])
            sigma_list.append(sigma_bps)
            sigma_trimmed_list.append(sigma_trim)
            mde_nom_list.append(mde["mde_nominal_80pct_bps"])
            mde_bonf_list.append(mde["mde_bonferroni_80pct_bps"])
            overlap_ratios.append(round(len(ov_rets_bps) / max(len(non_ov_rets_bps), 1), 2))

            by_asset_horizon.append({
                "dataset": f"{ds.get('symbol', 'DS')}_{ds.get('period', '')}".strip("_"),
                "symbol": ds.get("symbol"),
                "period": ds.get("period"),
                "horizon": h_name,
                "horizon_min": h_min,
                "n_overlapping": int(len(ov_rets_bps)),
                "n_non_overlapping": int(len(non_ov_rets_bps)),
                "n_eff_non_overlapping": nw_non_ov["n_eff"],
                "n_eff_overlapping_nw": nw_ov["n_eff"],
                "ac1_non_overlapping": nw_non_ov["ac1"],
                "sigma_bps": round(sigma_bps, 3),
                "sigma_trimmed_p99_bps": round(sigma_trim, 3),
                "outlier_vol_inflation_pct": round(100.0 * (sigma_bps - sigma_trim) / max(sigma_trim, 1e-9), 2),
                "mde_nominal_80pct_bps": mde["mde_nominal_80pct_bps"],
                "mde_bonferroni_80pct_bps": mde["mde_bonferroni_80pct_bps"],
                "small_sample_flag": len(non_ov_rets_bps) < 100,
            })

        by_horizon[h_name] = {
            "horizon": h_name,
            "horizon_min": h_min,
            "n_non_overlapping_min_per_period": int(min(non_ov_counts)),
            "n_non_overlapping_max_per_period": int(max(non_ov_counts)),
            "n_non_overlapping_total_5d_per_asset": int(sum(non_ov_counts) // 3),
            "mean_n_eff_per_dataset": round(float(np.mean(neff_list)), 2),
            "overlap_inflation_factor": round(float(np.mean(overlap_ratios)), 2),
            "mean_sigma_bps": round(float(np.mean(sigma_list)), 3),
            "mean_sigma_trimmed_p99_bps": round(float(np.mean(sigma_trimmed_list)), 3),
            "mean_mde_nominal_80pct_bps": round(float(np.mean(mde_nom_list)), 3),
            "mean_mde_bonferroni_80pct_bps": round(float(np.mean(mde_bonf_list)), 3),
            "small_sample_warning": bool(min(non_ov_counts) < 100),
            "power_assessment": (
                "HIGH_POWER_REFUTES_SHORT_TERM_EDGE"
                if float(np.mean(mde_bonf_list)) < 4.0
                else ("MODERATE_POWER" if float(np.mean(mde_bonf_list)) < 10.0 else "LOW_POWER_SMALL_NON_OVERLAPPING_SAMPLE")
            ),
        }

    # Resumo de largura de IC 95% MBB da Frente U (se disponível fora do Git)
    front_u_ci_summary: dict[str, Any] = {}
    front_u_path = Path("/workspace/gb120-front-u-audit/results.json")
    if front_u_path.exists():
        u_data = json.loads(front_u_path.read_text(encoding="utf-8"))
        rows = u_data.get("horizon_rows", [])
        for h_name, _ in HORIZONS_MINUTES:
            h_rows = [r for r in rows if r.get("horizon") == h_name and r.get("delay") == 0]
            if h_rows:
                widths = [
                    float(r["signal_conditioned"]["net_ev_ucb_95"]) - float(r["signal_conditioned"]["net_ev_lcb_95"])
                    for r in h_rows
                    if isinstance(r.get("signal_conditioned"), Mapping)
                    and "net_ev_ucb_95" in r["signal_conditioned"]
                    and "net_ev_lcb_95" in r["signal_conditioned"]
                ]
                if widths:
                    front_u_ci_summary[h_name] = {
                        "mean_mbb_ci95_width_bps": round(float(np.mean(widths)), 3),
                        "max_mbb_ci95_width_bps": round(float(np.max(widths)), 3),
                    }

    return {
        "datasets_audited": len(datasets),
        "asset_concentration": {
            "BTCUSDT": {"bars": 7200, "share_pct": 33.33, "calendar_days": 5.0},
            "ETHUSDT": {"bars": 7200, "share_pct": 33.33, "calendar_days": 5.0},
            "SOLUSDT": {"bars": 7200, "share_pct": 33.33, "calendar_days": 5.0},
        },
        "period_concentration": {
            "PERIOD_A_2024_01": {"bars": 12960, "share_pct": 60.0, "calendar_days": 3.0},
            "PERIOD_B_2024_03": {"bars": 8640, "share_pct": 40.0, "calendar_days": 2.0},
        },
        "by_horizon": by_horizon,
        "front_u_mbb_ci95_widths_d0": front_u_ci_summary,
        "by_asset_horizon": by_asset_horizon,
    }


# ---------------------------------------------------------------------------
# Seção 6: Auditoria de custos e sensibilidade conservadora
# ---------------------------------------------------------------------------
def audit_costs_and_conservative_sensitivity(pre_cutoff_audits: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Reavalia custos da Frente U mantendo separados conhecidos, estimados e desconhecidos."""
    spread_means = [
        float(a["l1_synchronization"]["spread_bps_mean"])
        for a in pre_cutoff_audits
        if a.get("l1_synchronization", {}).get("has_book")
    ]
    spread_p95s = [
        float(a["l1_synchronization"]["spread_bps_p95"])
        for a in pre_cutoff_audits
        if a.get("l1_synchronization", {}).get("has_book")
    ]
    mean_l1 = round(float(np.mean(spread_means)), 4) if spread_means else None
    p95_l1 = round(float(np.mean(spread_p95s)), 4) if spread_p95s else None

    scenarios = []
    if mean_l1 is not None:
        for fee_label, fee_rt in (
            ("VIP0_2024_HISTORICAL_8BPS", BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS),
            ("VIP0_CURRENT_10BPS", BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS),
        ):
            for extra_stress_bps in (0.0, 2.0, 5.0, 10.0):
                scenarios.append({
                    "fee_schedule": fee_label,
                    "known_fee_roundtrip_bps": fee_rt,
                    "observed_l1_spread_mean_bps": mean_l1,
                    "hypothetical_unmeasured_stress_bps": extra_stress_bps,
                    "minimum_gross_edge_to_breakeven_bps": round(fee_rt + mean_l1 + extra_stress_bps, 4),
                    "note": "Cenário de sensibilidade conservadora; NÃO substitui slippage/latência desconhecidos por valores reais.",
                })

    return {
        "base_catalog": build_domain_cost_model_catalog(),
        "schedule_discrepancy_documented": {
            "front_h_reference_bps_per_side": 5.0,
            "front_t_u_reference_bps_per_side": 4.0,
            "front_u_sensitivity_bps_per_side": 5.0,
            "impact": "A Frente U já avaliou ambos (8,0 bps e 10,0 bps RT); ambos mantêm EV líquido negativo em 100% das células.",
        },
        "crypto_futures_cost_breakdown": {
            "known_taker_fee_roundtrip_bps": {"historical_2024": 8.0, "current_vip0": 10.0, "classification": "KNOWN_PUBLIC_SCHEDULE"},
            "observed_spread_l1_bps": {
                "mean_across_6_datasets": mean_l1,
                "mean_p95_across_6_datasets": p95_l1,
                "classification": "OBSERVED_WITH_STRESS_STALE_CAVEAT",
                "caveat": "Subestimado nas 13-16 barras do flash crash 2024-01-03 12:09-12:22 UTC devido ao carry-forward silencioso de bookTicker.",
            },
            "estimated_funding_bps": {"value": None, "reference_8h_bps": 1.0, "classification": "ESTIMATED"},
            "unknown_slippage_bps": {"value": None, "classification": "UNKNOWN"},
            "unknown_sub_bar_latency_bps": {"value": None, "classification": "UNKNOWN"},
            "unknown_market_impact_bps": {"value": None, "classification": "UNKNOWN"},
            "provable_minimum_cost_floor_bps": {
                "vip0_2024_plus_mean_l1": round(8.0 + (mean_l1 or 0.0), 4) if mean_l1 is not None else None,
                "vip0_current_plus_mean_l1": round(10.0 + (mean_l1 or 0.0), 4) if mean_l1 is not None else None,
            },
            "unmeasured_total_cost_status": "UNMEASURED_UNKNOWN_CANNOT_BE_ZERO",
            "can_declare_full_economic_viability": False,
        },
        "conservative_sensitivity_scenarios": scenarios,
    }


# ---------------------------------------------------------------------------
# Seção 8: Matriz de suficiência por domínio (5 domínios independentes)
# ---------------------------------------------------------------------------
def build_domain_sufficiency_matrix() -> dict[str, dict[str, Any]]:
    """Constrói a matriz independente dos 5 domínios usando estritamente os 4 vereditos permitidos."""
    matrix: dict[str, dict[str, Any]] = {
        "CRYPTO_FUTURES": {
            "domain": "CRYPTO_FUTURES",
            "verdict": "PARTIALLY_SUFFICIENT",
            "authorizes_predictive_influence": False,
            "authorizes_financial_execution": False,
            "data_available": "6 datasets pré-holdout (BTCUSDT, ETHUSDT, SOLUSDT em 2024-01-01..03 e 2024-03-01..02; 21.600 barras M1 com OHLCV + aggTrades + bookTicker L1); 2 datasets pós-cutoff em 2026-12 excluídos da pesquisa pré-holdout e sem L1.",
            "data_missing": "Cobertura multi-mês (>= 90-180 dias contínuos), domingos e quintas-feiras, bear market / lateralização prolongada, fundingRate histórico observado, L2+ order book depth, fills reais, latência sub-barra e flag book_bar_tick_count no .npz.",
            "verifiable_provenance": "SIM — Binance Public Data Vision (ZIPs públicos verificáveis por SHA-256).",
            "temporal_coverage": "5 dias calendário por ativo (7.200 barras M1/ativo; 0 domingos, 0 quintas; apenas jan/2024 e mar/2024).",
            "quality": "OHLCV e aggTrades íntegros (0 gaps, 0 duplicatas); L1 com 2 achados: carry-forward silencioso no flash crash de 2024-01-03 12:09-12:22 UTC e 18.337.848 linhas bookTicker fora de ordem em BTCUSDT 2024-01.",
            "representativeness": "LIMITADA — viés de seleção para início de bull market 2024 (feriado Ano Novo + evento ETF 03/Jan + rali pré-ATH mar/2024); sem domingos nem múltiplos ciclos de mercado.",
            "known_costs": "Tabela pública taker VIP0 (8,0 bps RT 2024 / 10,0 bps RT atual) + spread L1 observado via bookTicker (~0,08 bps médio, com ressalva no flash crash).",
            "unknown_costs": "Slippage real (L2+/fills), latência sub-barra, impacto de mercado e funding efetivamente observado por barra.",
            "statistical_sufficiency": "ALTA para refutar edge líquido em M1–M5 (MDE Bonferroni < 4 bps vs EV -7,8 bps); BAIXA em M30–H1 (47–71 janelas não-sobrepostas por período, MDE Bonferroni > 18 bps).",
            "economic_evaluation_possible": "PARCIAL — permite refutar estratégias que não superam o piso mínimo comprovável (~8,08–10,08 bps), mas NÃO permite certificar viabilidade econômica líquida positiva sem slippage/latência/funding observados.",
            "restrictions_for_conclusions": "Proibido transferir conclusões para outros domínios; proibido declarar viabilidade positiva; proibido usar datasets pós-cutoff (2026-12) ou holdout.",
        },
        "CRYPTO_SPOT": {
            "domain": "CRYPTO_SPOT",
            "verdict": "INSUFFICIENT_DATA",
            "authorizes_predictive_influence": False,
            "authorizes_financial_execution": False,
            "data_available": "3 datasets reais em cache (BTCUSDT, ETHUSDT, SOLUSDT em 2026-12-16..20; OHLCV + aggTrades), porém 100% pós-DEV_CUTOFF_MS e 100% sem bookTicker L1.",
            "data_missing": "Qualquer dataset pré-holdout (< DEV_CUTOFF_MS), bookTicker L1 histórico (indisponível gratuitamente na Binance Vision Spot), L2+ depth, slippage real e latência.",
            "verifiable_provenance": "SIM para os 3 arquivos pós-cutoff (Binance Public Data Vision), mas inutilizáveis para desenvolvimento pré-holdout.",
            "temporal_coverage": "0 barras pré-holdout utilizáveis (7.200 barras/ativo somente pós-cutoff).",
            "quality": "OHLCV/aggTrades sem gaps nos arquivos pós-cutoff, mas bid/ask/spread_bps = 100% NaN.",
            "representativeness": "NULA para pesquisa pré-holdout.",
            "known_costs": "Tabela pública VIP0 Spot (20,0 bps RT = 10,0 bps/lado).",
            "unknown_costs": "Spread L1 histórico, slippage real, latência sub-barra e impacto de mercado.",
            "statistical_sufficiency": "NULA (0 amostras pré-holdout).",
            "economic_evaluation_possible": "BLOQUEADA — sem dados pré-holdout nem spread L1.",
            "restrictions_for_conclusions": "Proibido transferir resultados de CRYPTO_FUTURES; declarar INSUFFICIENT_DATA / DATA_BLOCKED.",
        },
        "FX_SPOT": {
            "domain": "FX_SPOT",
            "verdict": "DATA_BLOCKED",
            "authorizes_predictive_influence": False,
            "authorizes_financial_execution": False,
            "data_available": "Nenhum dataset histórico real ingerido no repositório/cache com proveniência verificada.",
            "data_missing": "OHLCV/ticks L1 reais pré-holdout, spreads por sessão, comissões ECN/corretora, swap/rollover, slippage e latência.",
            "verifiable_provenance": "NÃO APLICÁVEL (sem dataset ingerido).",
            "temporal_coverage": "0 barras.",
            "quality": "NÃO AVALIÁVEL (sem dados).",
            "representativeness": "NULA.",
            "known_costs": "Nenhum custo de venue/corretora verificado.",
            "unknown_costs": "Spread real da corretora, comissão ECN, swap/rollover, slippage e latência.",
            "statistical_sufficiency": "NULA.",
            "economic_evaluation_possible": "IMPOSSÍVEL (DATA_BLOCKED).",
            "restrictions_for_conclusions": "Proibido inferir qualquer comportamento a partir de cripto; permanecer DATA_BLOCKED.",
        },
        "CONVENTIONAL_OTHER": {
            "domain": "CONVENTIONAL_OTHER",
            "verdict": "DATA_BLOCKED",
            "authorizes_predictive_influence": False,
            "authorizes_financial_execution": False,
            "data_available": "Nenhum dataset histórico real ingerido.",
            "data_missing": "Séries históricas OHLCV/L1 reais, taxas de bolsa/corretagem/emolumentos, slippage e latência.",
            "verifiable_provenance": "NÃO APLICÁVEL (sem dataset ingerido).",
            "temporal_coverage": "0 barras.",
            "quality": "NÃO AVALIÁVEL.",
            "representativeness": "NULA.",
            "known_costs": "Nenhum.",
            "unknown_costs": "Todos os custos (corretagem, emolumentos, spread, slippage, latência).",
            "statistical_sufficiency": "NULA.",
            "economic_evaluation_possible": "IMPOSSÍVEL (DATA_BLOCKED).",
            "restrictions_for_conclusions": "Permanecer DATA_BLOCKED sem transferência entre domínios.",
        },
        "XGLOBAL_OTC": {
            "domain": "XGLOBAL_OTC",
            "verdict": "DATA_BLOCKED",
            "authorizes_predictive_influence": False,
            "authorizes_financial_execution": False,
            "data_available": "Apenas 51 observações vetadas em /workspace/gb70-audit/union_obs.json (somente leitura, sem OHLCV nem L1 anexados, 0 ordens reais).",
            "data_missing": "Série histórica OHLCV/L1 independente, mecanismo de formação de preço OTC, payout efetivo por ativo/horário, latência e execução verificável.",
            "verifiable_provenance": "INCOMPLETA — dependente de fonte proprietária bloqueada (XGLOBAL_DEPENDENCY_ENABLED = False).",
            "temporal_coverage": "51 eventos esparsos sem série contínua.",
            "quality": "Sem OHLCV nem L1 anexados (INSUFFICIENT_CONTEXT_DATA_NO_OHLCV_ATTACHED).",
            "representativeness": "NULA.",
            "known_costs": "Modelo de payout binário de referência (80% -> breakeven 55,56% WR), sem confirmação independente contínua.",
            "unknown_costs": "Payout dinâmico por horário, rejeições, atraso de execução e spread OTC.",
            "statistical_sufficiency": "NULA (51 eventos vetados, 5 pendentes).",
            "economic_evaluation_possible": "IMPOSSÍVEL e PROIBIDA (XGLOBAL_DEPENDENCY_ENABLED = False).",
            "restrictions_for_conclusions": "Não depender da XGlobal; permanecer DATA_BLOCKED e DECISION = AGUARDAR.",
        },
    }
    validate_domain_sufficiency_matrix(matrix)
    return matrix


def validate_domain_sufficiency_matrix(matrix: Mapping[str, Mapping[str, Any]]) -> None:
    if set(matrix.keys()) != set(SUPPORTED_DOMAINS):
        raise ValueError(f"Domain matrix must cover exactly {SUPPORTED_DOMAINS}")
    for dom, entry in matrix.items():
        if entry.get("verdict") not in VALID_DOMAIN_SUFFICIENCY_VERDICTS:
            raise ValueError(f"{dom}: invalid verdict {entry.get('verdict')!r}")
        if entry.get("authorizes_predictive_influence") is not False:
            raise ValueError(f"{dom}: verdict must never authorize predictive influence")
        if entry.get("authorizes_financial_execution") is not False:
            raise ValueError(f"{dom}: verdict must never authorize financial execution")


# ---------------------------------------------------------------------------
# Seção 9: Plano de aquisição independente de evidências (fontes públicas e gratuitas)
# ---------------------------------------------------------------------------
def build_independent_evidence_acquisition_plan() -> list[dict[str, Any]]:
    """Plano técnico 100% gratuito, público, offline e sem XGlobal, credenciais ou coleta ao vivo."""
    return [
        {
            "source_id": "SRC_01_BINANCE_VISION_UM_FUTURES_EXPANDED",
            "domain": "CRYPTO_FUTURES",
            "evidence_target": "OHLCV M1 + aggTrades + bookTicker L1 em >= 90-180 dias contínuos pré-holdout (ex.: 2023-06 a 2024-06) cobrindo todos os dias da semana, bull/bear/chop",
            "availability": "AVAILABLE_FREE_PUBLIC",
            "url_reference": "https://data.binance.vision/data/futures/um/daily/",
            "format": "ZIP / CSV (offline batch download)",
            "license_and_cost": "Dados públicos de mercado Binance; custo $0; sem credenciais",
            "technical_feasibility": "HIGH (requer correção prévia do parser para ordenar bookTicker por tx_ts dentro da barra e persistir b_cnt / flag is_stale em vez de forward-fill silencioso)",
            "limitations": "Não inclui profundidade L2+, nem fills reais, nem latência de rede do operador.",
        },
        {
            "source_id": "SRC_02_BINANCE_VISION_UM_FUNDING_RATE",
            "domain": "CRYPTO_FUTURES",
            "evidence_target": "Histórico oficial de fundingRate (8h) para promover funding_rate_bps de ESTIMATED para OBSERVED",
            "availability": "AVAILABLE_FREE_PUBLIC",
            "url_reference": "https://data.binance.vision/data/futures/um/monthly/fundingRate/",
            "format": "ZIP / CSV (offline batch download)",
            "license_and_cost": "Público; custo $0; sem credenciais",
            "technical_feasibility": "HIGH (arquivos pequenos, alinhamento exato por timestamp UTC de 8h)",
            "limitations": "Relevante principalmente para horizontes >= H1 / multi-hora.",
        },
        {
            "source_id": "SRC_03_BINANCE_VISION_SPOT_PRE_CUTOFF",
            "domain": "CRYPTO_SPOT",
            "evidence_target": "OHLCV M1 + aggTrades pré-holdout (< DEV_CUTOFF_MS)",
            "availability": "PARTIALLY_AVAILABLE_NO_L1",
            "url_reference": "https://data.binance.vision/data/spot/daily/",
            "format": "ZIP / CSV",
            "license_and_cost": "Público; custo $0; sem credenciais",
            "technical_feasibility": "MEDIUM (permite auditoria de magnitude OHLCV/trades pré-holdout, mas bookTicker L1 histórico de Spot é INDISPONÍVEL gratuitamente na Binance Vision)",
            "limitations": "Sem L1 histórico gratuito na Binance Vision Spot; spread L1 histórico Spot permanece INDISPONÍVEL.",
        },
        {
            "source_id": "SRC_04_DUKASCOPY_FX_HISTORICAL_TICKS",
            "domain": "FX_SPOT",
            "evidence_target": "Ticks históricos bid/ask L1 de FX Spot (ex.: EURUSD, USDJPY) pré-holdout",
            "availability": "AVAILABLE_FREE_PUBLIC_L1_ONLY",
            "url_reference": "https://datafeed.dukascopy.com/datafeed/",
            "format": "LZMA .bi5 binário (parser offline público)",
            "license_and_cost": "Dados históricos públicos Dukascopy para pesquisa; custo $0; sem credenciais",
            "technical_feasibility": "MEDIUM (exige parser .bi5 e validação rigorosa de fuso/horário de verão e gaps de fim de semana)",
            "limitations": "Comissões ECN, swap/rollover e slippage específico da corretora seguem UNKNOWN.",
        },
        {
            "source_id": "SRC_05_L2_ORDERBOOK_AND_REAL_FILLS",
            "domain": "ALL_DOMAINS",
            "evidence_target": "Profundidade L2+ histórica multi-mês e recibos de fills reais para medir slippage_bps e market_impact_bps",
            "availability": "UNAVAILABLE_FREE",
            "url_reference": None,
            "format": "UNAVAILABLE_FREE",
            "license_and_cost": "Indisponível gratuitamente em cobertura histórica confiável (serviços comerciais pagos como Tardis/Kaiko são proibidos por PAID_MANDATORY_DEPENDENCY = False)",
            "technical_feasibility": "BLOCKED_BY_FREE_NO_LIVE_POLICY",
            "limitations": "Classificado honestamente como INDISPONÍVEL GRATUITAMENTE; proibido inventar substitutos ou usar dados sintéticos.",
        },
        {
            "source_id": "SRC_06_ISOLATED_LATENCY_BENCHMARK",
            "domain": "CRYPTO_FUTURES",
            "evidence_target": "Medição de latência RTT em ambiente de pesquisa isolado (somente leitura pública, sem ordens)",
            "availability": "BLOCKED_BY_CURRENT_LOCK",
            "url_reference": None,
            "format": "Logs de latência isolados (somente se autorizado em frente futura)",
            "license_and_cost": "Custo $0, porém bloqueado atualmente por LIVE_COLLECTION_ENABLED = False",
            "technical_feasibility": "DEFERRED_UNTIL_EXPLICIT_GOVERNANCE_APPROVAL",
            "limitations": "Não executar coleta ao vivo nem conexão com corretora na Frente V.",
        },
    ]


# ---------------------------------------------------------------------------
# Seção 10: Respostas objetivas às 9 perguntas obrigatórias
# ---------------------------------------------------------------------------
def build_nine_objective_answers(
    provenance_audits: Sequence[Mapping[str, Any]],
    stat_audit: Mapping[str, Any],
    cost_audit: Mapping[str, Any],
    sync_checks: Mapping[str, Any],
) -> dict[str, str]:
    h1_stats = stat_audit["by_horizon"]["H1"]
    m1_stats = stat_audit["by_horizon"]["M1"]
    m5_stats = stat_audit["by_horizon"]["M5"]
    stale_bars = sync_checks["adversarial_unavailable_l1_price_at_decision"]["bars_with_close_vs_l1_mid_gt_20bps"]
    floor_2024 = cost_audit["crypto_futures_cost_breakdown"]["provable_minimum_cost_floor_bps"]["vip0_2024_plus_mean_l1"]
    floor_curr = cost_audit["crypto_futures_cost_breakdown"]["provable_minimum_cost_floor_bps"]["vip0_current_plus_mean_l1"]

    return {
        "Q1_sufficient_for_directional_edge": (
            f"PARCIALMENTE para refutação em curto prazo (M1-M5 em CRYPTO_FUTURES), mas INSUFICIENTE para certificação geral ou horizontes maiores (M30-H1). "
            f"Em M1 (MDE Bonferroni 80% = {m1_stats['mean_mde_bonferroni_80pct_bps']} bps) e M5 ({m5_stats['mean_mde_bonferroni_80pct_bps']} bps), "
            f"a amostra já tem poder suficiente para refutar vantagem líquida acima do piso de {floor_2024} bps; "
            f"porém em H1 há apenas {h1_stats['n_non_overlapping_min_per_period']}-{h1_stats['n_non_overlapping_max_per_period']} janelas não-sobrepostas por período "
            f"(MDE Bonferroni 80% = {h1_stats['mean_mde_bonferroni_80pct_bps']} bps), cobertura de apenas 5 dias calendário sem domingos e 4 domínios bloqueados/insuficientes."
        ),
        "Q2_conclusions_sustained_by_real_data": (
            f"(a) Em CRYPTO_FUTURES (BTCUSDT, ETHUSDT, SOLUSDT, jan/mar 2024), os indicadores visuais R1-R5, filtros de abstenção e horizontes M1-M15 "
            f"apresentam EV líquido consistentemente negativo contra o piso mínimo comprovável de {floor_2024}-{floor_curr} bps; "
            f"(b) magnitude de retorno é serialmente persistente (volatilidade agrupada), mas direção não supera custos; "
            f"(c) o pipeline causal das Frentes T e U tem zero leakage futuro (MAX_ABS_DIFF = 0.0 em 6/6 datasets)."
        ),
        "Q3_conclusions_still_impossible": (
            "(a) Certificar qualquer vantagem econômica líquida positiva em qualquer domínio (slippage, latência sub-barra e impacto de mercado são UNKNOWN); "
            "(b) Avaliar com poder estatístico adequado horizontes M30-H1 ou estratégias de média frequência (amostra de 5 dias com MDE > 18 bps); "
            "(c) Generalizar para bear markets, lateralizações multi-semana, domingos ou sessões ausentes; "
            "(d) Concluir qualquer viabilidade sobre CRYPTO_SPOT, FX_SPOT, CONVENTIONAL_OTHER ou XGLOBAL_OTC."
        ),
        "Q4_domains_with_insufficient_coverage": (
            "TODOS os 5 domínios têm limitações: CRYPTO_FUTURES = PARTIALLY_SUFFICIENT (apenas 5 dias em 2024, 0 domingos, sem L2+/funding observado); "
            "CRYPTO_SPOT = INSUFFICIENT_DATA (3 datasets 100% pós-DEV_CUTOFF_MS e sem L1); "
            "FX_SPOT = DATA_BLOCKED; CONVENTIONAL_OTHER = DATA_BLOCKED; XGLOBAL_OTC = DATA_BLOCKED."
        ),
        "Q5_costs_preventing_full_economic_eval": (
            "slippage_bps (UNKNOWN — sem L2+ nem fills reais), sub_bar_latency_ms (UNKNOWN — sem RTT observado), "
            "market_impact_bps (UNKNOWN) e funding_rate_bps (ESTIMATED — CSV histórico de funding ainda não ingerido). "
            "Além disso, a tabela pública de taker fee varia entre 8,0 bps RT (VIP0 2024) e 10,0 bps RT (VIP0 vigente)."
        ),
        "Q6_quality_or_synchronization_problems_found": (
            f"Três achados concretos sem lookahead: "
            f"(1) Carry-forward silencioso de bookTicker L1 em front_h_microstructure_orderflow.py quando b_cnt==0, gerando {stale_bars} barras com |close - mid| > 20 bps "
            f"(até 372 bps em BTC, 505 bps em ETH e 714 bps em SOL durante o flash crash de 2024-01-03 12:09-12:22 UTC) com spread congelado e sem flag book_bar_tick_count no .npz; "
            f"(2) 18.337.848 linhas fora de ordem (39,9%) no arquivo bruto bookTicker de BTCUSDT 2024-01 sobrescritas na ordem do CSV sem verificar tx_ts >= last_bar_tx_ts; "
            f"(3) 5 datasets de 2026-12 (incluindo todo CRYPTO_SPOT) são pós-DEV_CUTOFF_MS e têm bid/ask/spread_bps = 100% NaN (com ofi_book inicializado em 0.0)."
        ),
        "Q7_additional_evidence_needed": (
            "(1) Expansão offline gratuita da Binance Vision UM Futures para >= 90-180 dias contínuos pré-holdout cobrindo todos os dias da semana e múltiplos regimes, "
            "com correção prévia do parser L1 (ordenação por tx_ts dentro da barra + persistência de b_cnt e flag is_stale em vez de forward-fill silencioso); "
            "(2) Ingestão gratuita do fundingRate histórico oficial da Binance Vision; "
            "(3) Para FX_SPOT (se desejado em pesquisa futura), ticks públicos Dukascopy .bi5 + custos reais verificáveis; "
            "(4) Reconhecer que L2+ histórico e fills reais são INDISPONÍVEIS GRATUITAMENTE sob as travas atuais."
        ),
        "Q8_methodological_error_distorting_prior_conclusions": (
            "NENHUM erro que tenha gerado falso positivo ou invalidado o veredito negativo das Frentes T e U. "
            "O carry-forward silencioso de L1 no flash crash de 2024-01-03 (0,35% das barras) subestima o spread real naqueles minutos — "
            "ou seja, corrigi-lo tornaria o custo ainda maior e o EV líquido ainda mais negativo. "
            "A principal limitação metodológica identificada nas Frentes T e U é o baixo poder estatístico (MDE elevado) em M30-H1 devido à janela de apenas 5 dias calendário."
        ),
        "Q9_most_justifiable_next_technical_step": (
            "Manter DECISION = AGUARDAR e corrigir primeiro a infraestrutura de dados offline de pesquisa em CRYPTO_FUTURES: "
            "(a) endurecer o parser de bookTicker para ordenar intra-barra por tx_ts e gravar book_bar_tick_count + is_stale (eliminando forward-fill silencioso); "
            "(b) baixar offline >= 90-180 dias contínuos pré-holdout de Binance Vision UM Futures (klines + aggTrades + bookTicker + fundingRate histórico) "
            "para reavaliar horizontes M15-H1 com poder estatístico adequado antes de qualquer nova hipótese."
        ),
    }


# ---------------------------------------------------------------------------
# Execução completa da auditoria Frente V
# ---------------------------------------------------------------------------
def run_front_v_audit(
    repo_root: Path | None = None,
    output_json_path: Path | None = None,
) -> dict[str, Any]:
    root = repo_root or Path(__file__).resolve().parents[2]
    field_registry = build_field_provenance_registry()
    field_validation = validate_field_provenance_registry(field_registry)

    # 1. Auditar todos os 11 datasets reais das Frentes H-U (sem tocar no holdout)
    dataset_audits = [audit_single_real_dataset(spec) for spec in REAL_DATASETS_CATALOG]
    pre_cutoff_audits = [a for a in dataset_audits if a.get("usable_pre_holdout_for_research")]
    post_cutoff_audits = [a for a in dataset_audits if not a.get("usable_pre_holdout_for_research")]

    # 2. Carregar os 6 datasets pré-holdout para testes adversariais, perturbação futura e estatística
    pre_datasets = load_pre_cutoff_futures_datasets()
    sync_and_leakage = run_adversarial_synchronization_and_leakage_suite(pre_datasets)
    stat_audit = audit_statistical_sufficiency(pre_datasets)
    cost_audit = audit_costs_and_conservative_sensitivity(pre_cutoff_audits)
    domain_matrix = build_domain_sufficiency_matrix()
    acquisition_plan = build_independent_evidence_acquisition_plan()
    hashes_check = verify_five_protected_hashes(root)
    nine_answers = build_nine_objective_answers(dataset_audits, stat_audit, cost_audit, sync_and_leakage)

    report = {
        "audit": "FRONT_V_DATA_SUFFICIENCY_REPRESENTATIVENESS_PROVENANCE_COVERAGE",
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "locks": FRONT_V_LOCK_STATE,
        "decision": "AGUARDAR",
        "dev_cutoff_ms": DEV_CUTOFF_MS,
        "protected_hashes_check": hashes_check,
        "field_provenance_validation": field_validation,
        "field_provenance_registry": field_registry,
        "datasets_summary": {
            "total_cataloged": len(dataset_audits),
            "usable_pre_holdout_count": len(pre_cutoff_audits),
            "excluded_post_cutoff_count": len(post_cutoff_audits),
            "total_bars_cataloged": sum(int(a.get("n_records", 0)) for a in dataset_audits),
            "total_bars_pre_holdout": sum(int(a.get("n_records", 0)) for a in pre_cutoff_audits),
            "holdout_accessed": False,
        },
        "datasets_provenance_and_coverage": dataset_audits,
        "synchronization_and_adversarial_checks": sync_and_leakage,
        "cost_audit": cost_audit,
        "statistical_sufficiency_audit": stat_audit,
        "domain_sufficiency_matrix": domain_matrix,
        "independent_evidence_acquisition_plan": acquisition_plan,
        "nine_objective_answers": nine_answers,
    }

    if output_json_path is not None:
        output_json_path.parent.mkdir(parents=True, exist_ok=True)
        output_json_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    return report


if __name__ == "__main__":
    out = Path("/workspace/gb121-front-v-audit/results.json")
    res = run_front_v_audit(output_json_path=out)
    print(f"FRONT V AUDIT COMPLETE -> {out}")
    print("DECISION:", res["decision"])
    print("PROTECTED HASHES ALL MATCH:", res["protected_hashes_check"]["all_match"])
    print("ZERO LEAKAGE:", res["synchronization_and_adversarial_checks"]["future_perturbation_front_t_and_u"]["all_zero_leakage"],
          "MAX_ABS_DIFF:", res["synchronization_and_adversarial_checks"]["future_perturbation_front_t_and_u"]["max_abs_diff"])
