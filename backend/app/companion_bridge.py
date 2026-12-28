"""TITAN Android Companion Bridge — Authenticated Accessibility, Live Tick & Voice Protocol.

Safety & Governance Invariants:
- DECISION = "AGUARDAR" (core predictive governance unchanged)
- MARTINGALE = "1.0x_HARD_BLOCKED" (strictly flat / no martingale)
- MIN_STAKE_USD = 1.00
- Default selected_mode = "DEMO"
- Explicit user confirmation (confirmed=True) required to switch selected_mode to "REAL"
- Strict Screen-Match Guard: ANY tap requires detected_account_mode == selected_mode.
  Any mismatch or UNKNOWN account mode is hard-blocked with BLOCKED_ACCOUNT_MODE_MISMATCH.
- Closed markets (market_closed=True) are automatically excluded and blocked (BLOCKED_MARKET_CLOSED).
- Visible UI errors block taps safely (BLOCKED_VISIBLE_UI_ERROR).
- Permanent Kill-Switch halts immediately in both DEMO and REAL modes.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

DECISION: str = "AGUARDAR"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
MIN_STAKE_USD: float = 1.00
DEFAULT_AUTO_STAKE_FRACTION: float = 0.05
DEFAULT_ACCOUNT_MODE: str = "DEMO"
VALID_ACCOUNT_MODES = frozenset({"DEMO", "REAL"})
ALLOWED_ACTIONS = frozenset(
    {"NOOP", "SELECT_ASSET", "TAP_BUY", "TAP_SELL", "TAP_STAKE", "TAP_DEMO_BUY", "TAP_DEMO_SELL"}
)

TITAN_ASSET_CATALOG: tuple[str, ...] = (
    "BTCUSDT.OTC",
    "ETHUSDT.OTC",
    "SOLUSDT.OTC",
    "XRPUSDT.OTC",
    "ADAUSDT.OTC",
    "EURUSD.OTC",
    "GBPUSD.OTC",
    "EURGBP.OTC",
    "USDJPY.OTC",
    "GOOGLUSDT.OTC",
)

_ASSET_ALIASES: dict[str, str] = {
    "BTC": "BTCUSDT.OTC", "BITCOIN": "BTCUSDT.OTC", "BTCUSDT": "BTCUSDT.OTC", "BTCUSDT.OTC": "BTCUSDT.OTC", "BTC/USD": "BTCUSDT.OTC",
    "ETH": "ETHUSDT.OTC", "ETHEREUM": "ETHUSDT.OTC", "ETHUSDT": "ETHUSDT.OTC", "ETHUSDT.OTC": "ETHUSDT.OTC", "ETH/USD": "ETHUSDT.OTC",
    "SOL": "SOLUSDT.OTC", "SOLANA": "SOLUSDT.OTC", "SOLUSDT": "SOLUSDT.OTC", "SOLUSDT.OTC": "SOLUSDT.OTC",
    "XRP": "XRPUSDT.OTC", "RIPPLE": "XRPUSDT.OTC", "XRPUSDT": "XRPUSDT.OTC", "XRPUSDT.OTC": "XRPUSDT.OTC",
    "ADA": "ADAUSDT.OTC", "CARDANO": "ADAUSDT.OTC", "ADAUSDT": "ADAUSDT.OTC", "ADAUSDT.OTC": "ADAUSDT.OTC",
    "EURUSD": "EURUSD.OTC", "EUR/USD": "EURUSD.OTC", "EURUSD.OTC": "EURUSD.OTC",
    "GBPUSD": "GBPUSD.OTC", "GBP/USD": "GBPUSD.OTC", "GBPUSD.OTC": "GBPUSD.OTC",
    "EURGBP": "EURGBP.OTC", "EUR/GBP": "EURGBP.OTC", "EURGBP.OTC": "EURGBP.OTC",
    "USDJPY": "USDJPY.OTC", "USD/JPY": "USDJPY.OTC", "USDJPY.OTC": "USDJPY.OTC",
    "GOOGL": "GOOGLUSDT.OTC", "GOOGLE": "GOOGLUSDT.OTC", "GOOGLUSDT": "GOOGLUSDT.OTC", "GOOGLUSDT.OTC": "GOOGLUSDT.OTC",
}

_REAL_PATTERNS = (
    re.compile(r"\bCONTA\s+REAL\b", re.IGNORECASE),
    re.compile(r"\bREAL\s+ACCOUNT\b", re.IGNORECASE),
    re.compile(r"\bSALDO\s+REAL\b", re.IGNORECASE),
    re.compile(r"\bLIVE\s+ACCOUNT\b", re.IGNORECASE),
    re.compile(r"\bCONTA\s+LIVE\b", re.IGNORECASE),
    re.compile(r"\bREAL\b", re.IGNORECASE),
    re.compile(r"\bLIVE\b", re.IGNORECASE),
)

_DEMO_PATTERNS = (
    re.compile(r"\bCONTA\s+DEMO\b", re.IGNORECASE),
    re.compile(r"\bDEMO\s+ACCOUNT\b", re.IGNORECASE),
    re.compile(r"\bSALDO\s+DEMO\b", re.IGNORECASE),
    re.compile(r"\bPRACTICE\b", re.IGNORECASE),
    re.compile(r"\bCONTA\s+TREINO\b", re.IGNORECASE),
    re.compile(r"\bDEMO\b", re.IGNORECASE),
)

_CLOSED_MARKET_PATTERNS = (
    re.compile(r"\bMERCADO\s+FECHADO\b", re.IGNORECASE),
    re.compile(r"\bMARKET\s+CLOSED\b", re.IGNORECASE),
    re.compile(r"\bFECHADO\b", re.IGNORECASE),
    re.compile(r"\bCLOSED\b", re.IGNORECASE),
    re.compile(r"\bINDISPON[ÍI]VEL\b", re.IGNORECASE),
)

_COUNTDOWN_REGEX = re.compile(r"\b(\d{1,2}):([0-5]\d)\b")
_LIVE_PRICE_REGEX = re.compile(r"^\s*(\d{1,7}\.\d{2,6})\s*$")

_UI_ERROR_PATTERNS = (
    ("SALDO_INSUFICIENTE", re.compile(r"\b(saldo\s+insuficiente|insufficient\s+balance|fundos\s+insuficientes)\b", re.IGNORECASE)),
    ("DESCONECTADO", re.compile(r"\b(desconectado|sem\s+conex[ãa]o|connection\s+lost|offline|reconectando)\b", re.IGNORECASE)),
    ("MERCADO_FECHADO", re.compile(r"\b(mercado\s+fechado|market\s+closed)\b", re.IGNORECASE)),
    ("ERRO_GENERICO", re.compile(r"\b(erro|error|falha\s+na\s+ordem|order\s+failed)\b", re.IGNORECASE)),
)


def safety_locks_payload(selected_mode: str = DEFAULT_ACCOUNT_MODE) -> dict[str, Any]:
    mode = selected_mode if selected_mode in VALID_ACCOUNT_MODES else DEFAULT_ACCOUNT_MODE
    return {
        "selected_mode": mode,
        "demo_only_default": True,
        "mode_match_required": True,
        "decision": DECISION,
        "martingale": MARTINGALE,
        "min_stake": MIN_STAKE_USD,
        "asset_catalog_size": len(TITAN_ASSET_CATALOG),
    }


def _now_ms() -> int:
    return int(time.time() * 1000)


def normalize_asset_symbol(raw: str | None) -> str | None:
    if not raw:
        return None
    text = str(raw).strip().upper()
    if text in _ASSET_ALIASES:
        return _ASSET_ALIASES[text]
    compact = re.sub(r"\s+", "", text)
    if compact in _ASSET_ALIASES:
        return _ASSET_ALIASES[compact]
    for alias in sorted(_ASSET_ALIASES.keys(), key=len, reverse=True):
        if re.search(rf"(?<![A-Z0-9]){re.escape(alias)}(?![A-Z0-9])", text):
            return _ASSET_ALIASES[alias]
    return _normalize_dynamic_asset_symbol(text)


_DYNAMIC_ASSET_RE = re.compile(r"^([A-Z0-9]{2,16})(?:/([A-Z0-9]{2,12}))?(?:\.OTC)?$")


def _normalize_dynamic_asset_symbol(text: str) -> str | None:
    """Accept any single-token open-asset symbol, not only the 10-item seed catalog."""
    stripped = text.strip().upper()
    if not stripped:
        return None
    if " " in stripped and "/" not in stripped:
        return None
    compact = re.sub(r"\s+", "", stripped)
    match = _DYNAMIC_ASSET_RE.match(compact)
    if not match:
        return None
    base = match.group(1) + (match.group(2) or "")
    if base.isdigit() or len(base) < 3:
        return None
    if not re.search(r"[A-Z]", base):
        return None
    return base + ".OTC"


def parse_balance_info(balance_text: str | None) -> tuple[float | None, str]:
    if not balance_text:
        return None, "UNKNOWN"
    raw = str(balance_text).strip()
    currency = "UNKNOWN"
    upper = raw.upper()
    if "R$" in upper or "BRL" in upper or "REAIS" in upper or "REAL" in upper:
        currency = "BRL"
    elif "US$" in upper or "USD" in upper or "$" in upper or "DÓLAR" in upper or "DOLAR" in upper:
        currency = "USD"
    cleaned = re.sub(r"[^0-9,.-]", "", raw)
    if not cleaned:
        return None, currency
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        parts = cleaned.split(",")
        if len(parts[-1]) == 2:
            cleaned = cleaned.replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    try:
        return round(float(cleaned), 2), currency
    except ValueError:
        return None, currency


def detect_market_closed(market_closed_flag: bool | None = None, visible_texts: list[str] | None = None) -> bool:
    if market_closed_flag is True:
        return True
    if visible_texts:
        for text in visible_texts:
            if not text:
                continue
            for pat in _CLOSED_MARKET_PATTERNS:
                if pat.search(str(text)):
                    return True
    return False


def extract_countdown_seconds(countdown_seconds: int | None = None, visible_texts: list[str] | None = None) -> int | None:
    if countdown_seconds is not None and countdown_seconds >= 0:
        return int(countdown_seconds)
    if visible_texts:
        for text in visible_texts:
            if not text:
                continue
            m = _COUNTDOWN_REGEX.search(str(text))
            if m:
                return int(m.group(1)) * 60 + int(m.group(2))
    return None


def extract_visible_errors(explicit_errors: list[str] | None = None, visible_texts: list[str] | None = None) -> list[str]:
    found: list[str] = []
    if explicit_errors:
        for err in explicit_errors:
            s = str(err).strip()
            if s and s not in found:
                found.append(s)
    if visible_texts:
        for text in visible_texts:
            if not text:
                continue
            for code, pat in _UI_ERROR_PATTERNS:
                if pat.search(str(text)) and code not in found:
                    found.append(code)
    return found


def extract_live_price(
    live_price: float | None = None,
    live_price_raw: str | None = None,
    visible_texts: list[str] | None = None,
) -> tuple[float | None, str | None]:
    """Extract forming-candle live price quote (e.g. '1.08452', '94210.50', '0.62315')."""
    if live_price is not None and live_price > 0:
        raw = live_price_raw.strip() if live_price_raw else f"{live_price}"
        return round(float(live_price), 6), raw
    if live_price_raw:
        m = _LIVE_PRICE_REGEX.match(str(live_price_raw))
        if m:
            try:
                val = round(float(m.group(1)), 6)
                if val > 0:
                    return val, m.group(1)
            except ValueError:
                pass
    if visible_texts:
        for text in visible_texts:
            if not text:
                continue
            s = str(text).strip()
            if "$" in s or "%" in s or ":" in s:
                continue
            m = _LIVE_PRICE_REGEX.match(s)
            if m:
                try:
                    val = round(float(m.group(1)), 6)
                    if val > 0:
                        return val, m.group(1)
                except ValueError:
                    continue
    return None, None


def classify_account_mode(raw_mode: str | None, visible_texts: list[str] | None = None) -> tuple[str, str]:
    candidates: list[str] = []
    if raw_mode and str(raw_mode).strip():
        candidates.append(str(raw_mode).strip())
    if visible_texts:
        for item in visible_texts:
            if item and str(item).strip():
                candidates.append(str(item).strip())
    for text in candidates:
        for pattern in _REAL_PATTERNS:
            if pattern.search(text):
                return "REAL", f"real_indicator_detected:{text[:48]}"
    for text in candidates:
        for pattern in _DEMO_PATTERNS:
            if pattern.search(text):
                return "DEMO", f"demo_verified:{text[:48]}"
    return "UNKNOWN", "no_account_badge_verified"


def calculate_stake(
    bankroll: float | None,
    *,
    explicit_stake: float | None = None,
    min_stake: float = MIN_STAKE_USD,
    auto_fraction: float = DEFAULT_AUTO_STAKE_FRACTION,
    strict_cap: float | None = None,
) -> dict[str, Any]:
    if bankroll is None or bankroll <= 0:
        return {"ok": False, "stake": None, "mode": "EXPLICIT" if explicit_stake is not None else "AUTO", "reason": "INSUFFICIENT_OR_UNKNOWN_BANKROLL", "martingale": MARTINGALE}
    bankroll_val = round(float(bankroll), 2)
    cap = bankroll_val if strict_cap is None else min(bankroll_val, round(float(strict_cap), 2))
    if cap < min_stake:
        return {"ok": False, "stake": None, "mode": "EXPLICIT" if explicit_stake is not None else "AUTO", "reason": "BANKROLL_BELOW_MIN_STAKE", "martingale": MARTINGALE}
    if explicit_stake is not None:
        if explicit_stake <= 0:
            return {"ok": False, "stake": None, "mode": "EXPLICIT", "reason": "INVALID_NON_POSITIVE_STAKE", "martingale": MARTINGALE}
        raw_val = round(float(explicit_stake), 2)
        if raw_val < min_stake:
            return {"ok": True, "stake": round(min_stake, 2), "requested_stake": raw_val, "mode": "EXPLICIT_CLAMPED_MIN", "reason": "CLAMPED_TO_MIN_STAKE", "martingale": MARTINGALE}
        if raw_val > cap:
            return {"ok": True, "stake": round(cap, 2), "requested_stake": raw_val, "mode": "EXPLICIT_CLAMPED_CAP", "reason": "CLAMPED_TO_BANKROLL_CAP", "martingale": MARTINGALE}
        return {"ok": True, "stake": raw_val, "requested_stake": raw_val, "mode": "EXPLICIT", "reason": "EXPLICIT_STAKE_ACCEPTED", "martingale": MARTINGALE}
    computed = round(min(max(min_stake, bankroll_val * float(auto_fraction)), cap), 2)
    return {"ok": True, "stake": computed, "mode": "AUTO", "reason": "AUTO_CONSERVATIVE_BANKROLL_STAKE", "martingale": MARTINGALE}


def select_open_assets(
    candidates: list[dict[str, Any]] | None = None,
    *,
    preferred_asset: str | None = None,
    target_asset_count: int | str | None = None,
) -> dict[str, Any]:
    normalized_pref = normalize_asset_symbol(preferred_asset)
    pool: list[dict[str, Any]] = []
    if candidates:
        for idx, item in enumerate(candidates):
            sym = normalize_asset_symbol(item.get("symbol") or item.get("asset"))
            if not sym:
                continue
            if bool(item.get("market_closed", False) or item.get("marketClosed", False)):
                continue
            score = float(item.get("score", item.get("probability", 0.0)) or 0.0)
            pool.append({"symbol": sym, "score": score, "order": idx, "market_closed": False})
    else:
        for idx, sym in enumerate(TITAN_ASSET_CATALOG):
            pool.append({"symbol": sym, "score": 1.0 - (idx * 0.01), "order": idx, "market_closed": False})

    if not pool:
        return {"ok": False, "selected_assets": [], "selected_asset": None, "reason": "NO_OPEN_ASSETS", "open_count": 0}
    pool.sort(key=lambda e: (-e["score"], e["order"]))

    if normalized_pref and target_asset_count is None:
        for entry in pool:
            if entry["symbol"] == normalized_pref:
                return {"ok": True, "selected_assets": [normalized_pref], "selected_asset": normalized_pref, "target_asset_count": 1, "reason": "USER_EXPLICIT_ASSET_OVERRIDE", "open_count": len(pool)}
        return {"ok": True, "selected_assets": [pool[0]["symbol"]], "selected_asset": pool[0]["symbol"], "target_asset_count": 1, "reason": "PREFERRED_ASSET_CLOSED_FALLBACK_TOP_OPEN", "open_count": len(pool)}

    if isinstance(target_asset_count, str) and target_asset_count.upper() == "ALL":
        chosen = [e["symbol"] for e in pool]
        return {"ok": True, "selected_assets": chosen, "selected_asset": chosen[0], "target_asset_count": "ALL", "reason": "MULTI_ASSET_ALL_OPEN", "open_count": len(pool)}

    if isinstance(target_asset_count, int) and target_asset_count > 0:
        limit = min(len(pool), target_asset_count)
        chosen = [e["symbol"] for e in pool[:limit]]
        return {"ok": True, "selected_assets": chosen, "selected_asset": chosen[0], "target_asset_count": target_asset_count, "reason": f"MULTI_ASSET_TOP_{limit}_OPEN", "open_count": len(pool)}

    chosen = [pool[0]["symbol"]]
    return {"ok": True, "selected_assets": chosen, "selected_asset": chosen[0], "target_asset_count": None, "reason": "AUTO_TOP_RANKED_OPEN_ASSET", "open_count": len(pool)}


def select_best_open_asset(candidates: list[dict[str, Any]] | None = None, *, preferred_asset: str | None = None) -> dict[str, Any]:
    return select_open_assets(candidates, preferred_asset=preferred_asset, target_asset_count=None)


def parse_voice_command(text: str | None) -> dict[str, Any]:
    raw = (text or "").strip()
    if not raw:
        return {"intent": "UNKNOWN", "raw_text": "", "reason": "EMPTY_COMMAND"}
    lower = raw.lower()
    if re.search(r"\b(parar|pare|stop|cancelar|travar|kill\s*switch|encerrar)\b", lower):
        return {"intent": "STOP", "raw_text": raw, "stake_mode": None, "requested_stake": None, "requested_asset": None, "target_asset_count": None, "reason": "VOICE_STOP_KILL_SWITCH"}
    if re.search(r"\b(operar|iniciar|come[çc]ar|rodar|ativar)\b", lower):
        requested_asset = normalize_asset_symbol(raw)
        requested_stake: float | None = None
        target_asset_count: int | str | None = None
        currency = "USD"
        if re.search(r"\b(todos\s+os\s+ativos|todos\s+ativos|all\s+assets)\b", lower):
            target_asset_count = "ALL"
        else:
            cnt_match = re.search(r"\b(\d+)\s+ativos?\b", lower)
            if cnt_match:
                parsed_cnt = int(cnt_match.group(1))
                if parsed_cnt > 0:
                    target_asset_count = parsed_cnt
        neg_match = re.search(r"-\s*\d+(?:[.,]\d+)?", lower)
        if neg_match:
            val = float(neg_match.group(0).replace(" ", "").replace(",", "."))
            return {"intent": "OPERATE", "raw_text": raw, "stake_mode": "EXPLICIT", "requested_stake": val, "currency": currency, "requested_asset": requested_asset, "target_asset_count": target_asset_count, "reason": "INVALID_NEGATIVE_STAKE"}
        cents_match = re.search(r"(\d+(?:[.,]\d+)?)\s*centavos?", lower)
        if cents_match:
            requested_stake = round(float(cents_match.group(1).replace(",", ".")) / 100.0, 2)
        else:
            amt_match = re.search(r"(?:com|de|valor|entrada|stake|\$|r\$|us\$)\s*(?:r\$|us\$|\$)?\s*(\d+(?:[.,]\d+)?)", lower)
            if not amt_match:
                amt_match = re.search(r"(\d+(?:[.,]\d+)?)\s*(?:d[óo]lar(?:es)?|usd|reais|real|brl)", lower)
            if amt_match:
                requested_stake = round(float(amt_match.group(1).replace(",", ".")), 2)
        if re.search(r"\b(reais|real|brl)\b|r\$", lower):
            currency = "BRL"
        return {"intent": "OPERATE", "raw_text": raw, "stake_mode": "EXPLICIT" if requested_stake is not None else "AUTO", "requested_stake": requested_stake, "currency": currency, "requested_asset": requested_asset, "target_asset_count": target_asset_count, "reason": "VOICE_OPERATE_PARSED"}
    return {"intent": "UNKNOWN", "raw_text": raw, "stake_mode": None, "requested_stake": None, "requested_asset": normalize_asset_symbol(raw), "target_asset_count": None, "reason": "UNRECOGNIZED_VOICE_COMMAND"}


def _button_center(bounds: dict[str, Any] | None) -> tuple[float, float] | None:
    if not isinstance(bounds, dict):
        return None
    try:
        x, y, w, h = float(bounds["x"]), float(bounds["y"]), float(bounds["w"]), float(bounds["h"])
    except (KeyError, TypeError, ValueError):
        return None
    if w <= 0 or h <= 0 or x < 0 or y < 0:
        return None
    return round(x + (w / 2.0), 2), round(y + (h / 2.0), 2)


@dataclass
class CompanionSnapshotInput:
    device_id: str = "android-companion"
    account_mode: str | None = None
    visible_texts: list[str] | None = None
    active_asset: str | None = None
    balance_text: str | None = None
    detected_buttons: dict[str, dict[str, float]] | None = None
    requested_action: str | None = None
    target_asset: str | None = None
    market_closed: bool = False
    countdown_seconds: int | None = None
    visible_errors: list[str] | None = None
    live_price: float | None = None
    live_price_raw: str | None = None
    live_price_y: float | None = None
    open_assets: list[dict[str, Any]] | None = None
    client_ts_ms: int | None = None
    package_name: str | None = None
    app_version: str | None = None


class CompanionBridge:
    """SQLite WAL-backed state machine and audit ledger for TITAN Android Companion."""

    def __init__(self, db_path: Path | str):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._active_ws_count = 0
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), timeout=5.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA busy_timeout=5000;")
        return conn

    def _init_db(self) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS companion_state (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        selected_mode TEXT NOT NULL DEFAULT 'DEMO',
                        armed INTEGER NOT NULL DEFAULT 0,
                        kill_switch INTEGER NOT NULL DEFAULT 0,
                        connected INTEGER NOT NULL DEFAULT 0,
                        device_id TEXT NOT NULL DEFAULT '',
                        app_version TEXT NOT NULL DEFAULT '',
                        last_heartbeat_ms INTEGER NOT NULL DEFAULT 0,
                        heartbeat_latency_ms REAL,
                        last_account_mode TEXT NOT NULL DEFAULT 'UNKNOWN',
                        last_account_evidence TEXT NOT NULL DEFAULT '',
                        last_active_asset TEXT NOT NULL DEFAULT '',
                        last_market_closed INTEGER NOT NULL DEFAULT 0,
                        last_balance_text TEXT NOT NULL DEFAULT '',
                        last_balance_value REAL,
                        last_balance_currency TEXT NOT NULL DEFAULT 'UNKNOWN',
                        last_live_price REAL,
                        last_live_price_raw TEXT NOT NULL DEFAULT '',
                        last_live_price_y REAL,
                        last_tick_delta REAL,
                        last_detected_buttons_json TEXT NOT NULL DEFAULT '{}',
                        target_asset TEXT NOT NULL DEFAULT '',
                        target_asset_count TEXT NOT NULL DEFAULT '',
                        stake_mode TEXT NOT NULL DEFAULT 'AUTO',
                        explicit_stake REAL,
                        last_computed_stake REAL,
                        last_voice_command TEXT NOT NULL DEFAULT '',
                        updated_at_ms INTEGER NOT NULL DEFAULT 0
                    );
                    CREATE TABLE IF NOT EXISTS companion_events (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts_ms INTEGER NOT NULL,
                        event_type TEXT NOT NULL,
                        device_id TEXT NOT NULL DEFAULT '',
                        account_mode TEXT NOT NULL DEFAULT 'UNKNOWN',
                        active_asset TEXT NOT NULL DEFAULT '',
                        balance_text TEXT NOT NULL DEFAULT '',
                        balance_value REAL,
                        command_id TEXT NOT NULL DEFAULT '',
                        action TEXT NOT NULL DEFAULT '',
                        reason TEXT NOT NULL DEFAULT '',
                        latency_ms REAL,
                        payload_json TEXT NOT NULL DEFAULT '{}'
                    );
                    CREATE TABLE IF NOT EXISTS companion_commands (
                        command_id TEXT PRIMARY KEY,
                        created_at_ms INTEGER NOT NULL,
                        device_id TEXT NOT NULL DEFAULT '',
                        action TEXT NOT NULL,
                        target_asset TEXT NOT NULL DEFAULT '',
                        target_x REAL,
                        target_y REAL,
                        stake_amount REAL,
                        selected_mode_at_issue TEXT NOT NULL DEFAULT 'DEMO',
                        account_mode_at_issue TEXT NOT NULL,
                        status TEXT NOT NULL,
                        reason TEXT NOT NULL DEFAULT '',
                        ack_at_ms INTEGER,
                        execution_latency_ms REAL,
                        pre_balance_text TEXT NOT NULL DEFAULT '',
                        pre_balance_value REAL,
                        post_balance_text TEXT NOT NULL DEFAULT '',
                        post_balance_value REAL,
                        balance_delta REAL,
                        ack_detail TEXT NOT NULL DEFAULT ''
                    );
                    """
                )
                conn.execute(
                    "INSERT OR IGNORE INTO companion_state (id, selected_mode, armed, kill_switch, connected, updated_at_ms) VALUES (1, 'DEMO', 0, 0, 0, ?)",
                    (_now_ms(),),
                )
                conn.commit()

    def _get_state_row(self, conn: sqlite3.Connection) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM companion_state WHERE id = 1").fetchone()
        assert row is not None
        return row

    def _log_event(
        self, conn: sqlite3.Connection, *, event_type: str, device_id: str = "", account_mode: str = "UNKNOWN",
        active_asset: str = "", balance_text: str = "", balance_value: float | None = None, command_id: str = "",
        action: str = "", reason: str = "", latency_ms: float | None = None, payload: dict[str, Any] | None = None,
    ) -> int:
        cur = conn.execute(
            "INSERT INTO companion_events (ts_ms, event_type, device_id, account_mode, active_asset, balance_text, balance_value, command_id, action, reason, latency_ms, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_now_ms(), event_type, device_id, account_mode, active_asset, balance_text, balance_value, command_id, action, reason, latency_ms, json.dumps(payload or {}, ensure_ascii=False)),
        )
        return int(cur.lastrowid or 0)

    def set_mode(self, mode: str, *, confirmed: bool = False, reason: str = "user_mode_switch") -> dict[str, Any]:
        target_mode = (mode or "").strip().upper()
        now = _now_ms()
        with self._lock:
            with self._connect() as conn:
                row = self._get_state_row(conn)
                current_mode = row["selected_mode"]
                if target_mode not in VALID_ACCOUNT_MODES:
                    return {"ok": False, "selected_mode": current_mode, "reason": "INVALID_ACCOUNT_MODE", **safety_locks_payload(current_mode)}
                if target_mode == "REAL" and not confirmed:
                    self._log_event(conn, event_type="REAL_MODE_CONFIRMATION_REQUIRED", device_id=row["device_id"], account_mode=row["last_account_mode"], reason="explicit_confirmation_required_for_real_mode")
                    conn.commit()
                    return {"ok": False, "selected_mode": current_mode, "reason": "REAL_MODE_CONFIRMATION_REQUIRED", **safety_locks_payload(current_mode)}
                conn.execute("UPDATE companion_state SET selected_mode = ?, updated_at_ms = ? WHERE id = 1", (target_mode, now))
                self._log_event(conn, event_type="ACCOUNT_MODE_CHANGED", device_id=row["device_id"], account_mode=target_mode, reason=f"{current_mode}->{target_mode}:{reason}")
                conn.commit()
        return {"ok": True, "selected_mode": target_mode, "confirmed": confirmed, "reason": f"MODE_SET_{target_mode}", **safety_locks_payload(target_mode)}

    def handle_voice_command(self, text: str, *, device_id: str = "android-companion") -> dict[str, Any]:
        parsed = parse_voice_command(text)
        now = _now_ms()
        if parsed["intent"] == "STOP":
            ks = self.trigger_kill_switch(reason=f"voice_stop:{text[:64]}")
            with self._lock:
                with self._connect() as conn:
                    conn.execute("UPDATE companion_state SET last_voice_command = ?, updated_at_ms = ? WHERE id = 1", (text, now))
                    conn.commit()
            return {"ok": True, "parsed": parsed, "action_taken": "KILL_SWITCH_TRIGGERED", **ks}
        if parsed["intent"] == "OPERATE":
            req_stake = parsed.get("requested_stake")
            if req_stake is not None and req_stake <= 0:
                return {"ok": False, "parsed": parsed, "reason": "INVALID_NON_POSITIVE_STAKE", **safety_locks_payload()}
            with self._lock:
                with self._connect() as conn:
                    row = self._get_state_row(conn)
                    selected_mode = row["selected_mode"]
                    stake_mode = parsed["stake_mode"] or "AUTO"
                    target_asset = parsed.get("requested_asset") or ""
                    raw_cnt = parsed.get("target_asset_count")
                    cnt_str = "" if raw_cnt is None else str(raw_cnt)
                    bankroll = row["last_balance_value"]
                    stake_calc = calculate_stake(bankroll, explicit_stake=req_stake) if bankroll is not None else {"ok": True, "stake": req_stake, "mode": stake_mode, "reason": "AWAITING_BANKROLL_SNAPSHOT"}
                    conn.execute(
                        "UPDATE companion_state SET armed = 1, kill_switch = 0, stake_mode = ?, explicit_stake = ?, last_computed_stake = COALESCE(?, last_computed_stake), target_asset = CASE WHEN ? != '' THEN ? ELSE target_asset END, target_asset_count = CASE WHEN ? != '' THEN ? ELSE target_asset_count END, last_voice_command = ?, updated_at_ms = ? WHERE id = 1",
                        (stake_mode, req_stake, stake_calc.get("stake"), target_asset, target_asset, cnt_str, cnt_str, text, now),
                    )
                    self._log_event(conn, event_type="VOICE_COMMAND_OPERATE", device_id=device_id, account_mode=row["last_account_mode"], active_asset=target_asset or row["last_active_asset"], reason=parsed["reason"], payload={"parsed": parsed, "stake_calc": stake_calc})
                    conn.commit()
            return {"ok": True, "armed": True, "kill_switch": False, "parsed": parsed, "stake_calc": stake_calc, "target_asset": target_asset or None, "target_asset_count": raw_cnt, **safety_locks_payload(selected_mode)}
        return {"ok": False, "parsed": parsed, "reason": parsed["reason"], **safety_locks_payload()}

    def set_ws_connected(self, connected: bool, device_id: str = "") -> None:
        now = _now_ms()
        with self._lock:
            self._active_ws_count = self._active_ws_count + 1 if connected else max(0, self._active_ws_count - 1)
            is_connected = 1 if self._active_ws_count > 0 else 0
            with self._connect() as conn:
                conn.execute(
                    "UPDATE companion_state SET connected = ?, device_id = CASE WHEN ? != '' THEN ? ELSE device_id END, last_heartbeat_ms = CASE WHEN ? = 1 THEN ? ELSE last_heartbeat_ms END, updated_at_ms = ? WHERE id = 1",
                    (is_connected, device_id, device_id, is_connected, now, now),
                )
                self._log_event(conn, event_type="WS_CONNECTED" if connected else "WS_DISCONNECTED", device_id=device_id, reason=f"active_sockets={self._active_ws_count}")
                conn.commit()

    def record_heartbeat(self, client_ts_ms: int | None = None, device_id: str = "") -> dict[str, Any]:
        now = _now_ms()
        latency_ms = round(max(0.0, float(now - int(client_ts_ms))), 2) if client_ts_ms and client_ts_ms > 0 else None
        with self._lock:
            with self._connect() as conn:
                row = self._get_state_row(conn)
                selected_mode = row["selected_mode"]
                conn.execute(
                    "UPDATE companion_state SET last_heartbeat_ms = ?, heartbeat_latency_ms = COALESCE(?, heartbeat_latency_ms), device_id = CASE WHEN ? != '' THEN ? ELSE device_id END, updated_at_ms = ? WHERE id = 1",
                    (now, latency_ms, device_id, device_id, now),
                )
                conn.commit()
        return {"type": "pong", "client_ts_ms": client_ts_ms, "server_ts_ms": now, "latency_ms": latency_ms, **safety_locks_payload(selected_mode)}

    def arm(self, *, reset_kill_switch: bool = False, reason: str = "manual_user_arm") -> dict[str, Any]:
        now = _now_ms()
        with self._lock:
            with self._connect() as conn:
                row = self._get_state_row(conn)
                selected_mode = row["selected_mode"]
                if bool(row["kill_switch"]) and not reset_kill_switch:
                    self._log_event(conn, event_type="ARM_BLOCKED_KILL_SWITCH", device_id=row["device_id"], account_mode=row["last_account_mode"], reason="kill_switch_active_requires_explicit_reset")
                    conn.commit()
                    return {"ok": False, "armed": False, "kill_switch": True, "reason": "BLOCKED_KILL_SWITCH", **safety_locks_payload(selected_mode)}
                conn.execute("UPDATE companion_state SET armed = 1, kill_switch = 0, updated_at_ms = ? WHERE id = 1", (now,))
                self._log_event(conn, event_type=f"COMPANION_ARMED_{selected_mode}", device_id=row["device_id"], account_mode=row["last_account_mode"], reason=reason)
                conn.commit()
        return {"ok": True, "armed": True, "kill_switch": False, "reason": f"ARMED_{selected_mode}", **safety_locks_payload(selected_mode)}

    def disarm(self, *, reason: str = "manual_user_disarm") -> dict[str, Any]:
        now = _now_ms()
        with self._lock:
            with self._connect() as conn:
                row = self._get_state_row(conn)
                selected_mode = row["selected_mode"]
                conn.execute("UPDATE companion_state SET armed = 0, updated_at_ms = ? WHERE id = 1", (now,))
                self._log_event(conn, event_type="COMPANION_DISARMED", device_id=row["device_id"], account_mode=row["last_account_mode"], reason=reason)
                conn.commit()
                ks = bool(row["kill_switch"])
        return {"ok": True, "armed": False, "kill_switch": ks, "reason": "DISARMED", **safety_locks_payload(selected_mode)}

    def trigger_kill_switch(self, *, reason: str = "manual_kill_switch") -> dict[str, Any]:
        now = _now_ms()
        with self._lock:
            with self._connect() as conn:
                row = self._get_state_row(conn)
                selected_mode = row["selected_mode"]
                conn.execute("UPDATE companion_state SET armed = 0, kill_switch = 1, updated_at_ms = ? WHERE id = 1", (now,))
                self._log_event(conn, event_type="KILL_SWITCH_TRIGGERED", device_id=row["device_id"], account_mode=row["last_account_mode"], reason=reason)
                conn.commit()
        return {"ok": True, "armed": False, "kill_switch": True, "reason": "KILL_SWITCH_ACTIVE", **safety_locks_payload(selected_mode)}

    def ingest_snapshot(self, snap: CompanionSnapshotInput) -> dict[str, Any]:
        now = _now_ms()
        normalized_mode, mode_evidence = classify_account_mode(snap.account_mode, snap.visible_texts)
        balance_text = (snap.balance_text or "").strip()
        balance_value, balance_currency = parse_balance_info(balance_text)
        active_asset = normalize_asset_symbol(snap.active_asset) or (snap.active_asset or "").strip()
        market_closed = detect_market_closed(snap.market_closed, snap.visible_texts)
        countdown_seconds = extract_countdown_seconds(snap.countdown_seconds, snap.visible_texts)
        visible_errors = extract_visible_errors(snap.visible_errors, snap.visible_texts)
        live_price, live_price_raw = extract_live_price(snap.live_price, snap.live_price_raw, snap.visible_texts)
        buttons = snap.detected_buttons or {}
        latency_ms = round(max(0.0, float(now - int(snap.client_ts_ms))), 2) if snap.client_ts_ms and snap.client_ts_ms > 0 else None
        requested_action = (snap.requested_action or "NOOP").strip().upper()
        if requested_action not in ALLOWED_ACTIONS:
            requested_action = "NOOP"

        with self._lock:
            with self._connect() as conn:
                row = self._get_state_row(conn)
                selected_mode = row["selected_mode"]
                armed = bool(row["armed"])
                kill_switch = bool(row["kill_switch"])
                explicit_stake = row["explicit_stake"]
                persisted_target = (row["target_asset"] or "").strip()
                raw_cnt = (row["target_asset_count"] or "").strip()
                parsed_cnt: int | str | None = "ALL" if raw_cnt == "ALL" else (int(raw_cnt) if raw_cnt.isdigit() else None)

                prev_live_price = row["last_live_price"]
                tick_delta: float | None = None
                if live_price is not None and prev_live_price is not None:
                    tick_delta = round(live_price - float(prev_live_price), 6)

                preferred = normalize_asset_symbol(snap.target_asset) or normalize_asset_symbol(persisted_target)
                asset_choice = select_open_assets(snap.open_assets, preferred_asset=preferred, target_asset_count=parsed_cnt)
                resolved_target = asset_choice.get("selected_asset") or preferred or active_asset
                stake_calc = calculate_stake(balance_value, explicit_stake=explicit_stake)
                computed_stake = stake_calc.get("stake")

                conn.execute(
                    """
                    UPDATE companion_state
                    SET device_id = ?, app_version = CASE WHEN ? != '' THEN ? ELSE app_version END,
                        last_heartbeat_ms = ?, heartbeat_latency_ms = COALESCE(?, heartbeat_latency_ms),
                        last_account_mode = ?, last_account_evidence = ?, last_active_asset = ?,
                        last_market_closed = ?, last_balance_text = ?, last_balance_value = ?,
                        last_balance_currency = ?,
                        last_live_price = COALESCE(?, last_live_price),
                        last_live_price_raw = CASE WHEN ? != '' THEN ? ELSE last_live_price_raw END,
                        last_live_price_y = COALESCE(?, last_live_price_y),
                        last_tick_delta = COALESCE(?, last_tick_delta),
                        last_detected_buttons_json = ?,
                        target_asset = CASE WHEN ? != '' THEN ? ELSE target_asset END,
                        last_computed_stake = COALESCE(?, last_computed_stake), updated_at_ms = ?
                    WHERE id = 1
                    """,
                    (
                        snap.device_id, snap.app_version or "", snap.app_version or "", now, latency_ms,
                        normalized_mode, mode_evidence, active_asset, 1 if market_closed else 0,
                        balance_text, balance_value, balance_currency,
                        live_price, live_price_raw or "", live_price_raw or "", snap.live_price_y, tick_delta,
                        json.dumps(buttons, ensure_ascii=False), resolved_target or "", resolved_target or "", computed_stake, now,
                    ),
                )

                command_id = f"cmd-{uuid.uuid4().hex[:16]}"
                action, reason, cmd_status = "NOOP", "READY_NO_SIGNAL", "NOOP"
                tap_x: float | None = None
                tap_y: float | None = None

                if kill_switch:
                    reason, cmd_status = "BLOCKED_KILL_SWITCH", "BLOCKED"
                elif normalized_mode != selected_mode:
                    reason, cmd_status = "BLOCKED_ACCOUNT_MODE_MISMATCH", "BLOCKED_ACCOUNT_MODE_MISMATCH"
                elif not armed:
                    reason, cmd_status = "DISARMED", "DISARMED"
                elif market_closed and requested_action in ("TAP_BUY", "TAP_SELL", "TAP_DEMO_BUY", "TAP_DEMO_SELL"):
                    reason, cmd_status = "BLOCKED_MARKET_CLOSED", "BLOCKED_MARKET_CLOSED"
                elif visible_errors and requested_action in ("TAP_BUY", "TAP_SELL", "TAP_DEMO_BUY", "TAP_DEMO_SELL"):
                    reason, cmd_status = "BLOCKED_VISIBLE_UI_ERROR", "BLOCKED_VISIBLE_UI_ERROR"
                else:
                    if requested_action == "SELECT_ASSET" or (
                        resolved_target and active_asset and resolved_target.upper() != active_asset.upper()
                        and ("asset_selector" in buttons or f"asset:{resolved_target}" in buttons)
                    ):
                        btn_key = f"asset:{resolved_target}" if f"asset:{resolved_target}" in buttons else "asset_selector"
                        center = _button_center(buttons.get(btn_key))
                        if center is not None:
                            action, (tap_x, tap_y), reason, cmd_status = "SELECT_ASSET", center, f"SELECT_OPEN_ASSET:{resolved_target}", "ISSUED"
                        else:
                            reason = "MISSING_ASSET_SELECTOR_BOUNDS"
                    elif requested_action == "TAP_STAKE":
                        center = _button_center(buttons.get("stake_input") or buttons.get("stake"))
                        if center is not None and stake_calc.get("ok"):
                            action, (tap_x, tap_y), reason, cmd_status = "TAP_STAKE", center, f"STAKE_INPUT_AUTHORIZED:{computed_stake}", "ISSUED"
                        else:
                            reason = "MISSING_STAKE_BOUNDS_OR_INVALID_BANKROLL"
                    elif requested_action in ("TAP_BUY", "TAP_DEMO_BUY"):
                        center = _button_center(buttons.get("buy"))
                        if center is not None:
                            action = "TAP_DEMO_BUY" if selected_mode == "DEMO" else "TAP_BUY"
                            tap_x, tap_y = center
                            reason, cmd_status = f"{selected_mode}_BUY_AUTHORIZED", "ISSUED"
                        else:
                            reason = "MISSING_BUY_BUTTON_BOUNDS"
                    elif requested_action in ("TAP_SELL", "TAP_DEMO_SELL"):
                        center = _button_center(buttons.get("sell"))
                        if center is not None:
                            action = "TAP_DEMO_SELL" if selected_mode == "DEMO" else "TAP_SELL"
                            tap_x, tap_y = center
                            reason, cmd_status = f"{selected_mode}_SELL_AUTHORIZED", "ISSUED"
                        else:
                            reason = "MISSING_SELL_BUTTON_BOUNDS"

                event_type = (
                    "BLOCKED_ACCOUNT_MODE_MISMATCH" if reason == "BLOCKED_ACCOUNT_MODE_MISMATCH"
                    else ("BLOCKED_MARKET_CLOSED" if reason == "BLOCKED_MARKET_CLOSED"
                          else ("BLOCKED_VISIBLE_UI_ERROR" if reason == "BLOCKED_VISIBLE_UI_ERROR"
                                else ("COMMAND_ISSUED" if cmd_status == "ISSUED" else "SNAPSHOT_INGESTED")))
                )
                self._log_event(
                    conn, event_type=event_type, device_id=snap.device_id, account_mode=normalized_mode,
                    active_asset=active_asset, balance_text=balance_text, balance_value=balance_value,
                    command_id=command_id, action=action, reason=reason, latency_ms=latency_ms,
                    payload={"selected_mode": selected_mode, "market_closed": market_closed, "countdown_seconds": countdown_seconds, "visible_errors": visible_errors, "live_price": live_price, "tick_delta": tick_delta},
                )
                conn.execute(
                    "INSERT INTO companion_commands (command_id, created_at_ms, device_id, action, target_asset, target_x, target_y, stake_amount, selected_mode_at_issue, account_mode_at_issue, status, reason, pre_balance_text, pre_balance_value) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (command_id, now, snap.device_id, action, resolved_target or active_asset, tap_x, tap_y, computed_stake, selected_mode, normalized_mode, cmd_status, reason, balance_text, balance_value),
                )
                conn.commit()

        return {
            "command_id": command_id, "action": action, "status": cmd_status, "reason": reason,
            "mode_matched": normalized_mode == selected_mode, "account_mode": normalized_mode,
            "account_mode_evidence": mode_evidence, "account_mode_required": selected_mode,
            "armed": armed, "kill_switch": kill_switch, "active_asset": active_asset,
            "target_asset": resolved_target or active_asset, "market_closed": market_closed,
            "countdown_seconds": countdown_seconds, "visible_errors": visible_errors,
            "live_price": live_price, "live_price_raw": live_price_raw, "live_price_y": snap.live_price_y, "tick_delta": tick_delta,
            "stake_amount": computed_stake, "stake_calc": stake_calc, "asset_choice": asset_choice,
            "tap": {"x": tap_x, "y": tap_y} if tap_x is not None and tap_y is not None else None,
            "balance_text": balance_text, "balance_value": balance_value, "balance_currency": balance_currency,
            "server_ts_ms": now, "latency_ms": latency_ms, **safety_locks_payload(selected_mode),
        }

    def record_ack(
        self, *, command_id: str, device_id: str = "android-companion", executed: bool = False,
        status: str = "ACKED", execution_latency_ms: float | None = None, account_mode: str | None = None,
        post_balance_text: str | None = None, detail: str = "",
    ) -> dict[str, Any]:
        now = _now_ms()
        normalized_mode, _ = classify_account_mode(account_mode, None)
        post_text = (post_balance_text or "").strip()
        post_value, post_currency = parse_balance_info(post_text)
        with self._lock:
            with self._connect() as conn:
                state_row = self._get_state_row(conn)
                selected_mode = state_row["selected_mode"]
                cmd_row = conn.execute("SELECT * FROM companion_commands WHERE command_id = ?", (command_id,)).fetchone()
                pre_value = cmd_row["pre_balance_value"] if cmd_row is not None else None
                pre_text = (cmd_row["pre_balance_text"] or "") if cmd_row is not None else ""
                action = (cmd_row["action"] or "") if cmd_row is not None else ""
                balance_delta = round(post_value - float(pre_value), 2) if (pre_value is not None and post_value is not None) else None
                final_status = status.strip().upper() if status else ("EXECUTED" if executed else "SKIPPED")
                if cmd_row is not None:
                    conn.execute(
                        "UPDATE companion_commands SET status = ?, ack_at_ms = ?, execution_latency_ms = ?, post_balance_text = ?, post_balance_value = ?, balance_delta = ?, ack_detail = ? WHERE command_id = ?",
                        (final_status, now, execution_latency_ms, post_text, post_value, balance_delta, detail, command_id),
                    )
                else:
                    conn.execute(
                        "INSERT INTO companion_commands (command_id, created_at_ms, device_id, action, target_asset, selected_mode_at_issue, account_mode_at_issue, status, reason, ack_at_ms, execution_latency_ms, post_balance_text, post_balance_value, balance_delta, ack_detail) VALUES (?, ?, ?, 'UNKNOWN', '', ?, ?, ?, 'UNMATCHED_ACK', ?, ?, ?, ?, ?, ?)",
                        (command_id, now, device_id, selected_mode, normalized_mode, final_status, now, execution_latency_ms, post_text, post_value, balance_delta, detail),
                    )
                if post_text:
                    conn.execute(
                        "UPDATE companion_state SET last_balance_text = ?, last_balance_value = COALESCE(?, last_balance_value), last_balance_currency = CASE WHEN ? != 'UNKNOWN' THEN ? ELSE last_balance_currency END, updated_at_ms = ? WHERE id = 1",
                        (post_text, post_value, post_currency, post_currency, now),
                    )
                self._log_event(conn, event_type="COMMAND_ACK", device_id=device_id, account_mode=normalized_mode, balance_text=post_text, balance_value=post_value, command_id=command_id, action=action, reason=final_status, latency_ms=execution_latency_ms, payload={"executed": executed, "balance_delta": balance_delta})
                conn.commit()
        return {"ok": True, "command_id": command_id, "status": final_status, "executed": executed, "execution_latency_ms": execution_latency_ms, "pre_balance_text": pre_text, "pre_balance_value": pre_value, "post_balance_text": post_text, "post_balance_value": post_value, "balance_delta": balance_delta, "ack_at_ms": now, **safety_locks_payload(selected_mode)}

    def status(self, *, ledger_limit: int = 20) -> dict[str, Any]:
        with self._lock:
            with self._connect() as conn:
                row = self._get_state_row(conn)
                selected_mode = row["selected_mode"]
                cmd_rows = conn.execute(
                    "SELECT command_id, created_at_ms, device_id, action, target_asset, target_x, target_y, stake_amount, selected_mode_at_issue, account_mode_at_issue, status, reason, ack_at_ms, execution_latency_ms, pre_balance_text, pre_balance_value, post_balance_text, post_balance_value, balance_delta, ack_detail FROM companion_commands ORDER BY created_at_ms DESC LIMIT ?",
                    (max(1, min(100, int(ledger_limit))),),
                ).fetchall()
                event_count_row = conn.execute("SELECT COUNT(*) AS c FROM companion_events").fetchone()
                mismatch_count_row = conn.execute("SELECT COUNT(*) AS c FROM companion_events WHERE event_type = 'BLOCKED_ACCOUNT_MODE_MISMATCH'").fetchone()
        try:
            detected_buttons = json.loads(row["last_detected_buttons_json"] or "{}")
        except json.JSONDecodeError:
            detected_buttons = {}
        ledger = [dict(r) for r in cmd_rows]
        return {
            "connected": bool(row["connected"]) or self._active_ws_count > 0,
            "active_ws_connections": self._active_ws_count,
            "device_id": row["device_id"], "app_version": row["app_version"],
            "heartbeat_latency_ms": row["heartbeat_latency_ms"], "last_heartbeat_ms": row["last_heartbeat_ms"],
            "armed": bool(row["armed"]), "kill_switch": bool(row["kill_switch"]),
            "stake_mode": row["stake_mode"], "explicit_stake": row["explicit_stake"],
            "last_computed_stake": row["last_computed_stake"], "last_voice_command": row["last_voice_command"],
            "target_asset_count": row["target_asset_count"] or None, "asset_catalog": list(TITAN_ASSET_CATALOG),
            "last_snapshot": {
                "account_mode": row["last_account_mode"], "account_mode_evidence": row["last_account_evidence"],
                "active_asset": row["last_active_asset"], "market_closed": bool(row["last_market_closed"]),
                "balance_text": row["last_balance_text"], "balance_value": row["last_balance_value"], "balance_currency": row["last_balance_currency"],
                "live_price": row["last_live_price"], "live_price_raw": row["last_live_price_raw"],
                "live_price_y": row["last_live_price_y"], "tick_delta": row["last_tick_delta"],
                "detected_buttons": detected_buttons, "target_asset": row["target_asset"],
            },
            "last_command": ledger[0] if ledger else None, "ledger": ledger,
            "audit_events_count": int(event_count_row["c"]) if event_count_row else 0,
            "blocked_mode_mismatch_count": int(mismatch_count_row["c"]) if mismatch_count_row else 0,
            "db_path": str(self.db_path), **safety_locks_payload(selected_mode),
        }
