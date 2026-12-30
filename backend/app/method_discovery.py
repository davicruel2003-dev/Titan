"""Descoberta evolutiva em sombra de famílias ainda pouco testadas.

Cada variante nasce com created_at e só é pontuada em candles que fecham depois
disso. A correção de múltiplos testes usa todas as variantes já criadas.
Não altera DECISION e não liga operação. Domínios OTC e real ficam separados.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import random
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

from .collection_gate import IngestionType, SourceCategory, create_async_http_client, ensure_provenance_table, get_candle_provenance, get_gate, record_provenance_in_tx

from .safety import ASSETS
from .method_discovery_genome import (
    asset_allowed,
    clamp_param,
    dump_genome,
    genome_key,
    parse_genome,
    search_space_note,
    session_ok,
)
from .xglobal import CANDLES_URL, SLOT, guard_rest, rest_candle

log = logging.getLogger("titan.method_discovery")

POLL_INTERVAL_S = 300.0
EVOLVE_EVERY_MS = 6 * 3600_000
ACTIVE_CAP = 20
CLASSIC_COHORT_CAP = 13
MAX_STORED_VARIANTS = 80
PRESCREEN_CHILDREN = 8
ADMIT_BEST = 3
SEED_COUNT = 16
LOOKBACK_MS = {"5m": 8 * 3600_000, "15m": 24 * 3600_000, "30m": 48 * 3600_000}
INTERVALS = ("5m", "15m", "30m")
STEP_MS = {"5m": 300_000, "15m": 900_000, "30m": 1_800_000}
MIN_TRADES = 300
CODE_VERSION = "discovery-methodology-v1"
REQUIRED_SAMPLE = {
    "XGLOBAL_OTC": 296,
    "XGLOBAL_REAL": 3171,
}
CHECKPOINTS = (300, 600, 1200, 2400, 3171, 4800)
BOOTSTRAP_N = 200  # piso; a certificação aumenta as reamostragens conforme o alpha ajustado
BOOTSTRAP_TAIL_POINTS = 40
BOOTSTRAP_CAP = 20000
ALPHA = 0.05

OTC_ASSETS = tuple(ASSETS)
REAL_ASSETS = (
    "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT",
    "AUDUSD", "EURUSD", "EURGBP", "USDJPY", "USDCHF",
)
REAL_MARKET = {
    "BTCUSDT": "crypto", "ETHUSDT": "crypto", "SOLUSDT": "crypto", "XRPUSDT": "crypto",
    "AUDUSD": "forex", "EURUSD": "forex", "EURGBP": "forex", "USDJPY": "forex", "USDCHF": "forex",
}
PAYOUT = {
    **{s: 0.93 for s in OTC_ASSETS},
    "BTCUSDT": 0.76, "ETHUSDT": 0.76, "SOLUSDT": 0.76, "XRPUSDT": 0.76,
    "AUDUSD": 0.81, "EURUSD": 0.81, "USDJPY": 0.81, "EURGBP": 0.80, "USDCHF": 0.80,
}
PAYOUT_LABEL = "OWNER_OBSERVED_2026_12_19"

FAMILIES = (
    "sign_entropy",
    "autocorr_regime",
    "pattern_match",
    "round_number",
    "market_breadth",
    "candle_flow",
    "change_point",
    "online_logit",
    "move_speed",
    "move_acceleration",
    "exhaustion",
    "trend_vol_context",
    "cross_asset_lead",
    "pullback",
    "sr_breakout",
    "sr_bounce",
    "engulfing",
    "rsi",
    "ma_cross",
    "bollinger",
    "htf_confirm",
    "frozen_logit",
    "combined_tools",
    "swing_structure",
    "double_reversal",
)
CLASSIC_FAMILIES = (
    "pullback", "sr_breakout", "sr_bounce", "engulfing", "rsi",
    "ma_cross", "bollinger", "htf_confirm", "frozen_logit", "combined_tools",
    "swing_structure", "double_reversal",
)
CORE_FAMILIES = tuple(f for f in FAMILIES if f not in CLASSIC_FAMILIES)
DOMAINS = ("XGLOBAL_OTC", "XGLOBAL_REAL")
PARAMS = {
    "sign_entropy": (8, 16, 24),
    "autocorr_regime": (5, 10, 15),
    "pattern_match": (3, 4, 5),
    "round_number": (5, 10, 20),
    "market_breadth": (60, 70, 80),
    "candle_flow": (1, -1),
    "change_point": (15, 25, 40),
    "online_logit": (1, 2),
    "move_speed": (3, 5),
    "move_acceleration": (2, 4),
    "exhaustion": (4, 8),
    "trend_vol_context": (1, 2),
    "cross_asset_lead": (1, 2),
    "pullback": (5, 8),
    "sr_breakout": (10, 20),
    "sr_bounce": (10, 20),
    "engulfing": (1, 1),
    "rsi": (7, 14),
    "ma_cross": (5, 8),
    "bollinger": (1, 2),
    "htf_confirm": (1, 1),
    "frozen_logit": (1, 1),
    "combined_tools": (1, 1),
    "swing_structure": (2, 2),
    "double_reversal": (1, 1),
}

_SCHEMA = """

CREATE TABLE IF NOT EXISTS prediction_ledger (
    prediction_id TEXT PRIMARY KEY,
    model_id TEXT NOT NULL,
    code_version TEXT NOT NULL,
    asset TEXT NOT NULL,
    domain TEXT NOT NULL,
    timeframe TEXT NOT NULL,
    decision_ts INTEGER NOT NULL,
    direction INTEGER NOT NULL,
    estimated_probability REAL,
    price_at_decision REAL NOT NULL,
    expiry TEXT NOT NULL,
    observed_payout REAL,
    payout_label TEXT NOT NULL,
    params TEXT NOT NULL,
    state TEXT NOT NULL,
    outcome TEXT,
    abstention_reason TEXT,
    entry_reference_price REAL,
    entry_reference_ts INTEGER,
    theoretical_win INTEGER,
    executable_win INTEGER,
    tie INTEGER,
    legacy INTEGER NOT NULL DEFAULT 0,
    phase TEXT NOT NULL,
    written_at_ms INTEGER NOT NULL,
    settled_at_ms INTEGER,
    UNIQUE (model_id, asset, decision_ts)
);
CREATE TABLE IF NOT EXISTS abstention_counts (
    model_id TEXT NOT NULL,
    asset TEXT NOT NULL,
    reason TEXT NOT NULL,
    n INTEGER NOT NULL,
    PRIMARY KEY (model_id, asset, reason)
);
CREATE TABLE IF NOT EXISTS variant_registry (
    model_id TEXT PRIMARY KEY,
    created_at_ms INTEGER NOT NULL,
    retired INTEGER NOT NULL DEFAULT 0
);
CREATE TRIGGER IF NOT EXISTS prediction_ledger_no_delete
BEFORE DELETE ON prediction_ledger
BEGIN
    SELECT RAISE(ABORT, 'prediction ledger is immutable');
END;
CREATE TRIGGER IF NOT EXISTS prediction_ledger_immutable
BEFORE UPDATE ON prediction_ledger
BEGIN
    SELECT CASE WHEN
        NEW.prediction_id != OLD.prediction_id OR
        NEW.model_id != OLD.model_id OR
        NEW.code_version != OLD.code_version OR
        NEW.asset != OLD.asset OR
        NEW.domain != OLD.domain OR
        NEW.timeframe != OLD.timeframe OR
        NEW.decision_ts != OLD.decision_ts OR
        NEW.direction != OLD.direction OR
        IFNULL(NEW.estimated_probability, -1) != IFNULL(OLD.estimated_probability, -1) OR
        NEW.price_at_decision != OLD.price_at_decision OR
        NEW.expiry != OLD.expiry OR
        IFNULL(NEW.observed_payout, -1) != IFNULL(OLD.observed_payout, -1) OR
        NEW.payout_label != OLD.payout_label OR
        NEW.params != OLD.params OR
        NEW.legacy != OLD.legacy OR
        NEW.phase != OLD.phase OR
        NEW.written_at_ms != OLD.written_at_ms
    THEN RAISE(ABORT, 'prediction fields are immutable') END;
    SELECT CASE WHEN OLD.state = 'SETTLED' THEN RAISE(ABORT, 'settlement already recorded') END;
    SELECT CASE WHEN OLD.entry_reference_price IS NOT NULL AND NEW.entry_reference_price IS NOT OLD.entry_reference_price
        THEN RAISE(ABORT, 'entry reference already recorded') END;
END;

