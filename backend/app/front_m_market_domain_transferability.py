"""FRENTE M — COMPATIBILIDADE DE MERCADO, EVIDENCIA GRATUITA E LIMITES DE APLICABILIDADE.

Independent domain-compatibility, free-evidence, and transferability audit for TITAN VISION AI:
- Section 2: Non-negotiable governance & operational guardrails (100% independent of XGlobal).
- Section 3: Auditable inventory of the 5 market domains (CRYPTO_SPOT, CRYPTO_FUTURES, FX_SPOT,
             CONVENTIONAL_OTHER, XGLOBAL_OTC).
- Section 4: Technically verified catalog of public, free market data sources with provenance
             and license enforcement.
- Section 5: Cross-market evidence transfer matrix & executable blocking validators (Fronts H-L).
- Section 6: Product operational contract identification, ambiguity guard, and real codebase audit.
- Section 7: 11x5 TITAN capability matrix by domain.
- Section 9: Objective 7-criterion gate for opening new research lines.
- Section 10: Product safety & UI communication validator.
- Section 12: Reproducible audit artifact builder.

No new indicators, directional engines, filters, or strategies are introduced in this front.
Mandatory operational state: DECISION = AGUARDAR.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

# ---------------------------------------------------------------------------
# Section 2: Mandatory Governance Constants & Protected SHA-256 Registry
# ---------------------------------------------------------------------------

FRONT_ID = "FRONT_M"
FRONT_NAME = "COMPATIBILIDADE DE MERCADO, EVIDENCIA GRATUITA E LIMITES DE APLICABILIDADE"
BASE_COMMIT = "a19ca5817e5738645361d16c9474a53cac0d4470"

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

PROTECTED_FILES_SHA256: dict[str, str] = {
    "backend/app/http_auth.py": "12274c81d812adb60d12c1eed9070679cb1d33fcd29fab9913098e085d35591e",
    "render.yaml": "f066ab8731ecebcdb509eac0dfcc18c7944263423e08318d5ca7263e91635e46",
    "backend/requirements.txt": "be5eb2c8280a95f7124949426e053e8af4b0c522109a70f21dceed0b8d01778e",
    "/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json": "feaa47ec47ae708205ce804cb0535390d04e97e9f7e48a9bf40004e5f67375af",
    "/workspace/gb70-audit/union_obs.json": "0e4ac7c90ebc76db748f890911ce3e0488315d87af48410a8f8d1eb6adeb4551",
}

HOLDOUT_FREEZE_PATH = "/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json"
HOLDOUT_FREEZE_SHA256 = PROTECTED_FILES_SHA256[HOLDOUT_FREEZE_PATH]

# Canonical 5 Market Domains
MARKET_CRYPTO_SPOT = "CRYPTO_SPOT"
MARKET_CRYPTO_FUTURES = "CRYPTO_FUTURES"
MARKET_FX_SPOT = "FX_SPOT"
MARKET_CONVENTIONAL_OTHER = "CONVENTIONAL_OTHER"
MARKET_XGLOBAL_OTC = "XGLOBAL_OTC"
MARKET_UNKNOWN = "UNKNOWN"

VALID_DOMAINS: tuple[str, ...] = (
    MARKET_CRYPTO_SPOT,
    MARKET_CRYPTO_FUTURES,
    MARKET_FX_SPOT,
    MARKET_CONVENTIONAL_OTHER,
    MARKET_XGLOBAL_OTC,
)

# Source Classifications (Section 4)
SOURCE_USABLE_FOR_RESEARCH = "USABLE_FOR_RESEARCH"
SOURCE_USABLE_FOR_DIRECTIONAL_TEST = "USABLE_FOR_DIRECTIONAL_TEST"
SOURCE_USABLE_FOR_EXECUTION_SIMULATION = "USABLE_FOR_EXECUTION_SIMULATION"
SOURCE_INSUFFICIENT_DATA = "INSUFFICIENT_DATA"
SOURCE_LICENSE_BLOCKED = "LICENSE_BLOCKED"
SOURCE_DATA_BLOCKED = "DATA_BLOCKED"

VALID_SOURCE_CLASSIFICATIONS: tuple[str, ...] = (
    SOURCE_USABLE_FOR_RESEARCH,
    SOURCE_USABLE_FOR_DIRECTIONAL_TEST,
    SOURCE_USABLE_FOR_EXECUTION_SIMULATION,
    SOURCE_INSUFFICIENT_DATA,
    SOURCE_LICENSE_BLOCKED,
    SOURCE_DATA_BLOCKED,
)

# Capability Matrix Classifications (Section 7)
CAP_VALIDATED = "VALIDATED"
CAP_RESEARCH_ONLY = "RESEARCH_ONLY"
CAP_INSUFFICIENT_EVIDENCE = "INSUFFICIENT_EVIDENCE"
CAP_DATA_BLOCKED = "DATA_BLOCKED"
CAP_NOT_APPLICABLE = "NOT_APPLICABLE"

VALID_CAPABILITY_STATUSES: tuple[str, ...] = (
    CAP_VALIDATED,
    CAP_RESEARCH_ONLY,
    CAP_INSUFFICIENT_EVIDENCE,
    CAP_DATA_BLOCKED,
    CAP_NOT_APPLICABLE,
)

# 11 Mandatory TITAN Capabilities (Section 7)
CAPABILITIES_LIST: tuple[str, ...] = (
    "coleta_e_validacao_de_dados",
    "construcao_de_candles",
    "analise_de_tendencia",
    "previsao_de_magnitude",
    "previsao_direcional",
    "calibracao",
    "deteccao_de_oportunidades",
    "calculo_economico",
    "simulacao_de_execucao",
    "diagnostico_de_loss",
    "decisao_comprar_vender_aguardar",
)

# Minimum bars required per timeframe to avoid underpowered validation
MIN_REQUIRED_BARS_BY_TIMEFRAME: dict[str, int] = {
    "M1": 2000,
    "1m": 2000,
    "M5": 800,
    "5m": 800,
    "M15": 500,
    "15m": 500,
    "H1": 400,
    "1h": 400,
}

# Provenance tags
PROVENANCE_REAL_PUBLIC = "REAL_PUBLIC_CONVENTIONAL"
PROVENANCE_SYNTHETIC = "SYNTHETIC"
PROVENANCE_UNKNOWN = "UNKNOWN"
ALLOWED_REAL_PROVENANCES: frozenset[str] = frozenset({
    PROVENANCE_REAL_PUBLIC,
    "REAL_EXCHANGE_ARCHIVE",
    "REAL_OFFICIAL_PUBLIC_DATASET",
})


class DomainTransferError(ValueError):
    """Raised when an invalid cross-market, cross-asset, synthetic, or unverified transfer is attempted."""


# ---------------------------------------------------------------------------
# Governance & Integrity Verification Helpers
# ---------------------------------------------------------------------------

def get_operational_guardrails() -> dict[str, Any]:
    """Return all mandatory operational guardrails and verify none were relaxed."""
    return {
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


def assert_operational_guardrails(guardrails: dict[str, Any] | None = None) -> dict[str, Any]:
    """Validate that every operational guardrail holds its exact mandatory value."""
    g = get_operational_guardrails() if guardrails is None else dict(guardrails)
    expected = {
        "XGLOBAL_DEPENDENCY_ENABLED": False,
        "PAID_MANDATORY_DEPENDENCY": False,
        "REAL_ORDERS": 0,
        "LIVE_EXECUTION": "DISABLED",
        "LIVE_COLLECTION_ENABLED": False,
        "LIVE_BROKER_CONNECTION_ENABLED": False,
        "HOLDOUT": "FROZEN_AND_UNTOUCHED",
        "SYNTHETIC_DATA": "PROHIBITED",
        "MARTINGALE": "1.0x_HARD_BLOCKED",
        "DECISION": "AGUARDAR",
    }
    violations = [
        f"{k}: expected={v!r}, got={g.get(k)!r}"
        for k, v in expected.items()
        if g.get(k) != v
    ]
    if violations:
        raise DomainTransferError("Operational guardrail violation: " + "; ".join(violations))
    return {"ok": True, "guardrails": g, "violations": []}


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def verify_protected_files_sha256(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Verify SHA-256 hashes of the 5 protected files (repo-relative and absolute workspace paths)."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    results: dict[str, dict[str, Any]] = {}
    all_ok = True
    for raw_path, expected_hash in PROTECTED_FILES_SHA256.items():
        p = Path(raw_path) if raw_path.startswith("/") else root / raw_path
        if not p.exists():
            results[raw_path] = {
                "exists": False,
                "expected": expected_hash,
                "actual": None,
                "match": False,
            }
            all_ok = False
        else:
            actual = _sha256_file(p)
            match = actual == expected_hash
            results[raw_path] = {
                "exists": True,
                "expected": expected_hash,
                "actual": actual,
                "match": match,
            }
            if not match:
                all_ok = False
    return {"all_ok": all_ok, "files": results}


def verify_holdout_untouched(
    used_files: Sequence[str] = (),
    used_dates: Sequence[str] = (),
    holdout_dates: Sequence[str] = (),
    holdout_path: str | Path = HOLDOUT_FREEZE_PATH,
) -> dict[str, Any]:
    """Verify the frozen holdout file is untouched and never referenced in training/calibration/selection."""
    p = Path(holdout_path)
    violations: list[str] = []
    actual_hash: str | None = None
    if p.exists():
        actual_hash = _sha256_file(p)
        if actual_hash != HOLDOUT_FREEZE_SHA256:
            violations.append(
                f"Holdout freeze SHA-256 mismatch: expected={HOLDOUT_FREEZE_SHA256}, actual={actual_hash}"
            )
    for f in used_files:
        norm = str(f)
        if "holdout-freeze" in norm or norm == str(holdout_path):
            violations.append(f"Holdout freeze file referenced in experiment inputs: {norm}")
    overlap = sorted(set(used_dates).intersection(set(holdout_dates)))
    if overlap:
        violations.append(f"Holdout dates overlapped with experiment dates: {overlap}")
    if violations:
        raise DomainTransferError("; ".join(violations))
    return {
        "ok": True,
        "holdout_status": HOLDOUT,
        "holdout_file_present": p.exists(),
        "holdout_sha256": actual_hash,
        "violations": [],
    }


# ---------------------------------------------------------------------------
# Section 3: Auditable Inventory of the 5 Market Domains
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class DomainInventoryEntry:
    domain: str
    available_sources: tuple[str, ...]
    source_nature: str
    ohlcv_available: bool
    trades_available: bool
    bid_ask_available: str
    historical_spread_available: str
    book_depth_available: str
    reliable_timestamps: bool
    executable_prices_available: str
    costs_available: str
    sufficient_history: bool
    license_and_usage_restrictions: str
    coverage_limitations: str
    reproducibility: str
    domain_status: str
    execution_simulation_allowed: bool


def build_domain_inventory() -> dict[str, DomainInventoryEntry]:
    """Build the auditable inventory for the 5 mandatory market domains (Section 3)."""
    return {
        MARKET_CRYPTO_FUTURES: DomainInventoryEntry(
            domain=MARKET_CRYPTO_FUTURES,
            available_sources=(
                "Binance Public Data Vision (UM Futures)",
                "Bybit Public Data (trading/ perpetual trades)",
            ),
            source_nature="Official public exchange historical archives (CSV/ZIP, no account required)",
            ohlcv_available=True,
            trades_available=True,
            bid_ask_available="PARTIAL_HISTORICAL",
            historical_spread_available="PARTIAL_2024_ONLY",
            book_depth_available="L1_PARTIAL_ONLY",
            reliable_timestamps=True,
            executable_prices_available="PARTIAL_L1_2024_ONLY",
            costs_available="KNOWN_TAKER_AND_L1_SPREAD_2024_ONLY",
            sufficient_history=True,
            license_and_usage_restrictions="Binance public market data archive; research/backtesting allowed, non-redistributable commercial feed.",
            coverage_limitations=(
                "Binance bookTicker daily archive returns HTTP 200 in 2024-01/2024-03 (6 datasets cached) "
                "but HTTP 404 in 2026-12 (PERIOD_C_2026_12 is DATA_BLOCKED for spread). "
                "No L2+ depth, no real fill slippage, no execution latency."
            ),
            reproducibility="HIGH (deterministic SHA-verified public ZIP archives)",
            domain_status="RESEARCH_VALIDATED_NEGATIVE_NET_EDGE",
            execution_simulation_allowed=True,
        ),
        MARKET_CRYPTO_SPOT: DomainInventoryEntry(
            domain=MARKET_CRYPTO_SPOT,
            available_sources=(
                "Binance Public Data Vision (Spot)",
                "Bybit Public Data (spot/ trades)",
                "Kraken Public REST (/0/public/Trades)",
                "Coinbase Exchange Public REST (live L1 snapshot only)",
            ),
            source_nature="Official public exchange archives and public REST endpoints",
            ohlcv_available=True,
            trades_available=True,
            bid_ask_available="LIVE_SNAPSHOT_ONLY",
            historical_spread_available="NONE",
            book_depth_available="NONE",
            reliable_timestamps=True,
            executable_prices_available="NONE",
            costs_available="PARTIAL_FEE_ONLY",
            sufficient_history=True,
            license_and_usage_restrictions="Official exchange public data terms; research permitted, no paid dependency.",
            coverage_limitations=(
                "Binance Spot bookTicker archive returns HTTP 404 (not published). "
                "Bybit spot/ and Kraken Trades lack historical bid/ask. "
                "Spread is UNKNOWN -> net return and execution simulation are DATA_BLOCKED."
            ),
            reproducibility="HIGH for OHLCV/trades; BLOCKED for historical spread/execution",
            domain_status="DATA_BLOCKED_FOR_EXECUTION_COST",
            execution_simulation_allowed=False,
        ),
        MARKET_FX_SPOT: DomainInventoryEntry(
            domain=MARKET_FX_SPOT,
            available_sources=(
                "ECB Eurofxref (daily reference only)",
                "FRED DEXUSEU (daily noon reference only)",
                "Dukascopy Public Datafeed (LICENSE_BLOCKED / HTTP timeout)",
                "TrueFX (LICENSE_BLOCKED - requires account registration)",
                "HistData (LICENSE_BLOCKED - manual web form, unaudited broker provenance)",
                "Yahoo Finance (LICENSE_BLOCKED - unofficial API, personal use only, no bid/ask)",
                "Stooq (INSUFFICIENT_DATA - daily OHLC only, HTTP timeout)",
            ),
            source_nature="Decentralized OTC interbank market; public free sources are either daily reference fixes or license/account-restricted",
            ohlcv_available=True,
            trades_available=False,
            bid_ask_available="NONE",
            historical_spread_available="NONE",
            book_depth_available="NONE",
            reliable_timestamps=False,
            executable_prices_available="NONE",
            costs_available="UNKNOWN",
            sufficient_history=False,
            license_and_usage_restrictions=(
                "ECB/FRED are open public reference fixes (1 point/day, non-executable). "
                "Dukascopy, TrueFX, HistData and Yahoo Finance impose account/redistribution/non-commercial barriers."
            ),
            coverage_limitations=(
                "No free, account-free, cleanly licensed FX_SPOT source provides verifiable intraday "
                "bid/ask, executable fills, and broker/ECN fee/markup schedules."
            ),
            reproducibility="LOW/BLOCKED for intraday executable FX; HIGH only for non-executable daily fixes",
            domain_status="DATA_BLOCKED",
            execution_simulation_allowed=False,
        ),
        MARKET_CONVENTIONAL_OTHER: DomainInventoryEntry(
            domain=MARKET_CONVENTIONAL_OTHER,
            available_sources=(
                "FRED (daily macro/index series)",
                "Yahoo Finance (unofficial short intraday OHLCV, LICENSE_BLOCKED)",
                "Stooq (daily OHLC, HTTP timeout)",
            ),
            source_nature="Public macro repositories and unofficial equity/index portals",
            ohlcv_available=True,
            trades_available=False,
            bid_ask_available="NONE",
            historical_spread_available="NONE",
            book_depth_available="NONE",
            reliable_timestamps=False,
            executable_prices_available="NONE",
            costs_available="UNKNOWN",
            sufficient_history=False,
            license_and_usage_restrictions="Exchange equity/futures tick/L1 archives (NYSE, NASDAQ, CME) are paid; free portals restrict commercial/automated use.",
            coverage_limitations="Only daily OHLCV or 5-7d unofficial intraday candles without bid/ask, volume microstructure, or execution costs.",
            reproducibility="BLOCKED for execution simulation",
            domain_status="DATA_BLOCKED",
            execution_simulation_allowed=False,
        ),
        MARKET_XGLOBAL_OTC: DomainInventoryEntry(
            domain=MARKET_XGLOBAL_OTC,
            available_sources=(),
            source_nature="Proprietary broker OTC feed (XGLOBAL_DEPENDENCY_ENABLED = False)",
            ohlcv_available=False,
            trades_available=False,
            bid_ask_available="NONE",
            historical_spread_available="NONE",
            book_depth_available="NONE",
            reliable_timestamps=False,
            executable_prices_available="NONE",
            costs_available="UNKNOWN",
            sufficient_history=False,
            license_and_usage_restrictions="No independent public source exists; connecting to XGlobal or depending on broker endpoints is strictly prohibited.",
            coverage_limitations="100% DATA_BLOCKED. Candles/ticks from Binance or FX cannot be substituted for XGlobal OTC.",
            reproducibility="NONE (DATA_BLOCKED)",
            domain_status="DATA_BLOCKED",
            execution_simulation_allowed=False,
        ),
    }


def assess_domain_execution_readiness(domain: str) -> dict[str, Any]:
    """Explicitly reject treating OHLCV/candle availability as proof of execution simulation readiness."""
    inv = build_domain_inventory()
    if domain not in inv:
        return {
            "domain": domain,
            "execution_simulation_ready": False,
            "status": CAP_DATA_BLOCKED,
            "forced_decision": OPERATIONAL_DECISION,
            "reason": f"Unknown domain {domain!r}; defaulting to DATA_BLOCKED and AGUARDAR.",
        }
    entry = inv[domain]
    ready = (
        entry.execution_simulation_allowed
        and entry.bid_ask_available in {"FULL_HISTORICAL", "PARTIAL_HISTORICAL"}
        and entry.historical_spread_available != "NONE"
        and entry.costs_available != "UNKNOWN"
    )
    return {
        "domain": domain,
        "ohlcv_available": entry.ohlcv_available,
        "execution_simulation_ready": ready,
        "status": entry.domain_status,
        "forced_decision": OPERATIONAL_DECISION,
        "reason": (
            "Partial L1 execution simulation allowed ONLY for 2024-01/2024-03 cached UM Futures windows "
            "(L2+/slippage still UNKNOWN; 2026-12 bookTicker is DATA_BLOCKED)."
            if ready
            else f"Candles alone do not prove execution simulability; domain {domain} lacks verifiable historical bid/ask or costs."
        ),
    }


# ---------------------------------------------------------------------------
# Section 4: Technically Verified Catalog of Free Public Sources
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PublicSourceRecord:
    source_id: str
    name: str
    public_url: str
    market_covered: str
    instruments: tuple[str, ...]
    timeframes: tuple[str, ...]
    historical_period: str
    resolution: str
    available_fields: tuple[str, ...]
    known_costs: str
    limitations: str
    license: str
    reproducibility: str
    classification: str
    http_probe_status: int | None
    provenance_verified: bool
    is_synthetic: bool = False
    requires_account: bool = False
    verified_on_utc: str = "2026-12-26"


def build_public_sources_catalog() -> list[PublicSourceRecord]:
    """Return the technically verified catalog of public free sources investigated in Front M."""
    return [
        PublicSourceRecord(
            source_id="binance_vision_um_futures_2024_book",
            name="Binance Public Data Vision — UM Futures (2024-01 & 2024-03 with bookTicker)",
            public_url="https://data.binance.vision/data/futures/um/daily/",
            market_covered=MARKET_CRYPTO_FUTURES,
            instruments=("BTCUSDT", "ETHUSDT", "SOLUSDT"),
            timeframes=("tick", "M1", "M5", "M15"),
            historical_period="2024-01-01..2024-01-03 (Period A), 2024-03-01..2024-03-02 (Period B)",
            resolution="millisecond (aggTrades + L1 bookTicker) and 1m klines",
            available_fields=("open", "high", "low", "close", "volume", "agg_trades", "bid_price", "bid_qty", "ask_price", "ask_qty", "event_time_ms", "transact_time_ms"),
            known_costs="Binance VIP0 taker fee 5.0 bps/side (10.0 bps RT) + observed L1 spread (0.02-0.46 bps); slippage L2+ UNKNOWN (floor 0)",
            limitations="bookTicker archive discontinued after ~2024-04 (HTTP 404 in 2026-12); no L2+ depth; no real fill latency.",
            license="Binance Public Historical Market Data (free download, no account, research use)",
            reproducibility="HIGH — 6 datasets downloaded, SHA-verified and cached locally",
            classification=SOURCE_USABLE_FOR_EXECUTION_SIMULATION,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="binance_vision_um_futures_2026_nobook",
            name="Binance Public Data Vision — UM Futures (2026-12 without bookTicker)",
            public_url="https://data.binance.vision/data/futures/um/daily/aggTrades/",
            market_covered=MARKET_CRYPTO_FUTURES,
            instruments=("BTCUSDT", "ETHUSDT"),
            timeframes=("tick", "M1", "M5", "M15"),
            historical_period="2026-12-16..2026-12-20 (Period C)",
            resolution="millisecond (aggTrades) and 1m klines",
            available_fields=("open", "high", "low", "close", "volume", "agg_trades", "is_buyer_maker", "timestamp_ms"),
            known_costs="Taker fee 10.0 bps RT known, but bookTicker returns HTTP 404 -> spread_bps UNKNOWN",
            limitations="No historical bid/ask or spread (bookTicker HTTP 404); net return evaluation is DATA_BLOCKED.",
            license="Binance Public Historical Market Data (free, no account)",
            reproducibility="HIGH — 2 datasets cached locally",
            classification=SOURCE_USABLE_FOR_RESEARCH,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="binance_vision_spot_2026",
            name="Binance Public Data Vision — Spot (aggTrades & klines)",
            public_url="https://data.binance.vision/data/spot/daily/",
            market_covered=MARKET_CRYPTO_SPOT,
            instruments=("BTCUSDT", "ETHUSDT", "SOLUSDT"),
            timeframes=("tick", "M1", "M5", "M15"),
            historical_period="2026-12-16..2026-12-20 (Period C)",
            resolution="millisecond/microsecond (aggTrades) and 1m klines",
            available_fields=("open", "high", "low", "close", "volume", "agg_trades", "is_buyer_maker", "timestamp_ms"),
            known_costs="VIP0 Spot taker fee 10.0 bps/side (20.0 bps RT) known, but spot bookTicker returns HTTP 404 -> spread UNKNOWN",
            limitations="Binance does not publish historical Spot bookTicker archives (HTTP 404); cannot compute total known cost.",
            license="Binance Public Historical Market Data (free, no account)",
            reproducibility="HIGH — 3 datasets cached locally",
            classification=SOURCE_USABLE_FOR_RESEARCH,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="bybit_public_data_trading_spot",
            name="Bybit Public Data Repository (trading/ and spot/)",
            public_url="https://public.bybit.com/",
            market_covered=MARKET_CRYPTO_FUTURES,
            instruments=("BTCUSDT", "ETHUSDT", "SOLUSDT"),
            timeframes=("tick",),
            historical_period="Multi-year daily gzip CSV archives (verified directory HTTP 200)",
            resolution="tick-by-tick trades",
            available_fields=("timestamp", "symbol", "side", "size", "price", "tickDirection", "trdMatchID"),
            known_costs="Public VIP0 taker fee schedule known, but repository contains NO historical orderbook/bid-ask directory",
            limitations="Root directory exposes only kline_for_metatrader4/, premium_index/, spot_index/, trading/, spot/. No historical spread.",
            license="Bybit Public Market Data Archive (free, no account)",
            reproducibility="HIGH for trades; BLOCKED for spread/execution simulation",
            classification=SOURCE_USABLE_FOR_RESEARCH,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="kraken_public_rest_trades",
            name="Kraken Public REST API (/0/public/Trades)",
            public_url="https://api.kraken.com/0/public/Trades?pair=XBTUSD",
            market_covered=MARKET_CRYPTO_SPOT,
            instruments=("XBTUSD", "ETHUSD", "SOLUSD"),
            timeframes=("tick",),
            historical_period="Paginated historical trades via since cursor (verified HTTP 200)",
            resolution="tick-by-tick trades (sub-second timestamp)",
            available_fields=("price", "volume", "time", "buy_sell", "market_limit", "trade_id"),
            known_costs="Public Kraken Spot fee schedule known, but no historical bid/ask archive (only live Depth snapshot)",
            limitations="Rate-limited pagination; lacks historical L1/L2 bid/ask for spread reconstruction.",
            license="Kraken Public API Terms (free, no account for public endpoints)",
            reproducibility="MEDIUM (paginated REST, rate-limited)",
            classification=SOURCE_USABLE_FOR_RESEARCH,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="okx_public_rest_candles",
            name="OKX Public REST (/api/v5/market/history-candles) & Bulk CDN",
            public_url="https://www.okx.com/api/v5/market/history-candles?instId=BTC-USDT&bar=1m",
            market_covered=MARKET_CRYPTO_SPOT,
            instruments=("BTC-USDT", "ETH-USDT"),
            timeframes=("M1", "M5", "M15", "H1"),
            historical_period="Paginated candles only (CDN bulk /traderecords/trades/daily/ returned HTTP 404)",
            resolution="1m OHLCV bars",
            available_fields=("ts", "open", "high", "low", "close", "vol", "volCcy"),
            known_costs="Spread UNKNOWN; no historical bid/ask via public candle endpoint",
            limitations="OHLCV only; bulk trades CDN returned HTTP 404.",
            license="OKX Public API Terms",
            reproducibility="LOW (REST pagination, no bid/ask)",
            classification=SOURCE_INSUFFICIENT_DATA,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="coinbase_exchange_public_rest",
            name="Coinbase Exchange Public REST (/products/{id}/book & candles)",
            public_url="https://api.exchange.coinbase.com/products/BTC-USD/book?level=1",
            market_covered=MARKET_CRYPTO_SPOT,
            instruments=("BTC-USD", "ETH-USD"),
            timeframes=("live_snapshot", "M1"),
            historical_period="Live L1 snapshot only; candles capped at 300 bars per request",
            resolution="live snapshot / 1m OHLCV",
            available_fields=("live_bid", "live_ask", "ohlcv_300_bars"),
            known_costs="No historical spread archive; cannot reconstruct historical execution costs",
            limitations="No historical bid/ask archive.",
            license="Coinbase Exchange Public API Terms",
            reproducibility="LOW (live snapshot is non-reproducible historically)",
            classification=SOURCE_INSUFFICIENT_DATA,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="ecb_eurofxref_hist",
            name="European Central Bank — Euro Foreign Exchange Reference Rates",
            public_url="https://www.ecb.europa.eu/stats/eurofxref/eurofxref-hist.zip",
            market_covered=MARKET_FX_SPOT,
            instruments=("EURUSD", "EURGBP", "EURJPY", "EURCHF"),
            timeframes=("D1",),
            historical_period="1999-01-04..2026-12 (verified HTTP 200)",
            resolution="1 daily reference fixing (16:00 CET)",
            available_fields=("date", "reference_mid_rate"),
            known_costs="NONE — non-executable reference fixing, no bid/ask, no broker markup",
            limitations="Daily fixing only; zero intraday resolution, zero trades, zero bid/ask.",
            license="ECB Open Statistical Data (free public reference)",
            reproducibility="HIGH (official static archive)",
            classification=SOURCE_INSUFFICIENT_DATA,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="fred_dexuseu",
            name="FRED (Federal Reserve Bank of St. Louis) — DEXUSEU",
            public_url="https://fred.stlouisfed.org/graph/fredgraph.csv?id=DEXUSEU",
            market_covered=MARKET_FX_SPOT,
            instruments=("EURUSD",),
            timeframes=("D1",),
            historical_period="1999-01-04..2026-12 (verified HTTP 200, 129.6 KB CSV)",
            resolution="1 daily NY Fed noon buying rate",
            available_fields=("observation_date", "DEXUSEU"),
            known_costs="NONE — indicative daily reference rate only",
            limitations="Daily only; no intraday candles, no bid/ask, no executable prices.",
            license="Public Domain / Federal Reserve Economic Data",
            reproducibility="HIGH (direct CSV download)",
            classification=SOURCE_INSUFFICIENT_DATA,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="dukascopy_public_datafeed",
            name="Dukascopy Bank Public Tick Datafeed (.bi5)",
            public_url="https://datafeed.dukascopy.com/datafeed/EURUSD/2024/00/15/12h_ticks.bi5",
            market_covered=MARKET_FX_SPOT,
            instruments=("EURUSD", "GBPUSD", "USDJPY"),
            timeframes=("tick",),
            historical_period="Multi-year (direct HTTP probe timed out at 12s)",
            resolution="tick bid/ask (indicative Swiss FX Marketplace feed)",
            available_fields=("timestamp", "ask", "bid", "ask_volume", "bid_volume"),
            known_costs="Indicative Dukascopy feed only; third-party broker commissions/slippage UNKNOWN",
            limitations="HTTP probe timed out; Dukascopy Terms restrict redistribution and automated commercial use without agreement.",
            license="Proprietary Dukascopy Terms of Use (non-redistributable / restricted)",
            reproducibility="LOW/BLOCKED (network timeout + license restriction)",
            classification=SOURCE_LICENSE_BLOCKED,
            http_probe_status=0,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="truefx_historical_ticks",
            name="TrueFX Historical Tick Data",
            public_url="https://www.truefx.com/",
            market_covered=MARKET_FX_SPOT,
            instruments=("EURUSD", "GBPUSD", "USDJPY", "EURGBP"),
            timeframes=("tick",),
            historical_period="Monthly ZIP archives (gated behind account login)",
            resolution="millisecond bid/ask ticks",
            available_fields=("pair", "timestamp", "bid", "ask"),
            known_costs="Indicative ECN top-of-book; broker commissions/markups UNKNOWN",
            limitations="Requires account registration and accepting Terms of Service (prohibited by Section 4).",
            license="Registration-gated Terms of Service",
            reproducibility="BLOCKED (requires user account)",
            classification=SOURCE_LICENSE_BLOCKED,
            http_probe_status=200,
            provenance_verified=True,
            requires_account=True,
        ),
        PublicSourceRecord(
            source_id="histdata_forex",
            name="HistData.com Free Forex Historical Data",
            public_url="https://www.histdata.com/download-free-forex-data/",
            market_covered=MARKET_FX_SPOT,
            instruments=("EURUSD", "GBPUSD", "USDJPY"),
            timeframes=("M1", "tick"),
            historical_period="Multi-year manual web form downloads",
            resolution="1m OHLC (no spread) / manual tick CSVs",
            available_fields=("datetime", "open", "high", "low", "close", "volume"),
            known_costs="UNKNOWN — unaudited broker provenance, no verifiable fee/spread schedule",
            limitations="Manual anti-bot web download, unaudited origin, restrictive terms, no verifiable execution costs.",
            license="Proprietary website terms / unaudited broker origin",
            reproducibility="BLOCKED (manual form + unverified provenance)",
            classification=SOURCE_LICENSE_BLOCKED,
            http_probe_status=200,
            provenance_verified=False,
        ),
        PublicSourceRecord(
            source_id="yahoo_finance_chart_api",
            name="Yahoo Finance Unofficial Chart Endpoint (EURUSD=X / Equities)",
            public_url="https://query1.finance.yahoo.com/v8/finance/chart/EURUSD=X?range=5d&interval=1m",
            market_covered=MARKET_CONVENTIONAL_OTHER,
            instruments=("EURUSD=X", "^GSPC", "GOOGL"),
            timeframes=("M1_5D_ONLY", "D1"),
            historical_period="1m limited to ~5-7 days; daily multi-year (verified HTTP 200)",
            resolution="1m OHLCV (short window) / daily OHLCV",
            available_fields=("timestamp", "open", "high", "low", "close", "volume"),
            known_costs="UNKNOWN — no bid/ask, no spread, no trades",
            limitations="Unofficial API restricted to personal/non-commercial use; lacks bid/ask and multi-period 1m history.",
            license="Yahoo Terms of Service (personal, non-commercial, no redistribution)",
            reproducibility="LOW (unofficial endpoint, rolling 5-7d 1m window)",
            classification=SOURCE_LICENSE_BLOCKED,
            http_probe_status=200,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="stooq_daily_csv",
            name="Stooq Historical CSV Portal",
            public_url="https://stooq.com/q/d/l/?s=eurusd&i=d",
            market_covered=MARKET_CONVENTIONAL_OTHER,
            instruments=("EURUSD", "^SPX"),
            timeframes=("D1",),
            historical_period="Multi-year daily OHLC (HTTP probe timed out at 12s)",
            resolution="daily OHLC",
            available_fields=("date", "open", "high", "low", "close"),
            known_costs="UNKNOWN — no bid/ask, no intraday, no execution prices",
            limitations="Daily only, no bid/ask, network timeout on probe.",
            license="Stooq portal terms (non-commercial research)",
            reproducibility="LOW (timeout + daily only)",
            classification=SOURCE_INSUFFICIENT_DATA,
            http_probe_status=0,
            provenance_verified=True,
        ),
        PublicSourceRecord(
            source_id="xglobal_otc_unavailable",
            name="XGlobal OTC Independent Public Data (NONE)",
            public_url="NONE (XGLOBAL_DEPENDENCY_ENABLED = False)",
            market_covered=MARKET_XGLOBAL_OTC,
            instruments=(),
            timeframes=(),
            historical_period="NONE",
            resolution="NONE",
            available_fields=(),
            known_costs="UNKNOWN — proprietary OTC pricing and binary payout mechanics unavailable independently",
            limitations="No independent public source exists; connecting to XGlobal is strictly prohibited.",
            license="N/A — DATA_BLOCKED",
            reproducibility="NONE",
            classification=SOURCE_DATA_BLOCKED,
            http_probe_status=None,
            provenance_verified=False,
        ),
    ]


def validate_source_promotion(
    source: PublicSourceRecord,
    target_usage: str = SOURCE_USABLE_FOR_EXECUTION_SIMULATION,
) -> dict[str, Any]:
    """Enforce Section 4 rules: block promotion of unverified, synthetic, account-gated, or license-blocked sources."""
    reasons: list[str] = []
    if source.is_synthetic:
        reasons.append("SYNTHETIC_DATA is strictly prohibited as evidence.")
    if not source.provenance_verified:
        reasons.append(f"Source {source.source_id!r} lacks verified provenance.")
    if source.requires_account:
        reasons.append(f"Source {source.source_id!r} requires account creation / ToS acceptance.")
    if not source.public_url or source.public_url.startswith("NONE"):
        reasons.append(f"Source {source.source_id!r} has no verifiable public URL.")
    if source.http_probe_status != 200:
        reasons.append(f"Source {source.source_id!r} failed live HTTP verification (status={source.http_probe_status}).")
    if source.classification in {SOURCE_LICENSE_BLOCKED, SOURCE_DATA_BLOCKED, SOURCE_INSUFFICIENT_DATA}:
        reasons.append(f"Source classification is {source.classification}, blocking promotion to {target_usage}.")
    if target_usage == SOURCE_USABLE_FOR_EXECUTION_SIMULATION and source.classification != SOURCE_USABLE_FOR_EXECUTION_SIMULATION:
        reasons.append(
            f"Source {source.source_id!r} is classified as {source.classification}, not {SOURCE_USABLE_FOR_EXECUTION_SIMULATION}."
        )
    if target_usage == SOURCE_USABLE_FOR_DIRECTIONAL_TEST and source.classification not in {
        SOURCE_USABLE_FOR_DIRECTIONAL_TEST,
        SOURCE_USABLE_FOR_EXECUTION_SIMULATION,
    }:
        reasons.append(
            f"Source {source.source_id!r} lacks verifiable cost/bid-ask fields required for directional economic testing."
        )

    return {
        "source_id": source.source_id,
        "target_usage": target_usage,
        "promoted": len(reasons) == 0,
        "classification": source.classification,
        "reasons": reasons,
    }


# ---------------------------------------------------------------------------
# Section 5: Cross-Market Evidence Transfer Matrix & Blocking Validators
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class EvidenceTransferRule:
    result_id: str
    front: str
    summary: str
    original_market: str
    original_data: str
    evaluation_conditions: str
    reusable_domains: tuple[str, ...]
    retest_required_domains: tuple[str, ...]
    prohibited_domains: tuple[str, ...]
    prohibition_rationale: str


def build_evidence_transfer_matrix() -> list[EvidenceTransferRule]:
    """Build the complete Fronts H-L applicability & transferability matrix (Section 5)."""
    return [
        EvidenceTransferRule(
            result_id="H5_MICROSTRUCTURE_SIGNAL_FUTURES",
            front="Front H / I / L",
            summary="H5 order-flow / microstructure directional signal (WR ~53.1%-53.8% gross, 1-bar half-life, negative net EV after taker fees)",
            original_market=MARKET_CRYPTO_FUTURES,
            original_data="Binance UM Futures aggTrades + L1 bookTicker (Periods A 2024-01 & B 2024-03; BTC/ETH/SOL)",
            evaluation_conditions="Purged Walk-Forward, embargo, M1 h=1, VIP0 taker 10 bps RT + causal L1 spread",
            reusable_domains=(MARKET_CRYPTO_FUTURES,),
            retest_required_domains=(MARKET_CRYPTO_SPOT, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER),
            prohibited_domains=(MARKET_XGLOBAL_OTC,),
            prohibition_rationale="H5 in Binance Futures cannot be declared validated OR invalidated in XGlobal OTC; OTC has proprietary pricing and no order-flow tape.",
        ),
        EvidenceTransferRule(
            result_id="BINANCE_L1_SPREAD_ESTIMATE",
            front="Front H / J / L",
            summary="Observed L1 top-of-book spread (0.02-0.46 bps on Binance UM Futures)",
            original_market=MARKET_CRYPTO_FUTURES,
            original_data="Binance UM Futures bookTicker (Periods A & B)",
            evaluation_conditions="Causal bar-by-bar L1 spread (ask - bid) / mid * 10000",
            reusable_domains=(MARKET_CRYPTO_FUTURES,),
            retest_required_domains=(),
            prohibited_domains=(MARKET_CRYPTO_SPOT, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC),
            prohibition_rationale="Binance Futures spread cannot be transferred to Spot, FX, Conventional, or OTC.",
        ),
        EvidenceTransferRule(
            result_id="BINANCE_TAKER_FEE_SCHEDULE",
            front="Front J / K / L",
            summary="Binance VIP0 taker fee (10 bps RT Futures / 20 bps RT Spot)",
            original_market=MARKET_CRYPTO_FUTURES,
            original_data="Official Binance fee schedule for UM Futures VIP0",
            evaluation_conditions="Round-trip taker execution (5 bps entry + 5 bps exit)",
            reusable_domains=(MARKET_CRYPTO_FUTURES,),
            retest_required_domains=(),
            prohibited_domains=(MARKET_CRYPTO_SPOT, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC),
            prohibition_rationale="Exchange taker fees are venue- and contract-specific and cannot be applied to another market without explicit domain justification.",
        ),
        EvidenceTransferRule(
            result_id="CRYPTO_SPOT_VS_FUTURES_SEPARATION",
            front="Front H / I / K / L",
            summary="Crypto Spot microstructure & return behavior (Period C 2026-12 without bookTicker)",
            original_market=MARKET_CRYPTO_SPOT,
            original_data="Binance Spot aggTrades + klines (BTC/ETH/SOL, 2026-12-16..20)",
            evaluation_conditions="Gross return only; net return DATA_BLOCKED (no historical spot bookTicker)",
            reusable_domains=(MARKET_CRYPTO_SPOT,),
            retest_required_domains=(),
            prohibited_domains=(MARKET_CRYPTO_FUTURES, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER, MARKET_XGLOBAL_OTC),
            prohibition_rationale="Crypto Spot results do not prove Futures performance (different fee, leverage, funding, liquidity, and matching engine).",
        ),
        EvidenceTransferRule(
            result_id="FUTURES_VS_BINARY_OTC_CONTRACT",
            front="Front J / K / L",
            summary="Linear exchange return economics vs fixed-payout binary option break-even (80% payout -> 55.5556% WR)",
            original_market=MARKET_CRYPTO_FUTURES,
            original_data="Binance UM Futures linear returns (bps) vs analytical binary payoff formula",
            evaluation_conditions="Strict separation between linear exchange bps PnL and binary payout contract",
            reusable_domains=(MARKET_CRYPTO_FUTURES,),
            retest_required_domains=(),
            prohibited_domains=(MARKET_XGLOBAL_OTC,),
            prohibition_rationale="Futures linear performance does not prove binary option or OTC performance.",
        ),
        EvidenceTransferRule(
            result_id="MAGNITUDE_AUC_VS_DIRECTION",
            front="Front K / L",
            summary="Magnitude/volatility prediction (AUC > 0.70 for |r| expansion) vs directional predictability",
            original_market=MARKET_CRYPTO_FUTURES,
            original_data="Binance UM Futures & Spot M1/M5/M15 volatility regime features",
            evaluation_conditions="AUC measures unsigned movement magnitude, NOT signed directional edge",
            reusable_domains=(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_SPOT),
            retest_required_domains=(MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER),
            prohibited_domains=(MARKET_XGLOBAL_OTC,),
            prohibition_rationale="High magnitude AUC NEVER proves directional edge or positive EV_LCB_95 in any domain.",
        ),
        EvidenceTransferRule(
            result_id="CAUSAL_PROTOCOL_AND_STATISTICAL_GUARDS",
            front="Front B / H / I / J / K / L",
            summary="Methodological guards: Purged Walk-Forward, embargo, causal bar-by-bar costs, BH/FDR, Bonferroni, MBB 95% CI, no-synthetic, holdout freeze",
            original_market="METHODOLOGY_DOMAIN_AGNOSTIC",
            original_data="Software/statistical verification suite (15 falsification probes in Front L)",
            evaluation_conditions="Applies strictly to experimental methodology, NOT to empirical market parameters or edge claims",
            reusable_domains=(MARKET_CRYPTO_FUTURES, MARKET_CRYPTO_SPOT, MARKET_FX_SPOT, MARKET_CONVENTIONAL_OTHER),
            retest_required_domains=(),
            prohibited_domains=(),
            prohibition_rationale="Only statistical/causal methodology is portable across domains; empirical parameters, spreads, fees, calibrations and edge claims NEVER transfer.",
        ),
    ]


def validate_evidence_transfer(
    source_domain: str,
    target_domain: str,
    artifact_type: str = "empirical_result",
    strict: bool = False,
) -> dict[str, Any]:
    """Block transferring empirical results, spreads, fees, calibrations, or signals across domains.

    Only domain-agnostic statistical methodology (artifact_type == "statistical_methodology")
    may be reused across domains (still subject to target domain data availability).
    """
    allowed = False
    reason = ""
    if artifact_type == "statistical_methodology":
        if target_domain == MARKET_XGLOBAL_OTC:
            allowed = False
            reason = "Target domain XGLOBAL_OTC is DATA_BLOCKED; cannot declare validated execution or edge."
        elif target_domain in VALID_DOMAINS:
            allowed = True
            reason = "Statistical/causal methodology is portable, but requires independent target-domain data."
        else:
            allowed = False
            reason = f"Unknown target domain {target_domain!r}."
    elif source_domain not in VALID_DOMAINS or target_domain not in VALID_DOMAINS:
        allowed = False
        reason = f"Invalid or ambiguous domain pair ({source_domain!r} -> {target_domain!r}); transfer blocked."
    elif source_domain != target_domain:
        allowed = False
        reason = (
            f"Prohibited cross-market transfer of {artifact_type!r} from {source_domain} to {target_domain}. "
            "Independent target-domain evidence is mandatory."
        )
    elif target_domain == MARKET_XGLOBAL_OTC:
        allowed = False
        reason = "XGLOBAL_OTC is DATA_BLOCKED (XGLOBAL_DEPENDENCY_ENABLED=False)."
    else:
        allowed = True
        reason = f"Same-domain reuse within {source_domain} allowed subject to asset/period/cost checks."

    if strict and not allowed:
        raise DomainTransferError(reason)
    return {
        "allowed": allowed,
        "source_domain": source_domain,
        "target_domain": target_domain,
        "artifact_type": artifact_type,
        "forced_decision": OPERATIONAL_DECISION,
        "reason": reason,
    }


def validate_cost_transfer(
    cost_source_domain: str,
    target_domain: str,
    explicit_justification: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Block using spreads or fee schedules from one market domain inside another."""
    allowed = (
        cost_source_domain == target_domain
        and target_domain in VALID_DOMAINS
        and target_domain != MARKET_XGLOBAL_OTC
    )
    if not allowed:
        reason = (
            f"Cost structure from {cost_source_domain!r} cannot be applied to {target_domain!r} "
            f"(explicit_justification={explicit_justification!r} does not override missing domain cost observations)."
        )
        if strict:
            raise DomainTransferError(reason)
        return {"allowed": False, "reason": reason, "forced_decision": OPERATIONAL_DECISION}
    return {"allowed": True, "reason": "Cost structure matches target domain.", "forced_decision": OPERATIONAL_DECISION}


