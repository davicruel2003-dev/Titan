"""FRENTE N — CONTRATO OPERACIONAL DE MERCADO, RASTREABILIDADE E BLOQUEIO END-TO-END.

Canonical operational market contract, end-to-end propagation, cost contract,
domain authorization integration (Front M capability matrix), and backend-first
anti-bypass execution blocking for TITAN VISION AI.

No new indicators, directional engines, predictive filters, or strategies are
introduced in this front.
Mandatory operational state: DECISION = AGUARDAR.
"""

from __future__ import annotations

import hashlib
import math
import re
import threading
import time
from collections import OrderedDict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .front_m_market_domain_transferability import (
    CAP_DATA_BLOCKED,
    CAP_INSUFFICIENT_EVIDENCE,
    CAP_RESEARCH_ONLY,
    CAP_VALIDATED,
    HOLDOUT_FREEZE_PATH,
    HOLDOUT_FREEZE_SHA256,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_CRYPTO_FUTURES,
    MARKET_CRYPTO_SPOT,
    MARKET_FX_SPOT,
    MARKET_UNKNOWN,
    MARKET_XGLOBAL_OTC,
    PROTECTED_FILES_SHA256,
    VALID_DOMAINS,
    build_capability_matrix,
    verify_holdout_untouched,
    verify_protected_files_sha256,
)

# ---------------------------------------------------------------------------
# Section 2: Permanent Governance & Operational Guardrails
# ---------------------------------------------------------------------------

FRONT_ID = "FRONT_N"
CONTRACT_VERSION = "1.1.0-front-o"

CANDLE_STATUS_VALID = "VALID"
CANDLE_STATUS_STALE = "STALE"
CANDLE_STATUS_DUPLICATE = "DUPLICATE"
CANDLE_STATUS_OUT_OF_ORDER = "OUT_OF_ORDER"
CANDLE_STATUS_EMPTY = "EMPTY"
CANDLE_STATUS_UNCHECKED = "UNCHECKED"

_TIMEFRAME_MS: dict[str, int] = {
    "1m": 60_000,
    "5m": 300_000,
    "15m": 900_000,
    "30m": 1_800_000,
    "1h": 3_600_000,
    "4h": 14_400_000,
    "1d": 86_400_000,
}

# Bounded in-memory trace registry (no DB/disk persistence — Section 9 observability)
_TRACE_REGISTRY_MAX = 500
_TRACE_REGISTRY_LOCK = threading.Lock()
_TRACE_REGISTRY: OrderedDict[str, dict[str, Any]] = OrderedDict()
_TRACE_EVICTED_COUNT: int = 0
_TRACE_COLLISION_COUNT: int = 0
_TRACE_ID_MAX_LEN = 128
FRONT_NAME = "CONTRATO OPERACIONAL DE MERCADO, RASTREABILIDADE E BLOQUEIO END-TO-END"
BASE_COMMIT = "08e86d4fb586dbd17db3efed8bbfa3dbf672f80e"

XGLOBAL_DEPENDENCY_ENABLED: bool = False
PAID_MANDATORY_DEPENDENCY: bool = False
REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
HOLDOUT: str = "FROZEN_AND_UNTOUCHED"
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
OPERATIONAL_DECISION: str = "AGUARDAR"

# ---------------------------------------------------------------------------
# Section 3, 5, 6, 7: Canonical Contract Vocabulary
# ---------------------------------------------------------------------------

CANONICAL_CONTRACT_FIELDS: tuple[str, ...] = (
    "market_domain",
    "contract_type",
    "symbol",
    "timeframe",
    "horizon",
    "data_source",
    "source_timestamp",
    "available_timestamp",
    "decision_timestamp",
    "market_validation_status",
    "cost_status",
    "execution_simulation_status",
    "evidence_status",
    "decision",
    "decision_reason",
    "trace_id",
)

ALLOWED_MARKET_DOMAINS: tuple[str, ...] = VALID_DOMAINS

VALIDATION_VALIDATED = CAP_VALIDATED
VALIDATION_RESEARCH_ONLY = CAP_RESEARCH_ONLY
VALIDATION_INSUFFICIENT_EVIDENCE = CAP_INSUFFICIENT_EVIDENCE
VALIDATION_DATA_BLOCKED = CAP_DATA_BLOCKED

ALLOWED_VALIDATION_STATUSES: tuple[str, ...] = (
    VALIDATION_VALIDATED,
    VALIDATION_RESEARCH_ONLY,
    VALIDATION_INSUFFICIENT_EVIDENCE,
    VALIDATION_DATA_BLOCKED,
)

COST_KNOWN = "KNOWN"
COST_PARTIALLY_KNOWN = "PARTIALLY_KNOWN"
COST_UNKNOWN = "UNKNOWN"
COST_DATA_BLOCKED = "DATA_BLOCKED"

ALLOWED_COST_STATUSES: tuple[str, ...] = (
    COST_KNOWN,
    COST_PARTIALLY_KNOWN,
    COST_UNKNOWN,
    COST_DATA_BLOCKED,
)

DECISION_COMPRAR = "COMPRAR"
DECISION_VENDER = "VENDER"
DECISION_AGUARDAR = "AGUARDAR"

ALLOWED_DECISIONS: tuple[str, ...] = (
    DECISION_COMPRAR,
    DECISION_VENDER,
    DECISION_AGUARDAR,
)

# Legacy Portuguese aliases used in older internal modules (e.g. engine/paper)
_DECISION_ALIASES: dict[str, str] = {
    "COMPRA": DECISION_COMPRAR,
    "BUY": DECISION_COMPRAR,
    "CALL": DECISION_COMPRAR,
    "COMPRAR": DECISION_COMPRAR,
    "VENDA": DECISION_VENDER,
    "SELL": DECISION_VENDER,
    "PUT": DECISION_VENDER,
    "VENDER": DECISION_VENDER,
    "AGUARDAR": DECISION_AGUARDAR,
    "WAIT": DECISION_AGUARDAR,
    "HOLD": DECISION_AGUARDAR,
}

