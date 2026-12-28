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
import sqlite3
from pathlib import Path
import re
import threading
import time
from typing import Any, Sequence

from .candles import Candle, check_integrity
from .protocol import INTERVAL_MS
from .xglobal_asset_catalog import (
    PRIMARY_SOURCE,
    RESERVE_SOURCE,
    load_bridge_observed_payouts,
    lookup_catalog_asset,
    resolve_asset_classification,
    upsert_bridge_payout,
    validate_payout_pct,
)

MIN_CANDLES = 30
MIN_OUTCOMES = 30
MIN_HIT_RATE = 0.5
DEFAULT_PAYOUT = 0.80  # payout hipotético usado só para estimar vantagem quando não há payout real
REFERENCE_PAYOUT_PCT = 85.0  # referência explícita de payout quando a ponte não observou payout ao vivo
MAX_ASSETS_PER_REQUEST = 500
MAX_CANDLES_PER_REQUEST = 20000
ALLOWED_INTERVALS = ("1m",)

_OTC_SUFFIX = re.compile(r"[\s._/\-]*\(?\s*OTC\s*\)?\s*$")
_ALLOWED_RAW = re.compile(r"^[A-Za-z0-9\s._/\-()']+$")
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
        if closed_raw is None and ("market_open" in block or "marketOpen" in block):
            open_raw = block.get("market_open", block.get("marketOpen"))
            if not isinstance(open_raw, bool):
                rejected_symbols.append({"symbol": symbol, "reason": "MARKET_OPEN_INVALID"})
                continue
            closed_raw = not open_raw
        if closed_raw is not None:
            if not isinstance(closed_raw, bool):
                rejected_symbols.append({"symbol": symbol, "reason": "MARKET_CLOSED_INVALID"})
                continue
            # Se qualquer alias do mesmo ativo disser fechado, prevalece fechado.
            flags[symbol] = bool(flags.get(symbol, False) or closed_raw)
        raw_category = block.get("category")
        raw_payout = block.get("payout_pct", block.get("payout"))
        if raw_category is not None or raw_payout is not None:
            try:
                resolve_asset_classification(raw_symbol, raw_category)
            except ValueError as exc:
                rejected_symbols.append({"symbol": symbol, "reason": str(exc)})
                continue
        if raw_payout is not None:
            try:
                validate_payout_pct(raw_payout)
            except ValueError as exc:
                rejected_symbols.append({"symbol": symbol, "reason": str(exc)})
                continue
            upsert_bridge_payout(
                store,
                raw_symbol=raw_symbol,
                payout_pct=raw_payout,
                category=raw_category,
                market_open=not flags.get(symbol, False),
                observed_at_ms=block.get("observed_at_ms"),
                now_ms=now_ms,
            )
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



SHADOW_SYMBOLS: tuple[str, ...] = ("BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT", "ADAUSDT", "BCHUSDT")
SHADOW_INTERVALS: tuple[str, ...] = ("1m", "5m", "15m")
SHADOW_PAYOUT_85 = 0.85
SHADOW_PAYOUT_88 = 0.88
SHADOW_BREAKEVEN_85 = 1.0 / (1.0 + SHADOW_PAYOUT_85)  # 0.54054054...
SHADOW_TARGET_HIT_RATE = 0.58
SHADOW_TARGET_LCB_95 = 0.58
SHADOW_MIN_OUTCOMES = 20


def _ro_table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
        (name,),
    ).fetchone()
    return row is not None


def _ro_table_columns(conn: sqlite3.Connection, name: str) -> set[str]:
    return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({name})").fetchall()}


def _empty_shadow_opportunities(min_outcomes: int = SHADOW_MIN_OUTCOMES, *, max_active_assets: int | None = None, now_ms: int | None = None) -> dict[str, Any]:
    return {
        "mode": "READ_ONLY_SCANNER",
        "source": "shadow_learning.db",
        "decision": "AGUARDAR",
        "real_orders": 0,
        "martingale": "1.0x_HARD_BLOCKED",
        "breakeven_hit_rate_85": round(SHADOW_BREAKEVEN_85, 6),
        "target_hit_rate": SHADOW_TARGET_HIT_RATE,
        "target_wilson_lcb_95": SHADOW_TARGET_LCB_95,
        "min_settled_outcomes": int(min_outcomes),
        "symbols_scanned": [],
        "intervals_scanned": list(SHADOW_INTERVALS),
        "total_combinations_evaluated": 0,
        "qualified_count": 0,
        "target_58_count": 0,
        "lcb_58_count": 0,
        "qualified_opportunities": [],
        "all_ranked_opportunities": [],
        "top_opportunity": None,
        "dynamic_champion": select_dynamic_champion_asset([], min_settled_outcomes=min_outcomes, now_ms=now_ms),
        "qualified_multi_asset_ranking": select_multi_asset_ranking([], max_active_assets=max_active_assets, min_settled_outcomes=min_outcomes),
    }



DYNAMIC_CHAMPION_MIN_OUTCOMES = 20
DYNAMIC_CHAMPION_HYSTERESIS_LCB = 0.015
DYNAMIC_CHAMPION_HYSTERESIS_EV = 0.020
MULTI_ASSET_MIN = 1
MULTI_ASSET_MAX = 20

_DYNAMIC_CHAMPION_LOCK = threading.RLock()
_DYNAMIC_CHAMPION_STATES: dict[str, dict[str, Any]] = {}


def reset_dynamic_champion_state(state_key: str | None = None) -> None:
    """Limpa o estado em memória de rotação do ativo campeão (útil em testes isolados)."""
    with _DYNAMIC_CHAMPION_LOCK:
        if state_key is None:
            _DYNAMIC_CHAMPION_STATES.clear()
        else:
            _DYNAMIC_CHAMPION_STATES.pop(state_key, None)


def parse_max_active_assets(raw: Any) -> int | None:
    """Valida o seletor flexível multi-ativo (1 a 20 ativos simultâneos)."""
    if raw is None or raw == "":
        return None
    if isinstance(raw, bool):
        raise ValueError("max_active_assets must be an integer between 1 and 20")
    if isinstance(raw, int):
        val = raw
    elif isinstance(raw, str):
        text = raw.strip()
        if not text:
            return None
        val = int(text)
    else:
        raise ValueError("max_active_assets must be an integer between 1 and 20")
    if val < MULTI_ASSET_MIN or val > MULTI_ASSET_MAX:
        raise ValueError(f"max_active_assets must be between {MULTI_ASSET_MIN} and {MULTI_ASSET_MAX}")
    return val


