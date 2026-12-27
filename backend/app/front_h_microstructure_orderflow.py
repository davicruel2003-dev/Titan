"""TITAN VISION AI — Front H: Market Microstructure, Order Flow & New Predictive Targets.

Strictly offline, 100% independent from XGlobal (zero broker/XGlobal requests, endpoints,
documents, credentials, or authorizations), strictly causal, deterministic, and fail-closed.

Investigates real, verifiable public conventional market microstructure data (Binance Public
Data Vision Spot & UM Futures aggTrades/klines/bookTicker, plus documented public capability
audits of Coinbase, Kraken, and Dukascopy), strictly isolated from XGlobal OTC settlement.

MANDATORY HARD-LOCKED GUARDRAILS:
- REAL_ORDERS = 0
- LIVE_EXECUTION = "DISABLED"
- HOLDOUT = "FROZEN_AND_UNTOUCHED"
- LIVE_COLLECTION_ENABLED = False
- LIVE_BROKER_CONNECTION_ENABLED = False
- SYNTHETIC_DATA = "PROHIBITED"
- MARTINGALE = "1.0x_HARD_BLOCKED"
- OPERATIONAL_DECISION = "AGUARDAR"
- XGLOBAL_DEPENDENCY_ENABLED = False
- PAID_MANDATORY_DEPENDENCY = False
"""

from __future__ import annotations

import csv
import io
import json
import math
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
from sklearn.linear_model import LogisticRegression, Ridge
from sklearn.metrics import roc_auc_score
from sklearn.preprocessing import StandardScaler

from .architecture_registry import extract_minimal_causal_features
from .broker_evidence_manifest import verify_minimal_frozen_baseline_profile
from .front_b_predictive_intelligence import (
    TIMEFRAME_MINUTES,
    CausalLossRegimeDetector,
    UncertaintyCalibrator,
    build_directional_targets,
    compute_calibration_metrics,
    purged_walk_forward_splits,
)
from .front_c_edge_discovery import (
    EPS,
    _one_sided_pvalue_vs_breakeven,
    _rolling_mean_fast,
    _rolling_std_causal,
)
from .front_g_independent_edge_and_loss import (
    DECISION_AGUARDAR,
    DECISION_COMPRAR,
    DECISION_VENDER,
    PROTECTED_FILES_SHA256,
    SmartExperimentalAbstentionGate,
    SmartExperimentalGateConfig,
    verify_protected_files_sha256,
)
from .frontier_signal_investigation import (
    BREAKEVEN_WIN_RATE_80,
    DEFAULT_PAYOUT,
    MIN_OPERATIONAL_COVERAGE,
    MIN_OPERATIONAL_SAMPLES,
    apply_multiple_testing_corrections,
    compute_brier_skill_score,
    moving_block_bootstrap_ev_lcb,
)
from .triple_barrier import causal_entry_volatility

# =====================================================================
# HARD-LOCKED GOVERNANCE CONSTANTS (100% INDEPENDENT FROM XGLOBAL)
# =====================================================================

FRONT_H_MODE: str = "OFFLINE_INDEPENDENT_MICROSTRUCTURE_RESEARCH_ONLY"
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
HOLDOUT: str = "FROZEN_AND_UNTOUCHED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
OPERATIONAL_DECISION: str = "AGUARDAR"
XGLOBAL_DEPENDENCY_ENABLED: bool = False
PAID_MANDATORY_DEPENDENCY: bool = False

# Strict Market & Data Taxonomy
MARKET_CRYPTO_SPOT: str = "CRYPTO_SPOT"
MARKET_CRYPTO_FUTURES: str = "CRYPTO_FUTURES"
MARKET_FX_SPOT: str = "FX_SPOT"
MARKET_CONVENTIONAL_OTHER: str = "CONVENTIONAL_OTHER"
MARKET_XGLOBAL_OTC: str = "XGLOBAL_OTC"

VALID_MARKETS: frozenset[str] = frozenset({
    MARKET_CRYPTO_SPOT,
    MARKET_CRYPTO_FUTURES,
    MARKET_FX_SPOT,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_XGLOBAL_OTC,
})

DATA_CLASS_OHLCV: str = "OHLCV"
DATA_CLASS_TRADES: str = "TRADES"
DATA_CLASS_ORDER_BOOK: str = "ORDER_BOOK"
VALID_DATA_CLASSES: frozenset[str] = frozenset({
    DATA_CLASS_OHLCV,
    DATA_CLASS_TRADES,
    DATA_CLASS_ORDER_BOOK,
})

DATA_PROVENANCE_REAL_PUBLIC: str = "REAL_PUBLIC_CONVENTIONAL"
DATA_PROVENANCE_TEST_FIXTURE: str = "TEST_FIXTURE_ONLY"

# Documented public fee schedules (bps per side, VIP0 standard taker — never invented)
DOCUMENTED_MARKET_FEES_BPS_PER_SIDE: dict[str, float | None] = {
    MARKET_CRYPTO_SPOT: 10.0,     # Binance Spot standard VIP0 taker 0.10% / side
    MARKET_CRYPTO_FUTURES: 5.0,   # Binance UM Futures standard VIP0 taker 0.05% / side
    MARKET_FX_SPOT: None,         # Broker/ECN-specific; unknown without observed venue fee
    MARKET_CONVENTIONAL_OTHER: None,
    MARKET_XGLOBAL_OTC: None,     # Binary payout model (80% ref), not conventional taker fee
}

SLIPPAGE_SENSITIVITY_BPS: tuple[float, ...] = (0.0, 2.0, 5.0)

FRONT_H_HYPOTHESES_CATALOG: tuple[dict[str, str], ...] = (
    {
        "id": "H1_ORDER_FLOW_IMBALANCE",
        "title": "Order Flow Imbalance (OFI)",
        "math_definition": "OFI_t = (V_buy,t - V_sell,t) / (V_buy,t + V_sell,t + eps), plus rolling z-score and top-of-book queue OFI when bookTicker is available",
        "data_origin": "Public aggTrades (is_buyer_maker) and optional bookTicker (Binance Public Data Vision)",
        "requirements": "Strictly causal trade timestamps <= bar_close_ts; >= 500 OOS bars; zero future leakage",
        "rejection_criterion": "Reject if EV_LCB_95 <= 0, fails BH/FDR or Bonferroni, or adds <= 0 incremental value over OHLCV baseline",
    },
    {
        "id": "H2_VOLUME_DELTA",
        "title": "Volume Delta",
        "math_definition": "VD_t = V_buy,t - V_sell,t; multi-bar cumulative signed volume delta (3, 5, 10 bars) standardized by causal rolling std",
        "data_origin": "Public aggTrades (aggressive buy vs sell volume)",
        "requirements": "Verified is_buyer_maker sign convention (False=aggressive buy, True=aggressive sell)",
        "rejection_criterion": "Reject if EV_LCB_95 <= 0 or no OOS Brier/EV improvement over OHLCV baseline",
    },
    {
        "id": "H3_SPREAD_AND_LIQUIDITY",
        "title": "Spread and Top-of-Book Liquidity",
        "math_definition": "spread_bps_t = 1e4*(ask_t - bid_t)/mid_t; delta_spread_bps_t, rolling spread z-score, and log change in top-of-book depth (bid_qty + ask_qty)",
        "data_origin": "Public bookTicker historical archive (Binance UM Futures 2024; DATA_BLOCKED on Spot)",
        "requirements": "Verified best_ask >= best_bid > 0 and event_time <= bar_close_ts",
        "rejection_criterion": "DATA_BLOCKED if no public historical bid/ask archive; reject if EV_LCB_95 <= 0",
    },
    {
        "id": "H4_AGGRESSIVE_TRADE_FLOW",
        "title": "Aggressive Trade Flow",
        "math_definition": "count_imb_t = (N_buy,t - N_sell,t)/(N_t + eps), large_trade_imb_t = (V_large_buy - V_large_sell)/(V_t + eps), trade_intensity_z_t",
        "data_origin": "Public aggTrades individual trade counts and trade size distribution",
        "requirements": "Deduplicated agg_trade_id stream; causal rolling thresholds",
        "rejection_criterion": "Reject if EV_LCB_95 <= 0 or fails BH/FDR / Bonferroni",
    },
    {
        "id": "H5_LIQUIDITY_IMBALANCE",
        "title": "Liquidity Imbalance",
        "math_definition": "LI_t = (bid_qty_t - ask_qty_t) / (bid_qty_t + ask_qty_t + eps), mean intrabar LI, and causal rolling change/z-score",
        "data_origin": "Public bookTicker historical archive (Binance UM Futures 2024; DATA_BLOCKED on Spot)",
        "requirements": "Verified positive bid/ask quantities; causal event_time <= bar_close_ts",
        "rejection_criterion": "DATA_BLOCKED if no public historical bid/ask archive; reject if EV_LCB_95 <= 0",
    },
    {
        "id": "H6_MICROSTRUCTURE_MOMENTUM",
        "title": "Microstructure Momentum",
        "math_definition": "Velocity d1_OFI_t = OFI_t - OFI_{t-1}, acceleration d2_OFI_t = d1_OFI_t - d1_OFI_{t-1}, trade-rate acceleration, and flow sign-flip indicator",
        "data_origin": "Public aggTrades sequence",
        "requirements": "Strict chronological bar continuity without lookahead",
        "rejection_criterion": "Reject if EV_LCB_95 <= 0 or unstable across folds/regimes",
    },
    {
        "id": "H7_VOLATILITY_FLOW_INTERACTION",
        "title": "Volatility and Flow Interaction",
        "math_definition": "intrabar_rv_t = sqrt(sum((log(p_k/p_{k-1}))^2)) within bar; interaction = OFI_t * z(intrabar_rv_t) and vol-scaled volume delta",
        "data_origin": "Public aggTrades intrabar tick prices and signed volumes",
        "requirements": "Strictly intrabar ticks <= bar_close_ts; causal volatility scaling",
        "rejection_criterion": "Reject if EV_LCB_95 <= 0 or adds no incremental OOS value over OHLCV",
    },
    {
        "id": "H8_MULTI_SCALE_PREDICTIVE",
        "title": "Multi-Scale Predictive Features (M1 + M5 + M15)",
        "math_definition": "Causal alignment of current M1 OFI/VD/return with strictly completed M5 and M15 OFI/VD/return (higher-TF bucket_close_ts <= current M1 close_ts)",
        "data_origin": "Public aggTrades + klines aggregated into strictly completed M1, M5, M15 buckets",
        "requirements": "Zero higher-timeframe lookahead (only completed M5/M15 buckets <= t)",
        "rejection_criterion": "Reject if EV_LCB_95 <= 0, fails anti-leakage perturbation, or fails BH/FDR / Bonferroni",
    },
)

MICROSTRUCTURE_FIELDS_16: tuple[str, ...] = (
    "individual_trades",
    "aggressive_buy_sell_volume",
    "bid_ask",
    "spread",
    "order_book",
    "l2_depth",
    "buyer_seller_imbalance",
    "liquidity_change",
    "trade_imbalance",
    "volume_delta",
    "order_flow_imbalance",
    "liquidity_imbalance",
    "trade_frequency",
    "flow_acceleration",
    "spread_changes",
    "intrabar_volatility",
)


def guardrails_snapshot() -> dict[str, Any]:
    """Return hard-locked Front H governance guardrails."""
    return {
        "mode": FRONT_H_MODE,
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "HOLDOUT": HOLDOUT,
        "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
        "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "MARTINGALE": MARTINGALE,
        "OPERATIONAL_DECISION": OPERATIONAL_DECISION,
        "XGLOBAL_DEPENDENCY_ENABLED": XGLOBAL_DEPENDENCY_ENABLED,
        "PAID_MANDATORY_DEPENDENCY": PAID_MANDATORY_DEPENDENCY,
    }


# =====================================================================
# 1. STRICT MARKET & DATA SEPARATION + PUBLIC SOURCES INVENTORY
# =====================================================================

def validate_market_isolation(
    source_market: str,
    target_market: str,
    data_class: str = DATA_CLASS_TRADES,
    provenance: str = DATA_PROVENANCE_REAL_PUBLIC,
) -> dict[str, Any]:
    """Enforce strict separation between markets, data classes, and real vs fixture data.

    Raises ValueError if incompatible markets are equated or if conventional market data
    is used to claim performance/edge in XGlobal OTC, or if synthetic/fixture data is
    misrepresented as real market evidence.
    """
    if source_market not in VALID_MARKETS:
        raise ValueError(f"Unknown source_market: {source_market}")
    if target_market not in VALID_MARKETS:
        raise ValueError(f"Unknown target_market: {target_market}")
    if data_class not in VALID_DATA_CLASSES:
        raise ValueError(f"Unknown data_class: {data_class}")
    if provenance == "SYNTHETIC":
        raise ValueError("SYNTHETIC_DATA is PROHIBITED in TITAN VISION AI.")
    if source_market != target_market:
        raise ValueError(
            f"Cross-market equivalence prohibited: {source_market} results cannot be "
            f"transferred to or claimed as proof of edge in {target_market}."
        )
    if provenance == DATA_PROVENANCE_TEST_FIXTURE and target_market == MARKET_XGLOBAL_OTC:
        raise ValueError("Test fixtures cannot be presented as real OTC evidence.")
    return {
        "isolated": True,
        "source_market": source_market,
        "target_market": target_market,
        "data_class": data_class,
        "provenance": provenance,
        "otc_equivalence_allowed": False,
    }