def compute_net_return_guarded(
    gross_return_bps: float | None,
    entry_cost_bps: float | None,
    exit_cost_bps: float | None,
    spread_bps: float | None,
    slippage_bps: float | None = 0.0,
    strict: bool = False,
) -> dict[str, Any]:
    """Compute net return ONLY when all required cost components are known and finite.

    Never substitutes unknown/None spread or fee with 0.0.
    """
    missing: list[str] = []
    for name, val in (
        ("gross_return_bps", gross_return_bps),
        ("entry_cost_bps", entry_cost_bps),
        ("exit_cost_bps", exit_cost_bps),
        ("spread_bps", spread_bps),
    ):
        if val is None or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
            missing.append(name)

    if missing:
        reason = f"Cannot compute net return with unknown/non-finite components: {missing}"
        if strict:
            raise DomainTransferError(reason)
        return {
            "net_return_bps": None,
            "total_known_cost_bps": None,
            "cost_status": "INCONCLUSIVE_UNKNOWN_COSTS",
            "missing_components": missing,
            "forced_decision": OPERATIONAL_DECISION,
            "reason": reason,
        }

    slip_known = slippage_bps is not None and isinstance(slippage_bps, (int, float)) and math.isfinite(float(slippage_bps))
    slip_val = float(slippage_bps) if slip_known else 0.0
    total_cost = float(entry_cost_bps) + float(exit_cost_bps) + float(spread_bps) + slip_val
    net_ret = float(gross_return_bps) - total_cost
    return {
        "net_return_bps": round(net_ret, 6),
        "total_known_cost_bps": round(total_cost, 6),
        "cost_status": "KNOWN_EXCHANGE_COSTS_SLIPPAGE_FLOOR" if not slip_known else "KNOWN_FULL_COSTS",
        "missing_components": [],
        "forced_decision": OPERATIONAL_DECISION,
        "reason": "OK",
    }


