"""Scanner dinâmico de TODOS os ativos abertos + seletor flexível Top-N / ALL.

- Aceita qualquer símbolo OTC válido vindo da ponte somente leitura (/api/bridge/candles),
  sem o teto fixo de 10 ativos de `safety.ASSETS` (que continua sendo o universo do feed ao vivo).
- Normalização canônica de símbolos: "eur/usd (otc)", "EURUSD-OTC", "EURUSD_OTC", "EURUSD.OTC"
  viram sempre "EURUSD.OTC" (nunca cria entradas duplicadas do mesmo ativo).
- Deduplicação por (symbol, interval, open_time_ms) reutilizando Store.insert_candle (PRIMARY KEY).
- Isolamento por ativo: toda leitura é agrupada pelo símbolo canônico da própria linha.
- Ativos com marketClosed=True são excluídos automaticamente.
- Ranking honesto: só qualifica ativo aberto com amostra mínima de candles reais e de
  resultados liquidados (learning_samples WIN/LOSS). Sem dados => selected_assets=[] e AGUARDAR.

REAL_ORDERS=0 | DECISION=AGUARDAR | MARTINGALE=1.0x_HARD_BLOCKED | custo R$ 0
"""

from __future__ import annotations

import math
import re
import time
from typing import Any

from .candles import Candle, check_integrity
from .protocol import INTERVAL_MS

MIN_CANDLES = 30
MIN_OUTCOMES = 30
MIN_HIT_RATE = 0.5
DEFAULT_PAYOUT = 0.80  # payout hipotético usado só para estimar vantagem quando não há payout real
MAX_ASSETS_PER_REQUEST = 500
MAX_CANDLES_PER_REQUEST = 20000
ALLOWED_INTERVALS = ("1m",)

_OTC_SUFFIX = re.compile(r"[\s._/\-]*\(?\s*OTC\s*\)?\s*$")
_ALLOWED_RAW = re.compile(r"^[A-Za-z0-9\s._/\-()]+$")
_BASE_OK = re.compile(r"^[A-Z0-9]{2,24}$")


def canonical_symbol(raw: Any) -> str | None:
    """Normaliza um símbolo para a forma canônica BASE.OTC (ou BASE se não houver sufixo OTC).

    Retorna None para entradas inválidas (caracteres perigosos, vazio, longo demais).
    """
    if not isinstance(raw, str):
        return None
    text = raw.strip().upper()
    if not text or len(text) > 64 or not _ALLOWED_RAW.match(text):
        return None
    if ".." in text or text.startswith("/") or "//" in text:
        return None
    is_otc = False
    m = _OTC_SUFFIX.search(text)
    if m and m.start() > 0:
        is_otc = True
        text = text[: m.start()]
    base = re.sub(r"[^A-Z0-9]", "", text)
    if not _BASE_OK.match(base):
        return None
    return f"{base}.OTC" if is_otc else base


def _ensure_flags_table(store) -> None:
    store._conn.execute(
        """CREATE TABLE IF NOT EXISTS bridge_asset_flags (
             symbol TEXT PRIMARY KEY,
             market_closed INTEGER NOT NULL,
             updated_at_ms INTEGER NOT NULL
           )"""
    )


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _wilson_lower(wins: int, n: int, z: float = 1.96) -> float | None:
    if n <= 0:
        return None
    p = wins / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    margin = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return max(0.0, (centre - margin) / denom)


class IngestRejected(ValueError):
    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def _asset_blocks(body: Any) -> list[dict]:
    if not isinstance(body, dict):
        raise IngestRejected("PAYLOAD_INVALID")
    if "assets" in body:
        assets = body.get("assets")
        if not isinstance(assets, list) or not assets:
            raise IngestRejected("ASSETS_INVALID")
        if len(assets) > MAX_ASSETS_PER_REQUEST:
            raise IngestRejected("TOO_MANY_ASSETS")
        if not all(isinstance(a, dict) for a in assets):
            raise IngestRejected("ASSET_BLOCK_INVALID")
        return assets
    return [body]


