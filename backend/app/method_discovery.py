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

import httpx

from .safety import ASSETS
from .xglobal import CANDLES_URL, SLOT, guard_rest, rest_candle

log = logging.getLogger("titan.method_discovery")

POLL_INTERVAL_S = 300.0
EVOLVE_EVERY_MS = 6 * 3600_000
ACTIVE_CAP = 16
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
BOOTSTRAP_N = 200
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
)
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
    flag = os.environ.get("TITAN_METHOD_DISCOVERY", "1").strip().lower()
    return flag not in {"0", "off", "false", "no"}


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
    for family in FAMILIES:
        for domain in DOMAINS:
            for interval in INTERVALS:
                for param in PARAMS[family]:
                    out.append({"family": family, "domain": domain, "interval": interval, "param": int(param)})
    return out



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
    rng = random.Random(199)
    stats = []
    bcount = len(keys)
    for _ in range(BOOTSTRAP_N):
        picked = [keys[rng.randrange(bcount)] for _ in range(bcount)]
        vals = [w for k in picked for w in blocks[k]]
        stats.append(sum(vals) / len(vals) if vals else 0.0)
    stats.sort()
    idx = int(alpha * len(stats))
    if idx >= len(stats):
        idx = len(stats) - 1
    return stats[idx]


class MethodDiscovery:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(_SCHEMA)
        self.last_poll_ms: int | None = None
        self.last_report: dict[str, Any] | None = None
        self._seed_if_empty()
        with self._lock:
            self._migrate_methodology()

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
            for family in FAMILIES:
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
        raw = f"{seq}|{_genome_key(genome)}|{now}"
        vid = "v" + hashlib.sha256(raw.encode()).hexdigest()[:12]
        self._conn.execute(
            """INSERT INTO discovery_variants
               (id, genome, family, domain, interval, param, created_at_ms, parent_id, active)
               VALUES (?,?,?,?,?,?,?,?,1)""",
            (vid, _genome_key(genome), genome["family"], genome["domain"], genome["interval"], int(genome["param"]), now, parent_id),
        )
        self._register_variant(vid, now)
        return vid

    async def poll_and_score(self, now_ms: int | None = None) -> dict[str, Any]:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        report: dict[str, Any] = {"fetched": 0, "inserted": 0, "errors": [], "requests": 0}
        headers = {"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}
        async with httpx.AsyncClient(headers=headers, timeout=20) as client:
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
        self.maybe_evolve(now_ms)
        self.last_poll_ms = now_ms
        self.last_report = report
        return report

    def _store(self, symbol: str, interval: str, candles: list) -> int:
        domain = _domain(symbol)
        inserted = 0
        with self._lock:
            for c in candles:
                if not c.complete or not c.integrity_ok or c.source != "REST_HISTORICAL":
                    continue
                cur = self._conn.execute(
                    """INSERT OR IGNORE INTO discovery_candles
                       (symbol, domain, interval, open_time_ms, open, high, low, close)
                       VALUES (?,?,?,?,?,?,?,?)""",
                    (symbol, domain, interval, c.open_time_ms, c.open, c.high, c.low, c.close),
                )
                inserted += int(cur.rowcount == 1)
            cutoff = int(time.time() * 1000) - 8 * 86400_000
            self._conn.execute("DELETE FROM discovery_candles WHERE open_time_ms < ?", (cutoff,))
            self._conn.commit()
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

    def score_new(self) -> int:
        added = 0
        with self._lock:
            breadth = self._breadth_maps()
            for cand in self._active():
                symbols = OTC_ASSETS if cand["domain"] == "XGLOBAL_OTC" else REAL_ASSETS
                for symbol in symbols:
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
            if cand["family"] == "online_logit":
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

    def _features(self, bars, i) -> tuple[float, float, float]:
        prev = _sign(bars[i]["close"] - bars[i - 1]["close"])
        rng = bars[i]["high"] - bars[i]["low"]
        clv = 0.0 if rng <= 0 else ((bars[i]["close"] - bars[i]["low"]) / rng) * 2 - 1
        mom = _sign(bars[i]["close"] - bars[i - 3]["close"]) if i >= 3 else 0
        return float(prev), float(clv), float(mom)

    def _record_weakness(self, bars, i, lost: bool) -> None:
        prev, clv, mom = self._features(bars, i)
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
            "SELECT w0, w1, w2, w3, updates FROM discovery_online WHERE candidate_id=? AND symbol=?",
            (cid, symbol),
        ).fetchone()
        w = [0.0, 0.0, 0.0, 0.0] if row is None else [row["w0"], row["w1"], row["w2"], row["w3"]]
        updates = 0 if row is None else int(row["updates"])
        x = (1.0,) + self._features(bars, i)
        z = sum(wj * xj for wj, xj in zip(w, x))
        p = 1 / (1 + math.exp(-max(-20, min(20, z))))
        y = 1.0 if outcome > 0 else 0.0
        lr = 0.05 * float(emphasis)
        for k in range(4):
            w[k] += lr * (y - p) * x[k]
        self._conn.execute(
            """INSERT INTO discovery_online(candidate_id, symbol, w0, w1, w2, w3, updates)
               VALUES (?,?,?,?,?,?,?)
               ON CONFLICT(candidate_id, symbol) DO UPDATE SET
                 w0=excluded.w0, w1=excluded.w1, w2=excluded.w2, w3=excluded.w3, updates=excluded.updates""",
            (cid, symbol, w[0], w[1], w[2], w[3], updates + 1),
        )

    def _signal(self, cand, bars, i, symbol, breadth) -> int:
        family = cand["family"]
        param = int(cand["param"])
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
                "SELECT w0, w1, w2, w3, updates FROM discovery_online WHERE candidate_id=? AND symbol=?",
                (cand["id"], symbol),
            ).fetchone()
            if row is None or int(row["updates"]) < 20:
                return 0
            x = (1.0,) + self._features(bars, i)
            z = row["w0"] * x[0] + row["w1"] * x[1] + row["w2"] * x[2] + row["w3"] * x[3]
            p = 1 / (1 + math.exp(-max(-20, min(20, z))))
            margin = 0.04 * param
            if p >= 0.5 + margin:
                return 1
            if p <= 0.5 - margin:
                return -1
            return 0
        return 0

    def _stats(self, cid: str) -> dict[str, Any]:
        trades = self._conn.execute(
            """SELECT win, pnl, payout FROM discovery_trades
               WHERE candidate_id=? ORDER BY decision_open_ms, symbol""",
            (cid,),
        ).fetchall()
        n = len(trades)
        wins = sum(int(t["win"]) for t in trades)
        net = sum(float(t["pnl"]) for t in trades)
        acc = wins / n if n else None
        be = (sum(1 / (1 + float(t["payout"])) for t in trades) / n) if n else None
        return {"trades": trades, "n": n, "wins": wins, "net": net, "acc": acc, "be": be}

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
        active = list(self._active())
        scored = []
        for cand in active:
            st = self._stats(cand["id"])
            scored.append((cand, st))
            if st["n"] >= 60 and st["be"] is not None and st["acc"] is not None:
                if st["net"] <= -15 or st["acc"] < st["be"] - 0.05:
                    self._conn.execute(
                        "UPDATE discovery_variants SET active=0, retired_at_ms=?, retire_reason=? WHERE id=?",
                        (now_ms, "perdedor_claro", cand["id"]),
                    )
                    self._conn.execute(
                        "UPDATE variant_registry SET retired=1 WHERE model_id=?",
                        (cand["id"],),
                    )
        active = list(self._active())
        ranked = []
        for cand in active:
            st = self._stats(cand["id"])
            ranked.append((st["net"] if st["n"] else -1e9, st["n"], cand))
        ranked.sort(key=lambda x: (x[0], x[1]), reverse=True)
        tried = {r["genome"] for r in self._conn.execute("SELECT genome FROM discovery_variants")}
        slots = ACTIVE_CAP - len(active)
        parents = [item[2] for item in ranked[:3]]
        made = 0
        for parent in parents:
            if made >= slots:
                break
            child = self._mutate(parent, tried)
            if child is None:
                continue
            self._insert_variant(child, now_ms, parent["id"])
            tried.add(_genome_key(child))
            made += 1
        pool = [g for g in _all_genomes() if _genome_key(g) not in tried]
        random.Random(now_ms).shuffle(pool)
        for g in pool:
            if made >= slots:
                break
            self._insert_variant(g, now_ms, None)
            tried.add(_genome_key(g))
            made += 1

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
            if i + 1 < len(bars) and bars[i + 1]["open_time_ms"] == a["open_time_ms"] + step:
                nxt = bars[i + 1]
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
                       WHERE symbol=? AND interval=? AND open_time_ms=?""",
                    (row["asset"], row["timeframe"], decision_open + step),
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
            registry_n = self._conn.execute("SELECT COUNT(*) AS n FROM variant_registry").fetchone()["n"]
            m = max(1, int(registry_n))
            alpha_adj = ALPHA / m
            variants = self._conn.execute(
                "SELECT id, family, domain, interval, active FROM discovery_variants"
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
            "bootstrap": "time_block_one_sided_lower_bound",
            "bootstrap_n": BOOTSTRAP_N,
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
        if family == "online_logit":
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

    def status(self) -> dict[str, Any]:
        with self._lock:
            ever = self._conn.execute("SELECT COUNT(*) AS n FROM discovery_variants").fetchone()["n"]
            m = max(1, int(ever))
            z = _norm_sf_inv(ALPHA / m)
            rows = self._conn.execute("SELECT * FROM discovery_variants ORDER BY created_at_ms, id").fetchall()
            out = []
            found = []
            for cand in rows:
                st = self._stats(cand["id"])
                n, wins, net = st["n"], st["wins"], st["net"]
                acc, be = st["acc"], st["be"]
                lb = wilson_lower(wins, n, z) if n else None
                stable = False
                trades = st["trades"]
                if n >= MIN_TRADES:
                    mid = n // 2
                    stable = True
                    for half in (trades[:mid], trades[mid:]):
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
                if n < MIN_TRADES:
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
            "active_count": sum(1 for c in out if c["active"]),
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