def build_market_compatibility_matrix() -> list[dict[str, Any]]:
    """Return explicit market compatibility matrix identifying where each result is valid."""
    return [
        {
            "market": MARKET_CRYPTO_SPOT,
            "venue_example": "Binance Public Data Vision (Spot), Coinbase, Kraken",
            "data_classes_tested": [DATA_CLASS_OHLCV, DATA_CLASS_TRADES],
            "valid_for_markets": [MARKET_CRYPTO_SPOT],
            "invalid_for_markets": [MARKET_CRYPTO_FUTURES, MARKET_FX_SPOT, MARKET_XGLOBAL_OTC],
            "otc_settlement_compatible": False,
            "cost_model": "10.0 bps/side documented VIP0 taker + observed/unknown spread",
            "notes": "No free historical bookTicker/L2 archive on Binance Spot; H3/H5 DATA_BLOCKED on Spot.",
        },
        {
            "market": MARKET_CRYPTO_FUTURES,
            "venue_example": "Binance Public Data Vision (UM Perpetual Futures)",
            "data_classes_tested": [DATA_CLASS_OHLCV, DATA_CLASS_TRADES, DATA_CLASS_ORDER_BOOK],
            "valid_for_markets": [MARKET_CRYPTO_FUTURES],
            "invalid_for_markets": [MARKET_CRYPTO_SPOT, MARKET_FX_SPOT, MARKET_XGLOBAL_OTC],
            "otc_settlement_compatible": False,
            "cost_model": "5.0 bps/side documented VIP0 taker + observed bookTicker spread (when available)",
            "notes": "Historical bookTicker available through 2024 on data.binance.vision (discontinued in 2025+); full multi-level L2 not in free archive.",
        },
        {
            "market": MARKET_FX_SPOT,
            "venue_example": "Dukascopy Historical Data (tick bid/ask .bi5)",
            "data_classes_tested": [],
            "valid_for_markets": [MARKET_FX_SPOT],
            "invalid_for_markets": [MARKET_CRYPTO_SPOT, MARKET_CRYPTO_FUTURES, MARKET_XGLOBAL_OTC],
            "otc_settlement_compatible": False,
            "cost_model": "Observed bid/ask spread + venue-specific commission (INCONCLUSIVE if unknown)",
            "notes": "Direct HTTP probe to datafeed.dukascopy.com timed out from sandbox; no FX data invented.",
        },
        {
            "market": MARKET_XGLOBAL_OTC,
            "venue_example": "TITAN dev historical archive (OHLCV only; holdout frozen)",
            "data_classes_tested": [DATA_CLASS_OHLCV],
            "valid_for_markets": [MARKET_XGLOBAL_OTC],
            "invalid_for_markets": [MARKET_CRYPTO_SPOT, MARKET_CRYPTO_FUTURES, MARKET_FX_SPOT],
            "otc_settlement_compatible": True,
            "cost_model": "Binary 80% payout reference (EV = 0.80*WR - (1-WR), breakeven 55.56%)",
            "notes": "Zero XGlobal dependency in Front H; conventional Crypto/FX findings never prove OTC edge.",
        },
    ]


def build_public_microstructure_sources_inventory() -> dict[str, Any]:
    """Document real, empirically probed availability of free public microstructure sources."""
    sources = [
        {
            "source_id": "binance_public_data_vision_spot",
            "name": "Binance Public Data Vision — Spot",
            "market": MARKET_CRYPTO_SPOT,
            "url": "https://data.binance.vision/data/spot/daily/",
            "cost": "FREE_PUBLIC",
            "mandatory_paid_dependency": False,
            "license_terms": "Binance Public Market Data Archive (research/non-commercial redistribution rules apply)",
            "probe_status": "REACHABLE_HTTP_200_DOWNLOADED",
            "timestamp_resolution": "microseconds (16-digit epoch since 2025; normalized to ms)",
            "fields": {
                "individual_trades": True,
                "aggressive_buy_sell_volume": True,
                "bid_ask": False,
                "spread": False,
                "order_book": False,
                "l2_depth": False,
                "buyer_seller_imbalance": True,
                "liquidity_change": False,
                "trade_imbalance": True,
                "volume_delta": True,
                "order_flow_imbalance": True,
                "liquidity_imbalance": False,
                "trade_frequency": True,
                "flow_acceleration": True,
                "spread_changes": False,
                "intrabar_volatility": True,
            },
            "limitations": "No historical bookTicker or L2 depth ZIP archives for Spot (HTTP 404).",
        },
        {
            "source_id": "binance_public_data_vision_futures_um",
            "name": "Binance Public Data Vision — UM Futures",
            "market": MARKET_CRYPTO_FUTURES,
            "url": "https://data.binance.vision/data/futures/um/daily/",
            "cost": "FREE_PUBLIC",
            "mandatory_paid_dependency": False,
            "license_terms": "Binance Public Market Data Archive",
            "probe_status": "REACHABLE_HTTP_200_DOWNLOADED",
            "timestamp_resolution": "milliseconds (13-digit epoch; bookTicker includes both transaction_time and event_time)",
            "fields": {
                "individual_trades": True,
                "aggressive_buy_sell_volume": True,
                "bid_ask": True,
                "spread": True,
                "order_book": False,
                "l2_depth": False,
                "buyer_seller_imbalance": True,
                "liquidity_change": True,
                "trade_imbalance": True,
                "volume_delta": True,
                "order_flow_imbalance": True,
                "liquidity_imbalance": True,
                "trade_frequency": True,
                "flow_acceleration": True,
                "spread_changes": True,
                "intrabar_volatility": True,
            },
            "limitations": "bookTicker daily archives available up to 2024 (discontinued in 2025+); top-of-book (L1) only, no full multi-level L2 book snapshots.",
        },
        {
            "source_id": "coinbase_public_market_data",
            "name": "Coinbase Exchange Public Market Data REST",
            "market": MARKET_CRYPTO_SPOT,
            "url": "https://api.exchange.coinbase.com/products/BTC-USD/",
            "cost": "FREE_PUBLIC",
            "mandatory_paid_dependency": False,
            "license_terms": "Coinbase Exchange Public API Terms (rate-limited read-only REST)",
            "probe_status": "REACHABLE_HTTP_200_SNAPSHOT_ONLY",
            "timestamp_resolution": "microseconds ISO-8601 UTC",
            "fields": {
                "individual_trades": True,
                "aggressive_buy_sell_volume": True,
                "bid_ask": True,
                "spread": True,
                "order_book": True,
                "l2_depth": True,
                "buyer_seller_imbalance": True,
                "liquidity_change": False,
                "trade_imbalance": True,
                "volume_delta": True,
                "order_flow_imbalance": True,
                "liquidity_imbalance": True,
                "trade_frequency": True,
                "flow_acceleration": False,
                "spread_changes": False,
                "intrabar_volatility": False,
            },
            "limitations": "Public REST exposes live L2 snapshot (/book?level=2) and recent trades only; no free multi-day historical L2 archive.",
        },
        {
            "source_id": "kraken_public_market_data",
            "name": "Kraken Public Market Data REST",
            "market": MARKET_CRYPTO_SPOT,
            "url": "https://api.kraken.com/0/public/",
            "cost": "FREE_PUBLIC",
            "mandatory_paid_dependency": False,
            "license_terms": "Kraken Public REST API Terms (rate-limited read-only)",
            "probe_status": "REACHABLE_HTTP_200_SNAPSHOT_ONLY",
            "timestamp_resolution": "nanoseconds/seconds float epoch",
            "fields": {
                "individual_trades": True,
                "aggressive_buy_sell_volume": True,
                "bid_ask": True,
                "spread": True,
                "order_book": True,
                "l2_depth": True,
                "buyer_seller_imbalance": True,
                "liquidity_change": False,
                "trade_imbalance": True,
                "volume_delta": True,
                "order_flow_imbalance": True,
                "liquidity_imbalance": True,
                "trade_frequency": True,
                "flow_acceleration": False,
                "spread_changes": False,
                "intrabar_volatility": False,
            },
            "limitations": "Public /OHLC capped at 720 bars; /Depth is live snapshot only; /Trades requires heavy pagination for multi-day history.",
        },
        {
            "source_id": "dukascopy_historical_fx",
            "name": "Dukascopy Historical Data Feed (.bi5)",
            "market": MARKET_FX_SPOT,
            "url": "https://datafeed.dukascopy.com/datafeed/",
            "cost": "FREE_RESEARCH_TERMS_RESTRICTED",
            "mandatory_paid_dependency": False,
            "license_terms": "Dukascopy historical data terms (personal research only; redistribution restricted)",
            "probe_status": "TIMEOUT_FROM_SANDBOX",
            "timestamp_resolution": "milliseconds (hourly .bi5 tick bid/ask archives)",
            "fields": {
                "individual_trades": False,
                "aggressive_buy_sell_volume": False,
                "bid_ask": True,
                "spread": True,
                "order_book": False,
                "l2_depth": False,
                "buyer_seller_imbalance": False,
                "liquidity_change": True,
                "trade_imbalance": False,
                "volume_delta": False,
                "order_flow_imbalance": False,
                "liquidity_imbalance": True,
                "trade_frequency": False,
                "flow_acceleration": False,
                "spread_changes": True,
                "intrabar_volatility": True,
            },
            "limitations": "HTTP probe timed out from sandbox environment; no FX data downloaded or fabricated.",
        },
    ]
    return {
        "xglobal_dependency_count": 0,
        "paid_mandatory_dependency_count": 0,
        "fields_audited": list(MICROSTRUCTURE_FIELDS_16),
        "sources": sources,
        "market_compatibility_matrix": build_market_compatibility_matrix(),
    }


# =====================================================================
# 2. CAUSAL EVENT-STREAM INTEGRITY & ORDER BOOK RECONSTRUCTION
# =====================================================================

def normalize_timestamp_ms(ts: int | float) -> int:
    """Normalize epoch timestamps in seconds, milliseconds, microseconds, or nanoseconds to ms."""
    val = int(ts)
    if val <= 0:
        raise ValueError(f"Invalid non-positive timestamp: {ts}")
    if val >= 10**17:  # nanoseconds
        return val // 1_000_000
    if val >= 10**14:  # microseconds (e.g., Binance Spot 2025+)
        return val // 1_000
    if val < 10**11:   # seconds
        return val * 1_000
    return val


def evaluate_event_stream_integrity(
    events: Sequence[Mapping[str, Any]],
    bar_close_ts: int | None = None,
) -> dict[str, Any]:
    """Audit raw trade or book event stream for duplicates, out-of-order, delayed, or invalid timestamps."""
    seen_ids: set[Any] = set()
    duplicate_count = 0
    out_of_order_count = 0
    delayed_count = 0
    inconsistent_ts_count = 0
    invalid_value_count = 0
    accepted: list[dict[str, Any]] = []
    latencies_ms: list[float] = []
    prev_ts: int | None = None

    for ev in events:
        ev_id = ev.get("event_id")
        if ev_id is not None:
            if ev_id in seen_ids:
                duplicate_count += 1
                continue
            seen_ids.add(ev_id)

        raw_ts = ev.get("event_ts")
        if raw_ts is None or int(raw_ts) <= 0:
            inconsistent_ts_count += 1
            continue
        ts_ms = normalize_timestamp_ms(raw_ts)

        raw_rx = ev.get("receive_ts")
        rx_ms: int | None = None
        if raw_rx is not None:
            if int(raw_rx) <= 0:
                inconsistent_ts_count += 1
                continue
            rx_ms = normalize_timestamp_ms(raw_rx)
            if rx_ms < ts_ms:
                inconsistent_ts_count += 1
                continue
            latencies_ms.append(float(rx_ms - ts_ms))

        price = ev.get("price")
        qty = ev.get("qty")
        if price is not None and (not math.isfinite(float(price)) or float(price) <= 0.0):
            invalid_value_count += 1
            continue
        if qty is not None and (not math.isfinite(float(qty)) or float(qty) < 0.0):
            invalid_value_count += 1
            continue

        if prev_ts is not None and ts_ms < prev_ts:
            out_of_order_count += 1
        prev_ts = ts_ms if prev_ts is None else max(prev_ts, ts_ms)

        # Strict causal availability at decision time bar_close_ts:
        # Both event_ts and receive_ts (when present) must be <= bar_close_ts!
        if bar_close_ts is not None:
            effective_avail = rx_ms if rx_ms is not None else ts_ms
            if ts_ms > bar_close_ts or effective_avail > bar_close_ts:
                delayed_count += 1
                continue

        clean = dict(ev)
        clean["event_ts"] = ts_ms
        if rx_ms is not None:
            clean["receive_ts"] = rx_ms
        accepted.append(clean)

    accepted.sort(key=lambda x: (x["event_ts"], str(x.get("event_id", ""))))
    lat_arr = np.asarray(latencies_ms, dtype=np.float64) if latencies_ms else np.empty(0)
    return {
        "input_count": len(events),
        "accepted_count": len(accepted),
        "duplicate_count": duplicate_count,
        "out_of_order_count": out_of_order_count,
        "delayed_excluded_count": delayed_count,
        "inconsistent_ts_count": inconsistent_ts_count,
        "invalid_value_count": invalid_value_count,
        "latency_ms_p50": float(np.percentile(lat_arr, 50)) if lat_arr.size else None,
        "latency_ms_p95": float(np.percentile(lat_arr, 95)) if lat_arr.size else None,
        "latency_ms_max": float(np.max(lat_arr)) if lat_arr.size else None,
        "accepted_events": accepted,
    }