def ingest_bridge_candles(store, body: Any, *, now_ms: int | None = None) -> dict[str, Any]:
    """Grava candles somente leitura enviados pela ponte, para qualquer ativo OTC válido."""
    now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
    blocks = _asset_blocks(body)
    total_rows = sum(len(b.get("candles") or []) for b in blocks if isinstance(b.get("candles") or [], list))
    if total_rows > MAX_CANDLES_PER_REQUEST:
        raise IngestRejected("TOO_MANY_CANDLES")

    per_asset: dict[str, dict[str, Any]] = {}
    rejected_symbols: list[dict[str, Any]] = []
    flags: dict[str, bool] = {}
    inserted = duplicates = conflicts = rejected_candles = 0

    for block in blocks:
        raw_symbol = block.get("symbol")
        symbol = canonical_symbol(raw_symbol)
        if symbol is None:
            rejected_symbols.append({"symbol": str(raw_symbol)[:64], "reason": "SYMBOL_INVALID"})
            continue
        interval = str(block.get("interval") or "1m").strip().lower()
        if interval not in ALLOWED_INTERVALS:
            rejected_symbols.append({"symbol": symbol, "reason": "INTERVAL_INVALID"})
            continue
        closed_raw = block.get("marketClosed", block.get("market_closed"))
        if closed_raw is not None:
            if not isinstance(closed_raw, bool):
                rejected_symbols.append({"symbol": symbol, "reason": "MARKET_CLOSED_INVALID"})
                continue
            # Se qualquer alias do mesmo ativo disser fechado, prevalece fechado.
            flags[symbol] = bool(flags.get(symbol, False) or closed_raw)
        rows = block.get("candles") or []
        if not isinstance(rows, list):
            rejected_symbols.append({"symbol": symbol, "reason": "CANDLES_INVALID"})
            continue
        stat = per_asset.setdefault(
            symbol,
            {"symbol": symbol, "aliases": [], "received": 0, "inserted": 0, "duplicates": 0, "conflicts": 0, "rejected": 0},
        )
        alias = raw_symbol.strip() if isinstance(raw_symbol, str) else str(raw_symbol)
        if alias not in stat["aliases"]:
            stat["aliases"].append(alias)
        source = block.get("source") or "REST_HISTORICAL"
        if source not in ("LIVE_WS", "REST_HISTORICAL", "MIXED"):
            source = None
        for row in rows:
            stat["received"] += 1
            candle = _build_candle(row, symbol, interval, source, now_ms)
            if candle is None:
                stat["rejected"] += 1
                rejected_candles += 1
                continue
            existing_hash = _existing_market_hash(store, candle)
            ok = store.insert_candle(candle)
            if ok:
                stat["inserted"] += 1
                inserted += 1
            else:
                if existing_hash is not None and existing_hash != candle.market_content_sha256():
                    stat["conflicts"] += 1
                    conflicts += 1
                else:
                    stat["duplicates"] += 1
                    duplicates += 1

    if flags:
        with store._lock:
            _ensure_flags_table(store)
            for sym, closed in flags.items():
                store._conn.execute(
                    """INSERT INTO bridge_asset_flags (symbol, market_closed, updated_at_ms) VALUES (?,?,?)
                       ON CONFLICT(symbol) DO UPDATE SET market_closed=excluded.market_closed,
                       updated_at_ms=excluded.updated_at_ms""",
                    (sym, 1 if closed else 0, now_ms),
                )
            store._conn.commit()

    assets = sorted(per_asset.values(), key=lambda a: a["symbol"])
    for a in assets:
        a["market_closed"] = flags.get(a["symbol"])
    return {
        "ok": not rejected_symbols and rejected_candles == 0,
        "read_only": True,
        "real_orders": 0,
        "decision": "AGUARDAR",
        "assets_received": len(blocks),
        "distinct_assets_accepted": len(assets),
        "inserted": inserted,
        "duplicates_ignored": duplicates,
        "conflicts_not_overwritten": conflicts,
        "rejected_candles": rejected_candles,
        "rejected_symbols": rejected_symbols,
        "assets": assets,
        "asset_cap": None,
    }


def _existing_market_hash(store, candle: Candle) -> str | None:
    with store._lock:
        row = store._conn.execute(
            "SELECT symbol, interval, open_time_ms, open, high, low, close, volume, source, received_at_ms FROM candles WHERE symbol=? AND interval=? AND open_time_ms=?",
            (candle.symbol, candle.interval, candle.open_time_ms),
        ).fetchone()
    if row is None:
        return None
    return Candle(
        symbol=row[0], interval=row[1], open_time_ms=int(row[2]), open=float(row[3]), high=float(row[4]),
        low=float(row[5]), close=float(row[6]), volume=float(row[7]), source=row[8], received_at_ms=int(row[9]),
    ).market_content_sha256()