def _opp_key(item: dict[str, Any]) -> tuple[str, str, str]:
    return (
        str(item.get("symbol") or ""),
        str(item.get("interval") or ""),
        str(item.get("direction") or ""),
    )


def _is_anti_loss_vetoed(item: dict[str, Any]) -> bool:
    ces = item.get("chart_exhaustion_shadow")
    if not isinstance(ces, dict):
        return False
    if ces.get("anti_loss_allowed") is False:
        latest_dir = ces.get("latest_direction")
        if latest_dir is None or latest_dir == item.get("direction"):
            return True
    return False


def _recent_stability_score(item: dict[str, Any]) -> float:
    """Medida causal e determinística de estabilidade (aderência entre hit_rate e wilson_lcb_95 + Nível 1)."""
    hr = float(item.get("hit_rate") or 0.0)
    lcb = float(item.get("wilson_lcb_95") or 0.0)
    tightness = max(0.0, min(1.0, lcb / max(hr, 1e-6))) if hr > 0.0 else 0.0
    recent_hr = item.get("recent_hit_rate")
    if recent_hr is not None:
        try:
            stability = 0.60 * tightness + 0.40 * max(0.0, min(1.0, float(recent_hr)))
        except (TypeError, ValueError):
            stability = tightness
    else:
        stability = tightness
    ces = item.get("chart_exhaustion_shadow")
    if isinstance(ces, dict) and ces.get("level1_wilson_lcb_95") is not None:
        try:
            stability = 0.80 * stability + 0.20 * max(0.0, min(1.0, float(ces["level1_wilson_lcb_95"])))
        except (TypeError, ValueError):
            pass
    return round(stability, 6)


def _champion_summary(item: dict[str, Any]) -> dict[str, Any]:
    ces = item.get("chart_exhaustion_shadow") if isinstance(item.get("chart_exhaustion_shadow"), dict) else {}
    return {
        "symbol": str(item.get("symbol") or ""),
        "interval": str(item.get("interval") or ""),
        "direction": str(item.get("direction") or ""),
        "settled_outcomes": int(item.get("settled_outcomes") or 0),
        "wins": int(item.get("wins") or 0),
        "losses": int(item.get("losses") or 0),
        "hit_rate": round(float(item.get("hit_rate") or 0.0), 6),
        "wilson_lcb_95": round(float(item.get("wilson_lcb_95") or 0.0), 6),
        "ev_85": round(float(item.get("ev_85") or 0.0), 6),
        "recent_stability": _recent_stability_score(item),
        "anti_loss_level1_allowed": ces.get("anti_loss_allowed"),
        "anti_loss_level1_vetoed": _is_anti_loss_vetoed(item),
        "htf_trend_aligned": ces.get("htf_trend_aligned"),
        "score": round(float(item.get("score") or 0.0), 6),
    }


def _champion_sort_key(item: dict[str, Any], *, min_settled_outcomes: int) -> tuple[Any, ...]:
    n = int(item.get("settled_outcomes") or 0)
    above_be = bool(item.get("above_breakeven_85"))
    vetoed = _is_anti_loss_vetoed(item)
    eligible = (n >= min_settled_outcomes) and above_be and (not vetoed)
    lcb = float(item.get("wilson_lcb_95") or 0.0)
    ev85 = float(item.get("ev_85") or -9.0)
    stability = _recent_stability_score(item)
    ces = item.get("chart_exhaustion_shadow") if isinstance(item.get("chart_exhaustion_shadow"), dict) else {}
    ces_bonus = 0.03 if ces.get("anti_loss_allowed") is True else 0.0
    composite = round(0.55 * lcb + 0.30 * max(-1.0, min(1.0, ev85)) + 0.15 * stability + ces_bonus, 6)
    return (
        0 if eligible else 1,
        0 if not vetoed else 1,
        -composite,
        -lcb,
        -ev85,
        -stability,
        -n,
        str(item.get("symbol") or ""),
        str(item.get("interval") or ""),
        str(item.get("direction") or ""),
    )