def reconstruct_order_book_snapshot(
    bids: Sequence[tuple[float, float]],
    asks: Sequence[tuple[float, float]],
    depth_levels: int = 5,
) -> dict[str, Any]:
    """Reconstruct and validate an L1/L2 order book snapshot (bids desc, asks asc, non-crossed)."""
    clean_bids = [(float(p), float(q)) for p, q in bids if float(p) > 0.0 and float(q) > 0.0]
    clean_asks = [(float(p), float(q)) for p, q in asks if float(p) > 0.0 and float(q) > 0.0]
    if not clean_bids or not clean_asks:
        raise ValueError("Order book snapshot requires non-empty positive bids and asks.")

    clean_bids.sort(key=lambda x: x[0], reverse=True)
    clean_asks.sort(key=lambda x: x[0])

    best_bid, top_bid_qty = clean_bids[0]
    best_ask, top_ask_qty = clean_asks[0]
    if best_ask < best_bid:
        raise ValueError(f"Crossed order book detected: best_bid={best_bid} > best_ask={best_ask}")

    mid = 0.5 * (best_bid + best_ask)
    spread = best_ask - best_bid
    spread_bps = 10_000.0 * spread / max(mid, EPS)
    top_liq_imb = (top_bid_qty - top_ask_qty) / max(top_bid_qty + top_ask_qty, EPS)

    k = max(1, int(depth_levels))
    depth_bid = sum(q for _, q in clean_bids[:k])
    depth_ask = sum(q for _, q in clean_asks[:k])
    depth_liq_imb = (depth_bid - depth_ask) / max(depth_bid + depth_ask, EPS)

    return {
        "best_bid": best_bid,
        "best_ask": best_ask,
        "mid_price": mid,
        "spread": spread,
        "spread_bps": spread_bps,
        "top_bid_qty": top_bid_qty,
        "top_ask_qty": top_ask_qty,
        "liquidity_imbalance_l1": top_liq_imb,
        "depth_bid_k": depth_bid,
        "depth_ask_k": depth_ask,
        "liquidity_imbalance_l2": depth_liq_imb,
        "levels_used": min(k, len(clean_bids), len(clean_asks)),
        "bids_sorted": clean_bids[:k],
        "asks_sorted": clean_asks[:k],
    }


def build_microstructure_bars_from_trades(
    trades: Sequence[Mapping[str, Any]],
    klines: Sequence[Mapping[str, Any]],
    book_events: Sequence[Mapping[str, Any]] | None = None,
    large_trade_quantile: float = 0.90,
) -> dict[str, Any]:
    """Strictly causal aggregation of trade and optional bookTicker streams onto M1 klines.

    Every bar i only consumes events with event_ts in [open_ts, close_ts] AND
    (receive_ts is None or receive_ts <= close_ts), preventing delayed-event leakage.
    """
    n = len(klines)
    if n == 0:
        raise ValueError("klines must be non-empty.")

    # Sort klines chronologically
    ordered_klines = sorted(klines, key=lambda r: normalize_timestamp_ms(r["open_ts"]))
    open_ts = np.array([normalize_timestamp_ms(r["open_ts"]) for r in ordered_klines], dtype=np.int64)
    close_ts = np.array(
        [normalize_timestamp_ms(r.get("close_ts", int(open_ts[i]) + 59_999)) for i, r in enumerate(ordered_klines)],
        dtype=np.int64,
    )
    o = np.array([float(r["open"]) for r in ordered_klines], dtype=np.float64)
    h = np.array([float(r["high"]) for r in ordered_klines], dtype=np.float64)
    l = np.array([float(r["low"]) for r in ordered_klines], dtype=np.float64)
    c = np.array([float(r["close"]) for r in ordered_klines], dtype=np.float64)
    v = np.array([float(r["volume"]) for r in ordered_klines], dtype=np.float64)

    trade_audit = evaluate_event_stream_integrity(trades)
    clean_trades = trade_audit["accepted_events"]

    buy_vol = np.zeros(n, dtype=np.float64)
    sell_vol = np.zeros(n, dtype=np.float64)
    buy_count = np.zeros(n, dtype=np.float64)
    sell_count = np.zeros(n, dtype=np.float64)
    large_buy_vol = np.zeros(n, dtype=np.float64)
    large_sell_vol = np.zeros(n, dtype=np.float64)
    intrabar_rv = np.zeros(n, dtype=np.float64)
    vwap_num = np.zeros(n, dtype=np.float64)
    vwap_den = np.zeros(n, dtype=np.float64)
    delayed_trades_excluded = 0

    # Group trades by bar using searchsorted on open_ts; causal rolling large-trade threshold
    bar_trade_lists: list[list[dict[str, Any]]] = [[] for _ in range(n)]
    for tr in clean_trades:
        ts_ms = int(tr["event_ts"])
        idx = int(np.searchsorted(open_ts, ts_ms, side="right")) - 1
        if idx < 0 or idx >= n or ts_ms > close_ts[idx]:
            continue
        rx_ms = tr.get("receive_ts")
        if rx_ms is not None and int(rx_ms) > close_ts[idx]:
            delayed_trades_excluded += 1
            continue
        bar_trade_lists[idx].append(tr)

    recent_qtys: list[float] = []
    for i in range(n):
        tr_list = bar_trade_lists[i]
        # Causal threshold computed strictly from PRIOR bars (fallback to median of first bar only at i=0)
        if len(recent_qtys) >= 20:
            large_thr = float(np.quantile(recent_qtys[-2000:], large_trade_quantile))
        else:
            large_thr = float("inf")
        prev_p: float | None = None
        sq_ret_sum = 0.0
        for tr in tr_list:
            p = float(tr["price"])
            q = float(tr["qty"])
            is_buyer_maker = bool(tr.get("is_buyer_maker", False))
            # Binance/standard convention: is_buyer_maker=False => aggressive BUY; True => aggressive SELL
            if not is_buyer_maker:
                buy_vol[i] += q
                buy_count[i] += 1.0
                if q >= large_thr:
                    large_buy_vol[i] += q
            else:
                sell_vol[i] += q
                sell_count[i] += 1.0
                if q >= large_thr:
                    large_sell_vol[i] += q
            vwap_num[i] += p * q
            vwap_den[i] += q
            if prev_p is not None and prev_p > 0.0 and p > 0.0:
                lr = math.log(p / prev_p)
                sq_ret_sum += lr * lr
            prev_p = p
            recent_qtys.append(q)
        intrabar_rv[i] = math.sqrt(sq_ret_sum)
        if len(recent_qtys) > 4000:
            recent_qtys = recent_qtys[-2000:]

    has_book = book_events is not None and len(book_events) > 0
    bid = np.full(n, np.nan, dtype=np.float64)
    ask = np.full(n, np.nan, dtype=np.float64)
    bid_qty = np.full(n, np.nan, dtype=np.float64)
    ask_qty = np.full(n, np.nan, dtype=np.float64)
    spread_bps = np.full(n, np.nan, dtype=np.float64)
    mean_spread_bps = np.full(n, np.nan, dtype=np.float64)
    max_spread_bps = np.full(n, np.nan, dtype=np.float64)
    mean_liq_imb = np.full(n, np.nan, dtype=np.float64)
    ofi_book = np.zeros(n, dtype=np.float64)
    delayed_book_excluded = 0
    book_audit: dict[str, Any] | None = None

    if has_book and book_events is not None:
        book_audit = evaluate_event_stream_integrity(book_events)
        clean_book = book_audit["accepted_events"]
        bar_book_lists: list[list[dict[str, Any]]] = [[] for _ in range(n)]
        for ev in clean_book:
            ts_ms = int(ev["event_ts"])
            idx = int(np.searchsorted(open_ts, ts_ms, side="right")) - 1
            if idx < 0 or idx >= n or ts_ms > close_ts[idx]:
                continue
            rx_ms = ev.get("receive_ts")
            if rx_ms is not None and int(rx_ms) > close_ts[idx]:
                delayed_book_excluded += 1
                continue
            bar_book_lists[idx].append(ev)

        prev_b = np.nan
        prev_bq = np.nan
        prev_a = np.nan
        prev_aq = np.nan
        for i in range(n):
            blist = bar_book_lists[i]
            if not blist:
                if i > 0 and np.isfinite(bid[i - 1]):
                    bid[i], ask[i] = bid[i - 1], ask[i - 1]
                    bid_qty[i], ask_qty[i] = bid_qty[i - 1], ask_qty[i - 1]
                    spread_bps[i] = spread_bps[i - 1]
                    mean_spread_bps[i] = spread_bps[i - 1]
                    max_spread_bps[i] = spread_bps[i - 1]
                    mean_liq_imb[i] = mean_liq_imb[i - 1]
                continue
            sp_sum = 0.0
            sp_max = 0.0
            li_sum = 0.0
            ofi_sum = 0.0
            valid_cnt = 0
            for ev in blist:
                bp = float(ev["best_bid"])
                bq = float(ev["best_bid_qty"])
                ap = float(ev["best_ask"])
                aq = float(ev["best_ask_qty"])
                if bp <= 0.0 or ap < bp or bq < 0.0 or aq < 0.0:
                    continue
                mid = 0.5 * (bp + ap)
                sp = 10_000.0 * (ap - bp) / max(mid, EPS)
                li = (bq - aq) / max(bq + aq, EPS)
                if np.isfinite(prev_b):
                    # Cont-Kukanov-Stoikov (2014) top-of-book Order Flow Imbalance
                    e_bid = bq if bp > prev_b else (bq - prev_bq if bp == prev_b else -prev_bq)
                    e_ask = -aq if ap > prev_a else (prev_aq - aq if ap == prev_a else prev_aq)
                    ofi_sum += (e_bid + e_ask)
                prev_b, prev_bq, prev_a, prev_aq = bp, bq, ap, aq
                sp_sum += sp
                if sp > sp_max:
                    sp_max = sp
                li_sum += li
                valid_cnt += 1
            if valid_cnt > 0:
                bid[i], ask[i] = prev_b, prev_a
                bid_qty[i], ask_qty[i] = prev_bq, prev_aq
                mid_last = 0.5 * (prev_b + prev_a)
                spread_bps[i] = 10_000.0 * (prev_a - prev_b) / max(mid_last, EPS)
                mean_spread_bps[i] = sp_sum / valid_cnt
                max_spread_bps[i] = sp_max
                mean_liq_imb[i] = li_sum / valid_cnt
                ofi_book[i] = ofi_sum

    vwap = np.where(vwap_den > EPS, vwap_num / np.maximum(vwap_den, EPS), c)
    return {
        "t": open_ts,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "buy_count": buy_count,
        "sell_count": sell_count,
        "trade_count": buy_count + sell_count,
        "large_buy_vol": large_buy_vol,
        "large_sell_vol": large_sell_vol,
        "intrabar_rv": intrabar_rv,
        "vwap": vwap,
        "has_book": has_book,
        "bid": bid,
        "ask": ask,
        "bid_qty": bid_qty,
        "ask_qty": ask_qty,
        "spread_bps": spread_bps,
        "mean_spread_bps": mean_spread_bps,
        "max_spread_bps": max_spread_bps,
        "mean_liq_imb": mean_liq_imb,
        "ofi_book": ofi_book,
        "integrity": {
            "trade_input_count": trade_audit["input_count"],
            "trade_accepted_count": trade_audit["accepted_count"],
            "trade_duplicates": trade_audit["duplicate_count"],
            "trade_out_of_order": trade_audit["out_of_order_count"],
            "trade_delayed_excluded": delayed_trades_excluded,
            "trade_inconsistent_ts": trade_audit["inconsistent_ts_count"],
            "book_input_count": book_audit["input_count"] if book_audit else 0,
            "book_duplicates": book_audit["duplicate_count"] if book_audit else 0,
            "book_out_of_order": book_audit["out_of_order_count"] if book_audit else 0,
            "book_delayed_excluded": delayed_book_excluded,
            "book_latency_ms_p50": book_audit["latency_ms_p50"] if book_audit else None,
            "book_latency_ms_p95": book_audit["latency_ms_p95"] if book_audit else None,
            "book_latency_ms_max": book_audit["latency_ms_max"] if book_audit else None,
        },
    }