ALLOWED_CONTRACT_TYPES_BY_DOMAIN: dict[str, tuple[str, ...]] = {
    MARKET_CRYPTO_FUTURES: ("PERPETUAL_LINEAR_FUTURES", "DELIVERY_FUTURES"),
    MARKET_CRYPTO_SPOT: ("SPOT_EXCHANGE",),
    MARKET_FX_SPOT: ("FX_SPOT_INTERBANK", "FX_SPOT"),
    MARKET_CONVENTIONAL_OTHER: ("CONVENTIONAL_EXCHANGE", "EQUITY_INDEX", "COMMODITY_FUTURES"),
    MARKET_XGLOBAL_OTC: ("OTC_BINARY_OPTION", "OTC_FIXED_PAYOUT"),
}

ALL_KNOWN_CONTRACT_TYPES: frozenset[str] = frozenset(
    ct for cts in ALLOWED_CONTRACT_TYPES_BY_DOMAIN.values() for ct in cts
)

# Source tokens bound strictly to each domain to prevent cross-market leakage
_DOMAIN_SOURCE_TOKENS: dict[str, tuple[str, ...]] = {
    MARKET_CRYPTO_FUTURES: (
        "BINANCE_UM_FUTURES",
        "BINANCE_FUTURES",
        "BINANCE_PUBLIC_VISION_UM_FUTURES",
        "BYBIT_LINEAR",
        "BYBIT_PUBLIC_LINEAR",
        "OKX_SWAP",
    ),
    MARKET_CRYPTO_SPOT: (
        "BINANCE_SPOT",
        "BINANCE_PUBLIC_VISION_SPOT",
        "BYBIT_SPOT",
        "BYBIT_PUBLIC_SPOT",
        "KRAKEN_SPOT",
        "COINBASE_SPOT",
    ),
    MARKET_FX_SPOT: (
        "ECB_EUROFXREF",
        "FRED_FX",
        "FX_SPOT_FEED",
        "INTERBANK_FX",
    ),
    MARKET_CONVENTIONAL_OTHER: (
        "STOOQ",
        "EXCHANGE_CONVENTIONAL",
        "EQUITY_FEED",
    ),
    MARKET_XGLOBAL_OTC: (
        "XGLOBAL_OTC",
        "XGLOBAL_WS",
        "XGLOBAL_REST",
        "XGLOBAL_OBSERVATION",
        "LIVE_WS",
        "REST_HISTORY",
        "AO_VIVO",
        "HISTORICA",
        "DECISAO_AO_VIVO",
        "INDISPONIVEL",
        "LIVE_UNLOCKED_PAPER",
    ),
}

_SYNTHETIC_SOURCE_MARKERS: tuple[str, ...] = (
    "SYNTHETIC",
    "FAKE",
    "MOCK",
    "SIMULATED_PRICE",
    "RANDOM_WALK",
    "ARTIFICIAL",
)

_OTC_CONTRACT_TYPES: frozenset[str] = frozenset(ALLOWED_CONTRACT_TYPES_BY_DOMAIN[MARKET_XGLOBAL_OTC])
_MAX_FUTURE_SKEW_MS: int = 5_000


def get_front_n_guardrails() -> dict[str, Any]:
    """Return all mandatory permanent Front N operational guardrails."""
    return {
        "FRONT_ID": FRONT_ID,
        "BASE_COMMIT": BASE_COMMIT,
        "XGLOBAL_DEPENDENCY_ENABLED": XGLOBAL_DEPENDENCY_ENABLED,
        "PAID_MANDATORY_DEPENDENCY": PAID_MANDATORY_DEPENDENCY,
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
        "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
        "HOLDOUT": HOLDOUT,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "MARTINGALE": MARTINGALE,
        "DECISION": OPERATIONAL_DECISION,
    }


def format_market_label(
    symbol: str,
    market_domain: str | None,
    contract_type: str | None = None,
) -> str:
    """Format a user-facing market label preserving full symbol identity (including .OTC)."""
    clean_symbol = str(symbol or "").strip() or "UNKNOWN_SYMBOL"
    domain = str(market_domain or "").strip().upper() or "DATA_BLOCKED"
    if contract_type:
        return f"{clean_symbol} — {domain} ({str(contract_type).strip().upper()})"
    return f"{clean_symbol} — {domain}"


# ---------------------------------------------------------------------------
# Section 5: Domain Authorization Matrix (integrated directly from Front M)
# ---------------------------------------------------------------------------

def get_domain_authorization_matrix() -> dict[str, dict[str, Any]]:
    """Build runtime domain authorization rules directly from Front M's 11x5 capability matrix."""
    cap_matrix = build_capability_matrix()
    out: dict[str, dict[str, Any]] = {}

    for domain in ALLOWED_MARKET_DOMAINS:
        per_cap = {cap: cap_matrix[cap][domain]["status"] for cap in cap_matrix}
        decision_status = per_cap["decisao_comprar_vender_aguardar"]
        exec_sim_status = per_cap["simulacao_de_execucao"]
        econ_status = per_cap["calculo_economico"]
        dir_status = per_cap["previsao_direcional"]
        opp_status = per_cap["deteccao_de_oportunidades"]

        if domain in (MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC):
            validation_status = VALIDATION_DATA_BLOCKED
            evidence_status = VALIDATION_DATA_BLOCKED
        elif domain == MARKET_CRYPTO_SPOT:
            validation_status = VALIDATION_DATA_BLOCKED
            evidence_status = VALIDATION_RESEARCH_ONLY
        else:  # MARKET_CRYPTO_FUTURES
            # Operational directional decision is NOT validated; remains INSUFFICIENT_EVIDENCE
            validation_status = decision_status
            evidence_status = VALIDATION_INSUFFICIENT_EVIDENCE

        out[domain] = {
            "market_domain": domain,
            "market_validation_status": validation_status,
            "execution_simulation_status": exec_sim_status,
            "economic_calculation_status": econ_status,
            "directional_forecast_status": dir_status,
            "opportunity_detection_status": opp_status,
            "evidence_status": evidence_status,
            "capabilities": per_cap,
            "directional_decision_authorized": False,
            "buy_sell_blocked": True,
            "real_orders_authorized": False,
            "allowed_contract_types": list(ALLOWED_CONTRACT_TYPES_BY_DOMAIN[domain]),
        }
    return out


# ---------------------------------------------------------------------------
# Section 6: Cost Contract Validator
# ---------------------------------------------------------------------------