def select_dynamic_champion_asset(
    opportunities: Sequence[dict[str, Any]],
    *,
    previous_state: dict[str, Any] | None = None,
    min_settled_outcomes: int = DYNAMIC_CHAMPION_MIN_OUTCOMES,
    hysteresis_lcb_margin: float = DYNAMIC_CHAMPION_HYSTERESIS_LCB,
    hysteresis_ev_margin: float = DYNAMIC_CHAMPION_HYSTERESIS_EV,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """Seleção causal, determinística e com histerese anti-ruído do ativo campeão dinâmico.

    Ranqueia combinações (symbol, interval, direction) por wilson_lcb_95, ev_85,
    estabilidade recente e status do Freio Anti-Loss Nível 1.
    """
    ts_ms = int(now_ms) if now_ms is not None else int(time.time() * 1000)
    items = [dict(it) for it in opportunities if isinstance(it, dict)]
    ordered = sorted(items, key=lambda it: _champion_sort_key(it, min_settled_outcomes=min_settled_outcomes))

    eligible: list[dict[str, Any]] = []
    by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for it in ordered:
        k = _opp_key(it)
        by_key[k] = it
        n = int(it.get("settled_outcomes") or 0)
        if n >= min_settled_outcomes and bool(it.get("above_breakeven_85")) and (not _is_anti_loss_vetoed(it)):
            eligible.append(it)

    prior_switches: list[dict[str, Any]] = []
    prior_champ: dict[str, Any] | None = None
    if isinstance(previous_state, dict):
        raw_sw = previous_state.get("champion_switches")
        if isinstance(raw_sw, list):
            prior_switches = [dict(s) for s in raw_sw]
        if isinstance(previous_state.get("current_champion_asset"), dict):
            prior_champ = dict(previous_state["current_champion_asset"])

    top_eligible = eligible[0] if eligible else None
    selected: dict[str, Any] | None = None
    switched = False
    switch_reason = "NO_QUALIFIED_CHAMPION"
    blocked_challenger: dict[str, Any] | None = None

    if top_eligible is None:
        selected = None
        if prior_champ is not None:
            switched = True
            switch_reason = "INCUMBENT_LOST_QUALIFICATION_NO_REPLACEMENT"
            prior_switches.append(
                {
                    "timestamp_ms": ts_ms,
                    "from": prior_champ,
                    "to": None,
                    "reason": switch_reason,
                    "lcb_delta": None,
                    "ev_85_delta": None,
                }
            )
    elif prior_champ is None:
        selected = _champion_summary(top_eligible)
        switched = False
        switch_reason = "INITIAL_CHAMPION_SELECTED"
    else:
        prior_key = _opp_key(prior_champ)
        top_key = _opp_key(top_eligible)
        incumbent_now = by_key.get(prior_key)
        incumbent_eligible = (
            incumbent_now is not None
            and int(incumbent_now.get("settled_outcomes") or 0) >= min_settled_outcomes
            and bool(incumbent_now.get("above_breakeven_85"))
            and (not _is_anti_loss_vetoed(incumbent_now))
        )
        if top_key == prior_key and incumbent_eligible:
            selected = _champion_summary(incumbent_now)
            switched = False
            switch_reason = "INCUMBENT_RETAINED_TOP"
        elif not incumbent_eligible:
            selected = _champion_summary(top_eligible)
            switched = True
            inc_vetoed = incumbent_now is not None and _is_anti_loss_vetoed(incumbent_now)
            switch_reason = "INCUMBENT_ANTI_LOSS_VETOED" if inc_vetoed else "INCUMBENT_DISQUALIFIED_SWITCH"
            lcb_delta = round(float(selected["wilson_lcb_95"]) - float(prior_champ.get("wilson_lcb_95") or 0.0), 6)
            ev_delta = round(float(selected["ev_85"]) - float(prior_champ.get("ev_85") or 0.0), 6)
            prior_switches.append(
                {
                    "timestamp_ms": ts_ms,
                    "from": prior_champ,
                    "to": selected,
                    "reason": switch_reason,
                    "lcb_delta": lcb_delta,
                    "ev_85_delta": ev_delta,
                }
            )
        else:
            inc_summary = _champion_summary(incumbent_now)
            chal_summary = _champion_summary(top_eligible)
            lcb_delta = round(chal_summary["wilson_lcb_95"] - inc_summary["wilson_lcb_95"], 6)
            ev_delta = round(chal_summary["ev_85"] - inc_summary["ev_85"], 6)
            clears_lcb = lcb_delta >= hysteresis_lcb_margin
            clears_ev = (ev_delta >= hysteresis_ev_margin) and (chal_summary["wilson_lcb_95"] >= inc_summary["wilson_lcb_95"])
            if clears_lcb or clears_ev:
                selected = chal_summary
                switched = True
                if clears_lcb and clears_ev:
                    switch_reason = "CHALLENGER_SUPERIOR_LCB_AND_EV"
                elif clears_lcb:
                    switch_reason = "CHALLENGER_SUPERIOR_WILSON_LCB_95"
                else:
                    switch_reason = "CHALLENGER_SUPERIOR_EV_85"
                prior_switches.append(
                    {
                        "timestamp_ms": ts_ms,
                        "from": inc_summary,
                        "to": selected,
                        "reason": switch_reason,
                        "lcb_delta": lcb_delta,
                        "ev_85_delta": ev_delta,
                    }
                )
            else:
                selected = inc_summary
                switched = False
                switch_reason = "HYSTERESIS_HOLD_INCUMBENT"
                blocked_challenger = {
                    **chal_summary,
                    "lcb_delta": lcb_delta,
                    "ev_85_delta": ev_delta,
                }

    return {
        "current_champion_asset": selected,
        "switched": switched,
        "switch_reason": switch_reason,
        "champion_switches": prior_switches[-50:],
        "champion_switches_count": len(prior_switches),
        "hysteresis_blocked_challenger": blocked_challenger,
        "ranked_candidates_count": len(ordered),
        "eligible_candidates_count": len(eligible),
        "hysteresis_policy": {
            "min_settled_outcomes": int(min_settled_outcomes),
            "hysteresis_lcb_margin": float(hysteresis_lcb_margin),
            "hysteresis_ev_margin": float(hysteresis_ev_margin),
            "anti_loss_level1_veto_blocks_champion": True,
            "strictly_causal": True,
        },
        "decision": "AGUARDAR",
        "real_orders": 0,
        "martingale": "1.0x_HARD_BLOCKED",
    }


def select_multi_asset_ranking(
    opportunities: Sequence[dict[str, Any]],
    *,
    max_active_assets: int | None = None,
    min_settled_outcomes: int = DYNAMIC_CHAMPION_MIN_OUTCOMES,
) -> dict[str, Any]:
    """Seleção flexível multi-ativo O(N): suporta de 1 a 20 ativos qualificados simultâneos."""
    cap = parse_max_active_assets(max_active_assets)
    items = [dict(it) for it in opportunities if isinstance(it, dict)]
    ordered = sorted(items, key=lambda it: _champion_sort_key(it, min_settled_outcomes=min_settled_outcomes))

    # O(N) single pass: melhor combinação (interval, direction) qualificada por ativo distinto
    best_per_symbol: dict[str, dict[str, Any]] = {}
    for it in ordered:
        n = int(it.get("settled_outcomes") or 0)
        if n < min_settled_outcomes or not bool(it.get("above_breakeven_85")) or _is_anti_loss_vetoed(it):
            continue
        sym = str(it.get("symbol") or "")
        if not sym or sym in best_per_symbol:
            continue
        summary = _champion_summary(it)
        summary["multi_asset_rank"] = len(best_per_symbol) + 1
        best_per_symbol[sym] = summary

    all_qualified = list(best_per_symbol.values())
    effective_limit = MULTI_ASSET_MAX if cap is None else cap
    active_assets = all_qualified[:effective_limit]
    return {
        "min_active_assets": MULTI_ASSET_MIN,
        "max_active_assets_cap": MULTI_ASSET_MAX,
        "requested_max_active_assets": cap,
        "effective_limit": effective_limit,
        "total_qualified_assets": len(all_qualified),
        "active_assets_count": len(active_assets),
        "active_assets": active_assets,
        "all_qualified_assets": all_qualified,
        "complexity": "O(N)",
        "decision": "AGUARDAR",
        "real_orders": 0,
        "martingale": "1.0x_HARD_BLOCKED",
    }


def scan_shadow_opportunities(
    shadow_db_path: str | Path | None,
    *,
    min_outcomes: int = SHADOW_MIN_OUTCOMES,
    max_active_assets: int | None = None,
    now_ms: int | None = None,
) -> dict[str, Any]:
    """
    Leitura estritamente somente-leitura (mode=ro) do shadow_learning.db para ranquear
    combinacoes reais (symbol, interval, direction CALL/PUT) em 1m/5m/15m por:
    wilson_lcb_95, ev_85 (breakeven 54,05%), meta 58%, contexto de microestrutura
    (OBI/CVD/spread) e status do chart_exhaustion_shadow (com Freio Anti-Loss Nivel 1).
    """
    empty = _empty_shadow_opportunities(min_outcomes=min_outcomes, max_active_assets=max_active_assets, now_ms=now_ms)
    if shadow_db_path is None:
        return empty
    db_path = Path(shadow_db_path)
    if not db_path.is_file():
        return empty

    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=2.0)
        conn.row_factory = sqlite3.Row
    except sqlite3.Error:
        return empty

    try:
        if not _ro_table_exists(conn, "shadow_predictions"):
            return empty

        # 1. Aggregated settled outcomes per (symbol, interval, direction)
        pred_rows = conn.execute(
            """SELECT symbol, interval, prediction,
                      COUNT(*) AS n,
                      SUM(CASE WHEN hit = 1 THEN 1 ELSE 0 END) AS hits
               FROM shadow_predictions
               WHERE scored_at_ms IS NOT NULL
                 AND hit IS NOT NULL
                 AND prediction IN ('SHADOW_UP', 'SHADOW_DOWN')
                 AND interval IN ('1m', '5m', '15m')
               GROUP BY symbol, interval, prediction"""
        ).fetchall()

        # 2. Latest microstructure snapshot per symbol (if table exists)
        micro_by_sym: dict[str, dict[str, Any]] = {}
        if _ro_table_exists(conn, "microstructure_snapshots"):
            for r in conn.execute(
                """SELECT m.symbol, m.captured_at_ms, m.obi_l1, m.obi_l5, m.spread_bps,
                          m.cvd_60s, m.cvd_300s, m.aggressor_imbalance_60s
                   FROM microstructure_snapshots m
                   INNER JOIN (
                       SELECT symbol, MAX(captured_at_ms) AS max_ts
                       FROM microstructure_snapshots
                       GROUP BY symbol
                   ) latest
                   ON m.symbol = latest.symbol AND m.captured_at_ms = latest.max_ts"""
            ).fetchall():
                micro_by_sym[str(r["symbol"])] = {
                    "available": True,
                    "captured_at_ms": int(r["captured_at_ms"]),
                    "obi_l1": None if r["obi_l1"] is None else round(float(r["obi_l1"]), 6),
                    "obi_l5": None if r["obi_l5"] is None else round(float(r["obi_l5"]), 6),
                    "spread_bps": None if r["spread_bps"] is None else round(float(r["spread_bps"]), 4),
                    "cvd_60s": None if r["cvd_60s"] is None else round(float(r["cvd_60s"]), 6),
                    "cvd_300s": None if r["cvd_300s"] is None else round(float(r["cvd_300s"]), 6),
                    "aggressor_imbalance_60s": (
                        None if r["aggressor_imbalance_60s"] is None else round(float(r["aggressor_imbalance_60s"]), 6)
                    ),
                }

        # 3. Chart exhaustion shadow Level 1 status per (symbol, interval, direction)
        ces_stats: dict[tuple[str, str, str], dict[str, Any]] = {}
        ces_latest: dict[tuple[str, str], dict[str, Any]] = {}
        if _ro_table_exists(conn, "chart_exhaustion_shadow_signals"):
            cols = _ro_table_columns(conn, "chart_exhaustion_shadow_signals")
            has_al = {"anti_loss_allowed", "anti_loss_veto_reason", "htf_trend_aligned"}.issubset(cols)
            al_filter = "AND anti_loss_allowed = 1" if has_al else ""
            for r in conn.execute(
                f"""SELECT symbol, interval, direction,
                           COUNT(*) AS n,
                           SUM(CASE WHEN hit_close_to_close = 1 THEN 1 ELSE 0 END) AS hits
                    FROM chart_exhaustion_shadow_signals
                    WHERE settled_at_ms IS NOT NULL
                      AND hit_close_to_close IS NOT NULL
                      AND direction IN ('CALL', 'PUT')
                      {al_filter}
                    GROUP BY symbol, interval, direction"""
            ).fetchall():
                cn = int(r["n"])
                ch = int(r["hits"])
                chr_val = (ch / cn) if cn > 0 else None
                clcb = _wilson_lower(ch, cn) if cn > 0 else None
                cev85 = (chr_val * SHADOW_PAYOUT_85 - (1.0 - chr_val)) if chr_val is not None else None
                ces_stats[(str(r["symbol"]), str(r["interval"]), str(r["direction"]))] = {
                    "level1_n": cn,
                    "level1_hits": ch,
                    "level1_hit_rate": round(chr_val, 6) if chr_val is not None else None,
                    "level1_wilson_lcb_95": round(clcb, 6) if clcb is not None else None,
                    "level1_ev_85": round(cev85, 6) if cev85 is not None else None,
                }

            sel_al = "anti_loss_allowed, anti_loss_veto_reason, htf_trend_aligned" if has_al else "1 AS anti_loss_allowed, NULL AS anti_loss_veto_reason, 0 AS htf_trend_aligned"
            for r in conn.execute(
                f"""SELECT s.symbol, s.interval, s.direction, s.basis_open_time_ms, {sel_al}
                    FROM chart_exhaustion_shadow_signals s
                    INNER JOIN (
                        SELECT symbol, interval, MAX(basis_open_time_ms) AS max_t
                        FROM chart_exhaustion_shadow_signals
                        GROUP BY symbol, interval
                    ) latest
                    ON s.symbol = latest.symbol AND s.interval = latest.interval AND s.basis_open_time_ms = latest.max_t"""
            ).fetchall():
                ces_latest[(str(r["symbol"]), str(r["interval"]))] = {
                    "latest_direction": str(r["direction"]),
                    "anti_loss_allowed": bool(int(r["anti_loss_allowed"])) if r["anti_loss_allowed"] is not None else True,
                    "anti_loss_veto_reason": r["anti_loss_veto_reason"],
                    "htf_trend_aligned": bool(int(r["htf_trend_aligned"])) if r["htf_trend_aligned"] is not None else False,
                    "level2_inversion_enabled": False,
                }

        all_items: list[dict[str, Any]] = []
        symbols_seen: set[str] = set()

        for r in pred_rows:
            sym = str(r["symbol"])
            iv = str(r["interval"])
            direction = "CALL" if str(r["prediction"]) == "SHADOW_UP" else "PUT"
            n = int(r["n"])
            hits = int(r["hits"])
            losses = n - hits
            if n <= 0:
                continue
            symbols_seen.add(sym)

            hr = hits / n
            lcb = _wilson_lower(hits, n) or 0.0
            ev85 = hr * SHADOW_PAYOUT_85 - (1.0 - hr)
            ev88 = hr * SHADOW_PAYOUT_88 - (1.0 - hr)

            above_be = hr >= SHADOW_BREAKEVEN_85
            meets_58 = hr >= SHADOW_TARGET_HIT_RATE
            meets_lcb_58 = lcb >= SHADOW_TARGET_LCB_95
            qualified = (n >= min_outcomes) and above_be

            disq: list[str] = []
            if n < min_outcomes:
                disq.append("INSUFFICIENT_SETTLED_OUTCOMES")
            if not above_be:
                disq.append("BELOW_BREAKEVEN_85")

            micro = micro_by_sym.get(sym) or {
                "available": False,
                "captured_at_ms": None,
                "obi_l1": None,
                "obi_l5": None,
                "spread_bps": None,
                "cvd_60s": None,
                "cvd_300s": None,
                "aggressor_imbalance_60s": None,
            }

            ces_supported = iv in ("1m", "15m")
            ces_s = ces_stats.get((sym, iv, direction), {})
            ces_l = ces_latest.get((sym, iv), {})
            ces_info = {
                "supported": ces_supported,
                "level2_inversion_enabled": False,
                "latest_direction": ces_l.get("latest_direction"),
                "anti_loss_allowed": ces_l.get("anti_loss_allowed"),
                "anti_loss_veto_reason": ces_l.get("anti_loss_veto_reason"),
                "htf_trend_aligned": ces_l.get("htf_trend_aligned"),
                "level1_n": ces_s.get("level1_n", 0),
                "level1_hit_rate": ces_s.get("level1_hit_rate"),
                "level1_wilson_lcb_95": ces_s.get("level1_wilson_lcb_95"),
                "level1_ev_85": ces_s.get("level1_ev_85"),
            }

            # Composite score: Wilson LCB 95% + EV@85% + microstructure tightness/alignment + Level 1 chart exhaustion
            ev_norm = max(0.0, min(1.0, (ev85 + 1.0) / (1.0 + SHADOW_PAYOUT_85)))
            micro_bonus = 0.0
            if micro["available"]:
                sp = micro["spread_bps"]
                if sp is not None and sp <= 5.0:
                    micro_bonus += 0.03
                obi = micro["obi_l5"]
                if obi is not None:
                    aligned = (obi > 0.10) if direction == "CALL" else (obi < -0.10)
                    if aligned:
                        micro_bonus += 0.02

            ces_bonus = 0.0
            if ces_supported:
                if ces_info["level1_wilson_lcb_95"] is not None:
                    ces_bonus += 0.05 * float(ces_info["level1_wilson_lcb_95"])
                if ces_info["latest_direction"] == direction and ces_info["anti_loss_allowed"] is False:
                    ces_bonus -= 0.05

            rank_score = round(0.60 * lcb + 0.30 * ev_norm + micro_bonus + ces_bonus, 6)

            all_items.append(
                {
                    "symbol": sym,
                    "interval": iv,
                    "direction": direction,
                    "source": "shadow_learning.db",
                    "settled_outcomes": n,
                    "wins": hits,
                    "losses": losses,
                    "hit_rate": round(hr, 6),
                    "wilson_lcb_95": round(lcb, 6),
                    "calibrated_assertiveness": round(lcb, 6),
                    "ev_85": round(ev85, 6),
                    "ev_88": round(ev88, 6),
                    "advantage_ev": round(ev85, 6),
                    "effective_payout_pct": REFERENCE_PAYOUT_PCT,
                    "effective_payout_source": "REFERENCE_85_PCT",
                    "expected_profit_per_dollar": round(ev85, 6),
                    "simulated_profit_usd_1x": round(hits * REFERENCE_PAYOUT_PCT / 100.0 - losses * 1.0, 6),
                    "profitable_ev_positive": bool(ev85 > 0.0),
                    "above_breakeven_85": above_be,
                    "meets_target_58": meets_58,
                    "meets_lcb_58": meets_lcb_58,
                    "qualified": qualified,
                    "disqualify_reasons": disq,
                    "score": rank_score,
                    "microstructure": micro,
                    "chart_exhaustion_shadow": ces_info,
                }
            )

        all_items.sort(
            key=lambda it: (
                0 if it["qualified"] else 1,
                -(it["score"] or 0.0),
                -(it["wilson_lcb_95"] or 0.0),
                -(it["ev_85"] or -9.0),
                -it["settled_outcomes"],
                it["symbol"],
                it["interval"],
                it["direction"],
            )
        )
        for idx, it in enumerate(all_items, start=1):
            it["rank"] = idx

        qualified_items = [it for it in all_items if it["qualified"]]
        for idx, it in enumerate(qualified_items, start=1):
            it["qualified_rank"] = idx

        ordered_syms = [s for s in SHADOW_SYMBOLS if s in symbols_seen] + sorted(
            s for s in symbols_seen if s not in SHADOW_SYMBOLS
        )
        state_key = str(Path(shadow_db_path).resolve())
        with _DYNAMIC_CHAMPION_LOCK:
            prev_state = _DYNAMIC_CHAMPION_STATES.get(state_key)
            dyn_champ = select_dynamic_champion_asset(
                all_items,
                previous_state=prev_state,
                min_settled_outcomes=min_outcomes,
                now_ms=now_ms,
            )
            _DYNAMIC_CHAMPION_STATES[state_key] = dyn_champ
        multi_ranking = select_multi_asset_ranking(
            all_items,
            max_active_assets=max_active_assets,
            min_settled_outcomes=min_outcomes,
        )
        return {
            "mode": "READ_ONLY_SCANNER",
            "source": "shadow_learning.db",
            "decision": "AGUARDAR",
            "real_orders": 0,
            "martingale": "1.0x_HARD_BLOCKED",
            "breakeven_hit_rate_85": round(SHADOW_BREAKEVEN_85, 6),
            "target_hit_rate": SHADOW_TARGET_HIT_RATE,
            "target_wilson_lcb_95": SHADOW_TARGET_LCB_95,
            "min_settled_outcomes": int(min_outcomes),
            "symbols_scanned": ordered_syms,
            "intervals_scanned": list(SHADOW_INTERVALS),
            "total_combinations_evaluated": len(all_items),
            "qualified_count": len(qualified_items),
            "target_58_count": sum(1 for it in qualified_items if it["meets_target_58"]),
            "lcb_58_count": sum(1 for it in qualified_items if it["meets_lcb_58"]),
            "qualified_opportunities": qualified_items,
            "all_ranked_opportunities": all_items,
            "top_opportunity": qualified_items[0] if qualified_items else None,
            "dynamic_champion": dyn_champ,
            "qualified_multi_asset_ranking": multi_ranking,
        }
    finally:
        if conn is not None:
            conn.close()