def load_binance_vision_microstructure_dataset(
    data_dir: str | Path,
    symbol: str,
    dates: Sequence[str],
    market: str,
    include_book_ticker: bool = False,
) -> dict[str, Any]:
    """Stream real Binance Public Data Vision ZIP archives into strictly causal M1 microstructure bars.

    Processes multi-million-row aggTrades and bookTicker ZIPs in constant memory without
    storing raw ticks in RAM. Strictly validates market isolation.
    """
    validate_market_isolation(market, market, DATA_CLASS_TRADES, DATA_PROVENANCE_REAL_PUBLIC)
    base = Path(data_dir)
    klines_rows: list[dict[str, Any]] = []
    kline_ts_seen: set[int] = set()
    kline_dups = 0

    for dt in dates:
        kz = base / f"{symbol}-1m-{dt}.zip"
        if not kz.exists():
            raise FileNotFoundError(f"Missing klines archive: {kz}")
        with zipfile.ZipFile(kz) as zf:
            name = zf.namelist()[0]
            with zf.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
                for row in reader:
                    if not row or not row[0][0].isdigit():
                        continue
                    ots = normalize_timestamp_ms(int(row[0]))
                    if ots in kline_ts_seen:
                        kline_dups += 1
                        continue
                    kline_ts_seen.add(ots)
                    cts = normalize_timestamp_ms(int(row[6]))
                    klines_rows.append({
                        "open_ts": ots,
                        "close_ts": cts,
                        "open": float(row[1]),
                        "high": float(row[2]),
                        "low": float(row[3]),
                        "close": float(row[4]),
                        "volume": float(row[5]),
                    })

    klines_rows.sort(key=lambda r: r["open_ts"])
    n = len(klines_rows)
    open_ts = np.array([r["open_ts"] for r in klines_rows], dtype=np.int64)
    close_ts = np.array([r["close_ts"] for r in klines_rows], dtype=np.int64)
    o = np.array([r["open"] for r in klines_rows], dtype=np.float64)
    h = np.array([r["high"] for r in klines_rows], dtype=np.float64)
    l = np.array([r["low"] for r in klines_rows], dtype=np.float64)
    c = np.array([r["close"] for r in klines_rows], dtype=np.float64)
    v = np.array([r["volume"] for r in klines_rows], dtype=np.float64)

    t_start = int(open_ts[0])
    step_ms = 60_000
    ts_to_idx = {int(open_ts[i]): i for i in range(n)}
    gaps = int(np.sum(np.diff(open_ts) != step_ms))

    buy_vol = np.zeros(n, dtype=np.float64)
    sell_vol = np.zeros(n, dtype=np.float64)
    buy_count = np.zeros(n, dtype=np.float64)
    sell_count = np.zeros(n, dtype=np.float64)
    large_buy_vol = np.zeros(n, dtype=np.float64)
    large_sell_vol = np.zeros(n, dtype=np.float64)
    sq_ret_sum = np.zeros(n, dtype=np.float64)
    prev_bar_price = np.full(n, np.nan, dtype=np.float64)
    vwap_num = np.zeros(n, dtype=np.float64)
    vwap_den = np.zeros(n, dtype=np.float64)

    trade_total = 0
    trade_dups = 0
    trade_ooo = 0
    last_tid = -1
    last_ts = -1
    ts_unit_detected = "ms"
    # Causal rolling large-trade size threshold updated at bar boundaries using previous bar's mean*3
    running_trade_qty_sum = 0.0
    running_trade_qty_cnt = 0
    current_large_thr = float("inf")
    last_bar_idx_seen = -1

    for dt in dates:
        az = base / f"{symbol}-aggTrades-{dt}.zip"
        if not az.exists():
            raise FileNotFoundError(f"Missing aggTrades archive: {az}")
        with zipfile.ZipFile(az) as zf:
            name = zf.namelist()[0]
            with zf.open(name) as fh:
                reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
                for row in reader:
                    if not row or not row[0][0].isdigit():
                        continue
                    trade_total += 1
                    tid = int(row[0])
                    if tid == last_tid:
                        trade_dups += 1
                        continue
                    last_tid = tid
                    raw_ts = int(row[5])
                    if raw_ts >= 10**14:
                        ts_unit_detected = "us_normalized_to_ms"
                        ts_ms = raw_ts // 1_000
                    else:
                        ts_ms = raw_ts
                    if ts_ms < last_ts:
                        trade_ooo += 1
                    else:
                        last_ts = ts_ms
                    bucket_ts = (ts_ms // step_ms) * step_ms
                    idx = ts_to_idx.get(bucket_ts, -1)
                    if idx < 0:
                        continue
                    if idx > last_bar_idx_seen:
                        if running_trade_qty_cnt >= 50:
                            current_large_thr = 3.0 * (running_trade_qty_sum / running_trade_qty_cnt)
                        last_bar_idx_seen = idx
                    p = float(row[1])
                    q = float(row[2])
                    is_bm = row[6].strip().lower() == "true"
                    if not is_bm:
                        buy_vol[idx] += q
                        buy_count[idx] += 1.0
                        if q >= current_large_thr:
                            large_buy_vol[idx] += q
                    else:
                        sell_vol[idx] += q
                        sell_count[idx] += 1.0
                        if q >= current_large_thr:
                            large_sell_vol[idx] += q
                    vwap_num[idx] += p * q
                    vwap_den[idx] += q
                    pp = prev_bar_price[idx]
                    if np.isfinite(pp) and pp > 0.0 and p > 0.0:
                        lr = math.log(p / pp)
                        sq_ret_sum[idx] += lr * lr
                    prev_bar_price[idx] = p
                    running_trade_qty_sum += q
                    running_trade_qty_cnt += 1

    intrabar_rv = np.sqrt(sq_ret_sum)
    vwap = np.where(vwap_den > EPS, vwap_num / np.maximum(vwap_den, EPS), c)

    has_book = False
    bid = np.full(n, np.nan, dtype=np.float64)
    ask = np.full(n, np.nan, dtype=np.float64)
    bid_qty = np.full(n, np.nan, dtype=np.float64)
    ask_qty = np.full(n, np.nan, dtype=np.float64)
    spread_bps = np.full(n, np.nan, dtype=np.float64)
    mean_spread_bps = np.full(n, np.nan, dtype=np.float64)
    max_spread_bps = np.full(n, np.nan, dtype=np.float64)
    mean_liq_imb = np.full(n, np.nan, dtype=np.float64)
    ofi_book = np.zeros(n, dtype=np.float64)
    book_total = 0
    book_dups = 0
    book_ooo = 0
    book_delayed = 0
    lat_sample: list[int] = []

    if include_book_ticker:
        sp_sum = np.zeros(n, dtype=np.float64)
        sp_max = np.zeros(n, dtype=np.float64)
        li_sum = np.zeros(n, dtype=np.float64)
        b_cnt = np.zeros(n, dtype=np.int64)
        prev_b = np.nan
        prev_bq = np.nan
        prev_a = np.nan
        prev_aq = np.nan
        last_uid = -1
        last_bts = -1

        for dt in dates:
            bz = base / f"{symbol}-bookTicker-{dt}.zip"
            if not bz.exists():
                continue
            has_book = True
            with zipfile.ZipFile(bz) as zf:
                name = zf.namelist()[0]
                with zf.open(name) as fh:
                    reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8"))
                    for row in reader:
                        if not row or not row[0][0].isdigit():
                            continue
                        book_total += 1
                        uid = int(row[0])
                        if uid == last_uid:
                            book_dups += 1
                            continue
                        last_uid = uid
                        tx_ts = int(row[5])
                        ev_ts = int(row[6])
                        if tx_ts < last_bts:
                            book_ooo += 1
                        else:
                            last_bts = tx_ts
                        if book_total % 500 == 0 and ev_ts >= tx_ts:
                            lat_sample.append(ev_ts - tx_ts)
                        bucket_ts = (tx_ts // step_ms) * step_ms
                        idx = ts_to_idx.get(bucket_ts, -1)
                        if idx < 0:
                            continue
                        # Strictly causal: if event_time > close_ts of bar, exclude from bar idx!
                        if ev_ts > close_ts[idx]:
                            book_delayed += 1
                            continue
                        bp = float(row[1])
                        bq = float(row[2])
                        ap = float(row[3])
                        aq = float(row[4])
                        if bp <= 0.0 or ap < bp:
                            continue
                        mid = 0.5 * (bp + ap)
                        sp = 10_000.0 * (ap - bp) / max(mid, EPS)
                        li = (bq - aq) / max(bq + aq, EPS)
                        if np.isfinite(prev_b):
                            e_bid = bq if bp > prev_b else (bq - prev_bq if bp == prev_b else -prev_bq)
                            e_ask = -aq if ap > prev_a else (prev_aq - aq if ap == prev_a else prev_aq)
                            ofi_book[idx] += (e_bid + e_ask)
                        prev_b, prev_bq, prev_a, prev_aq = bp, bq, ap, aq
                        bid[idx], ask[idx] = bp, ap
                        bid_qty[idx], ask_qty[idx] = bq, aq
                        spread_bps[idx] = sp
                        sp_sum[idx] += sp
                        if sp > sp_max[idx]:
                            sp_max[idx] = sp
                        li_sum[idx] += li
                        b_cnt[idx] += 1

        if has_book:
            for i in range(n):
                if b_cnt[i] > 0:
                    mean_spread_bps[i] = sp_sum[i] / b_cnt[i]
                    max_spread_bps[i] = sp_max[i]
                    mean_liq_imb[i] = li_sum[i] / b_cnt[i]
                elif i > 0 and np.isfinite(bid[i - 1]):
                    bid[i], ask[i] = bid[i - 1], ask[i - 1]
                    bid_qty[i], ask_qty[i] = bid_qty[i - 1], ask_qty[i - 1]
                    spread_bps[i] = spread_bps[i - 1]
                    mean_spread_bps[i] = mean_spread_bps[i - 1]
                    max_spread_bps[i] = max_spread_bps[i - 1]
                    mean_liq_imb[i] = mean_liq_imb[i - 1]

    lat_arr = np.asarray(lat_sample, dtype=np.float64) if lat_sample else np.empty(0)
    return {
        "symbol": symbol,
        "market": market,
        "dates": list(dates),
        "provenance": DATA_PROVENANCE_REAL_PUBLIC,
        "t": open_ts,
        "close_ts": close_ts,
        "o": o,
        "h": h,
        "l": l,
        "c": c,
        "v": v,
        "buy_vol": buy_vol,
        "sell_vol": sell_vol,
        "buy_count": buy_count,
        "sell_count": sell_count,
        "trade_count": buy_count + sell_count,
        "large_buy_vol": large_buy_vol,
        "large_sell_vol": large_sell_vol,
        "intrabar_rv": intrabar_rv,
        "vwap": vwap,
        "has_book": has_book,
        "bid": bid,
        "ask": ask,
        "bid_qty": bid_qty,
        "ask_qty": ask_qty,
        "spread_bps": spread_bps,
        "mean_spread_bps": mean_spread_bps,
        "max_spread_bps": max_spread_bps,
        "mean_liq_imb": mean_liq_imb,
        "ofi_book": ofi_book,
        "quality": {
            "m1_bars": n,
            "start_utc": datetime.fromtimestamp(t_start / 1000.0, tz=timezone.utc).isoformat(),
            "end_utc": datetime.fromtimestamp(int(close_ts[-1]) / 1000.0, tz=timezone.utc).isoformat(),
            "kline_duplicates": kline_dups,
            "kline_gaps": gaps,
            "timestamp_unit": ts_unit_detected,
            "trade_total_rows": trade_total,
            "trade_duplicates": trade_dups,
            "trade_out_of_order": trade_ooo,
            "has_book": has_book,
            "book_total_rows": book_total,
            "book_duplicates": book_dups,
            "book_out_of_order": book_ooo,
            "book_delayed_excluded": book_delayed,
            "book_latency_ms_p50": float(np.percentile(lat_arr, 50)) if lat_arr.size else None,
            "book_latency_ms_p95": float(np.percentile(lat_arr, 95)) if lat_arr.size else None,
            "book_latency_ms_p99": float(np.percentile(lat_arr, 99)) if lat_arr.size else None,
            "book_latency_ms_max": float(np.max(lat_arr)) if lat_arr.size else None,
        },
    }


def aggregate_microstructure_m1_to_timeframe(
    m1_bars: Mapping[str, Any],
    tf: str,
) -> dict[str, Any]:
    """Aggregate M1 microstructure bars into strictly COMPLETE M1, M5, or M15 buckets."""
    tf_u = tf.upper()
    if tf_u not in TIMEFRAME_MINUTES:
        raise ValueError(f"Unsupported timeframe: {tf}")
    if tf_u == "M1":
        return dict(m1_bars)

    mins = TIMEFRAME_MINUTES[tf_u]
    bucket_ms = mins * 60_000
    t = np.asarray(m1_bars["t"], dtype=np.int64)
    close_ts = np.asarray(m1_bars["close_ts"], dtype=np.int64)
    buckets = (t // bucket_ms) * bucket_ms

    out_lists: dict[str, list[Any]] = {
        k: [] for k in (
            "t", "close_ts", "o", "h", "l", "c", "v",
            "buy_vol", "sell_vol", "buy_count", "sell_count", "trade_count",
            "large_buy_vol", "large_sell_vol", "intrabar_rv", "vwap",
            "bid", "ask", "bid_qty", "ask_qty", "spread_bps",
            "mean_spread_bps", "max_spread_bps", "mean_liq_imb", "ofi_book",
        )
    }
    has_book = bool(m1_bars.get("has_book", False))
    incomplete_discarded = 0

    n = len(t)
    i = 0
    while i < n:
        b = buckets[i]
        j = i + 1
        while j < n and buckets[j] == b:
            j += 1
        if (j - i) == mins and int(t[j - 1] - t[i]) == (mins - 1) * 60_000:
            sl = slice(i, j)
            out_lists["t"].append(int(b))
            out_lists["close_ts"].append(int(close_ts[j - 1]))
            out_lists["o"].append(float(m1_bars["o"][i]))
            out_lists["h"].append(float(np.max(m1_bars["h"][sl])))
            out_lists["l"].append(float(np.min(m1_bars["l"][sl])))
            out_lists["c"].append(float(m1_bars["c"][j - 1]))
            out_lists["v"].append(float(np.sum(m1_bars["v"][sl])))
            out_lists["buy_vol"].append(float(np.sum(m1_bars["buy_vol"][sl])))
            out_lists["sell_vol"].append(float(np.sum(m1_bars["sell_vol"][sl])))
            out_lists["buy_count"].append(float(np.sum(m1_bars["buy_count"][sl])))
            out_lists["sell_count"].append(float(np.sum(m1_bars["sell_count"][sl])))
            out_lists["trade_count"].append(float(np.sum(m1_bars["trade_count"][sl])))
            out_lists["large_buy_vol"].append(float(np.sum(m1_bars["large_buy_vol"][sl])))
            out_lists["large_sell_vol"].append(float(np.sum(m1_bars["large_sell_vol"][sl])))
            out_lists["intrabar_rv"].append(float(math.sqrt(float(np.sum(np.square(m1_bars["intrabar_rv"][sl]))))))
            v_slice = np.asarray(m1_bars["v"][sl], dtype=np.float64)
            v_sum = float(np.sum(v_slice))
            out_lists["vwap"].append(
                float(np.sum(np.asarray(m1_bars["vwap"][sl]) * v_slice) / v_sum)
                if v_sum > EPS else float(m1_bars["c"][j - 1])
            )
            if has_book:
                out_lists["bid"].append(float(m1_bars["bid"][j - 1]))
                out_lists["ask"].append(float(m1_bars["ask"][j - 1]))
                out_lists["bid_qty"].append(float(m1_bars["bid_qty"][j - 1]))
                out_lists["ask_qty"].append(float(m1_bars["ask_qty"][j - 1]))
                out_lists["spread_bps"].append(float(m1_bars["spread_bps"][j - 1]))
                out_lists["mean_spread_bps"].append(float(np.nanmean(m1_bars["mean_spread_bps"][sl])))
                out_lists["max_spread_bps"].append(float(np.nanmax(m1_bars["max_spread_bps"][sl])))
                out_lists["mean_liq_imb"].append(float(np.nanmean(m1_bars["mean_liq_imb"][sl])))
                out_lists["ofi_book"].append(float(np.sum(m1_bars["ofi_book"][sl])))
            else:
                for bk in ("bid", "ask", "bid_qty", "ask_qty", "spread_bps", "mean_spread_bps", "max_spread_bps", "mean_liq_imb"):
                    out_lists[bk].append(float("nan"))
                out_lists["ofi_book"].append(0.0)
        else:
            incomplete_discarded += 1
        i = j

    res: dict[str, Any] = {
        "symbol": m1_bars.get("symbol", "UNKNOWN"),
        "market": m1_bars.get("market", MARKET_CRYPTO_SPOT),
        "provenance": m1_bars.get("provenance", DATA_PROVENANCE_REAL_PUBLIC),
        "timeframe": tf_u,
        "has_book": has_book,
        "incomplete_buckets_discarded": incomplete_discarded,
    }
    for k, vals in out_lists.items():
        dtype = np.int64 if k in ("t", "close_ts") else np.float64
        res[k] = np.asarray(vals, dtype=dtype)
    return res


# =====================================================================
# 3. CAUSAL MICROSTRUCTURE HYPOTHESES H1–H8 & ANTI-LEAKAGE AUDIT
# =====================================================================

def _causal_zscore(x: np.ndarray, window: int = 20) -> np.ndarray:
    mu = _rolling_mean_fast(x, window)
    sd = _rolling_std_causal(x, window)
    return np.clip((x - mu) / np.maximum(sd, EPS), -6.0, 6.0)


def _causal_align_higher_tf(
    base_close_ts: np.ndarray,
    htf_close_ts: np.ndarray,
    htf_values: np.ndarray,
) -> np.ndarray:
    """Strictly causal alignment: at bar i (base_close_ts[i]), read ONLY the latest
    COMPLETED higher-TF bar with htf_close_ts <= base_close_ts[i]."""
    out = np.zeros(len(base_close_ts), dtype=np.float64)
    if len(htf_close_ts) == 0:
        return out
    idx = np.searchsorted(htf_close_ts, base_close_ts, side="right") - 1
    valid = idx >= 0
    out[valid] = htf_values[idx[valid]]
    return out


def compute_microstructure_hypothesis_features(
    bars: Mapping[str, Any],
    hypothesis_id: str,
    m5_bars: Mapping[str, Any] | None = None,
    m15_bars: Mapping[str, Any] | None = None,
) -> tuple[np.ndarray, list[str], str]:
    """Compute strictly causal feature matrix for Front H hypotheses H1–H8.

    Returns (X, feature_names, availability_status) where availability_status is
    'AVAILABLE' or 'DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK'.
    """
    c = np.asarray(bars["c"], dtype=np.float64)
    o = np.asarray(bars["o"], dtype=np.float64)
    bv = np.asarray(bars["buy_vol"], dtype=np.float64)
    sv = np.asarray(bars["sell_vol"], dtype=np.float64)
    bc = np.asarray(bars["buy_count"], dtype=np.float64)
    sc = np.asarray(bars["sell_count"], dtype=np.float64)
    tc = np.asarray(bars["trade_count"], dtype=np.float64)
    lbv = np.asarray(bars["large_buy_vol"], dtype=np.float64)
    lsv = np.asarray(bars["large_sell_vol"], dtype=np.float64)
    rv = np.asarray(bars["intrabar_rv"], dtype=np.float64)
    vwap = np.asarray(bars["vwap"], dtype=np.float64)
    has_book = bool(bars.get("has_book", False))
    n = len(c)

    tot_vol = np.maximum(bv + sv, EPS)
    ofi = (bv - sv) / tot_vol
    vd = bv - sv

    if hypothesis_id == "H1_ORDER_FLOW_IMBALANCE":
        cols = [
            ofi,
            _causal_zscore(ofi, 20),
            _rolling_mean_fast(ofi, 5),
            (c - vwap) / np.maximum(c, EPS) * 10_000.0,
        ]
        names = ["ofi", "ofi_z20", "ofi_ma5", "close_vs_vwap_bps"]
        if has_book:
            ofi_b = np.nan_to_num(np.asarray(bars["ofi_book"], dtype=np.float64), nan=0.0)
            cols.append(_causal_zscore(ofi_b, 20))
            names.append("book_ofi_z20")
        return np.column_stack(cols), names, "AVAILABLE"

    if hypothesis_id == "H2_VOLUME_DELTA":
        vd_z = _causal_zscore(vd, 20)
        cvd3 = _rolling_mean_fast(vd, 3) * 3.0
        cvd5 = _rolling_mean_fast(vd, 5) * 5.0
        cvd10 = _rolling_mean_fast(vd, 10) * 10.0
        cols = [
            vd_z,
            _causal_zscore(cvd3, 20),
            _causal_zscore(cvd5, 20),
            _causal_zscore(cvd10, 20),
        ]
        return np.column_stack(cols), ["vd_z20", "cvd3_z20", "cvd5_z20", "cvd10_z20"], "AVAILABLE"

    if hypothesis_id == "H3_SPREAD_AND_LIQUIDITY":
        if not has_book:
            return np.zeros((n, 0), dtype=np.float64), [], "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK"
        sp = np.nan_to_num(np.asarray(bars["spread_bps"], dtype=np.float64), nan=0.0)
        msp = np.nan_to_num(np.asarray(bars["mean_spread_bps"], dtype=np.float64), nan=0.0)
        xsp = np.nan_to_num(np.asarray(bars["max_spread_bps"], dtype=np.float64), nan=0.0)
        bq = np.nan_to_num(np.asarray(bars["bid_qty"], dtype=np.float64), nan=0.0)
        aq = np.nan_to_num(np.asarray(bars["ask_qty"], dtype=np.float64), nan=0.0)
        depth = np.log1p(np.maximum(bq + aq, 0.0))
        d_sp = np.diff(sp, prepend=sp[0])
        d_depth = np.diff(depth, prepend=depth[0])
        cols = [sp, _causal_zscore(msp, 20), d_sp, _causal_zscore(xsp, 20), d_depth]
        return np.column_stack(cols), ["spread_bps", "mean_spread_z20", "delta_spread_bps", "max_spread_z20", "delta_log_depth"], "AVAILABLE"

    if hypothesis_id == "H4_AGGRESSIVE_TRADE_FLOW":
        cnt_imb = (bc - sc) / np.maximum(tc, 1.0)
        large_imb = (lbv - lsv) / tot_vol
        large_share = (lbv + lsv) / tot_vol
        tc_z = _causal_zscore(np.log1p(np.maximum(tc, 0.0)), 20)
        cols = [cnt_imb, large_imb, large_share, tc_z]
        return np.column_stack(cols), ["trade_count_imb", "large_trade_imb", "large_trade_share", "trade_intensity_z20"], "AVAILABLE"

    if hypothesis_id == "H5_LIQUIDITY_IMBALANCE":
        if not has_book:
            return np.zeros((n, 0), dtype=np.float64), [], "DATA_BLOCKED_NO_PUBLIC_HISTORICAL_BOOK"
        bq = np.nan_to_num(np.asarray(bars["bid_qty"], dtype=np.float64), nan=0.0)
        aq = np.nan_to_num(np.asarray(bars["ask_qty"], dtype=np.float64), nan=0.0)
        li_last = (bq - aq) / np.maximum(bq + aq, EPS)
        li_mean = np.nan_to_num(np.asarray(bars["mean_liq_imb"], dtype=np.float64), nan=0.0)
        d_li = np.diff(li_mean, prepend=li_mean[0])
        cols = [li_last, li_mean, d_li, _causal_zscore(li_mean, 20)]
        return np.column_stack(cols), ["liq_imb_last", "liq_imb_mean", "delta_liq_imb", "liq_imb_z20"], "AVAILABLE"

    if hypothesis_id == "H6_MICROSTRUCTURE_MOMENTUM":
        d1_ofi = np.diff(ofi, prepend=ofi[0])
        d2_ofi = np.diff(d1_ofi, prepend=d1_ofi[0])
        log_tc = np.log1p(np.maximum(tc, 0.0))
        d1_tc = np.diff(log_tc, prepend=log_tc[0])
        prev_ofi = np.concatenate([[0.0], ofi[:-1]])
        sign_flip = np.where(ofi * prev_ofi < 0.0, np.sign(ofi), 0.0)
        cols = [d1_ofi, d2_ofi, d1_tc, sign_flip]
        return np.column_stack(cols), ["ofi_velocity", "ofi_accel", "trade_rate_velocity", "ofi_sign_flip"], "AVAILABLE"

    if hypothesis_id == "H7_VOLATILITY_FLOW_INTERACTION":
        rv_z = _causal_zscore(rv, 20)
        interaction = ofi * rv_z
        vol_scaled_vd = vd / np.maximum(rv * tot_vol, EPS)
        vol_scaled_vd = np.clip(_causal_zscore(np.tanh(vol_scaled_vd * 0.01), 20), -6.0, 6.0)
        rv_ratio = rv / np.maximum(_rolling_mean_fast(rv, 20), EPS)
        cols = [rv_z, interaction, vol_scaled_vd, np.clip(rv_ratio, 0.0, 5.0)]
        return np.column_stack(cols), ["intrabar_rv_z20", "ofi_x_rv_z", "vol_scaled_vd_z", "intrabar_rv_ratio"], "AVAILABLE"

    if hypothesis_id == "H8_MULTI_SCALE_PREDICTIVE":
        base_ret = (c - o) / np.maximum(o, EPS)
        base_close_ts = np.asarray(bars["close_ts"], dtype=np.int64)
        # Compute strictly causal higher-timeframe OFI and return
        cols = [ofi, base_ret]
        names = ["m1_ofi", "m1_ret"]
        if m5_bars is not None and len(m5_bars["c"]) > 0:
            m5_ofi = (m5_bars["buy_vol"] - m5_bars["sell_vol"]) / np.maximum(m5_bars["buy_vol"] + m5_bars["sell_vol"], EPS)
            m5_ret = (m5_bars["c"] - m5_bars["o"]) / np.maximum(m5_bars["o"], EPS)
            cols.append(_causal_align_higher_tf(base_close_ts, m5_bars["close_ts"], m5_ofi))
            cols.append(_causal_align_higher_tf(base_close_ts, m5_bars["close_ts"], m5_ret))
            names.extend(["m5_completed_ofi", "m5_completed_ret"])
        else:
            cols.append(_rolling_mean_fast(ofi, 5))
            cols.append(_rolling_mean_fast(base_ret, 5))
            names.extend(["scale5_ofi", "scale5_ret"])
        if m15_bars is not None and len(m15_bars["c"]) > 0:
            m15_ofi = (m15_bars["buy_vol"] - m15_bars["sell_vol"]) / np.maximum(m15_bars["buy_vol"] + m15_bars["sell_vol"], EPS)
            m15_ret = (m15_bars["c"] - m15_bars["o"]) / np.maximum(m15_bars["o"], EPS)
            cols.append(_causal_align_higher_tf(base_close_ts, m15_bars["close_ts"], m15_ofi))
            cols.append(_causal_align_higher_tf(base_close_ts, m15_bars["close_ts"], m15_ret))
            names.extend(["m15_completed_ofi", "m15_completed_ret"])
        else:
            cols.append(_rolling_mean_fast(ofi, 15))
            cols.append(_rolling_mean_fast(base_ret, 15))
            names.extend(["scale15_ofi", "scale15_ret"])
        return np.column_stack(cols), names, "AVAILABLE"

    raise ValueError(f"Unknown Front H hypothesis_id: {hypothesis_id}")


def verify_front_h_anti_leakage(bars: Mapping[str, Any]) -> dict[str, Any]:
    """Perturb all OHLCV, trade-flow, and book fields strictly after t_cut and prove max_diff == 0.0."""
    n = len(bars["c"])
    t_cut = max(30, int(n * 0.6))
    perturbed = {k: (np.array(v, copy=True) if isinstance(v, np.ndarray) else v) for k, v in bars.items()}
    for key in ("o", "h", "l", "c", "v", "buy_vol", "sell_vol", "buy_count", "sell_count",
                "trade_count", "large_buy_vol", "large_sell_vol", "intrabar_rv", "vwap", "ofi_book"):
        if key in perturbed and isinstance(perturbed[key], np.ndarray):
            perturbed[key][t_cut + 1:] = perturbed[key][t_cut + 1:] * 1.75 + 12.34
    if bool(perturbed.get("has_book", False)):
        for key in ("bid", "ask", "bid_qty", "ask_qty", "spread_bps", "mean_spread_bps", "max_spread_bps", "mean_liq_imb"):
            if key in perturbed and isinstance(perturbed[key], np.ndarray):
                perturbed[key][t_cut + 1:] = np.nan_to_num(perturbed[key][t_cut + 1:], nan=1.0) * 1.5 + 3.21

    m5_orig = aggregate_microstructure_m1_to_timeframe(bars, "M5") if bars.get("timeframe", "M1") == "M1" else None
    m15_orig = aggregate_microstructure_m1_to_timeframe(bars, "M15") if bars.get("timeframe", "M1") == "M1" else None
    m5_pert = aggregate_microstructure_m1_to_timeframe(perturbed, "M5") if perturbed.get("timeframe", "M1") == "M1" else None
    m15_pert = aggregate_microstructure_m1_to_timeframe(perturbed, "M15") if perturbed.get("timeframe", "M1") == "M1" else None

    per_hyp: dict[str, float] = {}
    max_all = 0.0
    for item in FRONT_H_HYPOTHESES_CATALOG:
        hid = item["id"]
        x0, _, st0 = compute_microstructure_hypothesis_features(bars, hid, m5_orig, m15_orig)
        x1, _, st1 = compute_microstructure_hypothesis_features(perturbed, hid, m5_pert, m15_pert)
        if st0 != "AVAILABLE" or st1 != "AVAILABLE" or x0.shape[1] == 0:
            per_hyp[hid] = 0.0
            continue
        diff = float(np.max(np.abs(np.nan_to_num(x0[:t_cut + 1]) - np.nan_to_num(x1[:t_cut + 1]))))
        per_hyp[hid] = diff
        if diff > max_all:
            max_all = diff

    return {
        "passed": max_all == 0.0,
        "max_abs_diff": max_all,
        "t_cut": t_cut,
        "per_hypothesis_max_diff": per_hyp,
    }


# =====================================================================
# 4. DOCUMENTED COST MODEL & NEW PREDICTIVE TARGETS
# =====================================================================

def evaluate_market_cost_model(
    market: str,
    gross_returns: np.ndarray,
    positions: np.ndarray,
    observed_spread_bps: np.ndarray | None = None,
    fee_bps_per_side: float | None = None,
) -> dict[str, Any]:
    """Evaluate gross vs net return, documented fees, observed spread, slippage sensitivity & drawdown.

    Never invents missing costs: if fee_bps_per_side or observed_spread_bps is unavailable,
    explicitly flags cost_completeness and classifies the economic verdict as INCONCLUSIVE_UNKNOWN_COSTS.
    """
    fee_side = DOCUMENTED_MARKET_FEES_BPS_PER_SIDE.get(market) if fee_bps_per_side is None else fee_bps_per_side
    g = np.asarray(gross_returns, dtype=np.float64)
    pos = np.asarray(positions, dtype=np.float64)
    active = np.abs(pos) > 0.0
    n_trades = int(np.sum(active))

    has_fee = fee_side is not None and math.isfinite(float(fee_side))
    has_spread = (
        observed_spread_bps is not None
        and len(observed_spread_bps) == len(g)
        and bool(np.any(np.isfinite(observed_spread_bps)))
    )

    if not has_fee or not has_spread:
        cost_status = "INCONCLUSIVE_UNKNOWN_COSTS"
        missing_components = []
        if not has_fee:
            missing_components.append("documented_venue_fee_bps")
        if not has_spread:
            missing_components.append("observed_bid_ask_spread_bps")
    else:
        cost_status = "COMPLETE_DOCUMENTED_AND_OBSERVED"
        missing_components = []

    if n_trades == 0:
        return {
            "market": market,
            "n_trades": 0,
            "cost_status": cost_status,
            "missing_cost_components": missing_components,
            "fee_bps_round_trip": (2.0 * float(fee_side)) if has_fee else None,
            "mean_observed_spread_bps": float(np.nanmean(observed_spread_bps)) if has_spread and observed_spread_bps is not None else None,
            "gross_mean_bps": 0.0,
            "net_mean_bps_documented_floor": 0.0,
            "max_drawdown_bps": 0.0,
            "slippage_sensitivity": {},
        }

    gross_trade_bps = (pos[active] * g[active]) * 10_000.0
    fee_rt_bps = 2.0 * float(fee_side) if has_fee else 0.0
    spread_vec = (
        np.nan_to_num(observed_spread_bps[active], nan=float(np.nanmean(observed_spread_bps)))
        if (has_spread and observed_spread_bps is not None)
        else np.zeros(n_trades, dtype=np.float64)
    )

    net_floor = gross_trade_bps - fee_rt_bps - spread_vec
    eq = np.cumsum(net_floor)
    peak = np.maximum.accumulate(np.concatenate([[0.0], eq]))[1:]
    max_dd = float(np.max(peak - eq)) if len(eq) else 0.0

    slip_table: dict[str, dict[str, float]] = {}
    for slip in SLIPPAGE_SENSITIVITY_BPS:
        net_s = net_floor - 2.0 * slip
        slip_table[f"slip_{slip:.1f}bps_per_side"] = {
            "net_mean_bps": float(np.mean(net_s)),
            "net_total_bps": float(np.sum(net_s)),
            "positive_trade_rate": float(np.mean(net_s > 0.0)),
        }

    return {
        "market": market,
        "n_trades": n_trades,
        "cost_status": cost_status,
        "missing_cost_components": missing_components,
        "fee_bps_round_trip": fee_rt_bps if has_fee else None,
        "mean_observed_spread_bps": float(np.mean(spread_vec)) if has_spread else None,
        "gross_mean_bps": float(np.mean(gross_trade_bps)),
        "gross_total_bps": float(np.sum(gross_trade_bps)),
        "net_mean_bps_documented_floor": float(np.mean(net_floor)),
        "net_total_bps_documented_floor": float(np.sum(net_floor)),
        "max_drawdown_bps": max_dd,
        "slippage_sensitivity": slip_table,
    }


def build_new_predictive_targets(
    bars: Mapping[str, Any],
    horizon: int = 5,
    barrier_horizon: int = 10,
    barrier_k: float = 1.0,
    tb_k: float = 1.5,
    fee_bps_round_trip: float = 10.0,
) -> dict[str, Any]:
    """Build economically defined predictive targets STRICTLY SEPARATE from 1-candle binary WR."""
    c = np.asarray(bars["c"], dtype=np.float64)
    h = np.asarray(bars["h"], dtype=np.float64)
    l = np.asarray(bars["l"], dtype=np.float64)
    n = len(c)

    # 1. Continuous 1-bar future log-return
    fut_log_ret = np.full(n, np.nan, dtype=np.float64)
    if n > 1:
        fut_log_ret[:-1] = np.log(np.maximum(c[1:], EPS) / np.maximum(c[:-1], EPS))

    # 2. MFE & MAE over forward window H (for a long direction, in bps)
    mfe_bps = np.full(n, np.nan, dtype=np.float64)
    mae_bps = np.full(n, np.nan, dtype=np.float64)
    for i in range(n - horizon):
        entry = c[i]
        if entry <= 0.0:
            continue
        hi = float(np.max(h[i + 1: i + 1 + horizon]))
        lo = float(np.min(l[i + 1: i + 1 + horizon]))
        mfe_bps[i] = 10_000.0 * (hi - entry) / entry
        mae_bps[i] = 10_000.0 * (entry - lo) / entry

    # Causal entry volatility (reusing Front/Cycle triple_barrier.causal_entry_volatility)
    t_arr = np.asarray(bars["t"], dtype=np.int64)
    bar_ms = int(np.median(np.diff(t_arr))) if len(t_arr) > 1 else 60_000
    sigma = np.maximum(np.nan_to_num(causal_entry_volatility(t_arr, np.asarray(bars["o"], dtype=np.float64), h, l, c, bar_ms=max(bar_ms, 60_000), window=20, min_periods=5), nan=0.0005), 0.0005)

    # 3. First-Passage target (+k*sigma vs -k*sigma symmetric barrier)
    fp_label = np.full(n, np.nan, dtype=np.float64)  # 1.0 = upper hit first, 0.0 = lower hit first
    # 4. Triple Barrier target (+tb_k*sigma, -tb_k*sigma, or vertical expiry sign)
    tb_label = np.full(n, np.nan, dtype=np.float64)
    tb_ret = np.full(n, np.nan, dtype=np.float64)

    for i in range(n - barrier_horizon):
        entry = c[i]
        sig = float(sigma[i])
        if entry <= 0.0 or not math.isfinite(sig) or sig <= 0.0:
            continue
        up_fp = entry * (1.0 + barrier_k * sig)
        dn_fp = entry * (1.0 - barrier_k * sig)
        for step in range(1, barrier_horizon + 1):
            hi_s = h[i + step]
            lo_s = l[i + step]
            if hi_s >= up_fp and lo_s <= dn_fp:
                break  # ambiguous same-bar touch -> NaN
            if hi_s >= up_fp:
                fp_label[i] = 1.0
                break
            if lo_s <= dn_fp:
                fp_label[i] = 0.0
                break

        up_tb = entry * (1.0 + tb_k * sig)
        dn_tb = entry * (1.0 - tb_k * sig)
        hit = False
        for step in range(1, barrier_horizon + 1):
            hi_s = h[i + step]
            lo_s = l[i + step]
            if hi_s >= up_tb and lo_s <= dn_tb:
                hit = True
                break
            if hi_s >= up_tb:
                tb_label[i] = 1.0
                tb_ret[i] = (up_tb - entry) / entry
                hit = True
                break
            if lo_s <= dn_tb:
                tb_label[i] = 0.0
                tb_ret[i] = (dn_tb - entry) / entry
                hit = True
                break
        if not hit:
            r_end = (c[i + barrier_horizon] - entry) / entry
            tb_ret[i] = r_end
            if r_end > 0.0:
                tb_label[i] = 1.0
            elif r_end < 0.0:
                tb_label[i] = 0.0

    # 5. Spread-adjusted movement target (1 if |r_{t+1}| exceeds round-trip cost)
    sp = (
        np.nan_to_num(np.asarray(bars["spread_bps"], dtype=np.float64), nan=0.0)
        if bool(bars.get("has_book", False))
        else np.zeros(n, dtype=np.float64)
    )
    cost_thr = (fee_bps_round_trip + sp) / 10_000.0
    spread_adj_move = np.where(np.isfinite(fut_log_ret), (np.abs(fut_log_ret) > cost_thr).astype(np.float64), np.nan)

    return {
        "separate_from_1candle_directional_wr": True,
        "continuous_log_return_1bar": fut_log_ret,
        "mfe_bps": mfe_bps,
        "mae_bps": mae_bps,
        "first_passage_label": fp_label,
        "triple_barrier_label": tb_label,
        "triple_barrier_return": tb_ret,
        "spread_adjusted_move_exceeds_cost": spread_adj_move,
    }


def _evaluate_binary_oos(
    X: np.ndarray,
    y: np.ndarray,
    n_folds: int = 4,
    embargo: int = 5,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Run strictly causal Purged Walk-Forward logistic regression and return (oos_idx, oos_p, oos_y)."""
    n = len(y)
    splits = purged_walk_forward_splits(n, n_folds=n_folds, embargo_bars=embargo, min_train_bars=min(200, max(60, n // 4)))
    idx_list: list[np.ndarray] = []
    p_list: list[np.ndarray] = []
    y_list: list[np.ndarray] = []

    for tr, te in splits:
        tr_ok = tr[np.isfinite(y[tr]) & np.all(np.isfinite(X[tr]), axis=1)]
        te_ok = te[np.isfinite(y[te]) & np.all(np.isfinite(X[te]), axis=1)]
        if len(tr_ok) < 40 or len(te_ok) < 10:
            continue
        y_tr = y[tr_ok].astype(np.int64)
        if len(np.unique(y_tr)) < 2:
            continue
        scaler = StandardScaler()
        X_tr = scaler.fit_transform(X[tr_ok])
        X_te = scaler.transform(X[te_ok])
        clf = LogisticRegression(max_iter=300, random_state=42)
        clf.fit(X_tr, y_tr)
        p_te = np.clip(clf.predict_proba(X_te)[:, 1], 1e-4, 1.0 - 1e-4)
        idx_list.append(te_ok)
        p_list.append(p_te)
        y_list.append(y[te_ok].astype(np.float64))

    if not idx_list:
        return np.empty(0, dtype=np.int64), np.empty(0, dtype=np.float64), np.empty(0, dtype=np.float64)
    return np.concatenate(idx_list), np.concatenate(p_list), np.concatenate(y_list)


def evaluate_new_predictive_targets_oos(
    bars: Mapping[str, Any],
    X_combined: np.ndarray,
    market: str,
    n_folds: int = 4,
    embargo: int = 5,
) -> dict[str, Any]:
    """Evaluate all new predictive targets OOS, strictly separated from 1-candle directional WR."""
    fee_side = DOCUMENTED_MARKET_FEES_BPS_PER_SIDE.get(market)
    fee_rt = 2.0 * float(fee_side) if fee_side is not None else 0.0
    targets = build_new_predictive_targets(bars, fee_bps_round_trip=fee_rt)
    n = len(bars["c"])
    splits = purged_walk_forward_splits(n, n_folds=n_folds, embargo_bars=embargo, min_train_bars=min(200, max(60, n // 4)))
    sp = np.asarray(bars["spread_bps"], dtype=np.float64) if bool(bars.get("has_book", False)) else None

    # 1. Continuous 1-bar future log-return (Ridge OOS)
    y_cont = targets["continuous_log_return_1bar"]
    cont_pred_l, cont_true_l, cont_idx_l = [], [], []
    for tr, te in splits:
        tr_ok = tr[np.isfinite(y_cont[tr]) & np.all(np.isfinite(X_combined[tr]), axis=1)]
        te_ok = te[np.isfinite(y_cont[te]) & np.all(np.isfinite(X_combined[te]), axis=1)]
        if len(tr_ok) < 40 or len(te_ok) < 10:
            continue
        sc = StandardScaler()
        reg = Ridge(alpha=50.0)
        reg.fit(sc.fit_transform(X_combined[tr_ok]), y_cont[tr_ok])
        cont_pred_l.append(reg.predict(sc.transform(X_combined[te_ok])))
        cont_true_l.append(y_cont[te_ok])
        cont_idx_l.append(te_ok)

    if cont_pred_l:
        cp = np.concatenate(cont_pred_l)
        ct = np.concatenate(cont_true_l)
        ci = np.concatenate(cont_idx_l)
        ss_res = float(np.sum((ct - cp) ** 2))
        ss_tot = float(np.sum((ct - np.mean(ct)) ** 2))
        r2 = 1.0 - ss_res / max(ss_tot, EPS)
        ic = float(np.corrcoef(cp, ct)[0, 1]) if (np.std(cp) > EPS and np.std(ct) > EPS) else 0.0
        pos_cont = np.sign(cp)
        cost_cont = evaluate_market_cost_model(
            market=market,
            gross_returns=ct,
            positions=pos_cont,
            observed_spread_bps=(sp[ci] if sp is not None else None),
        )
    else:
        r2, ic, cost_cont = 0.0, 0.0, evaluate_market_cost_model(market, np.empty(0), np.empty(0))

    # 2. MFE / MAE descriptive & ratio summary
    mfe = targets["mfe_bps"]
    mae = targets["mae_bps"]
    mfe_valid = mfe[np.isfinite(mfe)]
    mae_valid = mae[np.isfinite(mae)]
    mfe_mae_summary = {
        "n_valid": int(len(mfe_valid)),
        "mean_mfe_bps": float(np.mean(mfe_valid)) if len(mfe_valid) else 0.0,
        "mean_mae_bps": float(np.mean(mae_valid)) if len(mae_valid) else 0.0,
        "mfe_to_mae_ratio": float(np.mean(mfe_valid) / max(float(np.mean(mae_valid)), EPS)) if len(mfe_valid) else 0.0,
    }

    # 3. First-Passage (+k*sigma vs -k*sigma)
    fp_idx, fp_p, fp_y = _evaluate_binary_oos(X_combined, targets["first_passage_label"], n_folds, embargo)
    fp_cal = compute_calibration_metrics(fp_y, fp_p) if len(fp_y) >= 20 else {"brier": 0.25, "ece": 0.0}
    fp_bss = compute_brier_skill_score(fp_y, fp_p) if len(fp_y) >= 20 else 0.0
    fp_auc = float(roc_auc_score(fp_y, fp_p)) if (len(fp_y) >= 20 and len(np.unique(fp_y)) == 2) else 0.5

    # 4. Triple Barrier (+TP, -SL, vertical expiry) + net cost check
    tb_idx, tb_p, tb_y = _evaluate_binary_oos(X_combined, targets["triple_barrier_label"], n_folds, embargo)
    tb_cal = compute_calibration_metrics(tb_y, tb_p) if len(tb_y) >= 20 else {"brier": 0.25, "ece": 0.0}
    tb_bss = compute_brier_skill_score(tb_y, tb_p) if len(tb_y) >= 20 else 0.0
    tb_auc = float(roc_auc_score(tb_y, tb_p)) if (len(tb_y) >= 20 and len(np.unique(tb_y)) == 2) else 0.5
    tb_cost = (
        evaluate_market_cost_model(
            market=market,
            gross_returns=targets["triple_barrier_return"][tb_idx],
            positions=np.where(tb_p >= 0.5, 1.0, -1.0),
            observed_spread_bps=(sp[tb_idx] if sp is not None else None),
        )
        if len(tb_idx) >= 20
        else evaluate_market_cost_model(market, np.empty(0), np.empty(0))
    )

    # 5. Spread-adjusted movement exceeds round-trip cost
    sa = targets["spread_adjusted_move_exceeds_cost"]
    sa_valid = sa[np.isfinite(sa)]

    return {
        "separate_from_1candle_directional_wr": True,
        "market": market,
        "continuous_return_1bar": {
            "n_oos": int(cost_cont["n_trades"]),
            "oos_r2": float(r2),
            "oos_ic": float(ic),
            "cost_evaluation": cost_cont,
        },
        "mfe_mae_horizon5": mfe_mae_summary,
        "first_passage_symmetric_1sigma": {
            "n_oos": int(len(fp_y)),
            "favorable_hit_prob_mean": float(np.mean(fp_p)) if len(fp_p) else 0.5,
            "empirical_hit_rate": float(np.mean(fp_y)) if len(fp_y) else 0.5,
            "brier": float(fp_cal["brier"]),
            "ece": float(fp_cal["ece"]),
            "bss": float(fp_bss),
            "auc": float(fp_auc),
        },
        "triple_barrier_1_5sigma_h10": {
            "n_oos": int(len(tb_y)),
            "brier": float(tb_cal["brier"]),
            "ece": float(tb_cal["ece"]),
            "bss": float(tb_bss),
            "auc": float(tb_auc),
            "cost_evaluation": tb_cost,
        },
        "spread_adjusted_movement": {
            "n_valid": int(len(sa_valid)),
            "pct_bars_exceeding_documented_cost": float(np.mean(sa_valid)) if len(sa_valid) else 0.0,
        },
    }


# =====================================================================
# 5. MANDATORY 5-WAY INCREMENTAL VALUE TEST & PERMUTATION IMPORTANCE
# =====================================================================

def _summarize_model_oos(
    model_id: str,
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
    bars: Mapping[str, Any],
    market: str,
    payout: float = DEFAULT_PAYOUT,
) -> dict[str, Any]:
    """Summarize directional OOS metrics (80% reference EV + conventional cost-adjusted return)."""
    n_oos = int(len(oos_y))
    if n_oos == 0:
        return {
            "model_id": model_id,
            "n_oos": 0,
            "win_rate": 0.0,
            "ev_80_reference": -1.0,
            "ev_lcb_95": -1.0,
            "brier": 0.25,
            "bss": 0.0,
            "auc": 0.5,
            "p_value_vs_be": 1.0,
            "promoted": False,
        }

    pred_up = oos_p >= 0.5
    wins = (pred_up == (oos_y >= 0.5)).astype(np.float64)
    wr = float(np.mean(wins))
    ev_80 = payout * wr - (1.0 - wr)
    boot = moving_block_bootstrap_ev_lcb(wins, payout=payout, block_size=10, n_boot=300, seed=42)
    ev_lcb = float(boot["ev_lcb"])
    cal = compute_calibration_metrics(oos_y, oos_p)
    bss = compute_brier_skill_score(oos_y, oos_p)
    auc = float(roc_auc_score(oos_y, oos_p)) if len(np.unique(oos_y)) == 2 else 0.5
    pval = float(_one_sided_pvalue_vs_breakeven(int(np.sum(wins)), n_oos, BREAKEVEN_WIN_RATE_80))

    c = np.asarray(bars["c"], dtype=np.float64)
    fut_r = np.zeros(len(c), dtype=np.float64)
    fut_r[:-1] = (c[1:] - c[:-1]) / np.maximum(c[:-1], EPS)
    pos = np.where(pred_up, 1.0, -1.0)
    sp = np.asarray(bars["spread_bps"], dtype=np.float64) if bool(bars.get("has_book", False)) else None
    cost_eval = evaluate_market_cost_model(
        market=market,
        gross_returns=fut_r[oos_idx],
        positions=pos,
        observed_spread_bps=(sp[oos_idx] if sp is not None else None),
    )

    return {
        "model_id": model_id,
        "n_oos": n_oos,
        "win_rate": wr,
        "ev_80_reference": ev_80,
        "ev_lcb_95": ev_lcb,
        "brier": float(cal["brier"]),
        "ece": float(cal["ece"]),
        "bss": float(bss),
        "auc": float(auc),
        "p_value_vs_be": pval,
        "conventional_cost_model": cost_eval,
        "promoted": False,  # updated after BH/FDR + Bonferroni + cost completeness check
    }


def _compute_oos_permutation_importance(
    X: np.ndarray,
    y: np.ndarray,
    feature_names: Sequence[str],
    n_folds: int = 4,
    embargo: int = 5,
    n_repeats: int = 5,
) -> list[dict[str, Any]]:
    """Compute strictly out-of-sample permutation feature importance (delta Brier on test folds)."""
    n = len(y)
    splits = purged_walk_forward_splits(n, n_folds=n_folds, embargo_bars=embargo, min_train_bars=min(200, max(60, n // 4)))
    rng = np.random.default_rng(42)
    base_briers: list[float] = []
    perm_deltas = np.zeros(X.shape[1], dtype=np.float64)
    fold_count = 0

    for tr, te in splits:
        tr_ok = tr[np.isfinite(y[tr]) & np.all(np.isfinite(X[tr]), axis=1)]
        te_ok = te[np.isfinite(y[te]) & np.all(np.isfinite(X[te]), axis=1)]
        if len(tr_ok) < 40 or len(te_ok) < 10:
            continue
        y_tr = y[tr_ok].astype(np.int64)
        if len(np.unique(y_tr)) < 2:
            continue
        sc = StandardScaler()
        X_tr = sc.fit_transform(X[tr_ok])
        X_te = sc.transform(X[te_ok])
        clf = LogisticRegression(max_iter=300, random_state=42)
        clf.fit(X_tr, y_tr)
        p0 = np.clip(clf.predict_proba(X_te)[:, 1], 1e-4, 1.0 - 1e-4)
        b0 = float(np.mean((p0 - y[te_ok]) ** 2))
        base_briers.append(b0)
        for j in range(X.shape[1]):
            d_sum = 0.0
            for _ in range(n_repeats):
                Xp = X_te.copy()
                Xp[:, j] = rng.permutation(Xp[:, j])
                pp = np.clip(clf.predict_proba(Xp)[:, 1], 1e-4, 1.0 - 1e-4)
                d_sum += float(np.mean((pp - y[te_ok]) ** 2)) - b0
            perm_deltas[j] += d_sum / n_repeats
        fold_count += 1

    if fold_count == 0:
        return []
    out = [
        {
            "feature": feature_names[j],
            "oos_delta_brier": float(perm_deltas[j] / fold_count),
        }
        for j in range(len(feature_names))
    ]
    out.sort(key=lambda r: r["oos_delta_brier"], reverse=True)
    return out


def evaluate_microstructure_loss_anticipation(
    bars: Mapping[str, Any],
    oos_idx: np.ndarray,
    oos_p: np.ndarray,
    oos_y: np.ndarray,
) -> dict[str, Any]:
    """Test whether microstructure features anticipate losses and measure false_block_risk (WINs blocked)."""
    if len(oos_idx) == 0:
        return {"n_oos": 0, "signals": {}, "incremental_loss_filter_justified": False}

    pred_up = oos_p >= 0.5
    wins = pred_up == (oos_y >= 0.5)
    losses = ~wins
    n_loss = int(np.sum(losses))
    n_win = int(np.sum(wins))

    bv = np.asarray(bars["buy_vol"], dtype=np.float64)[oos_idx]
    sv = np.asarray(bars["sell_vol"], dtype=np.float64)[oos_idx]
    ofi = (bv - sv) / np.maximum(bv + sv, EPS)
    tc = np.asarray(bars["trade_count"], dtype=np.float64)[oos_idx]
    rv = np.asarray(bars["intrabar_rv"], dtype=np.float64)[oos_idx]
    has_book = bool(bars.get("has_book", False))

    # Adverse flow pressure: predicted UP but OFI < -0.25, or predicted DOWN but OFI > +0.25
    adverse_flow = (pred_up & (ofi < -0.25)) | ((~pred_up) & (ofi > 0.25))
    # Momentum loss / low activity: trade count below 25th percentile
    low_activity = tc < float(np.percentile(tc, 25))
    # High intrabar volatility shock (potential late entry / false breakout)
    vol_shock = rv > float(np.percentile(rv, 80))

    conditions: dict[str, np.ndarray] = {
        "adverse_order_flow_pressure": adverse_flow,
        "momentum_loss_low_trade_rate": low_activity,
        "intrabar_volatility_shock": vol_shock,
    }
    if has_book:
        sp = np.nan_to_num(np.asarray(bars["spread_bps"], dtype=np.float64)[oos_idx], nan=0.0)
        li = np.nan_to_num(np.asarray(bars["mean_liq_imb"], dtype=np.float64)[oos_idx], nan=0.0)
        conditions["spread_widening_p80"] = sp > float(np.percentile(sp, 80))
        conditions["adverse_liquidity_imbalance"] = (pred_up & (li < -0.30)) | ((~pred_up) & (li > 0.30))

    signals: dict[str, Any] = {}
    any_useful = False
    for name, mask in conditions.items():
        loss_hit = float(np.sum(mask & losses) / max(n_loss, 1))
        win_block = float(np.sum(mask & wins) / max(n_win, 1))
        sep = loss_hit - win_block
        if sep >= 0.05:
            any_useful = True
        signals[name] = {
            "loss_recall_rate": loss_hit,
            "false_block_risk_win_rate": win_block,
            "net_separation_loss_minus_win": sep,
            "flagged_count": int(np.sum(mask)),
        }

    return {
        "n_oos": int(len(oos_idx)),
        "n_wins": n_win,
        "n_losses": n_loss,
        "signals": signals,
        "incremental_loss_filter_justified": any_useful,
    }


def run_incremental_value_comparison(
    bars: Mapping[str, Any],
    market: str,
    m5_bars: Mapping[str, Any] | None = None,
    m15_bars: Mapping[str, Any] | None = None,
    n_folds: int = 4,
    embargo: int = 5,
) -> dict[str, Any]:
    """Run the mandatory 5-way incremental value comparison + H1–H8 + new targets + gate check."""
    validate_market_isolation(market, market, DATA_CLASS_TRADES, bars.get("provenance", DATA_PROVENANCE_REAL_PUBLIC))

    c = np.asarray(bars["c"], dtype=np.float64)
    o = np.asarray(bars["o"], dtype=np.float64)
    h = np.asarray(bars["h"], dtype=np.float64)
    l = np.asarray(bars["l"], dtype=np.float64)
    v = np.asarray(bars["v"], dtype=np.float64)
    y_masked = np.asarray(build_directional_targets(c), dtype=np.float64)

    # M1: Frozen OHLCV Baseline (reusing architecture_registry.extract_minimal_causal_features)
    X_ohlcv = extract_minimal_causal_features(o, h, l, c)
    ohlcv_names = [f"ohlcv_min_{j}" for j in range(X_ohlcv.shape[1])]

    # Compute H1–H8 individually
    hyp_results: dict[str, Any] = {}
    micro_blocks: list[np.ndarray] = []
    micro_names: list[str] = []
    flow_blocks: list[np.ndarray] = []
    flow_names: list[str] = []
    pvals_for_mt: list[tuple[str, float]] = []

    for item in FRONT_H_HYPOTHESES_CATALOG:
        hid = item["id"]
        Xh, fnames, status = compute_microstructure_hypothesis_features(bars, hid, m5_bars, m15_bars)
        if status != "AVAILABLE" or Xh.shape[1] == 0:
            hyp_results[hid] = {
                "hypothesis_id": hid,
                "status": status,
                "promoted": False,
            }
            continue
        idx_h, p_h, y_h = _evaluate_binary_oos(Xh, y_masked, n_folds=n_folds, embargo=embargo)
        summ = _summarize_model_oos(hid, idx_h, p_h, y_h, bars, market)
        summ["status"] = "EVALUATED"
        hyp_results[hid] = summ
        pvals_for_mt.append((hid, summ["p_value_vs_be"]))

        micro_blocks.append(Xh)
        micro_names.extend(fnames)
        if hid in ("H1_ORDER_FLOW_IMBALANCE", "H2_VOLUME_DELTA", "H4_AGGRESSIVE_TRADE_FLOW", "H6_MICROSTRUCTURE_MOMENTUM"):
            flow_blocks.append(Xh)
            flow_names.extend(fnames)

    X_micro = np.column_stack(micro_blocks)
    X_flow = np.column_stack(flow_blocks)
    X_combined = np.column_stack([X_ohlcv, X_micro])
    combined_names = list(ohlcv_names) + micro_names

    # 5-Way Mandatory Models
    idx1, p1, y1 = _evaluate_binary_oos(X_ohlcv, y_masked, n_folds=n_folds, embargo=embargo)
    idx2, p2, y2 = _evaluate_binary_oos(X_micro, y_masked, n_folds=n_folds, embargo=embargo)
    idx3, p3, y3 = _evaluate_binary_oos(X_flow, y_masked, n_folds=n_folds, embargo=embargo)
    idx4, p4, y4 = _evaluate_binary_oos(X_combined, y_masked, n_folds=n_folds, embargo=embargo)

    m1_res = _summarize_model_oos("M1_OHLCV_FROZEN_BASELINE", idx1, p1, y1, bars, market)
    m2_res = _summarize_model_oos("M2_MICROSTRUCTURE_ONLY", idx2, p2, y2, bars, market)
    m3_res = _summarize_model_oos("M3_TRADE_FLOW_ONLY", idx3, p3, y3, bars, market)
    m4_res = _summarize_model_oos("M4_COMBINED_OHLCV_PLUS_MICROSTRUCTURE", idx4, p4, y4, bars, market)

    # M5: Combined + SmartExperimentalAbstentionGate (3-way COMPRAR/VENDER/AGUARDAR, REAL_ORDERS=0)
    gate = SmartExperimentalAbstentionGate(SmartExperimentalGateConfig())
    reg_det = CausalLossRegimeDetector()
    regime_info = reg_det.evaluate_series(o, h, l, c)
    regimes_arr = regime_info["regimes"]
    gate_decisions: list[str] = []
    for k, bar_i in enumerate(idx4):
        pk = float(p4[k])
        dec = gate.decide(
            p_up_cal=pk,
            p_up_lcb_95=max(0.0, pk - 0.05),
            p_up_ucb_95=min(1.0, pk + 0.05),
            p_std=0.05,
            regime=str(regimes_arr[bar_i]) if bar_i < len(regimes_arr) else "NEUTRAL",
            p_loss_pre_entry=0.50,
            bars_available=int(bar_i) + 1,
        )
        gate_decisions.append(dec["decision"])
    n_comprar = sum(1 for d in gate_decisions if d == DECISION_COMPRAR)
    n_vender = sum(1 for d in gate_decisions if d == DECISION_VENDER)
    n_aguardar = sum(1 for d in gate_decisions if d == DECISION_AGUARDAR)
    m5_res = {
        "model_id": "M5_COMBINED_WITH_ABSTENTION_GATE",
        "n_oos": len(gate_decisions),
        "n_comprar": n_comprar,
        "n_vender": n_vender,
        "n_aguardar": n_aguardar,
        "abstention_rate": float(n_aguardar / max(len(gate_decisions), 1)),
        "coverage": float((n_comprar + n_vender) / max(len(gate_decisions), 1)),
        "real_orders": REAL_ORDERS,
        "operational_decision": OPERATIONAL_DECISION,
        "promoted": False,
    }

    # Multiple-testing correction (BH/FDR + Bonferroni) across all evaluated hypotheses + M2/M3/M4
    for m_res in (m2_res, m3_res, m4_res):
        pvals_for_mt.append((m_res["model_id"], m_res["p_value_vs_be"]))

    mt_names = [k for k, _ in pvals_for_mt]
    mt_pvals = [v for _, v in pvals_for_mt]
    mt_out = apply_multiple_testing_corrections(mt_pvals, alpha=0.05) if mt_pvals else []
    mt_map = {mt_names[i]: mt_out[i] for i in range(len(mt_out))}
    bh_survivors = 0
    bonf_survivors = 0
    for k, row in mt_map.items():
        if row.get("bh_significant"):
            bh_survivors += 1
        if row.get("bonferroni_significant"):
            bonf_survivors += 1
        if k in hyp_results:
            hyp_results[k]["bh_significant"] = bool(row.get("bh_significant", False))
            hyp_results[k]["bonferroni_significant"] = bool(row.get("bonferroni_significant", False))
            hyp_results[k]["promoted"] = bool(
                hyp_results[k].get("ev_lcb_95", -1.0) > 0.0
                and hyp_results[k]["bh_significant"]
                and hyp_results[k]["bonferroni_significant"]
                and hyp_results[k].get("n_oos", 0) >= MIN_OPERATIONAL_SAMPLES
            )

    # Ablation deltas vs frozen OHLCV baseline
    ablation_deltas = {
        mid: {
            "delta_win_rate": float(m["win_rate"] - m1_res["win_rate"]),
            "delta_ev_80": float(m["ev_80_reference"] - m1_res["ev_80_reference"]),
            "delta_brier": float(m["brier"] - m1_res["brier"]),
            "delta_auc": float(m["auc"] - m1_res["auc"]),
        }
        for mid, m in (
            ("M2_vs_M1_OHLCV", m2_res),
            ("M3_vs_M1_OHLCV", m3_res),
            ("M4_vs_M1_OHLCV", m4_res),
        )
    }

    # Regime stability for M4
    regime_stability: dict[str, Any] = {}
    if len(idx4) > 0:
        pred4 = p4 >= 0.5
        wins4 = (pred4 == (y4 >= 0.5)).astype(np.float64)
        for reg_name in ("FAVORABLE", "NEUTRAL", "ADVERSE_LOSS_REGIME"):
            mask = np.array([str(regimes_arr[i]) == reg_name for i in idx4], dtype=bool)
            cnt = int(np.sum(mask))
            wr_r = float(np.mean(wins4[mask])) if cnt > 0 else 0.0
            regime_stability[reg_name] = {
                "n": cnt,
                "win_rate": wr_r,
                "ev_80_reference": DEFAULT_PAYOUT * wr_r - (1.0 - wr_r) if cnt > 0 else 0.0,
            }

    perm_imp = _compute_oos_permutation_importance(X_combined, y_masked, combined_names, n_folds=n_folds, embargo=embargo)
    loss_anticipation = evaluate_microstructure_loss_anticipation(bars, idx4, p4, y4)
    new_targets = evaluate_new_predictive_targets_oos(bars, X_combined, market, n_folds=n_folds, embargo=embargo)

    return {
        "symbol": bars.get("symbol", "UNKNOWN"),
        "market": market,
        "timeframe": bars.get("timeframe", "M1"),
        "has_book": bool(bars.get("has_book", False)),
        "otc_equivalence_claimed": False,
        "hypotheses_h1_h8": hyp_results,
        "five_way_comparison": {
            "M1_OHLCV_FROZEN_BASELINE": m1_res,
            "M2_MICROSTRUCTURE_ONLY": m2_res,
            "M3_TRADE_FLOW_ONLY": m3_res,
            "M4_COMBINED_OHLCV_PLUS_MICROSTRUCTURE": m4_res,
            "M5_COMBINED_WITH_ABSTENTION_GATE": m5_res,
        },
        "ablation_deltas_vs_ohlcv": ablation_deltas,
        "multiple_testing": {
            "total_tests": len(mt_out),
            "bh_fdr_survivors": bh_survivors,
            "bonferroni_survivors": bonf_survivors,
        },
        "regime_stability_m4": regime_stability,
        "oos_permutation_importance_top10": perm_imp[:10],
        "microstructure_loss_anticipation": loss_anticipation,
        "new_predictive_targets": new_targets,
    }


def run_front_h_full_validation(
    datasets: Sequence[Mapping[str, Any]],
    repo_root: str | Path = ".",
) -> dict[str, Any]:
    """Execute complete Front H empirical validation across isolated conventional datasets."""
    protected_check = verify_protected_files_sha256(repo_root)
    baseline_check = verify_minimal_frozen_baseline_profile()
    sources_inventory = build_public_microstructure_sources_inventory()

    evaluations: list[dict[str, Any]] = []
    anti_leakage_results: dict[str, Any] = {}
    total_promoted = 0

    for ds in datasets:
        sym = str(ds.get("symbol", "UNKNOWN"))
        mkt = str(ds.get("market", MARKET_CRYPTO_SPOT))
        label = f"{mkt}:{sym}" + ("_BOOK" if ds.get("has_book") else "")
        m5 = aggregate_microstructure_m1_to_timeframe(ds, "M5")
        m15 = aggregate_microstructure_m1_to_timeframe(ds, "M15")

        anti_leakage_results[label] = verify_front_h_anti_leakage(ds)

        for tf_name, tf_bars in (("M1", ds), ("M5", m5), ("M15", m15)):
            if len(tf_bars["c"]) < 160:
                continue
            tf_bars_copy = dict(tf_bars)
            tf_bars_copy["timeframe"] = tf_name
            ev = run_incremental_value_comparison(
                bars=tf_bars_copy,
                market=mkt,
                m5_bars=m5 if tf_name == "M1" else None,
                m15_bars=m15 if tf_name == "M1" else None,
                n_folds=4,
                embargo=5,
            )
            ev["dataset_label"] = label
            for h_res in ev["hypotheses_h1_h8"].values():
                if h_res.get("promoted"):
                    total_promoted += 1
            evaluations.append(ev)

    return {
        "guardrails": guardrails_snapshot(),
        "protected_files_sha256": protected_check,
        "minimal_frozen_baseline": baseline_check,
        "sources_inventory": sources_inventory,
        "anti_leakage": anti_leakage_results,
        "evaluations": evaluations,
        "summary": {
            "total_evaluations": len(evaluations),
            "total_hypotheses_promoted": total_promoted,
            "all_anti_leakage_passed": all(r["passed"] for r in anti_leakage_results.values()),
            "operational_decision": OPERATIONAL_DECISION,
        },
    }