CREATE TABLE IF NOT EXISTS discovery_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS discovery_candles (
    symbol TEXT NOT NULL, domain TEXT NOT NULL, interval TEXT NOT NULL,
    open_time_ms INTEGER NOT NULL, open REAL NOT NULL, high REAL NOT NULL,
    low REAL NOT NULL, close REAL NOT NULL,
    PRIMARY KEY (symbol, interval, open_time_ms)
);
CREATE TABLE IF NOT EXISTS discovery_variants (
    id TEXT PRIMARY KEY,
    genome TEXT NOT NULL,
    family TEXT NOT NULL,
    domain TEXT NOT NULL,
    interval TEXT NOT NULL,
    param INTEGER NOT NULL,
    created_at_ms INTEGER NOT NULL,
    parent_id TEXT,
    active INTEGER NOT NULL,
    retired_at_ms INTEGER,
    retire_reason TEXT
);
CREATE TABLE IF NOT EXISTS discovery_trades (
    candidate_id TEXT NOT NULL, symbol TEXT NOT NULL, domain TEXT NOT NULL,
    interval TEXT NOT NULL, decision_open_ms INTEGER NOT NULL,
    direction INTEGER NOT NULL, win INTEGER NOT NULL, pnl REAL NOT NULL, payout REAL NOT NULL,
    PRIMARY KEY (candidate_id, symbol, decision_open_ms)
);
CREATE TABLE IF NOT EXISTS discovery_cursor (
    candidate_id TEXT NOT NULL, symbol TEXT NOT NULL, last_decision_open_ms INTEGER NOT NULL,
    PRIMARY KEY (candidate_id, symbol)
);
CREATE TABLE IF NOT EXISTS discovery_online (
    candidate_id TEXT NOT NULL, symbol TEXT NOT NULL,
    w0 REAL NOT NULL, w1 REAL NOT NULL, w2 REAL NOT NULL, w3 REAL NOT NULL,
    updates INTEGER NOT NULL,
    PRIMARY KEY (candidate_id, symbol)
);
CREATE TABLE IF NOT EXISTS discovery_weakness (
    context TEXT PRIMARY KEY,
    losses INTEGER NOT NULL,
    wins INTEGER NOT NULL
);
"""


def discovery_enabled() -> bool:
    if "PYTEST_CURRENT_TEST" in os.environ:
        return False
    if not get_gate().authorize(
        SourceCategory.MARKET_DATA,
        "xglobal_method_discovery",
        "check_enabled",
        "method_discovery.discovery_enabled",
    ).allowed:
        return False
    flag = os.environ.get("TITAN_METHOD_DISCOVERY", "0").strip().lower()
    return flag in {"1", "on", "true", "yes"}


def resolve_discovery_db_path(shadow_db: str | Path) -> Path:
    return Path(shadow_db).resolve().parent / "method_discovery.db"


def _domain(symbol: str) -> str:
    return "XGLOBAL_OTC" if symbol.upper().endswith(".OTC") else "XGLOBAL_REAL"


def _norm_sf_inv(p: float) -> float:
    target = 1.0 - p
    lo, hi = 0.0, 8.0
    for _ in range(60):
        mid = (lo + hi) / 2
        cdf = 0.5 * (1.0 + math.erf(mid / math.sqrt(2)))
        if cdf < target:
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2


def wilson_lower(wins: int, n: int, z: float) -> float | None:
    if n <= 0:
        return None
    phat = wins / n
    denom = 1 + z * z / n
    centre = phat + z * z / (2 * n)
    margin = z * math.sqrt((phat * (1 - phat) + z * z / (4 * n)) / n)
    return (centre - margin) / denom


def _sign(x: float) -> int:
    if x > 0:
        return 1
    if x < 0:
        return -1
    return 0


def _flat(bar: dict) -> bool:
    return bar["high"] == bar["low"]


def _genome_key(g: dict) -> str:
    return f"{g['family']}|{g['domain']}|{g['interval']}|{g['param']}"


def _all_genomes() -> list[dict]:
    out = []
    for family in CORE_FAMILIES:
        for domain in DOMAINS:
            for interval in INTERVALS:
                for param in PARAMS[family]:
                    out.append({"family": family, "domain": domain, "interval": interval, "param": int(param)})
    return out




def _bootstrap_needed(alpha: float) -> int:
    alpha = min(max(float(alpha), 1e-12), 0.5)
    return max(BOOTSTRAP_N, int(math.ceil(BOOTSTRAP_TAIL_POINTS / alpha)))


def _bootstrap_resamples(alpha: float) -> int:
    """Reamostragens suficientes para o quantil do alpha ajustado por Bonferroni."""
    return min(BOOTSTRAP_CAP, _bootstrap_needed(alpha))


def _bootstrap_method(alpha: float) -> str:
    if _bootstrap_needed(alpha) > BOOTSTRAP_CAP:
        return "block_analytic_lower_bound"
    return "time_block_bootstrap"


def _block_analytic_lower(rows, wins, alpha: float) -> float | None:
    """Limite inferior unilateral conservador por blocos de tempo.

    Usa a média dos blocos e o erro padrão entre blocos, com o quantil normal
    do alpha ajustado. Não depende de reamostragem.
    """
    if not rows:
        return None
    blocks: dict[int, list[int]] = {}
    for row, win in zip(rows, wins):
        blocks.setdefault(int(row["decision_ts"]), []).append(int(win))
    means = [sum(v) / len(v) for v in blocks.values() if v]
    if not means:
        return None
    mu = sum(means) / len(means)
    if len(means) < 2:
        return 0.0
    var = sum((x - mu) ** 2 for x in means) / (len(means) - 1)
    se = math.sqrt(var / len(means))
    z = _norm_sf_inv(min(max(alpha, 1e-12), 0.5))
    return max(0.0, mu - z * se)


def _block_bootstrap_lower(rows, wins, alpha: float) -> float | None:
    """Limite inferior unilateral por bootstrap de blocos de tempo.

    Cada bloco é um decision_ts e contém todos os ativos daquele instante,
    para respeitar correlação entre ativos, sobreposição e dependência temporal.
    """
    if not rows:
        return None
    blocks: dict[int, list[int]] = {}
    for row, win in zip(rows, wins):
        blocks.setdefault(int(row["decision_ts"]), []).append(int(win))
    keys = list(blocks)
    if not keys:
        return None
    if _bootstrap_needed(alpha) > BOOTSTRAP_CAP:
        return _block_analytic_lower(rows, wins, alpha)
    rng = random.Random(199)
    stats = []
    bcount = len(keys)
    resamples = _bootstrap_resamples(alpha)
    for _ in range(resamples):
        picked = [keys[rng.randrange(bcount)] for _ in range(bcount)]
        vals = [w for k in picked for w in blocks[k]]
        stats.append(sum(vals) / len(vals) if vals else 0.0)
    stats.sort()
    idx = int(alpha * len(stats))
    if idx >= len(stats):
        idx = len(stats) - 1
    return stats[idx]



FROZEN_LOGIT = {
    "XGLOBAL_OTC": [-0.000527, -0.005013, -0.000319, -0.002523, -0.001492, -0.011632],
    "XGLOBAL_REAL": [-0.023579, -0.008323, -0.012593, -0.005762, -0.00606, -0.036915],
}
COMBINED_FEATURES = [
    "sign_entropy", "autocorr_regime", "pattern_match", "round_number", "candle_flow",
    "change_point", "move_speed", "move_acceleration", "exhaustion", "trend_vol_context",
    "pullback", "sr_breakout", "sr_bounce", "engulfing", "rsi", "ma_cross", "bollinger",
    "htf_confirm", "market_breadth", "online_logit", "cross_asset_lead", "frozen_logit",
    "swing_structure", "double_reversal",
]
COMBINED_PARAM = {
    "sign_entropy": 16, "autocorr_regime": 10, "pattern_match": 4, "round_number": 10,
    "candle_flow": 1, "change_point": 25, "move_speed": 3, "move_acceleration": 2,
    "exhaustion": 4, "trend_vol_context": 1, "pullback": 8, "sr_breakout": 20,
    "sr_bounce": 20, "engulfing": 1, "rsi": 14, "ma_cross": 5, "bollinger": 1, "htf_confirm": 1,
}
COMBINED_MODEL = {
    "XGLOBAL_OTC": {
        "features": COMBINED_FEATURES,
        "weights": [-0.0012, 0.006009, 0.010212, -0.016707, -0.001993, -0.013608, -0.000372, 0.003824, -0.008802, -0.019131, -0.00589, -0.0177, -0.00345, 0.008594, -0.011416, 0.003201, -0.00377, 0.00419, -0.021585, 0.001562, 0.008501, 0.005067, 0.0, -0.002037, 0.0016],
        "calibration": [0.997828, 0.0079],
        "threshold": 0.0,
    },
    "XGLOBAL_REAL": {
        "features": COMBINED_FEATURES,
        "weights": [-0.041645, -0.001473, -0.002999, 0.014099, 0.015669, -0.062585, -0.000689, -0.036996, -0.005455, -0.01014, 0.021049, -0.020041, -0.027622, 0.00965, 0.006757, 0.023664, -0.001058, 0.024216, -0.011081, -0.006573, 0.006653, -0.009173, 0.030284, -0.01286, -0.011498],
        "calibration": [0.996571, -0.0547],
        "threshold": 0.08,
    },
}

class MethodDiscovery:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        ensure_provenance_table(self._conn)
        self._migrate()
        self.last_poll_ms: int | None = None
        self.last_report: dict[str, Any] | None = None
        self._seed_if_empty()
        with self._lock:
            self._migrate_methodology()


    def _migrate(self) -> None:
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_variants)")}
        if "genome_json" not in cols:
            self._conn.execute("ALTER TABLE discovery_variants ADD COLUMN genome_json TEXT")
        online_cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_online)")}
        for col in ("w4", "w5"):
            if col not in online_cols:
                self._conn.execute(f"ALTER TABLE discovery_online ADD COLUMN {col} REAL NOT NULL DEFAULT 0")
        rows = self._conn.execute("SELECT id, genome, family, domain, interval, param, genome_json FROM discovery_variants").fetchall()
        for row in rows:
            if row["genome_json"]:
                continue
            g = parse_genome(row["genome"], row["family"], row["domain"], row["interval"], int(row["param"]))
            self._conn.execute("UPDATE discovery_variants SET genome_json=? WHERE id=?", (dump_genome(g), row["id"]))
        self._conn.commit()

    def _genome_of(self, cand) -> dict:
        raw = None
        try:
            raw = cand["genome_json"]
        except (KeyError, IndexError):
            raw = None
        if not raw:
            raw = cand["genome"]
        return parse_genome(raw, cand["family"], cand["domain"], cand["interval"], int(cand["param"]))

    def _seed_if_empty(self) -> None:
        with self._lock:
            n = self._conn.execute("SELECT COUNT(*) AS n FROM discovery_variants").fetchone()["n"]
            if n:
                return
            now = int(time.time() * 1000)
            genomes = _all_genomes()
            rng = random.Random(197)
            chosen = []
            # uma semente por família, depois completa até SEED_COUNT
            for family in CORE_FAMILIES:
                opts = [g for g in genomes if g["family"] == family]
                chosen.append(rng.choice(opts))
            rest = [g for g in genomes if _genome_key(g) not in {_genome_key(c) for c in chosen}]
            rng.shuffle(rest)
            chosen.extend(rest[: max(0, SEED_COUNT - len(chosen))])
            for g in chosen[:ACTIVE_CAP]:
                self._insert_variant(g, now, None)
            self._conn.execute(
                "INSERT OR REPLACE INTO discovery_meta(key, value) VALUES ('last_evolve_ms', ?)",
                (str(now),),
            )
            self._conn.commit()

    def _insert_variant(self, genome: dict, now: int, parent_id: str | None) -> str:
        seq = self._conn.execute("SELECT COUNT(*) AS n FROM discovery_variants").fetchone()["n"] + 1
        ident = genome_key(genome) if "tools" in genome else _genome_key(genome)
        raw = f"{seq}|{ident}|{now}"
        vid = "v" + hashlib.sha256(raw.encode()).hexdigest()[:12]
        if "tools" in genome:
            g = genome
            family = g["tools"][0]["family"]
            param = int(g["tools"][0]["param"])
            domain = g["domain"]
            interval = g["interval"]
            key = genome_key(g)
            gj = dump_genome(g)
        else:
            family = genome["family"]
            param = int(genome["param"])
            domain = genome["domain"]
            interval = genome["interval"]
            g = parse_genome("", family, domain, interval, param)
            key = _genome_key(genome)
            gj = dump_genome(g)
        self._conn.execute(
            """INSERT INTO discovery_variants
               (id, genome, family, domain, interval, param, created_at_ms, parent_id, active, genome_json)
               VALUES (?,?,?,?,?,?,?,?,1,?)""",
            (vid, key, family, domain, interval, param, now, parent_id, gj),
        )
        self._register_variant(vid, now)
        return vid

    async def poll_and_score(self, now_ms: int | None = None) -> dict[str, Any]:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        report: dict[str, Any] = {"fetched": 0, "inserted": 0, "errors": [], "requests": 0}
        decision = get_gate().authorize(
            SourceCategory.MARKET_DATA,
            "xglobal_method_discovery",
            "poll_and_score",
            "method_discovery.MethodDiscovery.poll_and_score",
        )
        if not decision.allowed:
            # Coleta bloqueada: nenhuma requisição externa, mas o processamento interno
            # sobre candles já armazenados continua (separação coleta x processamento).
            report["blocked"] = True
            report["reason"] = decision.reason
            report["authorization_id"] = decision.authorization_id
        else:
            headers = {"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}
            async with create_async_http_client(
                category=SourceCategory.MARKET_DATA,
                source="xglobal_method_discovery",
                caller="method_discovery.MethodDiscovery.poll_and_score",
                headers=headers,
                timeout=20,
            ) as client:
                jobs = [(s, "otc", iv) for s in OTC_ASSETS for iv in INTERVALS]
                jobs += [(s, REAL_MARKET[s], iv) for s in REAL_ASSETS for iv in INTERVALS]
                for symbol, market, interval in jobs:
                    start = now_ms - LOOKBACK_MS[interval]
                    report["requests"] += 1
                    try:
                        candles = await _fetch(client, symbol, market, interval, start, now_ms)
                    except Exception as exc:
                        report["errors"].append(f"{symbol}:{interval}:{type(exc).__name__}")
                        continue
                    report["fetched"] += len(candles)
                    report["inserted"] += self._store(symbol, interval, candles)
        self.score_new()
        self.record_ledger(now_ms)
        self.settle_ledger(now_ms)
        self.fill_free_slots_with_new_families(now_ms)
        self.ensure_classic_cohort(now_ms)
        from .combined_validation import run_cycle
        run_cycle(self, now_ms)
        self.maybe_evolve(now_ms)
        self.last_poll_ms = now_ms
        self.last_report = report
        return report

    def _store(self, symbol: str, interval: str, candles: list) -> int:
        domain = _domain(symbol)
        inserted = 0
        with self._lock:
          try:
            for c in candles:
                if not c.complete or not c.integrity_ok or c.source != "REST_HISTORICAL":
                    continue
                cur = self._conn.execute(
                    """INSERT OR IGNORE INTO discovery_candles
                       (symbol, domain, interval, open_time_ms, open, high, low, close)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (symbol, domain, interval, c.open_time_ms, c.open, c.high, c.low, c.close),
                )
                if cur.rowcount == 1:
                    record_provenance_in_tx(
                        self._conn,
                        candle_table="discovery_candles",
                        symbol=symbol,
                        domain=domain,
                        interval=interval,
                        open_time_ms=c.open_time_ms,
                        source=c.source,
                        received_at_ms=int(getattr(c, "received_at_ms", int(time.time() * 1000))),
                        authorization_id="INTERNAL_LOCAL",
                        ingest_path="method_discovery._store",
                        ingestion_type=IngestionType.TITAN_COLLECTION,
                    )
                    inserted += 1
            cutoff = int(time.time() * 1000) - 8 * 86400_000
            self._conn.execute("DELETE FROM discovery_candles WHERE open_time_ms < ?", (cutoff,))
            self._conn.commit()
          except Exception:
            # Falha (inclusive na proveniência) desfaz candles e proveniência deste banco.
            self._conn.rollback()
            raise
        return inserted

    def _bars(self, symbol: str, interval: str) -> list[dict]:
        rows = self._conn.execute(
            """SELECT open_time_ms, open, high, low, close FROM discovery_candles
               WHERE symbol=? AND interval=? ORDER BY open_time_ms""",
            (symbol, interval),
        ).fetchall()
        return [dict(r) for r in rows]

    def _active(self) -> list[sqlite3.Row]:
        return self._conn.execute("SELECT * FROM discovery_variants WHERE active=1").fetchall()

    def _core_active(self) -> list[sqlite3.Row]:
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_variants)")}
        if "cohort" not in cols:
            return self._active()
        return self._conn.execute(
            "SELECT * FROM discovery_variants WHERE active=1 AND COALESCE(cohort, 'core') NOT IN ('classic_tools', 'frozen_combined')"
        ).fetchall()

    def score_new(self) -> int:
        added = 0
        with self._lock:
            breadth = self._breadth_maps()
            for cand in self._active():
                symbols = OTC_ASSETS if cand["domain"] == "XGLOBAL_OTC" else REAL_ASSETS
                genome = self._genome_of(cand)
                for symbol in symbols:
                    if not asset_allowed(symbol, genome.get("assets", "all")):
                        continue
                    added += self._score_symbol(cand, symbol, breadth)
            self._conn.commit()
        return added

    def _breadth_maps(self) -> dict[tuple[str, str], dict[int, float]]:
        maps: dict[tuple[str, str], dict[int, float]] = {}
        for domain, symbols in (("XGLOBAL_OTC", OTC_ASSETS), ("XGLOBAL_REAL", REAL_ASSETS)):
            for interval in INTERVALS:
                step = STEP_MS[interval]
                ups: dict[int, list[int]] = {}
                for symbol in symbols:
                    bars = self._bars(symbol, interval)
                    for i in range(1, len(bars)):
                        if bars[i]["open_time_ms"] - bars[i - 1]["open_time_ms"] != step:
                            continue
                        ups.setdefault(bars[i]["open_time_ms"], []).append(1 if bars[i]["close"] > bars[i - 1]["close"] else 0)
                maps[(domain, interval)] = {
                    t: (sum(v) / len(v)) for t, v in ups.items() if v
                }
        return maps

    def _score_symbol(self, cand: sqlite3.Row, symbol: str, breadth: dict) -> int:
        interval = cand["interval"]
        step = STEP_MS[interval]
        bars = self._bars(symbol, interval)
        if len(bars) < 36:
            return 0
        cur = self._conn.execute(
            "SELECT last_decision_open_ms FROM discovery_cursor WHERE candidate_id=? AND symbol=?",
            (cand["id"], symbol),
        ).fetchone()
        last_done = int(cur["last_decision_open_ms"]) if cur else 0
        created = int(cand["created_at_ms"])
        added = 0
        newest = last_done
        payout = PAYOUT[symbol]
        for i in range(30, len(bars) - 1):
            a, b = bars[i], bars[i + 1]
            if a["open_time_ms"] <= last_done:
                continue
            if b["open_time_ms"] - a["open_time_ms"] != step:
                continue
            close_ms = a["open_time_ms"] + step
            if close_ms <= created:
                newest = max(newest, a["open_time_ms"])
                continue
            # Não descartar porque o candle seguinte é plano: isso usa o futuro.
            if _flat(a):
                newest = max(newest, a["open_time_ms"])
                continue
            direction = self._signal(cand, bars, i, symbol, breadth)
            newest = max(newest, a["open_time_ms"])
            move = b["close"] - a["close"]
            outcome = _sign(move)
            # Prediz primeiro; só aprende depois que o candle seguinte fechou.
            genome_now = self._genome_of(cand)
            if any(tool["family"] == "online_logit" for tool in genome_now["tools"]):
                lost = direction != 0 and not (
                    (direction > 0 and move > 0) or (direction < 0 and move < 0)
                )
                self._online_update(cand["id"], symbol, bars, i, outcome, emphasis=3.0 if lost else 1.0)
                if direction != 0:
                    self._record_weakness(bars, i, lost)
            if direction == 0:
                continue
            win = (direction > 0 and move > 0) or (direction < 0 and move < 0)
            pnl = payout if win else -1.0
            ins = self._conn.execute(
                """INSERT OR IGNORE INTO discovery_trades
                   (candidate_id, symbol, domain, interval, decision_open_ms, direction, win, pnl, payout)
                   VALUES (?,?,?,?,?,?,?,?,?)""",
                (cand["id"], symbol, cand["domain"], interval, a["open_time_ms"], direction, int(win), pnl, payout),
            )
            added += int(ins.rowcount == 1)
        if newest > last_done:
            self._conn.execute(
                """INSERT INTO discovery_cursor(candidate_id, symbol, last_decision_open_ms)
                   VALUES (?,?,?)
                   ON CONFLICT(candidate_id, symbol) DO UPDATE SET last_decision_open_ms=excluded.last_decision_open_ms""",
                (cand["id"], symbol, newest),
            )
        return added

    def _features(self, bars, i) -> tuple[float, float, float, float, float]:
        prev = _sign(bars[i]["close"] - bars[i - 1]["close"])
        rng = bars[i]["high"] - bars[i]["low"]
        clv = 0.0 if rng <= 0 else ((bars[i]["close"] - bars[i]["low"]) / rng) * 2 - 1
        mom = _sign(bars[i]["close"] - bars[i - 3]["close"]) if i >= 3 else 0
        prev2 = _sign(bars[i - 1]["close"] - bars[i - 2]["close"]) if i >= 2 else 0
        body = 0.0 if rng <= 0 else (bars[i]["close"] - bars[i]["open"]) / rng
        return float(prev), float(clv), float(mom), float(prev2), float(body)

    def _record_weakness(self, bars, i, lost: bool) -> None:
        prev, clv, mom, _prev2, _body = self._features(bars, i)
        keys = [
            "prev_up" if prev > 0 else "prev_down" if prev < 0 else "prev_flat",
            "clv_high" if clv >= 0.5 else "clv_low",
            "mom_up" if mom > 0 else "mom_down" if mom < 0 else "mom_flat",
        ]
        for key in keys:
            self._conn.execute(
                """INSERT INTO discovery_weakness(context, losses, wins) VALUES (?,?,?)
                   ON CONFLICT(context) DO UPDATE SET
                     losses=losses+excluded.losses, wins=wins+excluded.wins""",
                (key, int(lost), int(not lost)),
            )

    def _online_update(self, cid: str, symbol: str, bars, i, outcome: int, emphasis: float = 1.0) -> None:
        if outcome == 0:
            return
        row = self._conn.execute(
            "SELECT w0, w1, w2, w3, w4, w5, updates FROM discovery_online WHERE candidate_id=? AND symbol=?",
            (cid, symbol),
        ).fetchone()
        w = [0.0] * 6 if row is None else [row["w0"], row["w1"], row["w2"], row["w3"], row["w4"] or 0.0, row["w5"] or 0.0]
        updates = 0 if row is None else int(row["updates"])
        feats = self._features(bars, i)
        x = (1.0,) + feats
        if len(w) < 6:
            w = list(w) + [0.0] * (6 - len(w))
        z = sum(wj * xj for wj, xj in zip(w, x))
        p = 1 / (1 + math.exp(-max(-20, min(20, z))))
        y = 1.0 if outcome > 0 else 0.0
        lr = 0.05 * float(emphasis)
        for k in range(6):
            w[k] += lr * (y - p) * x[k]
        self._conn.execute(
            """INSERT INTO discovery_online(candidate_id, symbol, w0, w1, w2, w3, w4, w5, updates)
               VALUES (?,?,?,?,?,?,?,?,?)
               ON CONFLICT(candidate_id, symbol) DO UPDATE SET
                 w0=excluded.w0, w1=excluded.w1, w2=excluded.w2, w3=excluded.w3,
                 w4=excluded.w4, w5=excluded.w5, updates=excluded.updates""",
            (cid, symbol, w[0], w[1], w[2], w[3], w[4], w[5], updates + 1),
        )

    def _signal(self, cand, bars, i, symbol, breadth) -> int:
        genome = self._genome_of(cand)
        votes = []
        for tool in genome["tools"]:
            votes.append(self._tool_signal(tool["family"], int(tool["param"]), cand, bars, i, symbol, breadth))
        direction = self._combine(votes, genome.get("vote", "all"))
        if direction and int(genome.get("invert") or 0):
            direction = -direction
        if direction and not self._filters_ok(genome, bars, i):
            return 0
        return direction

    def _combine(self, votes, vote: str) -> int:
        nonzero = [v for v in votes if v]
        if not nonzero:
            return 0
        if vote == "majority":
            s = sum(nonzero)
            return 1 if s > 0 else -1 if s < 0 else 0
        if all(v == nonzero[0] for v in nonzero) and len(nonzero) == len(votes):
            return nonzero[0]
        return 0

    def _filters_ok(self, genome, bars, i) -> bool:
        from datetime import datetime, timezone
        hour = datetime.fromtimestamp(bars[i]["open_time_ms"] / 1000, timezone.utc).hour
        if not session_ok(hour, genome.get("session", "any")):
            return False
        vol_filter = genome.get("vol_filter", "any")
        if vol_filter == "any" or i < 40:
            return True
        def vol(end):
            rs = [bars[j]["close"] - bars[j - 1]["close"] for j in range(end - 19, end + 1)]
            mu = sum(rs) / len(rs)
            return math.sqrt(sum((x - mu) ** 2 for x in rs) / len(rs))
        cur = vol(i)
        hist = sorted(vol(j) for j in range(i - 20, i))
        med = hist[len(hist) // 2]
        if vol_filter == "high":
            return cur >= med
        if vol_filter == "low":
            return cur < med
        return True

    def _tool_signal(self, family, param, cand, bars, i, symbol, breadth) -> int:
        prev = bars[i]["close"] - bars[i - 1]["close"]
        s = _sign(prev)
        if family == "sign_entropy":
            n = param
            if i < n:
                return 0
            signs = [_sign(bars[j]["close"] - bars[j - 1]["close"]) for j in range(i - n + 1, i + 1)]
            up = sum(1 for x in signs if x > 0)
            dn = sum(1 for x in signs if x < 0)
            tot = up + dn
            if tot < n // 2:
                return 0
            p = up / tot
            ent = 0.0 if p in (0, 1) else -(p * math.log(p) + (1 - p) * math.log(1 - p)) / math.log(2)
            if ent > 0.85:
                return 0
            return 1 if up > dn else -1 if dn > up else 0
        if family == "autocorr_regime":
            if i < 32:
                return 0
            rets = [bars[j]["close"] - bars[j - 1]["close"] for j in range(i - 29, i + 1)]
            a, b = rets[:-1], rets[1:]
            ma, mb = sum(a) / len(a), sum(b) / len(b)
            num = sum((x - ma) * (y - mb) for x, y in zip(a, b))
            da = math.sqrt(sum((x - ma) ** 2 for x in a))
            db = math.sqrt(sum((y - mb) ** 2 for y in b))
            if da == 0 or db == 0:
                return 0
            ac = num / (da * db)
            thr = param / 100
            if ac >= thr:
                return s
            if ac <= -thr:
                return -s
            return 0
        if family == "pattern_match":
            k = param
            if i < k + 8:
                return 0
            pat = tuple(_sign(bars[j]["close"] - bars[j - 1]["close"]) for j in range(i - k + 1, i + 1))
            votes = []
            start = max(k, i - 80)
            for j in range(start, i - 1):
                prev_pat = tuple(_sign(bars[t]["close"] - bars[t - 1]["close"]) for t in range(j - k + 1, j + 1))
                if prev_pat == pat and j + 1 <= i:
                    votes.append(_sign(bars[j + 1]["close"] - bars[j]["close"]))
            if len(votes) < 3:
                return 0
            score = sum(votes)
            return _sign(score)
        if family == "round_number":
            price = bars[i]["close"]
            if price <= 0:
                return 0
            # grade relativa: param em décimos de ponto-base do preço, estável entre escalas
            step_px = price * (param / 10000)
            if step_px <= 0:
                return 0
            nearest = round(price / step_px) * step_px
            dist = abs(price - nearest)
            if dist > 0.15 * step_px:
                return 0
            return -s
        if family == "market_breadth":
            frac = breadth.get((cand["domain"], cand["interval"]), {}).get(bars[i]["open_time_ms"])
            if frac is None:
                return 0
            hi = param / 100
            lo = 1 - hi
            if frac >= hi:
                return 1
            if frac <= lo:
                return -1
            return 0
        if family == "candle_flow":
            rng = bars[i]["high"] - bars[i]["low"]
            if rng <= 0:
                return 0
            clv = (bars[i]["close"] - bars[i]["low"]) / rng
            direction = 1 if clv >= 0.8 else -1 if clv <= 0.2 else 0
            return direction * param
        if family == "change_point":
            if i < 24:
                return 0
            recent = [bars[j]["close"] - bars[j - 1]["close"] for j in range(i - 5, i + 1)]
            base = [bars[j]["close"] - bars[j - 1]["close"] for j in range(i - 23, i - 5)]
            mr, mb = sum(recent) / len(recent), sum(base) / len(base)
            sd = math.sqrt(sum((x - mb) ** 2 for x in base) / len(base))
            if sd <= 0:
                return 0
            shift = (mr - mb) / sd
            if abs(shift) < param / 10:
                return 0
            return _sign(mr)
        if family == "online_logit":
            row = self._conn.execute(
                "SELECT w0, w1, w2, w3, w4, w5, updates FROM discovery_online WHERE candidate_id=? AND symbol=?",
                (cand["id"], symbol),
            ).fetchone()
            if row is None or int(row["updates"]) < 20:
                return 0
            x = (1.0,) + self._features(bars, i)
            z = row["w0"] * x[0] + row["w1"] * x[1] + row["w2"] * x[2] + row["w3"] * x[3] + (row["w4"] or 0) * x[4] + (row["w5"] or 0) * x[5]
            p = 1 / (1 + math.exp(-max(-20, min(20, z))))
            margin = 0.04 * param
            if p >= 0.5 + margin:
                return 1
            if p <= 0.5 - margin:
                return -1
            return 0

        if family == "move_speed":
            k = max(2, int(param))
            if i < k or bars[i]["close"] == 0:
                return 0
            speed = (bars[i]["close"] - bars[i - k]["close"]) / abs(bars[i - k]["close"] or 1)
            if abs(speed) < 1e-8:
                return 0
            return _sign(speed)
        if family == "move_acceleration":
            k = max(2, int(param))
            if i < 2 * k:
                return 0
            speed_now = bars[i]["close"] - bars[i - k]["close"]
            speed_prev = bars[i - k]["close"] - bars[i - 2 * k]["close"]
            acc = speed_now - speed_prev
            if acc == 0:
                return 0
            return _sign(acc)
        if family == "exhaustion":
            k = max(3, int(param))
            if i < k + 1:
                return 0
            move = bars[i]["close"] - bars[i - k]["close"]
            last = bars[i]["close"] - bars[i - 1]["close"]
            if move == 0 or last == 0:
                return 0
            # movimento longo que perde velocidade: opera contra o movimento
            if _sign(move) == _sign(last) and abs(last) < abs(move) / k:
                return -_sign(move)
            return 0
        if family == "trend_vol_context":
            if i < 40:
                return 0
            trend = bars[i]["close"] - bars[i - 12]["close"]
            rets = [bars[j]["close"] - bars[j - 1]["close"] for j in range(i - 19, i + 1)]
            mu = sum(rets) / len(rets)
            vol = math.sqrt(sum((x - mu) ** 2 for x in rets) / len(rets))
            hist = []
            for end in range(i - 20, i):
                rs = [bars[j]["close"] - bars[j - 1]["close"] for j in range(end - 19, end + 1)]
                m = sum(rs) / len(rs)
                hist.append(math.sqrt(sum((x - m) ** 2 for x in rs) / len(rs)))
            med = sorted(hist)[len(hist) // 2]
            if trend == 0:
                return 0
            high = vol >= med
            # param 1: segue tendência em volatilidade alta; param 2: segue tendência em volatilidade baixa
            if int(param) == 1 and high:
                return _sign(trend)
            if int(param) != 1 and not high:
                return _sign(trend)
            return 0
        if family == "cross_asset_lead":
            lead = self._peer_lead(cand, bars, i, symbol)
            if lead is None or lead == 0:
                return 0
            direction = _sign(lead)
            if int(param) == 2:
                direction = -direction
            return direction

        if family == "pullback":
            look = max(5, int(param))
            if i < look + 1:
                return 0
            trend = _sign(bars[i - 1]["close"] - bars[i - look]["close"])
            last = _sign(bars[i]["close"] - bars[i - 1]["close"])
            if trend != 0 and last == -trend:
                return trend
            return 0
        if family == "sr_breakout":
            look = max(10, int(param))
            if i < look + 1:
                return 0
            hi = max(b["high"] for b in bars[i - look:i])
            lo = min(b["low"] for b in bars[i - look:i])
            if bars[i]["close"] > hi:
                return 1
            if bars[i]["close"] < lo:
                return -1
            return 0
        if family == "sr_bounce":
            look = max(10, int(param))
            if i < look + 1:
                return 0
            hi = max(b["high"] for b in bars[i - look:i])
            lo = min(b["low"] for b in bars[i - look:i])
            if bars[i]["low"] <= lo and bars[i]["close"] > bars[i]["open"]:
                return 1
            if bars[i]["high"] >= hi and bars[i]["close"] < bars[i]["open"]:
                return -1
            return 0
        if family == "engulfing":
            if i < 1:
                return 0
            a, b = bars[i - 1], bars[i]
            if a["close"] < a["open"] and b["close"] > b["open"] and b["close"] >= a["open"] and b["open"] <= a["close"]:
                return 1
            if a["close"] > a["open"] and b["close"] < b["open"] and b["close"] <= a["open"] and b["open"] >= a["close"]:
                return -1
            return 0
        if family == "rsi":
            n = max(7, int(param))
            if i < n:
                return 0
            gains = losses = 0.0
            for j in range(i - n + 1, i + 1):
                d = bars[j]["close"] - bars[j - 1]["close"]
                if d > 0:
                    gains += d
                else:
                    losses -= d
            if gains + losses == 0:
                return 0
            rs = gains / losses if losses else 999.0
            value = 100.0 - 100.0 / (1.0 + rs)
            if value <= 30:
                return 1
            if value >= 70:
                return -1
            return 0
        if family == "ma_cross":
            fast, slow = (8, 21) if int(param) == 8 else (5, 20)
            if i < slow + 1:
                return 0
            f = sum(bars[j]["close"] for j in range(i - fast + 1, i + 1)) / fast
            s = sum(bars[j]["close"] for j in range(i - slow + 1, i + 1)) / slow
            fp = sum(bars[j]["close"] for j in range(i - fast, i)) / fast
            sp = sum(bars[j]["close"] for j in range(i - slow, i)) / slow
            if fp <= sp and f > s:
                return 1
            if fp >= sp and f < s:
                return -1
            return 0
        if family == "bollinger":
            n = 20
            if i < n:
                return 0
            closes = [bars[j]["close"] for j in range(i - n + 1, i + 1)]
            m = sum(closes) / n
            sd = math.sqrt(sum((x - m) ** 2 for x in closes) / n)
            if sd <= 0:
                return 0
            z = (bars[i]["close"] - m) / sd
            fade = int(param) != 2
            if z >= 2:
                return -1 if fade else 1
            if z <= -2:
                return 1 if fade else -1
            return 0
        if family == "htf_confirm":
            base = _sign(bars[i]["close"] - bars[i - 1]["close"]) if i >= 1 else 0
            htf = self._htf_direction(symbol, cand["interval"], bars[i]["open_time_ms"] + STEP_MS[cand["interval"]])
            if base != 0 and base == htf:
                return base
            return 0
        if family == "frozen_logit":
            if i < 20 or bars[i]["close"] == 0:
                return 0
            p = self._frozen_logit_prob(cand["domain"], bars, i)
            if p >= 0.52:
                return 1
            if p <= 0.48:
                return -1
            return 0
        if family == "swing_structure":
            return self._swing_structure(bars, i)
        if family == "double_reversal":
            return self._double_reversal(bars, i)
        if family == "combined_tools":
            return self._combined_direction(cand, bars, i, symbol, breadth)
        return 0


    def _executable_expectancy(self, cid: str) -> float:
        """Expectativa líquida por trade após o payout, na entrada executável quando houver ledger."""
        rows = self._conn.execute(
            """SELECT executable_win, tie, observed_payout FROM prediction_ledger
               WHERE model_id=? AND state='SETTLED' AND legacy=0""",
            (cid,),
        ).fetchall()
        if rows:
            pnls = []
            for r in rows:
                if r["observed_payout"] is None:
                    continue
                win = 0 if int(r["tie"] or 0) == 1 else int(r["executable_win"] or 0)
                pnls.append(float(r["observed_payout"]) if win else -1.0)
            if pnls:
                return sum(pnls) / len(pnls)
        st = self._stats(cid)
        if not st["n"]:
            return -1e9
        return st["net"] / st["n"]

    def _peer_lead(self, cand, bars, i, symbol) -> float | None:
        domain = cand["domain"]
        interval = cand["interval"]
        peers = OTC_ASSETS if domain == "XGLOBAL_OTC" else REAL_ASSETS
        t = bars[i]["open_time_ms"]
        moves = []
        for peer in peers:
            if peer == symbol:
                continue
            row = self._conn.execute(
                """SELECT open, close FROM discovery_candles
                   WHERE symbol=? AND interval=? AND open_time_ms=?""",
                (peer, interval, t),
            ).fetchone()
            if row is None or row["open"] == 0:
                continue
            moves.append((row["close"] - row["open"]) / row["open"])
        if len(moves) < 2:
            return None
        return sum(moves) / len(moves)

    def _stats(self, cid: str) -> dict[str, Any]:
        trades = self._conn.execute(
            """SELECT win, pnl, payout, decision_open_ms FROM discovery_trades
               WHERE candidate_id=? ORDER BY decision_open_ms, symbol""",
            (cid,),
        ).fetchall()
        n = len(trades)
        wins = sum(int(t["win"]) for t in trades)
        net = sum(float(t["pnl"]) for t in trades)
        acc = wins / n if n else None
        be = (sum(1 / (1 + float(t["payout"])) for t in trades) / n) if n else None
        return {"trades": trades, "n": n, "wins": wins, "net": net, "acc": acc, "be": be}



    def _htf_direction(self, symbol: str, interval: str, decision_ts: int) -> int:
        htf = "30m" if interval != "30m" else "30m"
        step = STEP_MS[htf]
        row = self._conn.execute(
            """SELECT open, close FROM discovery_candles
               WHERE symbol=? AND interval=? AND open_time_ms + ? <= ?
               ORDER BY open_time_ms DESC LIMIT 1""",
            (symbol, htf, step, decision_ts),
        ).fetchone()
        if row is None:
            return 0
        return _sign(float(row["close"]) - float(row["open"]))

    def _frozen_logit_prob(self, domain: str, bars, i) -> float:
        weights = FROZEN_LOGIT.get(domain) or FROZEN_LOGIT["XGLOBAL_OTC"]
        c = bars[i]["close"]
        r1 = (bars[i]["close"] - bars[i - 1]["close"]) / c * 100
        r3 = (bars[i]["close"] - bars[i - 3]["close"]) / c * 100
        r8 = (bars[i]["close"] - bars[i - 8]["close"]) / c * 100
        gains = losses = 0.0
        for j in range(i - 13, i + 1):
            d = bars[j]["close"] - bars[j - 1]["close"]
            if d > 0:
                gains += d
            else:
                losses -= d
        rs = gains / losses if losses else 999.0
        rv = (100.0 - 100.0 / (1.0 + rs) - 50.0) / 50.0
        closes = [bars[j]["close"] for j in range(i - 19, i + 1)]
        m = sum(closes) / 20
        sd = math.sqrt(sum((x - m) ** 2 for x in closes) / 20)
        z = 0.0 if sd == 0 else (c - m) / sd
        x = (r1, r3, r8, rv, z)
        score = weights[0] + sum(w * v for w, v in zip(weights[1:], x))
        return 1 / (1 + math.exp(-max(-20, min(20, score))))

    def _causal_online_logit(self, symbol: str, interval: str, bars, i: int) -> int:
        """Sinal do online_logit reconstruído só com candles já fechados até i."""
        cache = getattr(self, "_online_cache", None)
        if cache is None:
            cache = {}
            self._online_cache = cache
        key = (symbol, interval, len(bars), bars[-1]["open_time_ms"] if bars else 0)
        series = cache.get(key)
        if series is None:
            series = self._replay_online_logit(bars, STEP_MS[interval])
            if len(cache) > 64:
                cache.clear()
            cache[key] = series
        if i < 0 or i >= len(series):
            return 0
        return int(series[i])

    def _replay_online_logit(self, bars, step: int) -> list[int]:
        w = [0.0] * 6
        updates = 0
        out = [0] * len(bars)
        for i in range(1, len(bars)):
            j = i - 1
            if j >= 3 and bars[i]["open_time_ms"] - bars[j]["open_time_ms"] == step:
                outcome = _sign(bars[i]["close"] - bars[j]["close"])
                if outcome != 0:
                    x = (1.0,) + self._features(bars, j)
                    z = sum(wj * xj for wj, xj in zip(w, x))
                    p = 1 / (1 + math.exp(-max(-20, min(20, z))))
                    y = 1.0 if outcome > 0 else 0.0
                    direction = 0
                    if updates >= 20:
                        if p >= 0.54:
                            direction = 1
                        elif p <= 0.46:
                            direction = -1
                    lost = direction != 0 and not (
                        (direction > 0 and outcome > 0) or (direction < 0 and outcome < 0)
                    )
                    lr = 0.05 * (3.0 if lost else 1.0)
                    for k in range(6):
                        w[k] += lr * (y - p) * x[k]
                    updates += 1
            if updates < 20 or i < 3:
                continue
            x = (1.0,) + self._features(bars, i)
            z = sum(wj * xj for wj, xj in zip(w, x))
            p = 1 / (1 + math.exp(-max(-20, min(20, z))))
            if p >= 0.54:
                out[i] = 1
            elif p <= 0.46:
                out[i] = -1
        return out


    def _confirmed_pivots(self, bars, i: int, wing: int = 2):
        highs, lows = [], []
        last = i - wing
        for k in range(wing, last + 1):
            hk = bars[k]["high"]
            lk = bars[k]["low"]
            is_high = all(hk > bars[k - d]["high"] and hk > bars[k + d]["high"] for d in range(1, wing + 1))
            is_low = all(lk < bars[k - d]["low"] and lk < bars[k + d]["low"] for d in range(1, wing + 1))
            if is_high:
                highs.append((k, hk))
            if is_low:
                lows.append((k, lk))
        return highs, lows

    def _swing_structure(self, bars, i: int) -> int:
        """Topos e fundos confirmados: HH+HL sobe, LH+LL desce. Pivô só vale depois das barras de confirmação."""
        if i < 8:
            return 0
        highs, lows = self._confirmed_pivots(bars, i)
        if len(highs) < 2 or len(lows) < 2:
            return 0
        h1, h2 = highs[-2][1], highs[-1][1]
        l1, l2 = lows[-2][1], lows[-1][1]
        if h2 > h1 and l2 > l1:
            return 1
        if h2 < h1 and l2 < l1:
            return -1
        return 0

    def _double_reversal(self, bars, i: int) -> int:
        """Topo duplo rompe o fundo entre os topos: baixa. Fundo duplo rompe o topo entre os fundos: alta."""
        if i < 8 or bars[i]["close"] <= 0:
            return 0
        highs, lows = self._confirmed_pivots(bars, i)
        price = bars[i]["close"]
        prev = bars[i - 1]["close"]
        tol = 0.0015
        down = up = False
        if len(highs) >= 2 and lows:
            (ka, ha), (kb, hb) = highs[-2], highs[-1]
            between = [lv for k, lv in lows if ka < k < kb]
            if between and abs(ha - hb) / price <= tol and prev >= min(between) and price < min(between):
                down = True
        if len(lows) >= 2 and highs:
            (ka, la), (kb, lb) = lows[-2], lows[-1]
            between = [hv for k, hv in highs if ka < k < kb]
            if between and abs(la - lb) / price <= tol and prev <= max(between) and price > max(between):
                up = True
        if down and not up:
            return -1
        if up and not down:
            return 1
        return 0


    def _combined_direction(self, cand, bars, i, symbol, breadth) -> int:
        domain = cand["domain"]
        spec = COMBINED_MODEL.get(domain) or COMBINED_MODEL["XGLOBAL_OTC"]
        xs = []
        for family in spec["features"]:
            if family == "market_breadth":
                xs.append(self._tool_signal("market_breadth", 70, cand, bars, i, symbol, breadth))
            elif family == "online_logit":
                xs.append(self._causal_online_logit(symbol, cand["interval"], bars, i))
            elif family == "cross_asset_lead":
                xs.append(self._tool_signal("cross_asset_lead", 1, cand, bars, i, symbol, breadth))
            elif family == "frozen_logit":
                if i < 20 or bars[i]["close"] == 0:
                    xs.append(0)
                else:
                    p_frozen = self._frozen_logit_prob(cand["domain"], bars, i)
                    xs.append(1 if p_frozen >= 0.52 else -1 if p_frozen <= 0.48 else 0)
            else:
                xs.append(self._tool_signal(family, COMBINED_PARAM.get(family, 1), cand, bars, i, symbol, breadth))
        w = spec["weights"]
        z = w[0] + sum(wj * xj for wj, xj in zip(w[1:], xs))
        p = 1 / (1 + math.exp(-max(-20, min(20, z))))
        a, b = spec["calibration"]
        logit = math.log(min(1 - 1e-6, max(1e-6, p)) / (1 - min(1 - 1e-6, max(1e-6, p))))
        pc = 1 / (1 + math.exp(-max(-20, min(20, a * logit + b))))
        thr = spec["threshold"]
        if pc >= 0.5 + thr:
            return 1
        if pc <= 0.5 - thr:
            return -1
        return 0

    def ensure_classic_cohort(self, now_ms: int) -> int:
        """Vagas próprias para as ferramentas clássicas e o modelo combinado. Não mexe nas 20 atuais."""
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_variants)")}
        if "cohort" not in cols:
            self._conn.execute("ALTER TABLE discovery_variants ADD COLUMN cohort TEXT NOT NULL DEFAULT 'core'")
        families = (
            "pullback", "sr_breakout", "sr_bounce", "engulfing", "rsi",
            "ma_cross", "bollinger", "htf_confirm", "frozen_logit", "combined_tools",
            "swing_structure", "double_reversal",
        )
        added = 0
        with self._lock:
            existing = self._conn.execute(
                "SELECT COUNT(*) AS n FROM discovery_variants WHERE cohort='classic_tools' OR (cohort='frozen_combined' AND interval='15m')"
            ).fetchone()["n"]
            if existing >= CLASSIC_COHORT_CAP:
                return 0
            present = {
                r["family"]
                for r in self._conn.execute(
                    "SELECT family FROM discovery_variants WHERE cohort='classic_tools'"
                )
            }
            plan = []
            for idx, family in enumerate(families):
                if family == "combined_tools":
                    plan.append((family, "XGLOBAL_OTC"))
                    plan.append((family, "XGLOBAL_REAL"))
                else:
                    plan.append((family, "XGLOBAL_OTC" if idx % 2 == 0 else "XGLOBAL_REAL"))
            present_pairs = {
                (r["family"], r["domain"])
                for r in self._conn.execute(
                    "SELECT family, domain FROM discovery_variants WHERE cohort IN ('classic_tools', 'frozen_combined', 'frozen_combined_duplicate')"
                )
            }
            for family, domain in plan:
                if existing + added >= CLASSIC_COHORT_CAP:
                    break
                if (family, domain) in present_pairs:
                    continue
                g = {
                    "tools": [{"family": family, "param": int(PARAMS[family][0])}],
                    "vote": "all",
                    "invert": 0,
                    "domain": domain,
                    "interval": "15m",
                    "vol_filter": "any",
                    "session": "any",
                    "assets": "all",
                }
                vid = self._insert_variant(g, now_ms, None)
                self._conn.execute("UPDATE discovery_variants SET cohort='classic_tools' WHERE id=?", (vid,))
                added += 1
            self._conn.commit()
        return added

    def fill_free_slots_with_new_families(self, now_ms: int) -> int:
        """Preenche vagas livres com as famílias novas, sem esperar o ciclo de 6h."""
        new_families = (
            "move_speed",
            "move_acceleration",
            "exhaustion",
            "trend_vol_context",
            "cross_asset_lead",
        )
        added = 0
        with self._lock:
            active = list(self._core_active())
            slots = max(0, ACTIVE_CAP - len(active))
            if slots <= 0:
                return 0
            present = set()
            tried = set()
            for row in self._conn.execute("SELECT family, genome, genome_json, active FROM discovery_variants"):
                tried.add(row["genome_json"] or row["genome"])
                if row["active"]:
                    present.add(row["family"])
            domains = ("XGLOBAL_OTC", "XGLOBAL_REAL")
            candidates = []
            for family in new_families:
                if family in present:
                    continue
                param = PARAMS[family][0]
                for domain in domains:
                    g = {
                        "tools": [{"family": family, "param": int(param)}],
                        "vote": "all",
                        "invert": 0,
                        "domain": domain,
                        "interval": "15m",
                        "vol_filter": "any",
                        "session": "any",
                        "assets": "all",
                    }
                    if genome_key(g) in tried:
                        continue
                    candidates.append(g)
            # Alterna domínio para não ocupar as vagas só com OTC.
            candidates.sort(key=lambda g: (new_families.index(g["tools"][0]["family"]), 0 if g["domain"] == "XGLOBAL_OTC" else 1))
            # Primeiro uma variante por família nova ainda ausente; depois completa as vagas
            # com outras combinações simples das mesmas famílias.
            used_family = set(present)
            for g in candidates:
                if added >= slots:
                    break
                fam = g["tools"][0]["family"]
                if fam in used_family:
                    continue
                self._insert_variant(g, now_ms, None)
                used_family.add(fam)
                tried.add(genome_key(g))
                added += 1
            if added < slots:
                for family in new_families:
                    for domain in domains:
                        for interval in INTERVALS:
                            for param in PARAMS[family]:
                                if added >= slots:
                                    break
                                g = {
                                    "tools": [{"family": family, "param": int(param)}],
                                    "vote": "all",
                                    "invert": 0,
                                    "domain": domain,
                                    "interval": interval,
                                    "vol_filter": "any",
                                    "session": "any",
                                    "assets": "all",
                                }
                                key = genome_key(g)
                                if key in tried:
                                    continue
                                self._insert_variant(g, now_ms, None)
                                tried.add(key)
                                added += 1
            self._conn.commit()
        return added

    def maybe_evolve(self, now_ms: int) -> None:
        with self._lock:
            row = self._conn.execute("SELECT value FROM discovery_meta WHERE key='last_evolve_ms'").fetchone()
            last = int(row["value"]) if row else 0
            if now_ms - last < EVOLVE_EVERY_MS:
                return
            self._evolve(now_ms)
            self._conn.execute(
                "INSERT OR REPLACE INTO discovery_meta(key, value) VALUES ('last_evolve_ms', ?)",
                (str(now_ms),),
            )
            self._conn.commit()

    def _evolve(self, now_ms: int) -> None:
        active = list(self._core_active())
        scored = []
        for cand in active:
            st = self._stats(cand["id"])
            scored.append((cand, st))
            genome = self._genome_of(cand)
            keep_learner = any(tool["family"] == "online_logit" for tool in genome["tools"]) or cand["family"] == "online_logit"
            # Baixa evidência ou baixa frequência permanece inconclusiva; não retira antes do mínimo de triagem.
            if (not keep_learner) and st["n"] >= MIN_TRADES and st["be"] is not None and st["acc"] is not None:
                if st["net"] <= -15 or st["acc"] < st["be"] - 0.05:
                    self._conn.execute(
                        "UPDATE discovery_variants SET active=0, retired_at_ms=?, retire_reason=? WHERE id=?",
                        (now_ms, "perdedor_claro", cand["id"]),
                    )
                    self._conn.execute(
                        "UPDATE variant_registry SET retired=1 WHERE model_id=?",
                        (cand["id"],),
                    )
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_variants)")}
        if "cohort" in cols:
            for cand in self._conn.execute(
                "SELECT * FROM discovery_variants WHERE active=1 AND cohort='classic_tools'"
            ).fetchall():
                if cand["family"] == "combined_tools":
                    continue
                st = self._stats(cand["id"])
                if st["n"] >= MIN_TRADES and st["be"] is not None and st["acc"] is not None:
                    if st["net"] <= -15 or st["acc"] < st["be"] - 0.05:
                        self._conn.execute(
                            "UPDATE discovery_variants SET active=0, retired_at_ms=?, retire_reason=? WHERE id=?",
                            (now_ms, "perdedor_claro", cand["id"]),
                        )
                        self._conn.execute(
                            "UPDATE variant_registry SET retired=1 WHERE model_id=?",
                            (cand["id"],),
                        )
        active = list(self._core_active())
        ranked = []
        for cand in active:
            ranked.append((self._executable_expectancy(cand["id"]), cand))
        ranked.sort(key=lambda x: x[0], reverse=True)
        ranked = [(score, 0, cand) for score, cand in ranked]
        tried = set()
        for r in self._conn.execute("SELECT genome, genome_json FROM discovery_variants"):
            tried.add(r["genome_json"] or r["genome"])
        slots = max(0, ACTIVE_CAP - len(active))
        parents = [item[2] for item in ranked[:4]]
        children = []
        rng = random.Random(now_ms)
        for _ in range(PRESCREEN_CHILDREN):
            if len(parents) >= 2 and rng.random() < 0.5:
                child = self._crossover(parents[0], parents[1], tried, rng)
                parent_id = parents[0]["id"]
            elif parents:
                child = self._mutate_genome(parents[rng.randrange(len(parents))], tried, rng)
                parent_id = parents[0]["id"]
            else:
                child = None
                parent_id = None
            if child is None:
                continue
            key = genome_key(child)
            if key in tried:
                continue
            tried.add(key)
            children.append((self._prescreen(child), child, parent_id))
        children.sort(key=lambda x: x[0], reverse=True)
        admitted = 0
        for _score, child, parent_id in children:
            if admitted >= min(ADMIT_BEST, slots):
                break
            self._insert_variant(child, now_ms, parent_id)
            admitted += 1
        self._cap_storage()


    def _crossover(self, a, b, tried, rng):
        ga, gb = self._genome_of(a), self._genome_of(b)
        tools = []
        for tool in ga["tools"][:2] + gb["tools"][:1]:
            if tool["family"] not in {t["family"] for t in tools}:
                tools.append({"family": tool["family"], "param": int(tool["param"])})
        child = {
            "tools": tools[:3] or ga["tools"],
            "vote": ga["vote"] if rng.random() < 0.5 else gb["vote"],
            "invert": ga["invert"] if rng.random() < 0.5 else gb["invert"],
            "domain": ga["domain"],
            "interval": ga["interval"] if rng.random() < 0.5 else gb["interval"],
            "vol_filter": ga["vol_filter"] if rng.random() < 0.5 else gb["vol_filter"],
            "session": ga["session"] if rng.random() < 0.5 else gb["session"],
            "assets": ga["assets"] if rng.random() < 0.5 else gb["assets"],
        }
        return child

    def _mutate_genome(self, parent, tried, rng):
        g = json.loads(dump_genome(self._genome_of(parent)))
        choice = rng.randrange(6)
        if choice == 0 and g["tools"]:
            tool = g["tools"][rng.randrange(len(g["tools"]))]
            lo_hi = tool["param"] + rng.choice([-2, -1, 1, 2, 3])
            tool["param"] = clamp_param(tool["family"], lo_hi)
        elif choice == 1:
            fam = rng.choice(list(FAMILIES))
            if len(g["tools"]) < 3 and fam not in {t["family"] for t in g["tools"]}:
                g["tools"].append({"family": fam, "param": clamp_param(fam, PARAMS[fam][0])})
            elif g["tools"]:
                g["tools"][0]["family"] = fam
                g["tools"][0]["param"] = clamp_param(fam, int(g["tools"][0]["param"]))
        elif choice == 2:
            g["invert"] = 0 if int(g.get("invert") or 0) else 1
        elif choice == 3:
            g["interval"] = rng.choice(list(INTERVALS))
        elif choice == 4:
            g["vol_filter"] = rng.choice(["any", "high", "low"])
            g["session"] = rng.choice(["any", "asia", "london", "ny"])
        else:
            g["assets"] = rng.choice(["all", "crypto", "fx"])
            g["vote"] = rng.choice(["all", "majority"])
        # guia: se uma família observada vai melhor, pode trocar a primeira ferramenta
        observed = self._observed_scores()
        if observed["family"]:
            best = max(observed["family"], key=observed["family"].get)
            if observed["family"].get(best, 0) > 0 and g["tools"] and rng.random() < 0.5:
                g["tools"][0]["family"] = best
                g["tools"][0]["param"] = clamp_param(best, int(g["tools"][0]["param"]))
        return g

    def _prescreen(self, genome) -> float:
        """Triagem só de desenvolvimento. Não grava ledger e não certifica."""
        domain = genome["domain"]
        interval = genome["interval"]
        symbols = OTC_ASSETS if domain == "XGLOBAL_OTC" else REAL_ASSETS
        step = STEP_MS[interval]
        net = 0.0
        n = 0
        breadth = self._breadth_maps()
        fake = {
            "id": "prescreen",
            "family": genome["tools"][0]["family"],
            "param": genome["tools"][0]["param"],
            "domain": domain,
            "interval": interval,
            "genome": dump_genome(genome),
            "genome_json": dump_genome(genome),
        }
        for symbol in symbols:
            if not asset_allowed(symbol, genome.get("assets", "all")):
                continue
            bars = self._bars(symbol, interval)
            for i in range(30, len(bars) - 1):
                a, b = bars[i], bars[i + 1]
                if b["open_time_ms"] - a["open_time_ms"] != step or _flat(a):
                    continue
                direction = self._signal(fake, bars, i, symbol, breadth)
                if direction == 0:
                    continue
                # Entrada executável: abertura do candle seguinte, já depois da decisão.
                move = b["close"] - b["open"]
                win = move != 0 and ((direction > 0 and move > 0) or (direction < 0 and move < 0))
                net += PAYOUT.get(symbol, 0.0) if win else -1.0
                n += 1
        if n == 0:
            return -1e6
        # Expectativa líquida, encolhida quando a amostra de desenvolvimento é pequena.
        return (net / n) * (n / (n + 8))

    def _cap_storage(self) -> None:
        """Não apaga variantes retiradas nem seus resultados. O registro global permanece."""
        return

    def _mutate(self, parent: sqlite3.Row, tried: set[str]) -> dict | None:
        base = {
            "family": parent["family"],
            "domain": parent["domain"],
            "interval": parent["interval"],
            "param": int(parent["param"]),
        }
        options = []
        for param in PARAMS[base["family"]]:
            g = dict(base)
            g["param"] = int(param)
            if _genome_key(g) not in tried:
                options.append(g)
        for interval in INTERVALS:
            g = dict(base)
            g["interval"] = interval
            if _genome_key(g) not in tried:
                options.append(g)
        weak = self._weakest_context()
        if weak in ("prev_up", "mom_up", "clv_high"):
            prefer = {"round_number", "autocorr_regime", "candle_flow"}
        elif weak in ("prev_down", "mom_down", "clv_low"):
            prefer = {"pattern_match", "change_point", "sign_entropy"}
        else:
            prefer = set()
        for family in FAMILIES:
            for interval in INTERVALS:
                for param in PARAMS[family]:
                    g = {"family": family, "domain": base["domain"], "interval": interval, "param": int(param)}
                    if _genome_key(g) not in tried:
                        options.append(g)
        if not options:
            return None
        observed = self._observed_scores()
        def rank(g):
            fam = observed["family"].get(g["family"], 0.0)
            iv = observed["interval"].get(g["interval"], 0.0)
            par = observed["param"].get((g["family"], int(g["param"])), 0.0)
            bonus = 1.0 if g["family"] in prefer else 0.0
            # Mantém o domínio do pai; escolhe ferramenta, parâmetro e tempo pelo resultado observado.
            return (bonus, fam + iv + par)
        options.sort(key=rank, reverse=True)
        return options[0]


    def _observed_scores(self) -> dict:
        family: dict[str, list[float]] = {}
        interval: dict[str, list[float]] = {}
        param: dict[tuple[str, int], list[float]] = {}
        for row in self._conn.execute("SELECT id, family, interval, param FROM discovery_variants"):
            st = self._stats(row["id"])
            if st["n"] < 10:
                continue
            family.setdefault(row["family"], []).append(st["net"])
            interval.setdefault(row["interval"], []).append(st["net"])
            param.setdefault((row["family"], int(row["param"])), []).append(st["net"])
        def avg(groups):
            return {k: sum(v) / len(v) for k, v in groups.items()}
        return {"family": avg(family), "interval": avg(interval), "param": avg(param)}

    def _weakest_context(self) -> str | None:
        rows = self._conn.execute("SELECT context, losses, wins FROM discovery_weakness").fetchall()
        worst = None
        worst_rate = -1.0
        for row in rows:
            n = int(row["losses"]) + int(row["wins"])
            if n < 20:
                continue
            rate = int(row["losses"]) / n
            if rate > worst_rate:
                worst_rate = rate
                worst = row["context"]
        return worst


    def _migrate_methodology(self) -> None:
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_trades)")}
        if "legacy" not in cols:
            self._conn.execute("ALTER TABLE discovery_trades ADD COLUMN legacy INTEGER NOT NULL DEFAULT 0")
        marked = self._conn.execute("SELECT value FROM discovery_meta WHERE key='legacy_marked'").fetchone()
        if marked is None:
            self._conn.execute("UPDATE discovery_trades SET legacy=1")
            self._conn.execute("INSERT INTO discovery_meta(key, value) VALUES ('legacy_marked', '1')")
        for row in self._conn.execute("SELECT id, created_at_ms, active FROM discovery_variants"):
            self._conn.execute(
                "INSERT OR IGNORE INTO variant_registry(model_id, created_at_ms, retired) VALUES (?,?,?)",
                (row["id"], row["created_at_ms"], 0 if row["active"] else 1),
            )
        self._conn.commit()

    def record_ledger(self, now_ms: int) -> int:
        added = 0
        with self._lock:
            self._migrate_methodology()
            breadth = self._breadth_maps()
            for cand in self._active():
                symbols = OTC_ASSETS if cand["domain"] == "XGLOBAL_OTC" else REAL_ASSETS
                for symbol in symbols:
                    added += self._record_symbol(cand, symbol, breadth, now_ms)
            self._conn.commit()
        return added

    def _record_symbol(self, cand, symbol, breadth, now_ms: int) -> int:
        interval = cand["interval"]
        step = STEP_MS[interval]
        bars = self._bars(symbol, interval)
        if len(bars) < 31:
            return 0
        created = int(cand["created_at_ms"])
        added = 0
        for i in range(30, len(bars)):
            a = bars[i]
            decision_ts = a["open_time_ms"] + step
            if decision_ts <= created or decision_ts > now_ms:
                continue
            outcome_close = decision_ts + step
            if now_ms >= outcome_close:
                continue
            self._ensure_abstention_cursor()
            cur = self._conn.execute(
                "SELECT last_decision_ts FROM abstention_cursor WHERE model_id=? AND asset=?",
                (cand["id"], symbol),
            ).fetchone()
            last_abs = int(cur["last_decision_ts"]) if cur else 0
            if _flat(a):
                if decision_ts > last_abs:
                    self._abstain(cand["id"], symbol, "decision_flat")
                    self._mark_abstention_cursor(cand["id"], symbol, decision_ts)
                continue
            direction = self._signal(cand, bars, i, symbol, breadth)
            if direction == 0:
                if decision_ts > last_abs:
                    self._abstain(cand["id"], symbol, "sem_evidencia")
                    self._mark_abstention_cursor(cand["id"], symbol, decision_ts)
                continue
            if decision_ts > last_abs:
                self._mark_abstention_cursor(cand["id"], symbol, decision_ts)
            nxt = None
            for later in bars[i + 1:]:
                if int(later["open_time_ms"]) > now_ms:
                    nxt = later
                    break
            pid = f"{cand['id']}:{symbol}:{decision_ts}"
            payout = PAYOUT.get(symbol)
            try:
                self._conn.execute(
                    """INSERT INTO prediction_ledger (
                        prediction_id, model_id, code_version, asset, domain, timeframe,
                        decision_ts, direction, estimated_probability, price_at_decision,
                        expiry, observed_payout, payout_label, params, state, outcome,
                        abstention_reason, entry_reference_price, entry_reference_ts,
                        theoretical_win, executable_win, tie, legacy, phase, written_at_ms
                    ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        pid, cand["id"], CODE_VERSION, symbol, cand["domain"], interval,
                        decision_ts, direction, None, a["close"], interval,
                        payout, PAYOUT_LABEL if payout is not None else "UNKNOWN",
                        cand["genome"], "PENDING", None, None,
                        None if nxt is None else nxt["open"],
                        None if nxt is None else nxt["open_time_ms"],
                        None, None, None, 0, "FROZEN_PROSPECTIVE", now_ms,
                    ),
                )
                added += 1
            except sqlite3.IntegrityError:
                if nxt is not None:
                    self._conn.execute(
                        """UPDATE prediction_ledger
                           SET entry_reference_price=?, entry_reference_ts=?
                           WHERE prediction_id=? AND entry_reference_price IS NULL AND state='PENDING'""",
                        (nxt["open"], nxt["open_time_ms"], pid),
                    )
        return added

    def _mark_abstention_cursor(self, model_id: str, symbol: str, decision_ts: int) -> None:
        self._conn.execute(
            """INSERT INTO abstention_cursor(model_id, asset, last_decision_ts) VALUES (?,?,?)
               ON CONFLICT(model_id, asset) DO UPDATE SET last_decision_ts=excluded.last_decision_ts""",
            (model_id, symbol, decision_ts),
        )

    def _abstain(self, model_id: str, symbol: str, reason: str) -> None:
        self._conn.execute(
            """INSERT INTO abstention_counts(model_id, asset, reason, n) VALUES (?,?,?,1)
               ON CONFLICT(model_id, asset, reason) DO UPDATE SET n=n+1""",
            (model_id, symbol, reason),
        )

    def settle_ledger(self, now_ms: int) -> int:
        settled = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM prediction_ledger WHERE state='PENDING' AND legacy=0"
            ).fetchall()
            for row in rows:
                step = STEP_MS[row["timeframe"]]
                decision_open = int(row["decision_ts"]) - step
                nxt = self._conn.execute(
                    """SELECT open_time_ms, open, close FROM discovery_candles
                       WHERE symbol=? AND interval=? AND open_time_ms > ?
                       ORDER BY open_time_ms LIMIT 1""",
                    (row["asset"], row["timeframe"], int(row["written_at_ms"])),
                ).fetchone()
                if nxt is None:
                    continue
                if row["entry_reference_price"] is None:
                    self._conn.execute(
                        """UPDATE prediction_ledger SET entry_reference_price=?, entry_reference_ts=?
                           WHERE prediction_id=? AND entry_reference_price IS NULL AND state='PENDING'""",
                        (nxt["open"], nxt["open_time_ms"], row["prediction_id"]),
                    )
                    row = self._conn.execute(
                        "SELECT * FROM prediction_ledger WHERE prediction_id=?",
                        (row["prediction_id"],),
                    ).fetchone()
                if now_ms < int(nxt["open_time_ms"]) + step:
                    continue
                entry = row["entry_reference_price"]
                if entry is None:
                    continue
                direction = int(row["direction"])
                exec_move = float(nxt["close"]) - float(entry)
                theo_move = float(nxt["close"]) - float(row["price_at_decision"])
                tie = 1 if exec_move == 0 else 0
                exec_win = 0 if tie else int((direction > 0 and exec_move > 0) or (direction < 0 and exec_move < 0))
                theo_win = 0 if theo_move == 0 else int((direction > 0 and theo_move > 0) or (direction < 0 and theo_move < 0))
                outcome = "TIE" if tie else ("WIN" if exec_win else "LOSS")
                self._conn.execute(
                    """UPDATE prediction_ledger
                       SET state='SETTLED', outcome=?, theoretical_win=?, executable_win=?, tie=?, settled_at_ms=?
                       WHERE prediction_id=? AND state='PENDING'""",
                    (outcome, theo_win, exec_win, tie, now_ms, row["prediction_id"]),
                )
                settled += 1
            self._conn.commit()
        return settled

    def ledger_summary(self) -> dict:
        with self._lock:
            self._migrate_methodology()
            reg = self._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger").fetchone()["n"]
            pending = self._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger WHERE state='PENDING'").fetchone()["n"]
            ties = self._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger WHERE tie=1").fetchone()["n"]
            settled = self._conn.execute("SELECT COUNT(*) AS n FROM prediction_ledger WHERE state='SETTLED'").fetchone()["n"]
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_trades)")}
            legacy = 0
            if "legacy" in cols:
                legacy = self._conn.execute("SELECT COUNT(*) AS n FROM discovery_trades WHERE legacy=1").fetchone()["n"]
            abst = self._conn.execute("SELECT COALESCE(SUM(n),0) AS n FROM abstention_counts").fetchone()["n"]
            before = self._conn.execute(
                """SELECT COUNT(*) AS n FROM prediction_ledger
                   WHERE written_at_ms < decision_ts + CASE timeframe WHEN '5m' THEN 300000 WHEN '15m' THEN 900000 ELSE 1800000 END"""
            ).fetchone()["n"]
        return {
            "registered": reg,
            "pending": pending,
            "settled": settled,
            "ties": ties,
            "legacy_discovery_trades": legacy,
            "abstentions_aggregated": abst,
            "written_before_outcome": before,
            "tie_rule": "empate = perda na certificacao enquanto a regra da corretora for desconhecida",
            "abstention_storage": "abstencoes agregadas por modelo, ativo e motivo",
        }


    def _ensure_abstention_cursor(self) -> None:
        self._conn.execute(
            """CREATE TABLE IF NOT EXISTS abstention_cursor (
                model_id TEXT NOT NULL, asset TEXT NOT NULL, last_decision_ts INTEGER NOT NULL,
                PRIMARY KEY (model_id, asset)
            )"""
        )

    def _register_variant(self, model_id: str, created_at_ms: int) -> None:
        self._conn.execute(
            "INSERT OR IGNORE INTO variant_registry(model_id, created_at_ms, retired) VALUES (?,?,0)",
            (model_id, created_at_ms),
        )

    def certification(self) -> dict:
        with self._lock:
            self._migrate_methodology()
            registry_n = self._conn.execute(
                "SELECT COUNT(*) AS n FROM variant_registry WHERE model_id NOT IN "
                "(SELECT id FROM discovery_variants WHERE COALESCE(retire_reason, '')='duplicado_modelo_congelado')"
            ).fetchone()["n"]
            m = max(1, int(registry_n))
            alpha_adj = ALPHA / m
            variants = self._conn.execute(
                "SELECT * FROM discovery_variants"
            ).fetchall()
            results = []
            for cand in variants:
                results.append(self._certify_one(cand, alpha_adj, m))
        return {
            "registry_size": m,
            "alpha": ALPHA,
            "alpha_adjusted": alpha_adj,
            "multiple_testing": "bonferroni_sobre_registro_global_incluindo_retirados",
            "checkpoints": list(CHECKPOINTS),
            "required_sample": dict(REQUIRED_SAMPLE),
            "screening_minimum": MIN_TRADES,
            "bootstrap": _bootstrap_method(alpha_adj),
            "bootstrap_n": _bootstrap_resamples(alpha_adj) if _bootstrap_method(alpha_adj) == "time_block_bootstrap" else 0,
            "bootstrap_cap": BOOTSTRAP_CAP,
            "bootstrap_needed": _bootstrap_needed(alpha_adj),
            "learner_certifies": False,
            "variants": results,
        }

    def _certify_one(self, cand, alpha_adj: float, registry_n: int) -> dict:
        family = cand["family"]
        domain = cand["domain"]
        rows = self._conn.execute(
            """SELECT decision_ts, executable_win, tie, observed_payout, asset
               FROM prediction_ledger
               WHERE model_id=? AND legacy=0 AND state='SETTLED' AND phase='FROZEN_PROSPECTIVE'
                 AND entry_reference_ts IS NOT NULL AND entry_reference_ts > written_at_ms
               ORDER BY decision_ts, asset""",
            (cand["id"],),
        ).fetchall()
        n = len(rows)
        required = REQUIRED_SAMPLE.get(domain)
        reached = [c for c in CHECKPOINTS if c <= n]
        checkpoint = reached[-1] if reached else None
        base = {
            "id": cand["id"],
            "family": family,
            "domain": domain,
            "settled": n,
            "checkpoint": checkpoint,
            "required_sample": required,
            "certifying": family != "online_logit",
        }
        genome = self._genome_of(cand)
        learner = family == "online_logit" or any(tool["family"] == "online_logit" for tool in genome.get("tools", []))
        base["certifying"] = not learner
        if learner:
            base["status"] = "NAO_CERTIFICA"
            base["reason"] = "aprendiz online adaptativo pode ser acompanhado, mas nao certifica"
            return base
        if checkpoint is None or required is None or checkpoint < max(MIN_TRADES, required):
            base["status"] = "INCONCLUSIVO"
            base["reason"] = "amostra insuficiente ou fora de checkpoint predefinido"
            return base
        sample = rows[:checkpoint]
        if any(r["observed_payout"] is None for r in sample):
            base["status"] = "INCONCLUSIVO"
            base["reason"] = "payout desconhecido: sem certificacao economica"
            return base
        wins = [0 if int(r["tie"] or 0) == 1 else int(r["executable_win"] or 0) for r in sample]
        payouts = [float(r["observed_payout"]) for r in sample]
        acc = sum(wins) / len(wins)
        be = sum(1.0 / (1.0 + p) for p in payouts) / len(payouts)
        net = sum((payouts[i] if wins[i] else -1.0) for i in range(len(wins)))
        lb = _block_bootstrap_lower(sample, wins, alpha_adj)
        base.update({
            "evaluated_n": checkpoint,
            "accuracy_executable": round(acc, 4),
            "breakeven": round(be, 4),
            "net_usd": round(net, 2),
            "bootstrap_lower": None if lb is None else round(lb, 4),
            "ties": sum(int(r["tie"] or 0) for r in sample),
        })
        if lb is not None and lb > be and net > 0:
            base["status"] = "CERTIFICADO"
            base["reason"] = "limite inferior do bootstrap por blocos acima do breakeven no checkpoint"
        elif net <= 0:
            base["status"] = "NAO_PASSOU"
            base["reason"] = "resultado economico nao positivo; resultado negativo preservado"
        else:
            base["status"] = "INCONCLUSIVO"
            base["reason"] = "limite inferior nao supera o breakeven"
        return base
    def _candle_counts(self) -> dict:
        out = {}
        for row in self._conn.execute("SELECT domain, interval, COUNT(*) AS n, COUNT(DISTINCT symbol) AS symbols, MAX(open_time_ms) AS last_open FROM discovery_candles GROUP BY domain, interval"):
            out[f"{row['domain']}:{row['interval']}"] = {"candles": row["n"], "symbols": row["symbols"], "last_open_ms": row["last_open"]}
        return out

    def _core_active_count(self, out: list[dict]) -> int:
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_variants)")}
        if "cohort" not in cols:
            return sum(1 for c in out if c["active"])
        classic = {
            r["id"]
            for r in self._conn.execute("SELECT id FROM discovery_variants WHERE cohort IN ('classic_tools', 'frozen_combined')")
        }
        return sum(1 for c in out if c["active"] and c["id"] not in classic)

    def _classic_active_count(self) -> int:
        cols = {r[1] for r in self._conn.execute("PRAGMA table_info(discovery_variants)")}
        if "cohort" not in cols:
            return 0
        return int(self._conn.execute(
            "SELECT COUNT(*) AS n FROM discovery_variants WHERE active=1 AND cohort='classic_tools'"
        ).fetchone()["n"])


    def status(self) -> dict[str, Any]:
        with self._lock:
            ever = self._conn.execute(
                "SELECT COUNT(*) AS n FROM discovery_variants WHERE COALESCE(retire_reason, '') != 'duplicado_modelo_congelado'"
            ).fetchone()["n"]
            m = max(1, int(ever))
            z = _norm_sf_inv(ALPHA / m)
            rows = self._conn.execute("SELECT * FROM discovery_variants ORDER BY created_at_ms, id").fetchall()
            out = []
            found = []
            for cand in rows:
                st = self._stats(cand["id"])
                n, wins, net = st["n"], st["wins"], st["net"]
                acc, be = st["acc"], st["be"]
                trades = st["trades"]
                clusters = {}
                for tr in trades:
                    clusters.setdefault(int(tr["decision_open_ms"]), []).append(tr)
                cluster_rows = []
                for ts in sorted(clusters):
                    group = clusters[ts]
                    cw = sum(int(x["win"]) for x in group)
                    cluster_rows.append({
                        "win": 1 if cw * 2 > len(group) else 0,
                        "pnl": sum(float(x["pnl"]) for x in group) / len(group),
                        "payout": sum(float(x["payout"]) for x in group) / len(group),
                    })
                n_eff = len(cluster_rows)
                wins_eff = sum(c["win"] for c in cluster_rows)
                lb = wilson_lower(wins_eff, n_eff, z) if n_eff else None
                stable = False
                if n_eff >= MIN_TRADES:
                    mid = n_eff // 2
                    stable = True
                    for half in (cluster_rows[:mid], cluster_rows[mid:]):
                        hn = len(half)
                        if hn == 0:
                            stable = False
                            break
                        hacc = sum(int(t["win"]) for t in half) / hn
                        hbe = sum(1 / (1 + float(t["payout"])) for t in half) / hn
                        hnet = sum(float(t["pnl"]) for t in half)
                        if not (hacc > hbe and hnet > 0):
                            stable = False
                            break
                if n_eff < MIN_TRADES:
                    state = "COLETANDO"
                elif lb is not None and be is not None and lb > be and net > 0 and stable:
                    state = "DESENVOLVIMENTO_NAO_CERTIFICA"
                else:
                    state = "NAO_PASSOU"
                item = {
                    "id": cand["id"],
                    "family": cand["family"],
                    "domain": cand["domain"],
                    "interval": cand["interval"],
                    "param": cand["param"],
                    "parent_id": cand["parent_id"],
                    "created_at_ms": cand["created_at_ms"],
                    "active": bool(cand["active"]),
                    "retire_reason": cand["retire_reason"],
                    "trades": n,
                    "independent_clusters": n_eff,
                    "wins": wins,
                    "accuracy": None if acc is None else round(acc, 4),
                    "breakeven": None if be is None else round(be, 4),
                    "wilson_lower": None if lb is None else round(lb, 4),
                    "net_usd": round(net, 2),
                    "stable_halves": stable,
                    "status": state,
                    "proven": False,
                    "label": "NAO_PROVADO",
                    "payout_label": PAYOUT_LABEL,
                }
                out.append(item)
                if False and state == "ENCONTRADO":
                    found.append(item["id"])
            leaders = sorted(
                [c for c in out if c["trades"] > 0],
                key=lambda c: (c["net_usd"], c["accuracy"] or 0, c["trades"]),
                reverse=True,
            )[:5]
            for c in leaders:
                c["label"] = "NAO_PROVADO"
        return {
            "shadow_only": True,
            "DECISION": "AGUARDAR",
            "REAL_ORDERS": 0,
            "cost": "R$ 0",
            "auto_enable_trading": False,
            "evolutionary": True,
            "prospective_only": True,
            "min_trades": MIN_TRADES,
            "active_cap": ACTIVE_CAP,
            "active_count": self._core_active_count(out),
            "classic_cohort_cap": CLASSIC_COHORT_CAP,
            "classic_cohort_active": self._classic_active_count(),
            "variants_ever_tried": ever,
            "families": list(FAMILIES),
            "multiple_testing": {
                "method": "wilson_one_sided_bonferroni",
                "alpha": ALPHA,
                "variants_ever_tried": ever,
                "z": round(z, 4),
            },
            "assets": {"XGLOBAL_OTC": list(OTC_ASSETS), "XGLOBAL_REAL": list(REAL_ASSETS)},
            "intervals": list(INTERVALS),
            "poll_interval_s": POLL_INTERVAL_S,
            "evolve_every_hours": EVOLVE_EVERY_MS / 3600_000,
            "last_poll_ms": self.last_poll_ms,
            "last_report": self.last_report,
            "ledger": self.ledger_summary(),
            "certification": self.certification(),
            "phases": {
                "development": "discovery_trades retrospectivos, inclusive legado; nao certificam",
                "validation": "nao usada para certificar",
                "frozen_prospective": "prediction_ledger gravado antes do resultado",
            },
            "candle_counts": self._candle_counts(),
            "search_space": search_space_note(),
            "otc_payout": {"value": 0.93, "label": PAYOUT_LABEL, "source": "OWNER_OBSERVED_SCREENSHOTS_XGLOBALBROKER_COM 2026-12-19"},
            "found": found,
            "found_count": len(found),
            "top_candidates": leaders,
            "candidates": out,
            "note": "Pesquisa sombra evolutiva. Top candidatos aparecem mesmo sem prova e ficam NAO_PROVADO até passar a barra. Payouts observados em 2026-12-19, podem mudar. Nada é ligado automaticamente.",
        }


async def _fetch(client, symbol: str, market: str, interval: str, start_ms: int, end_ms: int) -> list:
    if symbol not in OTC_ASSETS and symbol not in REAL_ASSETS:
        raise ValueError("símbolo fora da biblioteca de pesquisa")
    if interval not in INTERVALS:
        raise ValueError("intervalo fora da biblioteca de pesquisa")
    if market not in {"otc", "crypto", "forex"}:
        raise ValueError("mercado inválido")
    guard_rest(CANDLES_URL)
    get_gate().require_operation(
        SourceCategory.MARKET_DATA,
        "xglobal_method_discovery",
        "fetch_candles",
        "method_discovery._fetch",
        url=CANDLES_URL,
    )
    params = {
        "symbol": symbol,
        "slot": SLOT,
        "type": market,
        "interval": interval,
        "startTime": int(start_ms),
        "endTime": int(end_ms),
    }
    response = await client.get(CANDLES_URL, params=params)
    received = int(time.time() * 1000)
    if response.status_code == 401:
        raise RuntimeError("401 no agregador — sem tentativa de contorno")
    response.raise_for_status()
    body = response.json()
    rows = body.get("data") if isinstance(body, dict) else None
    if not isinstance(rows, list):
        raise RuntimeError("resposta de candles sem lista data")
    candles = []
    for row in rows:
        try:
            candle = rest_candle(row, symbol, interval, received)
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if candle.integrity_ok and candle.complete:
            candles.append(candle)
    candles.sort(key=lambda c: c.open_time_ms)
    return candles


def poll_and_score_sync(engine: MethodDiscovery) -> dict[str, Any]:
    return asyncio.run(engine.poll_and_score())