def rank_open_assets(
    hub,
    limit: Any = None,
    *,
    alias_top_one: bool = False,
    shadow_db_path: str | Path | None = None,
    max_active_assets: Any = None,
) -> dict[str, Any]:
    """Passagem única: 3 consultas agregadas, agrupamento por símbolo canônico, ordenação."""
    t0 = time.perf_counter()
    n_limit = 1 if alias_top_one else parse_limit(limit)
    parsed_max_active = parse_max_active_assets(max_active_assets)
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
            "SELECT symbol, method, result, regime, recorded_at_ms, expiry FROM learning_samples WHERE result IN ('WIN','LOSS')"
        ).fetchall():
            sym = canonical_symbol(row[0]) or str(row[0])
            bucket = outcomes.setdefault(
                sym, {"wins": 0, "n": 0, "methods": {}, "regimes": {}, "rows": []}
            )
            bucket["rows"].append((str(row[5] or ""), int(row[4] or 0), 1 if row[2] == "WIN" else 0))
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

    live_payouts = load_bridge_observed_payouts(store)

    ranking: list[dict[str, Any]] = []
    qualified: list[dict[str, Any]] = []
    for sym in open_assets:
        candles_n = candle_counts.get(sym, 0)
        oc = outcomes.get(sym) or {"wins": 0, "n": 0, "methods": {}, "regimes": {}}
        n = oc["n"]
        wins = oc["wins"]
        hit = (wins / n) if n else None
        wl = _wilson_lower(wins, n)
        payout_rec = live_payouts.get(sym)
        live_pct = payout_rec["live_observed_payout_pct"] if payout_rec else None
        eff_payout = (live_pct / 100.0) if live_pct is not None else DEFAULT_PAYOUT
        ev = (hit * eff_payout - (1 - hit)) if hit is not None else None
        # Lucratividade com payout efetivo: ao vivo observado (ponte) ou referência explícita 85%.
        effective_payout_pct = float(live_pct) if live_pct is not None else REFERENCE_PAYOUT_PCT
        eff_ref = effective_payout_pct / 100.0
        expected_profit = (hit * eff_ref - (1 - hit)) if hit is not None else None
        sim_profit = (wins * eff_ref - (n - wins) * 1.0) if n else 0.0
        cat_entry = lookup_catalog_asset(sym)
        if cat_entry is not None:
            asset_domain = cat_entry["domain"]
            asset_category = cat_entry["category"]
        else:
            _, asset_category, asset_domain = resolve_asset_classification(sym)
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
                + 0.15 * max(0.0, min(1.0, ((ev or 0.0) + 1.0) / (1.0 + eff_payout)))
                + 0.10 * max(0.0, min(1.0, ((expected_profit or 0.0) + 1.0) / (1.0 + eff_ref)))
                + 0.10 * (coherence or 0.0)
                + 0.10 * alignment,
                6,
            )
        item = {
            "symbol": sym,
            "category": asset_category,
            "domain": asset_domain,
            "data_source": PRIMARY_SOURCE,
            "source_priority": 1,
            "live_observed_payout_pct": live_pct,
            "payout_source": "BRIDGE_OBSERVED" if live_pct is not None else "DEFAULT_ESTIMATE",
            "candles": candles_n,
            "settled_outcomes": n,
            "wins": wins,
            "hit_rate": None if hit is None else round(hit, 4),
            "calibrated_assertiveness": None if wl is None else round(wl, 4),
            "advantage_ev": None if ev is None else round(ev, 4),
            "effective_payout_pct": round(effective_payout_pct, 4),
            "effective_payout_source": "BRIDGE_OBSERVED" if live_pct is not None else "REFERENCE_85_PCT",
            "expected_profit_per_dollar": None if expected_profit is None else round(expected_profit, 6),
            "simulated_profit_usd_1x": round(sim_profit, 6),
            "profitable_ev_positive": bool(expected_profit is not None and expected_profit > 0.0),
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

    resolved_shadow_path: Path | None = None
    if shadow_db_path is not None:
        resolved_shadow_path = Path(shadow_db_path)
    elif getattr(store, "path", None) is not None:
        candidate = Path(store.path).parent / "shadow_learning.db"
        if candidate.is_file():
            resolved_shadow_path = candidate

    shadow_scan = scan_shadow_opportunities(resolved_shadow_path, max_active_assets=parsed_max_active)

    bridge_symbols = set(open_assets) | set(excluded_closed)
    deduped_reserve_symbols: list[str] = []
    shadow_fallback_active = False
    effective_qualified = list(unique_qualified)
    selection_status = "QUALIFIED" if unique_qualified else "NO_QUALIFIED_OPEN_ASSET"
    reason: str | None = None if unique_qualified else "NO_QUALIFIED_OPEN_ASSET"
    total_scanned = len(open_assets)

    if not unique_qualified and shadow_scan["qualified_count"] > 0:
        reserve_opps: list[dict[str, Any]] = []
        for opp in shadow_scan["qualified_opportunities"]:
            opp_sym = str(opp.get("symbol") or "")
            if opp_sym in bridge_symbols:
                if opp_sym not in deduped_reserve_symbols:
                    deduped_reserve_symbols.append(opp_sym)
                continue
            reserve_opps.append({
                **opp,
                "category": "CRYPTO",
                "domain": "CRYPTO_SPOT",
                "data_source": RESERVE_SOURCE,
                "source_priority": 2,
            })
        if reserve_opps:
            shadow_fallback_active = True
            effective_qualified = reserve_opps
            selection_status = "QUALIFIED_SHADOW_FALLBACK"
            reason = None
            total_scanned = max(len(open_assets), len(shadow_scan["symbols_scanned"]))
    elif unique_qualified and shadow_scan["qualified_count"] > 0:
        # Prioridade estrita: X Global (ponte) vence sempre; Binance/public spot entra APENAS como
        # reserva para pares de cripto ausentes da ponte, com zero duplicação por símbolo canônico.
        reserve_seen: set[str] = set()
        reserve_added = 0
        for opp in shadow_scan["qualified_opportunities"]:
            opp_sym = str(opp.get("symbol") or "")
            if not opp_sym:
                continue
            if opp_sym in bridge_symbols:
                if opp_sym not in deduped_reserve_symbols:
                    deduped_reserve_symbols.append(opp_sym)
                continue
            if opp_sym in reserve_seen:
                continue
            reserve_seen.add(opp_sym)
            wl_opp = float(opp.get("wilson_lcb_95") or 0.0)
            ev_opp = float(opp.get("ev_85") or 0.0)
            score_opp = round(
                0.55 * wl_opp
                + 0.25 * max(0.0, min(1.0, (ev_opp + 1.0) / (1.0 + SHADOW_PAYOUT_85))),
                6,
            )
            effective_qualified.append({
                "symbol": opp_sym,
                "category": "CRYPTO",
                "domain": "CRYPTO_SPOT",
                "data_source": RESERVE_SOURCE,
                "source_priority": 2,
                "live_observed_payout_pct": None,
                "payout_source": "SHADOW_ESTIMATE_85",
                "candles": int(opp.get("n") or 0),
                "settled_outcomes": int(opp.get("n") or 0),
                "wins": int(opp.get("hits") or 0),
                "hit_rate": opp.get("hit_rate"),
                "calibrated_assertiveness": opp.get("wilson_lcb_95"),
                "advantage_ev": opp.get("ev_85"),
                "effective_payout_pct": REFERENCE_PAYOUT_PCT,
                "effective_payout_source": "REFERENCE_85_PCT",
                "expected_profit_per_dollar": opp.get("ev_85"),
                "simulated_profit_usd_1x": round(
                    int(opp.get("wins") or 0) * REFERENCE_PAYOUT_PCT / 100.0
                    - (int(opp.get("settled_outcomes") or 0) - int(opp.get("wins") or 0)) * 1.0,
                    6,
                ),
                "profitable_ev_positive": bool((opp.get("ev_85") or 0.0) > 0.0),
                "regime": None,
                "regime_coherence": None,
                "winning_engines": [],
                "engine_alignment": 0.0,
                "score": score_opp,
                "qualified": True,
                "disqualify_reasons": [],
            })
            reserve_added += 1
        if reserve_added > 0:
            effective_qualified.sort(
                key=lambda it: (
                    -(it["score"] or 0.0),
                    -(it["calibrated_assertiveness"] or 0.0),
                    -(it["advantage_ev"] or -9.0),
                    int(it.get("source_priority", 2)),
                    it["symbol"],
                )
            )
            for idx, it in enumerate(effective_qualified, start=1):
                it["rank"] = idx
            total_scanned = len(open_assets) + reserve_added

    selected = effective_qualified if n_limit is None else effective_qualified[:n_limit]
    payload = {
        "ok": True,
        "mode": "READ_ONLY_SCANNER",
        "limit": "all" if n_limit is None else n_limit,
        "total_assets_known": len(universe),
        "total_assets_scanned": total_scanned,
        "excluded_closed_assets": excluded_closed,
        "excluded_closed_count": len(excluded_closed),
        "qualified_count": len(effective_qualified),
        "qualified_assets": effective_qualified,
        "selected_count": len(selected),
        "selected_assets": selected,
        "selected_asset": selected[0] if (alias_top_one and selected) else (None if alias_top_one else (selected[0] if selected else None)),
        "selection_status": selection_status,
        "reason": reason,
        "shadow_fallback_active": shadow_fallback_active,
        "source_policy": {
            "primary": PRIMARY_SOURCE,
            "reserve_fallback": RESERVE_SOURCE,
            "deduplication": "STRICT_BY_CANONICAL_SYMBOL_XGLOBAL_WINS",
            "deduplicated_reserve_symbols": sorted(deduped_reserve_symbols),
        },
        "shadow_opportunities": shadow_scan,
        "dynamic_champion": shadow_scan.get("dynamic_champion"),
        "qualified_multi_asset_ranking": shadow_scan.get("qualified_multi_asset_ranking"),
        "decision": "AGUARDAR",
        "real_orders": 0,
        "martingale": "1.0x_HARD_BLOCKED",
        "thresholds": {
            "min_candles": MIN_CANDLES,
            "min_settled_outcomes": MIN_OUTCOMES,
            "min_hit_rate": MIN_HIT_RATE,
            "shadow_breakeven_85": round(SHADOW_BREAKEVEN_85, 6),
            "shadow_target_hit_rate": SHADOW_TARGET_HIT_RATE,
            "shadow_target_wilson_lcb_95": SHADOW_TARGET_LCB_95,
            "shadow_min_settled_outcomes": SHADOW_MIN_OUTCOMES,
        },
        "ranking_basis": "wilson95_lower(hit_rate) + vantagem/EV + coerência de regime + alinhamento do motor vencedor + shadow_learning(1m/5m/15m CALL/PUT)",
        "elapsed_ms": round((time.perf_counter() - t0) * 1000.0, 3),
    }
    if not alias_top_one:
        payload["selected_asset"] = selected[0] if selected else None
    _attach_profit_and_daily_windows(payload, store, resolved_shadow_path, live_payouts)
    return payload


def _attach_profit_and_daily_windows(
    payload: dict[str, Any],
    store,
    shadow_db_path: Path | None,
    live_payouts: dict[str, Any],
    *,
    now_ms: int | None = None,
) -> None:
    """Anexa lucro simulado 1.0x (histórico + diário 00:00 America/Sao_Paulo) por ativo.

    Somente leitura; o placar diário é uma janela por timestamp, nunca apaga histórico.
    """
    from .shadow_modes import (
        DAILY_RESET_TIMEZONE,
        asset_profit_windows,
        daily_window_start_ms,
        load_asset_outcome_rows,
        normalize_payouts,
        payout_for,
    )

    start_ms = daily_window_start_ms(now_ms)
    shadow_rows = load_asset_outcome_rows(shadow_db_path)
    bridge_rows: dict[str, list[tuple[str, int, int]]] = {}
    with store._lock:
        for row in store._conn.execute(
            "SELECT symbol, expiry, recorded_at_ms, result FROM learning_samples WHERE result IN ('WIN','LOSS')"
        ).fetchall():
            sym = canonical_symbol(row[0]) or str(row[0])
            bridge_rows.setdefault(sym, []).append(
                (str(row[1] or ""), int(row[2] or 0), 1 if row[3] == "WIN" else 0)
            )
    pay = normalize_payouts(live_payouts)

    def rows_for(sym: str) -> list[tuple[str, int, int]]:
        key = str(sym or "").upper()
        if key in bridge_rows:
            return bridge_rows[key]
        if key in shadow_rows:
            return shadow_rows[key]
        base = key[:-4] if key.endswith(".OTC") else key
        return shadow_rows.get(base, [])

    def enrich(item: dict[str, Any], *, interval: str | None) -> None:
        sym = str(item.get("symbol") or "")
        pct = item.get("effective_payout_pct")
        if pct is None:
            live = item.get("live_observed_payout_pct")
            pct = float(live) if live is not None else payout_for(sym, pay)[0]
            item["effective_payout_pct"] = round(float(pct), 4)
            item.setdefault(
                "effective_payout_source",
                "BRIDGE_OBSERVED" if live is not None else payout_for(sym, pay)[1],
            )
        windows = asset_profit_windows(rows_for(sym), float(pct), start_ms, interval=interval)
        item.update(windows)
        if item.get("simulated_profit_usd_1x") is None:
            item["simulated_profit_usd_1x"] = windows["shadow_simulated_profit_usd_1x"]

    seen_lists: list[list[dict[str, Any]]] = []
    for key in ("qualified_assets", "selected_assets"):
        lst = payload.get(key)
        if isinstance(lst, list):
            seen_lists.append(lst)
    for lst in seen_lists:
        for it in lst:
            if isinstance(it, dict):
                enrich(it, interval=None)
    sel = payload.get("selected_asset")
    if isinstance(sel, dict):
        enrich(sel, interval=None)

    shadow = payload.get("shadow_opportunities")
    opp_items: list[dict[str, Any]] = []
    if isinstance(shadow, dict):
        for key in ("all_ranked_opportunities", "qualified_opportunities"):
            for it in shadow.get(key) or []:
                if isinstance(it, dict):
                    opp_items.append(it)
        top = shadow.get("top_opportunity")
        if isinstance(top, dict):
            opp_items.append(top)
    for it in opp_items:
        enrich(it, interval=str(it.get("interval") or "") or None)

    pool: list[dict[str, Any]] = []
    for lst in seen_lists:
        pool.extend(it for it in lst if isinstance(it, dict))
    if not pool:
        pool = [it for it in opp_items]
    # Dedup por símbolo mantendo a primeira ocorrência.
    uniq: dict[str, dict[str, Any]] = {}
    for it in pool:
        uniq.setdefault(str(it.get("symbol")), it)
    candidates = [it for it in uniq.values() if int(it.get("settled_outcomes") or 0) >= 1 or int(it.get("all_time_n") or it.get("shadow_all_time_n") or 0) >= 1]

    def brief(it: dict[str, Any] | None) -> dict[str, Any] | None:
        if it is None:
            return None
        return {
            "symbol": it.get("symbol"),
            "interval": it.get("interval"),
            "hit_rate": it.get("hit_rate"),
            "effective_payout_pct": it.get("effective_payout_pct"),
            "expected_profit_per_dollar": it.get("expected_profit_per_dollar"),
            "simulated_profit_usd_1x": it.get("simulated_profit_usd_1x"),
            "daily_n": it.get("daily_n"),
            "daily_hit_rate": it.get("daily_hit_rate"),
            "daily_simulated_profit_usd_1x": it.get("daily_simulated_profit_usd_1x"),
        }

    acc = [it for it in candidates if it.get("hit_rate") is not None]
    # Nunca recomendar ativo com lucro simulado negativo (descartado por prejuízo).
    prof = [
        it
        for it in candidates
        if it.get("simulated_profit_usd_1x") is not None and float(it["simulated_profit_usd_1x"]) >= 0.0
    ]
    dprof = [
        it
        for it in candidates
        if int(it.get("daily_n") or 0) >= 1 and float(it.get("daily_simulated_profit_usd_1x") or 0.0) >= 0.0
    ]
    payload["highest_accuracy_asset"] = brief(
        max(acc, key=lambda it: (float(it["hit_rate"]), float(it.get("simulated_profit_usd_1x") or 0.0))) if acc else None
    )
    payload["highest_profit_asset"] = brief(
        max(prof, key=lambda it: (float(it["simulated_profit_usd_1x"]), float(it.get("hit_rate") or 0.0))) if prof else None
    )
    payload["highest_daily_profit_asset"] = brief(
        max(dprof, key=lambda it: float(it.get("daily_simulated_profit_usd_1x") or 0.0)) if dprof else None
    )
    payload["daily_reset_timezone"] = DAILY_RESET_TIMEZONE
    payload["daily_window_start_ms"] = start_ms
    payload["history_preserved"] = True
    payload["simulated_stake_usd"] = 1.0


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