def validate_data_provenance(
    provenance: str,
    is_synthetic: bool = False,
    source_url: str | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Reject synthetic data and unverified/missing provenance (Section 2, 4, 11)."""
    reasons: list[str] = []
    prov_norm = str(provenance or "").strip().upper()
    if is_synthetic or "SYNTH" in prov_norm or "MOCK" in prov_norm or "SIMULATED" in prov_norm:
        reasons.append("Synthetic or simulated data cannot be classified or used as real market evidence.")
    if prov_norm not in ALLOWED_REAL_PROVENANCES:
        reasons.append(f"Provenance {provenance!r} is not an approved verified real-data provenance.")
    if source_url is not None and (not str(source_url).strip() or str(source_url).strip().upper().startswith("NONE")):
        reasons.append("Traceable public source URL is required.")

    allowed = len(reasons) == 0
    if strict and not allowed:
        raise DomainTransferError("; ".join(reasons))
    return {"allowed": allowed, "provenance": prov_norm, "reasons": reasons}


def validate_timeframe_coverage(
    timeframe: str,
    n_bars: int,
    min_required_bars: int | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Block validating a timeframe when bar coverage is below the required statistical floor."""
    required = int(min_required_bars) if min_required_bars is not None else MIN_REQUIRED_BARS_BY_TIMEFRAME.get(timeframe, 1000)
    allowed = isinstance(n_bars, int) and n_bars >= required
    reason = (
        f"Coverage OK ({n_bars} >= {required} bars for {timeframe})."
        if allowed
        else f"Insufficient timeframe coverage for {timeframe}: n_bars={n_bars} < required={required}."
    )
    if strict and not allowed:
        raise DomainTransferError(reason)
    return {
        "allowed": allowed,
        "timeframe": timeframe,
        "n_bars": n_bars,
        "required_bars": required,
        "forced_decision": OPERATIONAL_DECISION,
        "reason": reason,
    }


def validate_model_asset_compatibility(
    model_asset: str,
    model_domain: str,
    target_asset: str,
    target_domain: str,
    target_independently_validated: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """Block reusing a model calibrated on one asset/domain on another without independent validation."""
    same_asset = str(model_asset).strip().upper() == str(target_asset).strip().upper()
    same_domain = str(model_domain).strip().upper() == str(target_domain).strip().upper()
    allowed = (same_asset and same_domain) or (same_domain and target_independently_validated)
    if target_domain == MARKET_XGLOBAL_OTC:
        allowed = False
    reason = (
        "Model matches calibrated asset and domain."
        if allowed
        else (
            f"Incompatible model transfer: calibrated on ({model_asset}, {model_domain}), "
            f"requested for ({target_asset}, {target_domain}), independently_validated={target_independently_validated}."
        )
    )
    if strict and not allowed:
        raise DomainTransferError(reason)
    return {"allowed": allowed, "reason": reason, "forced_decision": OPERATIONAL_DECISION}


def validate_directional_claim_from_magnitude(
    magnitude_auc: float,
    directional_ev_lcb_95: float | None = None,
    directional_oos_validated: bool = False,
    strict: bool = False,
) -> dict[str, Any]:
    """Block promoting or issuing a directional prediction based solely on magnitude AUC."""
    allowed = (
        directional_oos_validated
        and directional_ev_lcb_95 is not None
        and math.isfinite(float(directional_ev_lcb_95))
        and float(directional_ev_lcb_95) > 0.0
    )
    reason = (
        "Directional claim backed by positive OOS EV_LCB_95."
        if allowed
        else (
            f"Magnitude AUC ({magnitude_auc:.4f}) does NOT prove directional edge; "
            f"directional_oos_validated={directional_oos_validated}, directional_ev_lcb_95={directional_ev_lcb_95}."
        )
    )
    if strict and not allowed:
        raise DomainTransferError(reason)
    return {"allowed": allowed, "reason": reason, "forced_decision": OPERATIONAL_DECISION}


def validate_chronological_period_separation(
    train_dates: Sequence[str],
    eval_dates: Sequence[str],
    holdout_dates: Sequence[str] = (),
    strict: bool = False,
) -> dict[str, Any]:
    """Verify strict chronological separation between train, eval, and frozen holdout periods."""
    reasons: list[str] = []
    if not train_dates or not eval_dates:
        reasons.append("Both train_dates and eval_dates must be non-empty.")
    else:
        overlap_te = sorted(set(train_dates).intersection(set(eval_dates)))
        if overlap_te:
            reasons.append(f"Train/eval period overlap detected: {overlap_te}")
        if max(train_dates) >= min(eval_dates):
            reasons.append(
                f"Chronology violated: max(train)={max(train_dates)} >= min(eval)={min(eval_dates)}"
            )
    if holdout_dates:
        overlap_h = sorted((set(train_dates) | set(eval_dates)).intersection(set(holdout_dates)))
        if overlap_h:
            reasons.append(f"Frozen holdout overlap detected: {overlap_h}")

    allowed = len(reasons) == 0
    if strict and not allowed:
        raise DomainTransferError("; ".join(reasons))
    return {"allowed": allowed, "reasons": reasons}


# ---------------------------------------------------------------------------
# Section 6 & Section 10: Operational Contract & Product Safety Audit
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class OperationalContract:
    asset: str
    market_domain: str
    timeframe: str
    contract_type: str
    horizon_bars: int
    reference_price: float | None
    data_source: str
    timestamp_ms: int
    cost_bps: float | None
    expiration_ms: int | None


def identify_operational_domain(
    symbol: str,
    market_hint: str | None = None,
    source_hint: str | None = None,
    contract_type_hint: str | None = None,
) -> dict[str, Any]:
    """Identify market domain strictly without assuming identical symbols imply identical contracts.

    If the domain is ambiguous or contradictory, returns MARKET_UNKNOWN and forces AGUARDAR.
    """
    sym = str(symbol or "").strip().upper()
    m_hint = str(market_hint or "").strip().upper()
    s_hint = str(source_hint or "").strip().upper()
    c_hint = str(contract_type_hint or "").strip().upper()

    candidates: set[str] = set()
    if sym.endswith(".OTC") or "XGLOBAL" in s_hint or c_hint == "BINARY_OTC" or m_hint == MARKET_XGLOBAL_OTC:
        candidates.add(MARKET_XGLOBAL_OTC)
    if m_hint in VALID_DOMAINS:
        candidates.add(m_hint)
    if "FUTURES" in s_hint or "UM_FUTURES" in s_hint or "PERP" in c_hint:
        candidates.add(MARKET_CRYPTO_FUTURES)
    if "SPOT" in s_hint and ("BINANCE" in s_hint or "BYBIT" in s_hint or "KRAKEN" in s_hint or "COINBASE" in s_hint):
        candidates.add(MARKET_CRYPTO_SPOT)
    if "ECB" in s_hint or "FRED" in s_hint or "DUKASCOPY" in s_hint or "TRUEFX" in s_hint or c_hint == "FX_SPOT":
        candidates.add(MARKET_FX_SPOT)

    if len(candidates) != 1:
        return {
            "symbol": sym,
            "identified_domain": MARKET_UNKNOWN,
            "confident": False,
            "candidates": sorted(candidates),
            "forced_decision": OPERATIONAL_DECISION,
            "reason": (
                f"Ambiguous or missing domain identification for symbol {sym!r} "
                f"(candidates={sorted(candidates)}). Same symbol never implies same contract; forcing AGUARDAR."
            ),
        }

    domain = next(iter(candidates))
    return {
        "symbol": sym,
        "identified_domain": domain,
        "confident": True,
        "candidates": [domain],
        "forced_decision": OPERATIONAL_DECISION,
        "reason": f"Domain cleanly identified as {domain}.",
    }


def evaluate_operational_decision(
    contract: OperationalContract,
    proposed_signal: str,
    ev_lcb_95: float | None = None,
    strict: bool = False,
) -> dict[str, Any]:
    """Gate any operational signal against domain readiness, cost completeness, and governance locks.

    Every returned decision carries explicit data_origin, market_domain, and contract_type.
    Forces AGUARDAR whenever domain is DATA_BLOCKED, unknown, missing costs, or lacks EV_LCB_95 > 0.
    """
    sig = str(proposed_signal or OPERATIONAL_DECISION).strip().upper()
    inv = build_domain_inventory()
    reasons: list[str] = []

    if contract.market_domain not in inv:
        reasons.append(f"Unidentified market domain {contract.market_domain!r}.")
    else:
        entry = inv[contract.market_domain]
        if entry.domain_status.startswith("DATA_BLOCKED"):
            reasons.append(f"Domain {contract.market_domain} is {entry.domain_status}.")
        if not entry.execution_simulation_allowed:
            reasons.append(f"Domain {contract.market_domain} does not support verified execution simulation.")

    if not contract.data_source or contract.data_source.strip().upper() in {"UNKNOWN", "NONE", "SYNTHETIC"}:
        reasons.append(f"Invalid or untraceable data_source {contract.data_source!r}.")
    if contract.cost_bps is None or not math.isfinite(float(contract.cost_bps)):
        reasons.append("Unknown execution costs (cost_bps is None/non-finite).")
    if ev_lcb_95 is None or not math.isfinite(float(ev_lcb_95)) or float(ev_lcb_95) <= 0.0:
        reasons.append(f"EV_LCB_95 ({ev_lcb_95}) is not strictly positive after known costs.")
    if LIVE_EXECUTION == "DISABLED" or OPERATIONAL_DECISION == "AGUARDAR":
        reasons.append("Global governance lock enforces DECISION = AGUARDAR (LIVE_EXECUTION = DISABLED).")

    final_decision = OPERATIONAL_DECISION
    blocked = sig in {"COMPRAR", "VENDER", "BUY", "SELL"} and len(reasons) > 0
    if strict and blocked:
        raise DomainTransferError("; ".join(reasons))

    return {
        "decision": final_decision,
        "requested_signal": sig,
        "blocked": blocked,
        "is_system_error": False,
        "asset": contract.asset,
        "market_domain": contract.market_domain,
        "contract_type": contract.contract_type,
        "data_origin": contract.data_source,
        "timeframe": contract.timeframe,
        "horizon_bars": contract.horizon_bars,
        "cost_bps": contract.cost_bps,
        "reasons": reasons,
    }


def validate_ui_decision_payload(payload: dict[str, Any]) -> dict[str, Any]:
    """Enforce Section 10 product/UI safety rules on any decision payload."""
    violations: list[str] = []
    decision = str(payload.get("decision") or payload.get("signal") or "").strip().upper()
    if not payload.get("data_origin"):
        violations.append("Missing data_origin on decision payload.")
    if payload.get("market_domain") not in VALID_DOMAINS:
        violations.append(f"Missing or invalid market_domain ({payload.get('market_domain')!r}).")
    if not payload.get("contract_type"):
        violations.append("Missing contract_type on decision payload.")
    if payload.get("magnitude_presented_as_direction"):
        violations.append("Prohibited: presenting magnitude prediction as directional prediction.")
    if payload.get("auc_presented_as_operational_wr"):
        violations.append("Prohibited: presenting AUC as operational win rate.")
    if payload.get("cost_bps") is None and not payload.get("cost_status"):
        violations.append("Prohibited: hiding unknown costs without explicit cost_status.")
    if payload.get("win_rate") is not None:
        for req in ("sample_size", "period", "market_domain"):
            if not payload.get(req):
                violations.append(f"Prohibited: displaying win_rate without {req}.")
    if str(payload.get("data_origin", "")).upper().startswith("BINANCE") and payload.get("market_domain") == MARKET_XGLOBAL_OTC:
        violations.append("Prohibited: presenting Binance result as XGlobal OTC.")
    if payload.get("data_missing") and decision in {"COMPRAR", "VENDER", "BUY", "SELL"}:
        violations.append("Prohibited: converting missing data into BUY/SELL signal.")
    if decision == OPERATIONAL_DECISION and payload.get("is_system_error"):
        violations.append("Prohibited: treating AGUARDAR as a system failure.")
    return {"valid": len(violations) == 0, "violations": violations}


def audit_titan_codebase_contract(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Inspect the actual TITAN codebase (backend + frontend) for Section 6 and Section 10 compliance."""
    root = Path(repo_root) if repo_root is not None else Path(__file__).resolve().parents[2]
    app_js_path = root / "frontend" / "app.js"
    service_py_path = root / "backend" / "app" / "service.py"
    candles_py_path = root / "backend" / "app" / "candles.py"

    app_js = app_js_path.read_text(encoding="utf-8", errors="ignore") if app_js_path.exists() else ""
    service_py = service_py_path.read_text(encoding="utf-8", errors="ignore") if service_py_path.exists() else ""
    candles_py = candles_py_path.read_text(encoding="utf-8", errors="ignore") if candles_py_path.exists() else ""

    otc_assets_in_ui = re.findall(r'"([A-Z0-9]+\.OTC)"', app_js)
    ui_strips_otc_label = '.replace(".OTC", "")' in app_js
    ui_defaults_to_aguardar = 'suggestion: decision.signal || "AGUARDAR"' in app_js
    ui_blocks_trade_on_aguardar = 'trade.disabled = guess.suggestion === "AGUARDAR"' in app_js
    ui_has_market_domain_field = "market_domain" in app_js
    ui_has_cost_status_field = "cost_status" in app_js
    service_has_market_domain = "market_domain" in service_py
    service_tracks_close_at_decision = "close_at_decision" in service_py
    service_tracks_due_at_ms = "due_at_ms" in service_py
    service_tracks_horizon = '"horizon"' in service_py
    candles_tracks_source = "source: str" in candles_py

    contract_fields_audit = {
        "ativo": "PRESENT (symbol in Candle/service/app.js; UI hardcodes 10 .OTC symbols)",
        "mercado": "GAP_IN_RUNTIME_PRODUCT (5 canonical domains exist in research Fronts H-M, NOT propagated in service.py/app.js live decisions)",
        "timeframe": "PRESENT (interval in Candle/service.py)",
        "tipo_de_contrato": "GAP_IN_RUNTIME_PRODUCT (UI implicitly assumes OTC binary contract; no explicit contract_type field)",
        "horizonte": "PRESENT (horizon in service.py decisions)",
        "preco_de_referencia": "PRESENT (close_at_decision in service.py)",
        "fonte_de_dados": "PARTIAL (candle.source=LIVE_WS in backend, probability_source in UI; lacks venue/domain origin tag)",
        "timestamp": "PRESENT (open_time_ms, received_at_ms, recorded_at_ms)",
        "custos": "GAP_IN_RUNTIME_PRODUCT (UI uses hypothetical binary payout, no spread_bps/fee_bps/cost_status)",
        "expiracao": "PRESENT (due_at_ms = decision_close_at_ms + horizon * interval_ms)",
    }

    distinguishes_all_5_domains_in_runtime = bool(service_has_market_domain and ui_has_market_domain_field)
    gaps_found: list[str] = []
    if not distinguishes_all_5_domains_in_runtime:
        gaps_found.append(
            "Runtime product (service.py / frontend/app.js) does not yet carry explicit market_domain across the 5 canonical domains; "
            "Front M provides identify_operational_domain() and evaluate_operational_decision() to enforce AGUARDAR on ambiguity."
        )
    if ui_strips_otc_label:
        gaps_found.append(
            'frontend/app.js short-label helper strips ".OTC" via symbol.replace(".OTC", ""), risking visual confusion with spot/futures symbols.'
        )
    if not ui_has_cost_status_field:
        gaps_found.append(
            "frontend/app.js does not display explicit cost_status / unknown-cost warning when spread/fees are unavailable."
        )

    return {
        "files_inspected": {
            "frontend/app.js": app_js_path.exists(),
            "backend/app/service.py": service_py_path.exists(),
            "backend/app/candles.py": candles_py_path.exists(),
        },
        "ui_otc_assets_count": len(set(otc_assets_in_ui)),
        "ui_otc_assets_sample": sorted(set(otc_assets_in_ui)),
        "ui_defaults_to_aguardar": ui_defaults_to_aguardar,
        "ui_blocks_trade_on_aguardar": ui_blocks_trade_on_aguardar,
        "ui_strips_otc_label": ui_strips_otc_label,
        "runtime_distinguishes_all_5_domains": distinguishes_all_5_domains_in_runtime,
        "service_tracks_close_at_decision": service_tracks_close_at_decision,
        "service_tracks_due_at_ms": service_tracks_due_at_ms,
        "service_tracks_horizon": service_tracks_horizon,
        "candles_tracks_source": candles_tracks_source,
        "contract_fields_audit": contract_fields_audit,
        "gaps_found": gaps_found,
        "mandatory_fallback_when_ambiguous": OPERATIONAL_DECISION,
    }


# ---------------------------------------------------------------------------
# Section 7: 11x5 TITAN Capability Matrix by Domain
# ---------------------------------------------------------------------------

def build_capability_matrix() -> dict[str, dict[str, dict[str, str]]]:
    """Classify all 11 TITAN capabilities across all 5 market domains (Section 7).

    Strict rule: VALIDATED is used ONLY when independent evidence and verification criteria are met.
    """
    return {
        "coleta_e_validacao_de_dados": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_VALIDATED, "note": "8 real Binance UM Futures datasets verified (0 kline gaps/dups, SHA-checked)."},
            MARKET_CRYPTO_SPOT: {"status": CAP_VALIDATED, "note": "3 real Binance Spot datasets verified for OHLCV/aggTrades (bookTicker absent)."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No free, cleanly licensed intraday bid/ask source available."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No free intraday bid/ask or tick source with clear license."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "XGLOBAL_DEPENDENCY_ENABLED = False; no independent public source."},
        },
        "construcao_de_candles": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_VALIDATED, "note": "Deterministic M1/M5/M15 candle aggregation verified in Fronts H-L."},
            MARKET_CRYPTO_SPOT: {"status": CAP_VALIDATED, "note": "Deterministic M1/M5/M15 candle aggregation verified on Spot datasets."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No verified intraday FX tick/quote source."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No verified intraday conventional tick/quote source."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "No independent OTC source."},
        },
        "analise_de_tendencia": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_RESEARCH_ONLY, "note": "Descriptive/diagnostic only; not sufficient for positive net EV."},
            MARKET_CRYPTO_SPOT: {"status": CAP_RESEARCH_ONLY, "note": "Descriptive/diagnostic only; execution costs unknown."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No verified intraday FX dataset."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No verified intraday conventional dataset."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "No independent OTC dataset."},
        },
        "previsao_de_magnitude": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_RESEARCH_ONLY, "note": "OOS magnitude predictability observed (Front K), but unsigned; never directional."},
            MARKET_CRYPTO_SPOT: {"status": CAP_RESEARCH_ONLY, "note": "Unsigned magnitude research only; cannot authorize trades."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "Not tested on FX_SPOT."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "Not tested on CONVENTIONAL_OTHER."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "Not tested on XGLOBAL_OTC."},
        },
        "previsao_direcional": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_INSUFFICIENT_EVIDENCE, "note": "Gross H5 WR ~53.1%-53.8% yields negative net EV (-9.57 to -10.47 bps) after taker fees."},
            MARKET_CRYPTO_SPOT: {"status": CAP_DATA_BLOCKED, "note": "Historical spot spread unavailable (bookTicker HTTP 404)."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No verified intraday FX bid/ask dataset."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No verified intraday conventional dataset."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "No independent OTC dataset."},
        },
        "calibracao": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_RESEARCH_ONLY, "note": "Purged Walk-Forward probability calibration works methodologically, without positive net EV."},
            MARKET_CRYPTO_SPOT: {"status": CAP_RESEARCH_ONLY, "note": "Gross-only calibration; net economic calibration blocked by unknown spread."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No verified FX dataset."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No verified conventional dataset."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "No independent OTC dataset."},
        },
        "deteccao_de_oportunidades": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_INSUFFICIENT_EVIDENCE, "note": "Zero candidates achieved EV_LCB_95 > 0 after costs across Fronts J-L."},
            MARKET_CRYPTO_SPOT: {"status": CAP_DATA_BLOCKED, "note": "Cannot verify net opportunity without historical spread."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No verified FX dataset."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No verified conventional dataset."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "No independent OTC dataset."},
        },
        "calculo_economico": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_VALIDATED, "note": "Causal bar-by-bar cost & EV_LCB_95 accounting verified and fixed in Front L (L-D1/L-D2/L-D3)."},
            MARKET_CRYPTO_SPOT: {"status": CAP_DATA_BLOCKED, "note": "Taker fee known (20 bps RT), but historical spread is UNKNOWN (HTTP 404)."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "Broker spreads/markups/commissions unavailable in free sources."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "Execution costs unavailable in free sources."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "OTC pricing/payouts unavailable independently."},
        },
        "simulacao_de_execucao": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_RESEARCH_ONLY, "note": "L1 top-of-book verified in 2024-01/03 (<0.01 bps error), but L2+ depth/slippage/fill latency UNKNOWN and 2026-12 bookTicker HTTP 404."},
            MARKET_CRYPTO_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No historical spot bid/ask archive."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No free licensed intraday FX bid/ask archive."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No free intraday bid/ask archive."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "No independent OTC execution data."},
        },
        "diagnostico_de_loss": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_RESEARCH_ONLY, "note": "Loss attribution (fee drag, 1-bar half-life decay) audited in Fronts K-L."},
            MARKET_CRYPTO_SPOT: {"status": CAP_RESEARCH_ONLY, "note": "Gross loss diagnostics only; spread component unknown."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "No verified FX dataset."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "No verified conventional dataset."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "No independent OTC dataset."},
        },
        "decisao_comprar_vender_aguardar": {
            MARKET_CRYPTO_FUTURES: {"status": CAP_INSUFFICIENT_EVIDENCE, "note": "Negative net edge; only AGUARDAR is authorized."},
            MARKET_CRYPTO_SPOT: {"status": CAP_DATA_BLOCKED, "note": "Unknown spread; only AGUARDAR is authorized."},
            MARKET_FX_SPOT: {"status": CAP_DATA_BLOCKED, "note": "DATA_BLOCKED; only AGUARDAR is authorized."},
            MARKET_CONVENTIONAL_OTHER: {"status": CAP_DATA_BLOCKED, "note": "DATA_BLOCKED; only AGUARDAR is authorized."},
            MARKET_XGLOBAL_OTC: {"status": CAP_DATA_BLOCKED, "note": "DATA_BLOCKED; only AGUARDAR is authorized."},
        },
    }


# ---------------------------------------------------------------------------
# Section 9: 7-Criterion Gate for Opening New Research Lines
# ---------------------------------------------------------------------------

def evaluate_research_opportunity_criteria(
    domain: str,
    has_real_verifiable_source: bool,
    market_compatible: bool,
    adequate_temporal_resolution: bool,
    sufficient_history: bool,
    observable_or_defensible_costs: bool,
    chronological_separation_possible: bool,
    non_redundant_testable_hypothesis: bool,
) -> dict[str, Any]:
    """Evaluate all 7 mandatory Section 9 criteria before proposing any new research line."""
    criteria = {
        "1_real_verifiable_source": bool(has_real_verifiable_source),
        "2_market_compatible": bool(market_compatible),
        "3_adequate_temporal_resolution": bool(adequate_temporal_resolution),
        "4_sufficient_history": bool(sufficient_history),
        "5_observable_or_defensible_costs": bool(observable_or_defensible_costs),
        "6_chronological_separation_possible": bool(chronological_separation_possible),
        "7_non_redundant_testable_hypothesis": bool(non_redundant_testable_hypothesis),
    }
    failed = [k for k, v in criteria.items() if not v]
    return {
        "domain": domain,
        "criteria": criteria,
        "all_passed": len(failed) == 0,
        "failed_criteria": failed,
        "verdict": "ELIGIBLE_FOR_NEW_RESEARCH" if not failed else "BLOCKED_NO_ADEQUATE_FREE_SOURCE_OR_HYPOTHESIS",
    }


def evaluate_all_domains_research_gate() -> dict[str, dict[str, Any]]:
    """Run the Section 9 research gate across all 5 canonical market domains."""
    return {
        MARKET_CRYPTO_FUTURES: evaluate_research_opportunity_criteria(
            domain=MARKET_CRYPTO_FUTURES,
            has_real_verifiable_source=True,
            market_compatible=True,
            adequate_temporal_resolution=True,
            sufficient_history=True,
            observable_or_defensible_costs=True,
            chronological_separation_possible=True,
            non_redundant_testable_hypothesis=False,
        ),
        MARKET_CRYPTO_SPOT: evaluate_research_opportunity_criteria(
            domain=MARKET_CRYPTO_SPOT,
            has_real_verifiable_source=True,
            market_compatible=True,
            adequate_temporal_resolution=True,
            sufficient_history=True,
            observable_or_defensible_costs=False,
            chronological_separation_possible=True,
            non_redundant_testable_hypothesis=False,
        ),
        MARKET_FX_SPOT: evaluate_research_opportunity_criteria(
            domain=MARKET_FX_SPOT,
            has_real_verifiable_source=False,
            market_compatible=False,
            adequate_temporal_resolution=False,
            sufficient_history=False,
            observable_or_defensible_costs=False,
            chronological_separation_possible=False,
            non_redundant_testable_hypothesis=False,
        ),
        MARKET_CONVENTIONAL_OTHER: evaluate_research_opportunity_criteria(
            domain=MARKET_CONVENTIONAL_OTHER,
            has_real_verifiable_source=False,
            market_compatible=False,
            adequate_temporal_resolution=False,
            sufficient_history=False,
            observable_or_defensible_costs=False,
            chronological_separation_possible=False,
            non_redundant_testable_hypothesis=False,
        ),
        MARKET_XGLOBAL_OTC: evaluate_research_opportunity_criteria(
            domain=MARKET_XGLOBAL_OTC,
            has_real_verifiable_source=False,
            market_compatible=False,
            adequate_temporal_resolution=False,
            sufficient_history=False,
            observable_or_defensible_costs=False,
            chronological_separation_possible=False,
            non_redundant_testable_hypothesis=False,
        ),
    }


# ---------------------------------------------------------------------------
# Section 12: Reproducible Audit Artifact Builder
# ---------------------------------------------------------------------------

def run_front_m_audit(repo_root: str | Path | None = None) -> dict[str, Any]:
    """Execute the complete reproducible Front M audit and return a JSON-serializable report."""
    guardrails = assert_operational_guardrails()
    sha_check = verify_protected_files_sha256(repo_root=repo_root)
    holdout_check = verify_holdout_untouched()
    domain_inventory = {k: asdict(v) for k, v in build_domain_inventory().items()}
    domain_readiness = {d: assess_domain_execution_readiness(d) for d in VALID_DOMAINS}
    sources = [asdict(s) for s in build_public_sources_catalog()]
    source_promotions = {
        s.source_id: {
            "research": validate_source_promotion(s, SOURCE_USABLE_FOR_RESEARCH),
            "directional_test": validate_source_promotion(s, SOURCE_USABLE_FOR_DIRECTIONAL_TEST),
            "execution_simulation": validate_source_promotion(s, SOURCE_USABLE_FOR_EXECUTION_SIMULATION),
        }
        for s in build_public_sources_catalog()
    }
    transfer_matrix = [asdict(r) for r in build_evidence_transfer_matrix()]
    capability_matrix = build_capability_matrix()
    codebase_audit = audit_titan_codebase_contract(repo_root=repo_root)
    research_gate = evaluate_all_domains_research_gate()

    return {
        "front_id": FRONT_ID,
        "front_name": FRONT_NAME,
        "base_commit": BASE_COMMIT,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "operational_decision": OPERATIONAL_DECISION,
        "guardrails": guardrails,
        "protected_files_sha256": sha_check,
        "holdout": holdout_check,
        "domain_inventory": domain_inventory,
        "domain_execution_readiness": domain_readiness,
        "public_sources_catalog": sources,
        "source_promotion_verdicts": source_promotions,
        "evidence_transfer_matrix": transfer_matrix,
        "capability_matrix_11x5": capability_matrix,
        "titan_codebase_contract_audit": codebase_audit,
        "research_opportunity_gate": research_gate,
    }


def write_front_m_audit_artifact(output_path: str | Path, repo_root: str | Path | None = None) -> dict[str, Any]:
    """Run the Front M audit and persist the reproducible JSON artifact to output_path."""
    report = run_front_m_audit(repo_root=repo_root)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report