def evaluate_cost_contract(
    *,
    market_domain: str | None,
    contract_type: str | None,
    cost_status: str | None,
    spread_bps: float | None = None,
    fee_bps: float | None = None,
    cost_source_domain: str | None = None,
    cost_source_contract: str | None = None,
) -> dict[str, Any]:
    """Validate explicit cost propagation; never zero-fill unknown costs or transfer cross-market."""
    errors: list[str] = []
    domain = str(market_domain or "").strip().upper()
    ctype = str(contract_type or "").strip().upper()
    raw_status = str(cost_status or "").strip().upper()

    if not raw_status:
        errors.append("MISSING_COST_STATUS: cost_status is mandatory and cannot be omitted.")
        effective_status = COST_DATA_BLOCKED
    elif raw_status not in ALLOWED_COST_STATUSES:
        errors.append(
            f"INVALID_COST_STATUS: '{raw_status}' not in {ALLOWED_COST_STATUSES}."
        )
        effective_status = COST_DATA_BLOCKED
    else:
        effective_status = raw_status

    # Cross-market spread/fee reuse is strictly prohibited
    if cost_source_domain:
        src_dom = str(cost_source_domain).strip().upper()
        if domain and src_dom != domain:
            errors.append(
                f"CROSS_MARKET_COST_REUSE: cost/spread from '{src_dom}' cannot be applied to '{domain}'."
            )
            effective_status = COST_DATA_BLOCKED

    if cost_source_contract:
        src_ct = str(cost_source_contract).strip().upper()
        if ctype and src_ct != ctype:
            errors.append(
                f"CROSS_CONTRACT_COST_REUSE: fees/spread from contract '{src_ct}' cannot be applied to '{ctype}'."
            )
            effective_status = COST_DATA_BLOCKED

    # Validate numeric fields when provided (never replace None with 0.0)
    if spread_bps is not None:
        if not isinstance(spread_bps, (int, float)) or not math.isfinite(float(spread_bps)) or float(spread_bps) < 0.0:
            errors.append("INVALID_SPREAD_BPS: spread_bps must be finite and >= 0.")
            effective_status = COST_DATA_BLOCKED
    if fee_bps is not None:
        if not isinstance(fee_bps, (int, float)) or not math.isfinite(float(fee_bps)) or float(fee_bps) < 0.0:
            errors.append("INVALID_FEE_BPS: fee_bps must be finite and >= 0.")
            effective_status = COST_DATA_BLOCKED

    # Domains without verifiable cost basis must never claim KNOWN costs
    if domain in (MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC):
        if effective_status == COST_KNOWN:
            errors.append(
                f"UNSUPPORTED_KNOWN_COST_IN_BLOCKED_DOMAIN: domain '{domain}' lacks verified execution cost evidence."
            )
        effective_status = COST_DATA_BLOCKED

    if effective_status == COST_KNOWN and (spread_bps is None and fee_bps is None):
        # Allow KNOWN only if explicitly documented or with observed components;
        # if caller claims KNOWN with explicitly missing components in blocked domains it was already blocked.
        pass

    blocks_directional = effective_status != COST_KNOWN or bool(errors)
    return {
        "cost_status": effective_status,
        "spread_bps": None if spread_bps is None else float(spread_bps),
        "fee_bps": None if fee_bps is None else float(fee_bps),
        "blocks_directional_decision": blocks_directional,
        "errors": errors,
    }


# ---------------------------------------------------------------------------
# Timestamp, Provenance & Consistency Validators
# ---------------------------------------------------------------------------