def _build_candle(row: Any, symbol: str, interval: str, source: str | None, now_ms: int) -> Candle | None:
    if not isinstance(row, dict) or source is None:
        return None
    # Isolamento: se a linha declarar um símbolo, ele precisa ser o mesmo ativo canônico do bloco.
    if "symbol" in row and row.get("symbol") is not None:
        if canonical_symbol(row.get("symbol")) != symbol:
            return None
    t = row.get("open_time_ms", row.get("time", row.get("t")))
    if isinstance(t, bool) or not isinstance(t, int):
        tf = _num(t)
        if tf is None or tf != int(tf):
            return None
        t = int(tf)
    if t <= 0:
        return None
    if t < 10**11:  # segundos -> ms
        t *= 1000
    o, h, l, c = (_num(row.get(k)) for k in ("open", "high", "low", "close"))
    v = _num(row.get("volume", 0))
    if None in (o, h, l, c) or v is None:
        return None
    candle = Candle(
        symbol=symbol, interval=interval, open_time_ms=int(t),
        open=o, high=h, low=l, close=c, volume=v, source=source, received_at_ms=now_ms,
    )
    checked = check_integrity(candle, now_ms=now_ms)
    if not checked.integrity_ok or not checked.complete:
        return None
    if interval not in INTERVAL_MS:
        return None
    return checked


def _table_exists(store, name: str) -> bool:
    row = store._conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def parse_limit(limit: Any) -> int | None:
    """None => ALL. Inteiro >= 1 => Top-N. 0 ou 'all' => ALL."""
    if limit is None:
        return None
    if isinstance(limit, str):
        text = limit.strip().lower()
        if text in ("", "all", "todos", "tudo"):
            return None
        if not re.fullmatch(r"\d{1,4}", text):
            raise ValueError("LIMIT_INVALID")
        limit = int(text)
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 0:
        raise ValueError("LIMIT_INVALID")
    return None if limit == 0 else limit


def rank_open_assets(hub, limit: Any = None, *, alias_top_one: bool = False) -> dict[str, Any]:
    """Passagem única: 3 consultas agregadas, agrupamento por símbolo canônico, ordenação."""
    t0 = time.perf_counter()
    n_limit = 1 if alias_top_one else parse_limit(limit)
    store = hub.store

    candle_counts: dict[str, int] = {}
    outcomes: dict[str, dict[str, Any]] = {}
    closed: set[str] = set()

    with store._lock:
        for row in store._conn.execute(
            """SELECT symbol, COUNT(*) AS n FROM candles
               WHERE interval='1m' AND complete=1 AND integrity_ok=1 GROUP BY symbol"""
        ).fetchall():
            sym = canonical_symbol(row[0]) or str(row[0])
            candle_counts[sym] = candle_counts.get(sym, 0) + int(row[1])
        for row in store._conn.execute(
            "SELECT symbol, method, result, regime FROM learning_samples WHERE result IN ('WIN','LOSS')"
        ).fetchall():
            sym = canonical_symbol(row[0]) or str(row[0])
            bucket = outcomes.setdefault(sym, {"wins": 0, "n": 0, "methods": {}, "regimes": {}})
            win = row[2] == "WIN"
            bucket["n"] += 1
            bucket["wins"] += 1 if win else 0
            method = str(row[1] or "").strip() or "UNKNOWN"
            m = bucket["methods"].setdefault(method, [0, 0])
            m[1] += 1
            m[0] += 1 if win else 0
            if row[3]:
                reg = str(row[3])
                bucket["regimes"][reg] = bucket["regimes"].get(reg, 0) + 1
        if _table_exists(store, "bridge_asset_flags"):
            for row in store._conn.execute(
                "SELECT symbol FROM bridge_asset_flags WHERE market_closed=1"
            ).fetchall():
                closed.add(canonical_symbol(row[0]) or str(row[0]))
    for sym in getattr(hub, "market_closed_symbols", None) or set():
        closed.add(canonical_symbol(sym) or str(sym))

    universe = sorted(set(candle_counts) | set(outcomes))
    excluded_closed = sorted(s for s in universe if s in closed)
    open_assets = [s for s in universe if s not in closed]

    ranking: list[dict[str, Any]] = []
    qualified: list[dict[str, Any]] = []
    for sym in open_assets:
        candles_n = candle_counts.get(sym, 0)
        oc = outcomes.get(sym) or {"wins": 0, "n": 0, "methods": {}, "regimes": {}}
        n = oc["n"]
        wins = oc["wins"]
        hit = (wins / n) if n else None
        wl = _wilson_lower(wins, n)
        ev = (hit * DEFAULT_PAYOUT - (1 - hit)) if hit is not None else None
        regimes = oc["regimes"]
        dominant_regime = max(sorted(regimes), key=lambda r: regimes[r]) if regimes else None
        coherence = (regimes[dominant_regime] / sum(regimes.values())) if dominant_regime else None
        engines = []
        for method, (mw, mn) in oc["methods"].items():
            engines.append({"engine": method, "samples": mn, "hit_rate": round(mw / mn, 4) if mn else None})
        engines.sort(key=lambda e: (-(e["hit_rate"] or 0), -e["samples"], e["engine"]))
        winning = [e for e in engines if e["samples"] >= 5 and (e["hit_rate"] or 0) > MIN_HIT_RATE]
        alignment = (winning[0]["hit_rate"] if winning else 0.0) or 0.0

        reasons = []
        if candles_n < MIN_CANDLES:
            reasons.append("INSUFFICIENT_CANDLES")
        if n < MIN_OUTCOMES:
            reasons.append("INSUFFICIENT_SETTLED_OUTCOMES")
        if hit is not None and hit <= MIN_HIT_RATE:
            reasons.append("HIT_RATE_NOT_ABOVE_HALF")
        score = None
        if wl is not None:
            score = round(
                0.55 * wl
                + 0.25 * max(0.0, min(1.0, ((ev or 0.0) + 1.0) / (1.0 + DEFAULT_PAYOUT)))
                + 0.10 * (coherence or 0.0)
                + 0.10 * alignment,
                6,
            )
        item = {
            "symbol": sym,
            "candles": candles_n,
            "settled_outcomes": n,
            "wins": wins,
            "hit_rate": None if hit is None else round(hit, 4),
            "calibrated_assertiveness": None if wl is None else round(wl, 4),
            "advantage_ev": None if ev is None else round(ev, 4),
            "regime": dominant_regime,
            "regime_coherence": None if coherence is None else round(coherence, 4),
            "winning_engines": [e["engine"] for e in winning[:3]],
            "engine_alignment": round(alignment, 4),
            "score": score,
            "qualified": not reasons,
            "disqualify_reasons": reasons,
        }
        ranking.append(item)
        if not reasons:
            qualified.append(item)

    qualified.sort(
        key=lambda it: (
            -(it["score"] or 0.0),
            -(it["calibrated_assertiveness"] or 0.0),
            -(it["advantage_ev"] or -9.0),
            it["symbol"],
        )
    )
    # Garantia de unicidade: um símbolo aparece no máximo uma vez.
    seen: set[str] = set()
    unique_qualified = []
    for it in qualified:
        if it["symbol"] in seen:
            continue
        seen.add(it["symbol"])
        unique_qualified.append(it)
    for i, it in enumerate(unique_qualified, start=1):
        it["rank"] = i

    selected = unique_qualified if n_limit is None else unique_qualified[:n_limit]
    has = bool(unique_qualified)
    payload = {
        "ok": True,
        "mode": "READ_ONLY_SCANNER",
        "limit": "all" if n_limit is None else n_limit,
        "total_assets_known": len(universe),
        "total_assets_scanned": len(open_assets),
        "excluded_closed_assets": excluded_closed,
        "excluded_closed_count": len(excluded_closed),
        "qualified_count": len(unique_qualified),
        "qualified_assets": unique_qualified,
        "selected_count": len(selected),
        "selected_assets": selected,
        "selected_asset": selected[0] if (alias_top_one and selected) else (None if alias_top_one else (selected[0] if selected else None)),
        "selection_status": "QUALIFIED" if has else "NO_QUALIFIED_OPEN_ASSET",
        "reason": None if has else "NO_QUALIFIED_OPEN_ASSET",
        "decision": "AGUARDAR",
        "real_orders": 0,
        "martingale": "1.0x_HARD_BLOCKED",
        "thresholds": {"min_candles": MIN_CANDLES, "min_settled_outcomes": MIN_OUTCOMES, "min_hit_rate": MIN_HIT_RATE},
        "ranking_basis": "wilson95_lower(hit_rate) + vantagem/EV + coerência de regime + alinhamento do motor vencedor",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }
    if not alias_top_one:
        payload["selected_asset"] = selected[0] if selected else None
    return payload


def bridge_assets_status(hub) -> dict[str, Any]:
    store = hub.store
    with store._lock:
        rows = store._conn.execute(
            "SELECT symbol, COUNT(*) FROM candles WHERE interval='1m' GROUP BY symbol"
        ).fetchall()
        closed = []
        if _table_exists(store, "bridge_asset_flags"):
            closed = [r[0] for r in store._conn.execute(
                "SELECT symbol FROM bridge_asset_flags WHERE market_closed=1 ORDER BY symbol"
            ).fetchall()]
    symbols = sorted({canonical_symbol(r[0]) or str(r[0]) for r in rows})
    return {
        "stored_assets_count": len(symbols),
        "stored_assets": symbols,
        "stored_candles": sum(int(r[1]) for r in rows),
        "closed_assets": closed,
        "asset_cap": None,
    }