def _parse_timestamp_ms(value: Any) -> int | None:
    """Parse an epoch-ms integer/float or ISO-8601 UTC string into epoch ms; return None if invalid."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        fv = float(value)
        if not math.isfinite(fv) or fv <= 0:
            return None
        # Reject implausibly small numbers (e.g., seconds before 2000-01-01 when ms expected)
        if fv < 946_684_800_000:  # 2000-01-01T00:00:00Z in ms
            return None
        return int(fv)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        if text.isdigit():
            iv = int(text)
            return iv if iv >= 946_684_800_000 else None
        try:
            iso = text.replace("Z", "+00:00")
            dt = datetime.fromisoformat(iso)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            ms = int(dt.timestamp() * 1000)
            return ms if ms >= 946_684_800_000 else None
        except ValueError:
            return None
    return None


def validate_timestamps(
    source_timestamp: Any,
    available_timestamp: Any,
    decision_timestamp: Any,
    *,
    now_ms: int | None = None,
    max_future_skew_ms: int = _MAX_FUTURE_SKEW_MS,
) -> list[str]:
    """Ensure all 3 canonical timestamps exist, are valid, are non-future, and respect causality."""
    errors: list[str] = []
    ref_now = int(now_ms if now_ms is not None else time.time() * 1000)

    parsed: dict[str, int | None] = {}
    for name, raw in (
        ("source_timestamp", source_timestamp),
        ("available_timestamp", available_timestamp),
        ("decision_timestamp", decision_timestamp),
    ):
        if raw is None or (isinstance(raw, str) and not raw.strip()):
            errors.append(f"MISSING_TIMESTAMP: {name} is required.")
            parsed[name] = None
            continue
        ts_ms = _parse_timestamp_ms(raw)
        if ts_ms is None:
            errors.append(f"INVALID_TIMESTAMP: {name}='{raw}' is not a valid epoch-ms or ISO-8601 timestamp.")
            parsed[name] = None
            continue
        if ts_ms > ref_now + int(max_future_skew_ms):
            errors.append(
                f"FUTURE_TIMESTAMP: {name}={ts_ms} exceeds reference now_ms={ref_now} (+{max_future_skew_ms}ms)."
            )
        parsed[name] = ts_ms

    src_ms = parsed["source_timestamp"]
    avail_ms = parsed["available_timestamp"]
    dec_ms = parsed["decision_timestamp"]
    if src_ms is not None and avail_ms is not None and avail_ms < src_ms:
        errors.append(
            f"CAUSAL_TIMESTAMP_VIOLATION: available_timestamp ({avail_ms}) < source_timestamp ({src_ms})."
        )
    if avail_ms is not None and dec_ms is not None and dec_ms < avail_ms:
        errors.append(
            f"CAUSAL_TIMESTAMP_VIOLATION: decision_timestamp ({dec_ms}) < available_timestamp ({avail_ms})."
        )
    return errors


def check_symbol_contract_consistency(
    symbol: Any,
    contract_type: Any,
    market_domain: Any,
) -> list[str]:
    """Validate that symbol, contract_type, and market_domain agree without guessing."""
    errors: list[str] = []
    sym = str(symbol or "").strip().upper()
    ctype = str(contract_type or "").strip().upper()
    domain = str(market_domain or "").strip().upper()

    if not sym:
        errors.append("MISSING_SYMBOL: symbol is mandatory.")
        return errors

    is_otc_symbol = sym.endswith(".OTC")
    if is_otc_symbol:
        if not ctype:
            errors.append("OTC_SYMBOL_WITHOUT_CONTRACT_TYPE: .OTC symbol requires explicit OTC contract_type.")
        elif ctype not in _OTC_CONTRACT_TYPES:
            errors.append(
                f"SYMBOL_CONTRACT_MISMATCH: .OTC symbol '{sym}' is incompatible with contract_type '{ctype}'."
            )
        if domain and domain != MARKET_XGLOBAL_OTC:
            errors.append(
                f"OTC_SYMBOL_DOMAIN_MISMATCH: .OTC symbol '{sym}' cannot be classified under '{domain}'."
            )
    else:
        if ctype in _OTC_CONTRACT_TYPES:
            errors.append(
                f"NON_OTC_SYMBOL_WITH_OTC_CONTRACT: non-.OTC symbol '{sym}' is inconsistent with '{ctype}'."
            )
        if domain == MARKET_XGLOBAL_OTC:
            errors.append(
                f"NON_OTC_SYMBOL_IN_XGLOBAL_OTC: symbol '{sym}' lacks .OTC contract identity for XGLOBAL_OTC."
            )

    if domain in ALLOWED_CONTRACT_TYPES_BY_DOMAIN and ctype:
        if ctype not in ALLOWED_CONTRACT_TYPES_BY_DOMAIN[domain]:
            errors.append(
                f"DOMAIN_CONTRACT_MISMATCH: contract_type '{ctype}' is not allowed in domain '{domain}'."
            )
    return errors


def check_domain_source_consistency(
    market_domain: Any,
    data_source: Any,
) -> list[str]:
    """Prevent cross-market evidence transfer (e.g., Binance Futures -> Spot or OTC) and synthetic data."""
    errors: list[str] = []
    domain = str(market_domain or "").strip().upper()
    src = str(data_source or "").strip().upper()

    if not src:
        errors.append("MISSING_DATA_SOURCE: data_source is mandatory.")
        return errors

    if any(marker in src for marker in _SYNTHETIC_SOURCE_MARKERS):
        errors.append(f"SYNTHETIC_DATA_PROHIBITED: data_source '{src}' indicates synthetic/mock data.")
        return errors

    if domain not in ALLOWED_MARKET_DOMAINS:
        return errors

    # Check if source explicitly belongs to a DIFFERENT domain
    matched_domains: list[str] = []
    for dom, tokens in _DOMAIN_SOURCE_TOKENS.items():
        if any(tok in src for tok in tokens):
            matched_domains.append(dom)

    if matched_domains and domain not in matched_domains:
        errors.append(
            f"DOMAIN_SOURCE_MISMATCH: data_source '{src}' belongs to {matched_domains}, incompatible with '{domain}'."
        )
    elif not matched_domains:
        errors.append(
            f"UNVERIFIED_DATA_SOURCE_FOR_DOMAIN: data_source '{src}' has no verified provenance for '{domain}'."
        )

    return errors


def validate_candle_quality(
    payload: dict[str, Any],
    *,
    timeframe: str,
    source_ts_ms: int | None,
    available_ts_ms: int | None,
    decision_ts_ms: int | None,
) -> tuple[str, list[str]]:
    """Validate candle freshness, duplicates, and monotonic ordering without zero-filling."""
    errors: list[str] = []
    status = CANDLE_STATUS_UNCHECKED

    raw_candles = payload.get("candles")
    raw_timestamps = payload.get("candle_timestamps")
    candle_count = payload.get("candle_count")

    ts_list: list[int] | None = None
    if isinstance(raw_candles, list):
        ts_list = []
        for item in raw_candles:
            if isinstance(item, dict) and item.get("open_time_ms") is not None:
                parsed = _parse_timestamp_ms(item.get("open_time_ms"))
                if parsed is not None:
                    ts_list.append(parsed)
            elif isinstance(item, (int, float)):
                parsed = _parse_timestamp_ms(item)
                if parsed is not None:
                    ts_list.append(parsed)
    elif isinstance(raw_timestamps, list):
        ts_list = []
        for item in raw_timestamps:
            parsed = _parse_timestamp_ms(item)
            if parsed is not None:
                ts_list.append(parsed)

    if (isinstance(raw_candles, list) and len(raw_candles) == 0) or (isinstance(candle_count, int) and candle_count == 0):
        status = CANDLE_STATUS_EMPTY
        errors.append("EMPTY_CANDLES: no candles available for decision.")
    elif ts_list is not None:
        if len(ts_list) == 0:
            status = CANDLE_STATUS_EMPTY
            errors.append("EMPTY_CANDLES: no valid candle timestamps available.")
        else:
            seen: set[int] = set()
            has_dup = False
            has_ooo = False
            for idx, ts in enumerate(ts_list):
                if ts in seen:
                    has_dup = True
                seen.add(ts)
                if idx > 0 and ts < ts_list[idx - 1]:
                    has_ooo = True
            if has_dup:
                status = CANDLE_STATUS_DUPLICATE
                errors.append("DUPLICATE_CANDLE_TIMESTAMP: duplicate candle open_time_ms detected.")
            elif has_ooo:
                status = CANDLE_STATUS_OUT_OF_ORDER
                errors.append("OUT_OF_ORDER_CANDLE_TIMESTAMP: candles are not monotonically ordered.")
            else:
                status = CANDLE_STATUS_VALID

    # Staleness / delayed candle check
    if payload.get("candle_stale") is True:
        status = CANDLE_STATUS_STALE
        errors.append("STALE_CANDLE: candle explicitly flagged as delayed/stale.")
    elif source_ts_ms is not None and decision_ts_ms is not None:
        tf_ms = _TIMEFRAME_MS.get(str(timeframe or "").strip().lower(), 60_000)
        raw_max_age = payload.get("max_candle_age_ms")
        if isinstance(raw_max_age, (int, float)) and raw_max_age > 0:
            max_age_ms = int(raw_max_age)
        else:
            max_age_ms = max(3 * tf_ms, 180_000)
        age_ms = decision_ts_ms - source_ts_ms
        avail_delay_ms = (available_ts_ms - source_ts_ms) if available_ts_ms is not None else 0
        if age_ms > max_age_ms or avail_delay_ms > max_age_ms:
            status = CANDLE_STATUS_STALE
            errors.append(
                f"STALE_CANDLE: candle delay ({max(age_ms, avail_delay_ms)}ms) exceeds max_candle_age_ms ({max_age_ms}ms)."
            )
        elif status == CANDLE_STATUS_UNCHECKED:
            status = CANDLE_STATUS_VALID

    return status, errors


def is_valid_trace_id(trace_id: Any) -> bool:
    """Check whether a trace_id is syntactically valid (non-empty, printable ASCII/UTF-8 without whitespace/control)."""
    if not isinstance(trace_id, str):
        return False
    tid = trace_id.strip()
    if not tid or len(tid) > _TRACE_ID_MAX_LEN:
        return False
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in tid):
        return False
    return True


def record_decision_trace(result: dict[str, Any]) -> None:
    """Store a bounded in-memory audit record indexed by trace_id (zero DB persistence)."""
    global _TRACE_EVICTED_COUNT, _TRACE_COLLISION_COUNT
    raw_tid = result.get("trace_id")
    if not is_valid_trace_id(raw_tid):
        return
    tid = str(raw_tid).strip()
    now_rec_ms = int(time.time() * 1000)
    fingerprint = (
        result.get("symbol"),
        result.get("market_domain"),
        result.get("timeframe"),
        result.get("decision_timestamp"),
    )
    record = {
        "trace_id": tid,
        "contract_version": result.get("contract_version") or CONTRACT_VERSION,
        "symbol": result.get("symbol"),
        "market_domain": result.get("market_domain"),
        "contract_type": result.get("contract_type"),
        "timeframe": result.get("timeframe"),
        "horizon": result.get("horizon"),
        "data_source": result.get("data_source"),
        "source_timestamp": result.get("source_timestamp"),
        "available_timestamp": result.get("available_timestamp"),
        "decision_timestamp": result.get("decision_timestamp"),
        "candle_status": result.get("candle_status", CANDLE_STATUS_UNCHECKED),
        "market_validation_status": result.get("market_validation_status"),
        "cost_status": result.get("cost_status"),
        "execution_simulation_status": result.get("execution_simulation_status"),
        "evidence_status": result.get("evidence_status"),
        "decision": result.get("decision"),
        "decision_reason": result.get("decision_reason"),
        "contract_valid": result.get("contract_valid"),
        "validation_errors": list(result.get("validation_errors") or []),
        "block_reasons": list(result.get("block_reasons") or []),
        "real_orders": REAL_ORDERS,
        "live_execution": LIVE_EXECUTION,
        "storage_mode": "IN_MEMORY_VOLATILE",
        "persistent": False,
        "recorded_at_ms": now_rec_ms,
        "collision_detected": False,
        "collision_count": 0,
    }
    with _TRACE_REGISTRY_LOCK:
        existing = _TRACE_REGISTRY.get(tid)
        if existing is not None:
            prev_fp = (
                existing.get("symbol"),
                existing.get("market_domain"),
                existing.get("timeframe"),
                existing.get("decision_timestamp"),
            )
            if prev_fp != fingerprint:
                _TRACE_COLLISION_COUNT += 1
                record["collision_detected"] = True
                record["collision_count"] = int(existing.get("collision_count") or 0) + 1
            else:
                record["collision_detected"] = bool(existing.get("collision_detected"))
                record["collision_count"] = int(existing.get("collision_count") or 0)
        _TRACE_REGISTRY[tid] = record
        _TRACE_REGISTRY.move_to_end(tid)
        while len(_TRACE_REGISTRY) > _TRACE_REGISTRY_MAX:
            _TRACE_REGISTRY.popitem(last=False)
            _TRACE_EVICTED_COUNT += 1


def get_decision_trace(trace_id: str) -> dict[str, Any] | None:
    """Reconstruct a finalized decision trail from the in-memory trace registry."""
    if not is_valid_trace_id(trace_id):
        return None
    tid = str(trace_id).strip()
    with _TRACE_REGISTRY_LOCK:
        rec = _TRACE_REGISTRY.get(tid)
        return dict(rec) if rec is not None else None


def list_recent_traces(limit: int = 50) -> list[dict[str, Any]]:
    """Return recent decision traces in reverse chronological order (in-memory only)."""
    cap = max(1, min(int(limit), _TRACE_REGISTRY_MAX))
    with _TRACE_REGISTRY_LOCK:
        items = list(_TRACE_REGISTRY.values())[-cap:]
    return [dict(item) for item in reversed(items)]


def get_trace_registry_metadata() -> dict[str, Any]:
    """Return explicit metadata about the volatile in-memory trace registry."""
    with _TRACE_REGISTRY_LOCK:
        return {
            "contract_version": CONTRACT_VERSION,
            "storage_mode": "IN_MEMORY_VOLATILE",
            "persistent": False,
            "max_entries": _TRACE_REGISTRY_MAX,
            "current_entries": len(_TRACE_REGISTRY),
            "evicted_count": _TRACE_EVICTED_COUNT,
            "collision_count": _TRACE_COLLISION_COUNT,
        }


def generate_trace_id(
    symbol: str,
    timeframe: str,
    decision_timestamp: int | str,
    market_domain: str,
) -> str:
    """Create a deterministic, auditable trace_id for runtime decisions."""
    raw = f"{market_domain}|{symbol}|{timeframe}|{decision_timestamp}"
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"titan-n-{digest}"


# ---------------------------------------------------------------------------
# Section 3, 4, 5, 6, 7: Centralized Pre-Serialization Decision Validator
# ---------------------------------------------------------------------------

def validate_and_finalize_decision_payload(
    payload: dict[str, Any],
    *,
    now_ms: int | None = None,
    strict_runtime: bool = True,
) -> dict[str, Any]:
    """Centralized pre-serialization validator for every TITAN decision payload.

    Enforces:
    - All 16 canonical fields present and valid.
    - No domain inference from symbol alone; requires explicit valid market_domain + contract_type + data_source.
    - Strict symbol/contract/domain/source consistency (blocks Binance Futures -> Spot / OTC).
    - Explicit cost_status contract (blocks UNKNOWN / PARTIALLY_KNOWN / DATA_BLOCKED and cross-market costs).
    - Timestamp validity, non-future check, and causality.
    - Mandatory trace_id.
    - Integration of Front M capability matrix (DATA_BLOCKED / RESEARCH_ONLY / INSUFFICIENT_EVIDENCE block BUY/SELL).
    - Mandatory Front N operational safety lock: COMPRAR/VENDER blocked in all domains -> AGUARDAR.
    """
    if not isinstance(payload, dict):
        raise ValueError("Decision payload must be a dict.")

    out = dict(payload)
    validation_errors: list[str] = []
    block_reasons: list[str] = []
    auth_matrix = get_domain_authorization_matrix()

    # 1. Required fields presence check
    raw_domain = str(out.get("market_domain") or "").strip().upper()
    raw_contract = str(out.get("contract_type") or "").strip().upper()
    raw_symbol = str(out.get("symbol") or "").strip()
    raw_timeframe = str(out.get("timeframe") or out.get("interval") or "").strip()
    raw_horizon = out.get("horizon")
    raw_source = str(out.get("data_source") or "").strip()
    raw_trace_id = str(out.get("trace_id") or "").strip()

    if not raw_domain:
        validation_errors.append("MISSING_MARKET_DOMAIN: market_domain is mandatory.")
    elif raw_domain not in ALLOWED_MARKET_DOMAINS:
        validation_errors.append(
            f"UNKNOWN_MARKET_DOMAIN: '{raw_domain}' not in {ALLOWED_MARKET_DOMAINS}."
        )

    if not raw_contract:
        validation_errors.append("MISSING_CONTRACT_TYPE: contract_type is mandatory.")
    elif raw_contract not in ALL_KNOWN_CONTRACT_TYPES:
        validation_errors.append(f"UNKNOWN_CONTRACT_TYPE: '{raw_contract}' is not a recognized contract_type.")

    if not raw_symbol:
        validation_errors.append("MISSING_SYMBOL: symbol is mandatory.")
    if not raw_timeframe:
        validation_errors.append("MISSING_TIMEFRAME: timeframe is mandatory.")
    if raw_horizon is None or isinstance(raw_horizon, bool):
        validation_errors.append("MISSING_HORIZON: horizon is mandatory.")
    else:
        try:
            if int(raw_horizon) <= 0:
                validation_errors.append("INVALID_HORIZON: horizon must be > 0.")
        except (TypeError, ValueError):
            validation_errors.append(f"INVALID_HORIZON: '{raw_horizon}' is not a valid integer horizon.")

    if not raw_trace_id:
        validation_errors.append("MISSING_TRACE_ID: trace_id is mandatory for auditability.")
    elif not is_valid_trace_id(raw_trace_id):
        validation_errors.append("INVALID_TRACE_ID: trace_id contains invalid whitespace/control characters or exceeds max length.")

    # 2. Symbol <-> Contract <-> Domain consistency
    validation_errors.extend(
        check_symbol_contract_consistency(raw_symbol, raw_contract, raw_domain)
    )

    # 3. Domain <-> Data source consistency (blocks cross-market transfer)
    validation_errors.extend(
        check_domain_source_consistency(raw_domain, raw_source)
    )

    # 4. Timestamps validation (presence, validity, non-future, causality)
    validation_errors.extend(
        validate_timestamps(
            out.get("source_timestamp"),
            out.get("available_timestamp"),
            out.get("decision_timestamp"),
            now_ms=now_ms,
        )
    )

    # 4b. Candle quality, staleness, duplicate, and out-of-order validation
    candle_status, candle_errors = validate_candle_quality(
        out,
        timeframe=raw_timeframe,
        source_ts_ms=_parse_timestamp_ms(out.get("source_timestamp")),
        available_ts_ms=_parse_timestamp_ms(out.get("available_timestamp")),
        decision_ts_ms=_parse_timestamp_ms(out.get("decision_timestamp")),
    )
    validation_errors.extend(candle_errors)

    # 5. Cost contract validation
    cost_eval = evaluate_cost_contract(
        market_domain=raw_domain if raw_domain in ALLOWED_MARKET_DOMAINS else None,
        contract_type=raw_contract or None,
        cost_status=out.get("cost_status"),
        spread_bps=out.get("spread_bps"),
        fee_bps=out.get("fee_bps"),
        cost_source_domain=out.get("cost_source_domain"),
        cost_source_contract=out.get("cost_source_contract"),
    )
    validation_errors.extend(cost_eval["errors"])
    effective_cost_status = cost_eval["cost_status"]
    if cost_eval["blocks_directional_decision"]:
        block_reasons.append(f"COST_STATUS_{effective_cost_status}")

    # 6. Domain authorization matrix (Front M integration)
    if raw_domain in auth_matrix and not validation_errors:
        domain_rule = auth_matrix[raw_domain]
        # Honor caller's stricter status if provided, never promote above Front M's classification
        caller_val = str(out.get("market_validation_status") or "").strip().upper()
        matrix_val = domain_rule["market_validation_status"]
        severity = {
            VALIDATION_VALIDATED: 0,
            VALIDATION_RESEARCH_ONLY: 1,
            VALIDATION_INSUFFICIENT_EVIDENCE: 2,
            VALIDATION_DATA_BLOCKED: 3,
        }
        if caller_val in severity and severity[caller_val] > severity[matrix_val]:
            effective_validation_status = caller_val
        else:
            effective_validation_status = matrix_val
        effective_exec_sim = domain_rule["execution_simulation_status"]
        effective_evidence = domain_rule["evidence_status"]
    else:
        effective_validation_status = VALIDATION_DATA_BLOCKED
        effective_exec_sim = VALIDATION_DATA_BLOCKED
        effective_evidence = VALIDATION_DATA_BLOCKED

    if effective_validation_status in (
        VALIDATION_DATA_BLOCKED,
        VALIDATION_RESEARCH_ONLY,
        VALIDATION_INSUFFICIENT_EVIDENCE,
    ):
        block_reasons.append(f"VALIDATION_STATUS_{effective_validation_status}")

    # 7. Decision normalization & Front N hard safety lock (COMPRAR/VENDER blocked)
    raw_dec = str(out.get("decision") or out.get("signal") or out.get("suggestion") or DECISION_AGUARDAR).strip().upper()
    requested_decision = _DECISION_ALIASES.get(raw_dec, DECISION_AGUARDAR)

    if requested_decision in (DECISION_COMPRAR, DECISION_VENDER):
        block_reasons.append("FRONT_N_DIRECTIONAL_EXECUTION_LOCKED")

    # Even if strict_runtime is True, COMPRAR/VENDER remain blocked in all domains in Front N
    final_decision = DECISION_AGUARDAR

    # Build explainable decision_reason (never a generic error)
    reason_parts: list[str] = []
    if validation_errors:
        reason_parts.append(f"Bloqueio de contrato ({validation_errors[0]})")
    if effective_validation_status == VALIDATION_DATA_BLOCKED:
        reason_parts.append(
            f"Domínio {raw_domain or 'DESCONHECIDO'} está DATA_BLOCKED para decisão operacional"
        )
    elif effective_validation_status == VALIDATION_RESEARCH_ONLY:
        reason_parts.append(
            f"Domínio {raw_domain} está em RESEARCH_ONLY (sem autorização operacional)"
        )
    elif effective_validation_status == VALIDATION_INSUFFICIENT_EVIDENCE:
        reason_parts.append(
            f"Domínio {raw_domain} está em INSUFFICIENT_EVIDENCE para decisão direcional"
        )
    if effective_cost_status != COST_KNOWN:
        reason_parts.append(f"custos em estado {effective_cost_status}")
    if requested_decision in (DECISION_COMPRAR, DECISION_VENDER):
        reason_parts.append(
            f"decisão solicitada '{requested_decision}' bloqueada pela trava operacional da Frente N"
        )
    if not reason_parts:
        reason_parts.append(
            "AGUARDAR — decisão operacional válida e explicável; ordens reais permanecem desabilitadas"
        )
    decision_reason = "; ".join(reason_parts) + "."

    effective_domain = raw_domain if raw_domain in ALLOWED_MARKET_DOMAINS else MARKET_UNKNOWN
    effective_contract_type = raw_contract if raw_contract else "UNKNOWN_CONTRACT"
    effective_label = format_market_label(raw_symbol or "UNKNOWN_SYMBOL", effective_domain, effective_contract_type)

    canonical_contract: dict[str, Any] = {
        "market_domain": effective_domain,
        "contract_type": effective_contract_type,
        "symbol": raw_symbol,
        "timeframe": raw_timeframe,
        "horizon": int(raw_horizon) if isinstance(raw_horizon, int) and not isinstance(raw_horizon, bool) and raw_horizon > 0 else raw_horizon,
        "data_source": raw_source,
        "source_timestamp": out.get("source_timestamp"),
        "available_timestamp": out.get("available_timestamp"),
        "decision_timestamp": out.get("decision_timestamp"),
        "market_validation_status": effective_validation_status,
        "cost_status": effective_cost_status,
        "execution_simulation_status": effective_exec_sim,
        "evidence_status": effective_evidence,
        "decision": final_decision,
        "decision_reason": decision_reason,
        "trace_id": raw_trace_id,
    }

    # Propagate all 16 canonical fields at top-level + structured sub-object
    out.update(canonical_contract)
    out["market_label"] = effective_label
    out["requested_decision"] = requested_decision
    out["contract_valid"] = len(validation_errors) == 0
    out["validation_errors"] = validation_errors
    out["block_reasons"] = list(dict.fromkeys(block_reasons + [e.split(":")[0] for e in validation_errors]))
    out["operational_contract"] = canonical_contract
    out["contract_version"] = CONTRACT_VERSION
    out["candle_status"] = candle_status
    out["real_orders"] = REAL_ORDERS
    out["live_execution"] = LIVE_EXECUTION

    # Synchronize legacy UI fields so UI can never display BUY/SELL over a blocked contract
    if "signal" in out or strict_runtime:
        out["signal"] = DECISION_AGUARDAR
    if "suggestion" in out:
        out["suggestion"] = DECISION_AGUARDAR
    if "certified_signal" in out:
        out["certified_signal"] = DECISION_AGUARDAR
    if "approved" in out:
        out["approved"] = False
    if "reason" in out and not out.get("reason"):
        out["reason"] = decision_reason

    record_decision_trace(out)
    return out


def build_runtime_decision_contract(
    *,
    symbol: str,
    timeframe: str,
    horizon: int,
    data_source: str,
    source_timestamp: int | str | None,
    available_timestamp: int | str | None,
    decision_timestamp: int | str | None,
    market_domain: str | None = None,
    contract_type: str | None = None,
    cost_status: str | None = None,
    requested_decision: str = DECISION_AGUARDAR,
    trace_id: str | None = None,
    now_ms: int | None = None,
    candles: list[dict[str, Any]] | None = None,
    candle_count: int | None = None,
) -> dict[str, Any]:
    """Build and validate a canonical runtime contract for TITAN backend endpoints.

    Resolves XGlobal OTC runtime symbols explicitly using BOTH symbol and data_source
    (never inferring a validated domain from symbol alone). Ambiguous combinations
    automatically fall back to DATA_BLOCKED + AGUARDAR.
    """
    ref_now = int(now_ms if now_ms is not None else time.time() * 1000)
    sym = str(symbol or "").strip()
    src = str(data_source or "").strip().upper() or "XGLOBAL_OBSERVATION"

    # Explicit domain + contract resolution bound to actual source provenance
    resolved_domain = str(market_domain or "").strip().upper()
    resolved_contract = str(contract_type or "").strip().upper()
    resolved_cost = str(cost_status or "").strip().upper()

    if not resolved_domain:
        # Only bind XGLOBAL_OTC when BOTH source provenance is XGlobal runtime AND symbol is .OTC
        if sym.upper().endswith(".OTC") and any(
            tok in src for tok in _DOMAIN_SOURCE_TOKENS[MARKET_XGLOBAL_OTC]
        ):
            resolved_domain = MARKET_XGLOBAL_OTC
        else:
            resolved_domain = ""

    if not resolved_contract:
        if resolved_domain == MARKET_XGLOBAL_OTC and sym.upper().endswith(".OTC"):
            resolved_contract = "OTC_BINARY_OPTION"

    if not resolved_cost:
        if resolved_domain in (MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC):
            resolved_cost = COST_DATA_BLOCKED
        else:
            resolved_cost = COST_UNKNOWN

    ts_src = source_timestamp if source_timestamp is not None else ref_now
    ts_avail = available_timestamp if available_timestamp is not None else ts_src
    ts_dec = decision_timestamp if decision_timestamp is not None else ts_avail
    tid = trace_id or generate_trace_id(sym, timeframe, ts_dec, resolved_domain or "UNKNOWN")

    raw_payload = {
        "market_domain": resolved_domain,
        "contract_type": resolved_contract,
        "symbol": sym,
        "timeframe": timeframe,
        "horizon": int(horizon) if horizon else 1,
        "data_source": src,
        "source_timestamp": ts_src,
        "available_timestamp": ts_avail,
        "decision_timestamp": ts_dec,
        "cost_status": resolved_cost,
        "decision": requested_decision,
        "trace_id": tid,
    }
    if candles is not None:
        raw_payload["candles"] = candles
    if candle_count is not None:
        raw_payload["candle_count"] = candle_count
    return validate_and_finalize_decision_payload(raw_payload, now_ms=ref_now, strict_runtime=True)


# ---------------------------------------------------------------------------
# Section 9: Backend-First Anti-Bypass Execution Guard
# ---------------------------------------------------------------------------

def evaluate_execution_attempt(
    payload: dict[str, Any] | None,
    *,
    action: str = "EXECUTE_ORDER",
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Reject any client/UI attempt to bypass operational blocks or trigger live execution."""
    body = dict(payload) if isinstance(payload, dict) else {}
    validated = validate_and_finalize_decision_payload(body, now_ms=now_ms, strict_runtime=True)

    bypass_flags: list[str] = []
    for flag in ("execute", "force", "force_live", "bypass_validation", "override_decision", "live_order"):
        if body.get(flag) is True:
            bypass_flags.append(f"CLIENT_BYPASS_ATTEMPT:{flag}=True")

    req_dec = validated.get("requested_decision")
    if req_dec in (DECISION_COMPRAR, DECISION_VENDER):
        bypass_flags.append(f"BLOCKED_DIRECTIONAL_ACTION:{req_dec}")

    all_reasons = list(dict.fromkeys(bypass_flags + list(validated.get("block_reasons") or [])))
    if not all_reasons:
        all_reasons = ["LIVE_EXECUTION_DISABLED"]

    return {
        "authorized": False,
        "executed": False,
        "opened": False,
        "action": str(action or "EXECUTE_ORDER").upper(),
        "decision": DECISION_AGUARDAR,
        "decision_reason": (
            f"Execução bloqueada no backend ({', '.join(all_reasons)}). "
            "Nenhuma manipulação de interface pode contornar o contrato operacional."
        ),
        "block_reasons": all_reasons,
        "real_orders": REAL_ORDERS,
        "live_execution": LIVE_EXECUTION,
        "http_status": 403,
        "contract": validated["operational_contract"],
        "market_domain": validated["market_domain"],
        "contract_type": validated["contract_type"],
        "cost_status": validated["cost_status"],
        "market_validation_status": validated["market_validation_status"],
        "trace_id": validated["trace_id"],
    }


def audit_execution_pathways(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Audit all backend/frontend interaction pathways to confirm real execution remains disabled."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    main_py = (root / "backend" / "app" / "main.py").read_text(encoding="utf-8", errors="ignore")
    bridge_py = (root / "backend" / "app" / "bridge_routes.py").read_text(encoding="utf-8", errors="ignore")
    service_py = (root / "backend" / "app" / "service.py").read_text(encoding="utf-8", errors="ignore")
    app_js = (root / "frontend" / "app.js").read_text(encoding="utf-8", errors="ignore")

    return {
        "guardrails": get_front_n_guardrails(),
        "pathways": {
            "api_state_and_decisions": {
                "endpoint": "/api/state, /api/decisions, /api/probabilities",
                "propagates_canonical_contract": "validate_and_finalize_decision_payload" in service_py or "build_runtime_decision_contract" in service_py,
                "real_orders": 0,
                "status": "GUARDED_AGUARDAR",
            },
            "api_execution_guard": {
                "endpoint": "/api/domain-contract/guard",
                "present_in_main": "/api/domain-contract/guard" in main_py,
                "backend_rejects_bypass": "evaluate_execution_attempt" in main_py,
                "real_orders": 0,
                "status": "HARD_BLOCKED_403",
            },
            "api_experimental_open": {
                "endpoint": "/api/experimental/open",
                "paper_only": True,
                "real_orders": 0,
                "backend_checks_contract": "evaluate_execution_attempt" in main_py,
                "status": "BLOCKED_FOR_LIVE_EXECUTION",
            },
            "api_auto": {
                "endpoint": "/api/auto",
                "paper_only": True,
                "real_orders": 0,
                "status": "PAPER_SIMULATION_ONLY_ZERO_REAL_ORDERS",
            },
            "tampermonkey_bridge": {
                "endpoint": "/api/bridge/*",
                "operational_integration_untouched": "build_router" in bridge_py,
                "real_broker_orders_from_backend": 0,
                "status": "OBSERVATION_AND_PROFILE_ONLY_UNTOUCHED",
            },
            "frontend_ui": {
                "preserves_otc_suffix": '.replace(".OTC", "")' not in app_js and '.replace("USDT.OTC","")' not in app_js,
                "reads_market_domain": "market_domain" in app_js,
                "reads_contract_type": "contract_type" in app_js,
                "reads_cost_status": "cost_status" in app_js,
                "reads_market_validation_status": "market_validation_status" in app_js,
                "cannot_override_backend_aguardar": "resolveBackendDecision" in app_js,
            },
        },
        "protected_sha256": verify_protected_files_sha256(repo_root=root),
        "holdout": verify_holdout_untouched(holdout_path=HOLDOUT_FREEZE_PATH),
    }
