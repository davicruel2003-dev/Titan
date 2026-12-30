"""Monitoramento contínuo. Não afirma 24 horas se o feed estiver parado."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
from pathlib import Path

import numpy as np

from .auto_paper import AutoPaper
from .candle_quality_gate import evaluate_candle_quality_gate
from .candles import Candle, MinuteBuilder, aggregate, check_integrity, has_contiguous_tail, has_live_contiguous_tail, session_day
from .engine import decide
from .experimental import ExperimentalLedger, is_exact_due_candle
from .llm_advisors import AdvisorGate, ask_gemini_free, ask_ollama, build_prompt
from .paper import PaperEngine
from .protocol import INTERVAL_MS
from .probability import MIN_LIVE_CALIBRATION_BARS, latest_probability, with_suggestion
from .safety import ASSETS, safety_snapshot
from .front_n_operational_domain_contract import (
    build_runtime_decision_contract,
    get_domain_authorization_matrix,
    get_front_n_guardrails,
)
from .evolution import Evolution
from .scanner import Scanner
from .engine_pipeline import (
    CYCLE17_ABSTENTION_TRIGGERS,
    compute_directional_probability_and_ev80,
    evaluate_integrated_engines,
    evaluate_smart_abstention,
)
from .filter_monitor import build_filter_monitor_report, settle_due_filter_observations
from .loss_analyzer import build_ex_ante_loss_risk_context
from .meta_labeling import evaluate_meta_label
from .prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    REAL_ORDERS_LIMIT,
    build_prospective_observation_record,
    separate_signal_and_execution_buckets,
)
from .xglobal import XGlobalSocket, fetch_candles, fetch_symbols_metadata
from .settlement_sync_audit import CandleSyncGuard, TIMEFRAME_INTERVAL_MS
from .volume_diagnostics import VolumeDiagnostics

SCAN_FAST_S = 3
SCAN_SLOW_S = 12
KEEPALIVE_S = 600
KEEPALIVE_ENABLED_ENV = "TITAN_KEEPALIVE_ENABLED"
_KEEPALIVE_TRUE = frozenset({"true", "1", "yes", "on"})
_KEEPALIVE_FALSE = frozenset({"false", "0", "no", "off"})
CANDLE_BACKFILL_TIMEOUT_S = 20.0
CANDLE_BACKFILL_COOLDOWN_S = 30.0
CANDLE_BACKFILL_WINDOW_MS = 6 * 3_600_000
CANDLE_BACKFILL_MAX_BARS_PER_WINDOW = 360
CANDLE_BACKFILL_MAX_WINDOWS = 64

_INTERVAL_ALIASES: dict[str, str] = {
    "1m": "1m",
    "m1": "1m",
    "5m": "5m",
    "m5": "5m",
    "15m": "15m",
    "m15": "15m",
    "30m": "30m",
    "m30": "30m",
    "1h": "1h",
    "h1": "1h",
}


def normalize_candle_interval(interval: str) -> str:
    """Normaliza timeframes suportados (M1/M5/M15/M30/H1 e 1m/5m/15m/30m/1h)."""
    key = str(interval or "").strip().lower()
    canonical = _INTERVAL_ALIASES.get(key)
    if canonical is None or canonical not in INTERVAL_MS:
        raise ValueError(f"intervalo inválido para candles: {interval!r}")
    return canonical


def _is_valid_candle_ohlc(candle: Any) -> bool:
    """Valida integridade OHLCV finita e consistência estrutural sem fabricar substituições."""
    try:
        o = float(candle.open)
        h = float(candle.high)
        lo = float(candle.low)
        c = float(candle.close)
        v = float(getattr(candle, "volume", 0.0))
    except (AttributeError, TypeError, ValueError):
        return False
    vals = (o, h, lo, c, v)
    if any(not np.isfinite(x) for x in vals):
        return False
    if min(o, h, lo, c) <= 0.0 or v < 0.0:
        return False
    if lo > min(o, c) or h < max(o, c) or lo > h:
        return False
    if isinstance(candle, Candle):
        checked = check_integrity(candle, now_ms=candle.received_at_ms if candle.complete else None)
        if not checked.integrity_ok:
            return False
    return True


async def fetch_candles_windowed(
    client,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    *,
    window_bars: int = CANDLE_BACKFILL_MAX_BARS_PER_WINDOW,
    max_windows: int = CANDLE_BACKFILL_MAX_WINDOWS,
    window_timeout_s: float | None = CANDLE_BACKFILL_TIMEOUT_S,
    strict_ohlc: bool = True,
) -> list[Candle]:
    """Busca histórico em janelas semiabertas abaixo do limite usual de 500 candles da API.

    Portado seletivamente da PR #38 com validações de timeframes M1–H1, limite de janelas,
    timeout limitado por janela, deduplicação determinística e rejeição de OHLC inválido
    sem nunca preencher lacunas com dados sintéticos (SYNTHETIC_DATA=PROHIBITED).
    """
    canonical = normalize_candle_interval(interval)
    bar_ms = INTERVAL_MS[canonical]
    end = int(end_ms)
    start = ((int(start_ms) + bar_ms - 1) // bar_ms) * bar_ms
    if end <= start:
        return []

    bars_per_window = max(1, int(window_bars))
    window_span_ms = bars_per_window * bar_ms
    window_limit = max(1, int(max_windows))
    planned_windows = (end - start + window_span_ms - 1) // window_span_ms
    if planned_windows > window_limit:
        raise ValueError(
            f"janela de paginação excede o limite seguro ({planned_windows} > {window_limit})"
        )

    collected: dict[int, Candle] = {}
    cursor = start
    while cursor < end:
        window_end = min(cursor + window_span_ms, end)
        coro = fetch_candles(client, symbol, canonical, cursor, window_end)
        batch = (
            await asyncio.wait_for(coro, timeout=float(window_timeout_s))
            if window_timeout_s is not None
            else await coro
        )
        if not batch:
            cursor = window_end
            continue
        for candle in batch:
            opened = int(candle.open_time_ms)
            if not (cursor <= opened < window_end):
                continue
            if (opened - start) % bar_ms != 0:
                continue
            if strict_ohlc and not _is_valid_candle_ohlc(candle):
                continue
            # Deduplicação determinística (idempotente): mantém primeiro candle completo/válido
            existing = collected.get(opened)
            if existing is None:
                collected[opened] = candle
            elif (not getattr(existing, "complete", True)) and getattr(candle, "complete", False):
                collected[opened] = candle
        cursor = window_end
    return [collected[key] for key in sorted(collected)]


def candle_window_coverage(
    candles,
    interval: str,
    start_ms: int,
    end_ms: int,
    *,
    min_bars: int | None = None,
) -> dict:
    """Quantifica a cobertura real do backfill sem preencher lacunas artificialmente.

    Qualquer insuficiência, lacuna, OHLC inválido ou candle incompleto resulta em
    coverage_complete=False e decision='AGUARDAR' (fail-closed).
    """
    canonical = normalize_candle_interval(interval)
    bar_ms = INTERVAL_MS[canonical]
    start = int(start_ms)
    end = int(end_ms)
    first_expected = ((start + bar_ms - 1) // bar_ms) * bar_ms
    last_expected = (end // bar_ms) * bar_ms - bar_ms
    expected_count = max(0, (last_expected - first_expected) // bar_ms + 1)

    seen_ts: set[int] = set()
    valid_ts: set[int] = set()
    duplicate_count = 0
    out_of_order_count = 0
    invalid_ohlc_count = 0
    incomplete_count = 0
    prev_raw_ts: int | None = None

    for candle in candles:
        opened = int(candle.open_time_ms)
        if not (first_expected <= opened <= last_expected):
            continue
        if (opened - first_expected) % bar_ms != 0:
            continue
        if prev_raw_ts is not None and opened < prev_raw_ts:
            out_of_order_count += 1
        prev_raw_ts = opened

        if opened in seen_ts:
            duplicate_count += 1
        seen_ts.add(opened)

        if not _is_valid_candle_ohlc(candle):
            invalid_ohlc_count += 1
            continue
        if not getattr(candle, "complete", True) or not getattr(candle, "integrity_ok", True):
            incomplete_count += 1
            continue
        valid_ts.add(opened)

    timestamps = sorted(valid_ts)
    covered_count = len(timestamps)
    missing_count = max(0, expected_count - covered_count)
    leading_missing = (
        (timestamps[0] - first_expected) // bar_ms if timestamps else expected_count
    )
    trailing_missing = (
        (last_expected - timestamps[-1]) // bar_ms if timestamps else 0
    )
    interior_missing = max(0, missing_count - leading_missing - trailing_missing)

    gap_ranges: list[dict[str, int]] = []
    if expected_count > 0:
        if not timestamps:
            gap_ranges.append(
                {
                    "start_ms": first_expected,
                    "end_ms": last_expected,
                    "missing_bars": expected_count,
                }
            )
        else:
            if leading_missing > 0:
                gap_ranges.append(
                    {
                        "start_ms": first_expected,
                        "end_ms": timestamps[0] - bar_ms,
                        "missing_bars": leading_missing,
                    }
                )
            for previous, current in zip(timestamps, timestamps[1:]):
                gap_bars = (current - previous) // bar_ms - 1
                if gap_bars > 0:
                    gap_ranges.append(
                        {
                            "start_ms": previous + bar_ms,
                            "end_ms": current - bar_ms,
                            "missing_bars": gap_bars,
                        }
                    )
            if trailing_missing > 0:
                gap_ranges.append(
                    {
                        "start_ms": timestamps[-1] + bar_ms,
                        "end_ms": last_expected,
                        "missing_bars": trailing_missing,
                    }
                )

    missing_runs = [g["missing_bars"] for g in gap_ranges]
    tail_contiguous = bool(expected_count > 0 and timestamps and timestamps[-1] == last_expected)

    gate_reasons: list[str] = []
    if expected_count == 0:
        gate_reasons.append("EMPTY_WINDOW")
    if missing_count > 0:
        gate_reasons.append("INCOMPLETE_COVERAGE")
    if interior_missing > 0:
        gate_reasons.append("TEMPORAL_GAP")
    if invalid_ohlc_count > 0:
        gate_reasons.append("INVALID_OHLC")
    if incomplete_count > 0:
        gate_reasons.append("INCOMPLETE_CANDLE")
    if min_bars is not None and covered_count < int(min_bars):
        gate_reasons.append("INSUFFICIENT_CANDLES")
    if expected_count > 0 and not tail_contiguous:
        gate_reasons.append("TAIL_NOT_CONTIGUOUS")

    coverage_complete = len(gate_reasons) == 0
    return {
        "interval": canonical,
        "expected_count": expected_count,
        "covered_count": covered_count,
        "missing_count": missing_count,
        "coverage_percent": round(100.0 * covered_count / expected_count, 2) if expected_count else 0.0,
        "leading_missing_count": leading_missing,
        "interior_missing_count": interior_missing,
        "trailing_missing_count": trailing_missing,
        "max_missing_run": max(missing_runs, default=0),
        "tail_contiguous": tail_contiguous,
        "first_expected_open_ms": first_expected if expected_count else None,
        "last_expected_open_ms": last_expected if expected_count else None,
        "first_fetched_open_ms": timestamps[0] if timestamps else None,
        "last_fetched_open_ms": timestamps[-1] if timestamps else None,
        "invalid_ohlc_count": invalid_ohlc_count,
        "incomplete_count": incomplete_count,
        "duplicate_count": duplicate_count,
        "out_of_order_count": out_of_order_count,
        "gap_ranges": gap_ranges,
        "coverage_complete": coverage_complete,
        "decision": "OK" if coverage_complete else "AGUARDAR",
        "gate_reasons": tuple(gate_reasons),
    }


def evaluate_windowed_candle_coverage(
    candles,
    *,
    symbol: str,
    interval: str,
    start_ms: int,
    end_ms: int,
    min_bars: int = 1,
    now_ms: int | None = None,
    check_mtf: bool = False,
) -> dict:
    """Combina candle_window_coverage com evaluate_candle_quality_gate em modo fail-closed (AGUARDAR)."""
    canonical = normalize_candle_interval(interval)
    coverage = candle_window_coverage(candles, canonical, start_ms, end_ms, min_bars=min_bars)
    quality = evaluate_candle_quality_gate(
        candles,
        symbol=symbol,
        interval=canonical,
        min_bars=min_bars,
        now_ms=now_ms,
        check_mtf=check_mtf,
    )
    allowed = bool(coverage["coverage_complete"] and quality.allowed)
    reasons = tuple(dict.fromkeys([*coverage["gate_reasons"], *quality.reasons]))
    return {
        "symbol": symbol,
        "interval": canonical,
        "allowed": allowed,
        "decision": "OK" if allowed else "AGUARDAR",
        "reasons": reasons,
        "coverage": coverage,
        "quality_gate": quality.to_dict(),
    }


def is_valid_paper_settlement_candle(candle: Candle) -> bool:
    """Somente M1 LIVE_WS íntegro e recebido dentro da janela operacional liquida PAPER."""
    if getattr(candle, "interval", None) != "1m":
        return False
    if str(getattr(candle, "source", "")).strip().upper() != "LIVE_WS":
        return False
    if not getattr(candle, "complete", False) or not getattr(candle, "integrity_ok", False):
        return False
    try:
        close_at_ms = int(candle.open_time_ms) + INTERVAL_MS["1m"]
        received_lag_ms = int(candle.received_at_ms) - close_at_ms
    except (AttributeError, TypeError, ValueError, OverflowError):
        return False
    return -5_000 <= received_lag_ms <= 120_000

ROOT = Path(__file__).resolve().parents[2]
ARTIFACT = ROOT / "backend" / "artifacts" / "estudo.json"
PROBABILITIES = ROOT / "backend" / "artifacts" / "probabilidades-v1.json"
LIMIT = ROOT / "backend" / "artifacts" / "limite-v1.json"


def load_probabilities() -> dict:
    if not PROBABILITIES.exists():
        return {"assets": {}, "missing": True, "version": None}
    return json.loads(PROBABILITIES.read_text())


def load_limit() -> dict | None:
    if not LIMIT.exists():
        return None
    try:
        return json.loads(LIMIT.read_text())
    except json.JSONDecodeError:
        return None


def resolve_due_decisions(store, candle: Candle) -> int:
    """Rotula previsões somente com candles M1 de entrada e saída nos horários exatos."""
    resolved = 0
    for row in store.pending_decisions(candle.symbol):
        interval_ms = INTERVAL_MS.get(str(row.get("interval") or ""))
        horizon = int(row.get("horizon") or 0)
        entry = row.get("close_at_decision")
        if interval_ms is None or horizon <= 0 or entry is None:
            continue
        recorded_at_ms = int(row["decided_at_ms"])
        decision_close_at_ms = (recorded_at_ms // interval_ms) * interval_ms
        if recorded_at_ms - decision_close_at_ms >= INTERVAL_MS["1m"]:
            continue
        entry_candle = store.candle_close_at(candle.symbol, decision_close_at_ms)
        if entry_candle is None or not np.isclose(
            float(entry_candle["close"]), float(entry), rtol=1e-10, atol=1e-12
        ):
            continue
        due_at_ms = decision_close_at_ms + horizon * interval_ms
        exit_candle = store.candle_close_at(candle.symbol, due_at_ms)
        if exit_candle is None:
            continue
        exit_close = float(exit_candle["close"])
        signal = str(row.get("signal") or "").upper()
        if signal == "AGUARDAR":
            outcome = "sem_sinal"
        elif signal in ("COMPRA", "VENDA"):
            outcome = "empate" if exit_close == float(entry) else (
                "alta" if exit_close > float(entry) else "baixa"
            )
        else:
            continue
        store.resolve_decision(int(row["id"]), outcome, exit_close, due_at_ms)
        resolved += 1
    return resolved


def load_artifact() -> dict:
    if not ARTIFACT.exists():
        return {"assets": {}, "approved": [], "correlations": {}, "ranking": [], "missing": True}
    return json.loads(ARTIFACT.read_text())



def is_keepalive_enabled(env: dict[str, str] | None = None) -> bool:
    """Lê TITAN_KEEPALIVE_ENABLED. Padrão e falha segura: desabilitado.

    Ausente, vazio ou falso explícito mantém o keep-alive desligado, para o
    Render Free poder fazer spin-down após inatividade. Somente true/1/yes/on
    (sem diferenciar maiúsculas) habilita o comportamento existente.
    Valor inválido não ativa o mecanismo e não interrompe a inicialização.
    """
    source = os.environ if env is None else env
    raw = source.get(KEEPALIVE_ENABLED_ENV)
    if raw is None:
        return False
    value = str(raw).strip().lower()
    if value == "" or value in _KEEPALIVE_FALSE:
        return False
    if value in _KEEPALIVE_TRUE:
        return keepalive_security_allows()
    logging.getLogger("titan.keepalive").warning(
        "TITAN_KEEPALIVE_ENABLED inválido; keep-alive permanece desabilitado"
    )
    return False


def keepalive_security_allows() -> bool:
    """O keep-alive não pode operar se alguma trava permanente estiver violada."""
    from .front_aa_evidence_governance import FRONT_AA_LOCK_STATE
    from .research_reopening_gate import LIVE_BROKER_CONNECTION_ENABLED
    from .safety import LIVE_EXECUTION, MARTINGALE, REAL_ORDERS, SYNTHETIC_DATA

    locks_ok = (
        REAL_ORDERS == 0
        and LIVE_EXECUTION == "DISABLED"
        and LIVE_COLLECTION_ENABLED is False
        and LIVE_BROKER_CONNECTION_ENABLED is False
        and HOLDOUT_STATUS == "FROZEN_AND_UNTOUCHED"
        and SYNTHETIC_DATA == "PROHIBITED"
        and MARTINGALE == "1.0x_HARD_BLOCKED"
        and FRONT_AA_LOCK_STATE.get("predictive_influence_authorized") is False
        and FRONT_AA_LOCK_STATE.get("can_override_operational_contract") is False
        and FRONT_AA_LOCK_STATE.get("can_change_decision_from_aguardar") is False
        and FRONT_AA_LOCK_STATE.get("XGLOBAL_DEPENDENCY_ENABLED") is False
        and FRONT_AA_LOCK_STATE.get("PAID_MANDATORY_DEPENDENCY") is False
        and FRONT_AA_LOCK_STATE.get("DECISION") == "AGUARDAR"
    )
    if not locks_ok:
        logging.getLogger("titan.keepalive").warning(
            "keep-alive recusado: trava de segurança não preservada"
        )
    return locks_ok


def keepalive_status(env: dict[str, str] | None = None) -> dict:
    """Diagnóstico somente leitura. Não agenda tarefa e não altera a decisão."""
    enabled = is_keepalive_enabled(env)
    return {
        "env": KEEPALIVE_ENABLED_ENV,
        "enabled": enabled,
        "default_enabled": False,
        "interval_s": KEEPALIVE_S,
        "schedules_periodic_task": enabled,
        "decision": "AGUARDAR",
        "real_orders": 0,
    }


class Hub:
    def __init__(self, store):
        self.store = store
        self.artifact = load_artifact()
        self.probabilities = load_probabilities()
        self.limit = load_limit()
        self.paper = PaperEngine(store)
        self.experimental = ExperimentalLedger(store)
        self.auto = AutoPaper(store)
        self.interval = "1m"
        self._prob_cache = {}
        self.sync_guard = CandleSyncGuard()
        self._sync_guard_blocks: dict[str, dict] = {}
        self._frame_cache: dict[tuple, list] = {}
        self._live_p: dict[tuple, float] = {}
        self._live_p_at: dict[tuple, int] = {}
        self._scored_tip: dict[str, tuple[int, int]] = {}
        self._score_i = 0
        self._last_live_score: float | None = None
        self.last_heartbeat_ms = 0
        self.builders = {symbol: MinuteBuilder(symbol) for symbol in ASSETS}
        self.volume_diagnostics = {symbol: VolumeDiagnostics() for symbol in ASSETS}
        self.status = "PARADO"
        self.last_rx = {}
        self.decisions = {}
        self.socket = None
        self.task = None
        self.gate = AdvisorGate()
        self.started_at_ms = None
        self._tick_listeners = []
        self.evolution = Evolution(store)
        self.scanner = Scanner()
        self._tool_context = {}
        self._stop_scan = False
        self.market_closed_symbols: set[str] = set()
        self._symbols_meta: dict[str, dict] = {}
        self._symbols_meta_ts: float = 0.0
        self.auto.set_market_closed_provider(lambda sym: sym in self.market_closed_symbols)
        self._prospective_observations: list[dict] = []

    def on_status(self, status: str) -> None:
        self.status = status
        if status == "RECONECTANDO":
            for builder in self.builders.values():
                builder.discard_forming_after_disconnect()
        self._audit_safely("ws_status", {"status": status})
        logging.getLogger("titan.feed").info("titan_event=ws_status status=%s", status)

    def add_tick_listener(self, fn) -> None:
        self._tick_listeners.append(fn)

    def remove_tick_listener(self, fn) -> None:
        try:
            self._tick_listeners.remove(fn)
        except ValueError:
            pass

    def _emit_tick(self, micro: dict, received_at_ms: int) -> None:
        symbol = micro["symbol"]
        event = {
            "type": "tick",
            "symbol": symbol,
            "time_ms": int(micro["time_ms"]),
            "open": float(micro["open"]),
            "high": float(micro["high"]),
            "low": float(micro["low"]),
            "close": float(micro["close"]),
            "volume": micro.get("volume") if micro.get("volume_present", True) else None,
            "received_at_ms": int(received_at_ms),
            "forming": self.builders[symbol].snapshot_forming(),
        }
        for fn in list(self._tick_listeners):
            try:
                fn(event)
            except Exception:
                continue

    def _run_closed(self, candles: list[Candle]) -> None:
        for candle in candles:
            self._on_closed_m1(candle)

    async def _run_closed_later(self, candles: list[Candle]) -> None:
        await asyncio.sleep(0)
        # Processa velas fechadas fora do event loop: decisões/scanner/SQLite não podem
        # travar as respostas HTTP (/api/candles, /healthz) no worker único do Render.
        async with self._closed_async_lock():
            await asyncio.to_thread(self._run_closed, candles)

    def _closed_async_lock(self) -> asyncio.Lock:
        lock = getattr(self, "_closed_lock", None)
        if lock is None:
            lock = asyncio.Lock()
            self._closed_lock = lock
        return lock

    def on_price(self, micro: dict, received_at_ms: int) -> None:
        symbol = micro["symbol"]
        builder = self.builders[symbol]
        closed = builder.update(micro, received_at_ms)
        # Somente eventos aceitos pelo validador renovam frescor, diagnósticos
        # e interface. Ticks inválidos, duplicados ou fora de ordem não contam.
        if not builder.last_update_accepted:
            return
        self.last_rx[symbol] = received_at_ms
        self.volume_diagnostics[symbol].observe(
            int(micro["time_ms"]),
            micro.get("volume") if micro.get("volume_present", True) else None,
            int(received_at_ms)
        )
        audit_clock = getattr(self, "_feed_audit_at", None)
        if audit_clock is None:
            audit_clock = self._feed_audit_at = {}
        now_mono = time.monotonic()
        if now_mono - audit_clock.get(symbol, 0.0) >= 60.0:
            store = getattr(self, "store", None)
            if store is not None:
                count, tip = store.candle_tip(symbol, "1m")
                self._audit_safely(
                    "feed_heartbeat",
                    {
                        "symbol": symbol,
                        "status": getattr(self, "status", "DESCONHECIDO"),
                        "received_at_ms": int(received_at_ms),
                        "tick_time_ms": int(micro["time_ms"]),
                        "stored_m1_count": count,
                        "stored_m1_tip_ms": tip,
                        "builder_gap_count": len(builder.gaps),
                    },
                )
            audit_clock[symbol] = now_mono
        self._emit_tick(micro, received_at_ms)
        stored = [candle for candle in closed if self.store.insert_candle(candle)]
        if not stored:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            self._run_closed(stored)
            return
        self._loop = loop
        loop.create_task(self._run_closed_later(stored))

    def _frames(self, symbol: str, interval: str) -> list[Candle]:
        tip = self.store.candle_tip(symbol, "1m")
        key = (symbol, interval, tip)
        cached = self._frame_cache.get(key)
        if cached is not None:
            return cached
        rows = self.store.candles(symbol, "1m")
        m1 = []
        for row in rows:
            # Não reclassificar registros persistidos como íntegros: respeitar
            # os marcadores gravados antes de reconstruir/verificar o candle.
            if not bool(row.get("complete", 1)) or not bool(row.get("integrity_ok", 1)):
                continue
            candle = Candle(
                symbol=row["symbol"], interval="1m", open_time_ms=row["open_time_ms"],
                open=row["open"], high=row["high"], low=row["low"], close=row["close"], volume=row["volume"],
                source=row["source"], received_at_ms=row["received_at_ms"], complete=True, integrity_ok=True,
            )
            checked = check_integrity(candle, now_ms=row["received_at_ms"])
            if checked.integrity_ok:
                m1.append(checked)
        frames = m1 if interval == "1m" else aggregate(m1, interval)
        self._frame_cache = {item: value for item, value in self._frame_cache.items() if item[0] != symbol}
        self._frame_cache[key] = frames
        return frames

    def _quality(self, symbol: str) -> tuple[float, bool]:
        last = self.last_rx.get(symbol)
        fresh = last is not None and (int(time.time() * 1000) - last) < 15_000
        connected = self.status == "CONECTADO" and fresh
        gaps = len(self.builders[symbol].gaps[-30:])
        score = 1.0
        if self.status != "CONECTADO":
            score -= 0.45
        if not fresh:
            score -= 0.25
        score -= min(0.3, gaps * 0.02)
        return max(0.0, score), connected


    def _validate_closed_ordered_frames(self, frames: list[Candle]) -> tuple[bool, str | None]:
        if not frames:
            return False, "EMPTY_CANDLES"
        prev_t: int | None = None
        for c in frames:
            t = int(c.open_time_ms)
            if prev_t is not None and t <= prev_t:
                return False, "OUT_OF_ORDER_CANDLES"
            prev_t = t
            if not getattr(c, "complete", True) or not getattr(c, "integrity_ok", True):
                return False, "INCOMPLETE_OR_INVALID_CANDLE"
            vals = (float(c.open), float(c.high), float(c.low), float(c.close))
            if not all(np.isfinite(v) and v > 0.0 for v in vals):
                return False, "NON_FINITE_OR_NON_POSITIVE_OHLC"
            if vals[1] < max(vals[0], vals[3]) or vals[2] > min(vals[0], vals[3]):
                return False, "INVALID_OHLC_GEOMETRY"
        return True, None

    def _enrich_decision_with_integrated_engines(
        self,
        *,
        symbol: str,
        interval: str,
        frames: list[Candle],
        decision: dict,
        spec: dict,
        feed_delay_ms: int = 0,
        candle_source: str = "LIVE_WS",
        decision_id: int | str | None = None,
        decided_at_ms: int | None = None,
        enforce_abstention: bool = True,
        sync_guard_result: dict | None = None,
    ) -> dict:
        """Ciclo 14 + 17 + 18 + 19 + 20: integra os 14 motores, abstenção efetiva e registro prospectivo."""
        bar_ms = INTERVAL_MS.get(interval, 60_000)
        candles_valid, candle_err = self._validate_closed_ordered_frames(frames)
        original_signal = str(decision.get("signal") or "AGUARDAR").strip().upper()
        if original_signal not in ("COMPRA", "VENDA", "AGUARDAR"):
            original_signal = "AGUARDAR"
        decision["original_signal"] = original_signal
        prob_info = compute_directional_probability_and_ev80(
            p_up=decision.get("p_up"),
            p_down=decision.get("p_down"),
            direction=original_signal,
            payout=0.80,
        )
        prob_up = prob_info["p_up"] if prob_info["valid"] else None
        prob_down = prob_info["p_down"] if prob_info["valid"] else None
        best_prob = float(prob_info["directional_probability"]) if prob_info["valid"] and prob_info["directional_probability"] is not None else 0.5
        ev80 = float(prob_info["ev80"]) if prob_info["valid"] and prob_info["ev80"] is not None else -1.0

        m1_context = None
        if hasattr(self, "_frames"):
            try:
                m1_frames = self._frames(symbol, "1m")
                if len(m1_frames) >= 30:
                    m1_context = {
                        "open_time_ms": np.array([int(c.open_time_ms) for c in m1_frames], dtype=np.int64),
                        "open": np.array([float(c.open) for c in m1_frames], dtype=float),
                        "high": np.array([float(c.high) for c in m1_frames], dtype=float),
                        "low": np.array([float(c.low) for c in m1_frames], dtype=float),
                        "close": np.array([float(c.close) for c in m1_frames], dtype=float),
                    }
            except Exception:
                m1_context = None

        # Ciclo 53: validação obrigatória de sincronização via CandleSyncGuard
        sg_res = dict(sync_guard_result) if isinstance(sync_guard_result, dict) else None
        if sg_res is None and frames:
            guard = getattr(self, "sync_guard", None)
            if guard is None:
                guard = CandleSyncGuard()
                self.sync_guard = guard
            tf_key = interval if interval in TIMEFRAME_INTERVAL_MS else None
            if tf_key is not None:
                last_c = frames[-1]
                c_open = int(last_c.open_time_ms)
                c_close = c_open + bar_ms
                eff_dec_ms = int(decided_at_ms) if decided_at_ms is not None else c_close
                h_val = max(1, int(decision.get("horizon") or 1))
                eff_due_ms = int(decision.get("due_at_ms")) if decision.get("due_at_ms") is not None else (c_close + h_val * bar_ms)
                sg_res = guard.validate_entry_and_expiry(
                    timeframe=tf_key,
                    candle_open_ms=c_open,
                    decided_at_ms=eff_dec_ms,
                    due_at_ms=eff_due_ms,
                    horizon=h_val,
                    candle_closed=bool(getattr(last_c, "complete", True)),
                )
        if sg_res is not None:
            sg_ok = (sg_res.get("valid", True) is True) and (sg_res.get("accepted", True) is True)
            decision["sync_guard_audit"] = {**sg_res, "valid": sg_ok}
            blocks_map = getattr(self, "_sync_guard_blocks", None)
            if blocks_map is None:
                self._sync_guard_blocks = {}
                blocks_map = self._sync_guard_blocks
            if not sg_ok:
                blocks_map[symbol] = {
                    "symbol": symbol,
                    "interval": interval,
                    "reason": sg_res.get("reason"),
                    "decided_at_ms": decided_at_ms,
                    "candle_source": candle_source,
                }
            else:
                blocks_map.pop(symbol, None)
        else:
            decision["sync_guard_audit"] = {"valid": True, "reason": "OK"}

        if candles_valid:
            close_arr = np.array([float(c.close) for c in frames], dtype=float)
            eff_as_of_ms = int(decided_at_ms) if decided_at_ms is not None else (int(frames[-1].open_time_ms) + bar_ms)
            exp_hmm = None
            exp_meta_score = None
            exp_loss_ctx = None
            try:
                exp_hmm = compute_experimental_hmm_params(close_arr)
            except Exception:
                exp_hmm = None
            try:
                frames_by_tf = {interval: list(frames)}
                for _tf in ("1m", "5m", "15m"):
                    if _tf not in frames_by_tf and hasattr(self, "_frames"):
                        _f = self._frames(symbol, _tf)
                        if _f:
                            frames_by_tf[_tf] = list(_f)
                cand_dir = "CALL" if original_signal == "COMPRA" else ("PUT" if original_signal == "VENDA" else None)
                meta_out = evaluate_meta_label(
                    symbol=symbol,
                    direction=cand_dir,
                    frames_by_tf=frames_by_tf,
                    primary_interval=interval,
                    settled_trades=(),
                    now_ms=eff_as_of_ms,
                    primary_prob=prob_up,
                    forming=None,
                )
                if isinstance(meta_out, dict) and meta_out.get("meta_label_score") is not None:
                    exp_meta_score = float(meta_out["meta_label_score"])
            except Exception:
                exp_meta_score = None
            try:
                prior_obs = list(getattr(self, "_prospective_observations", None) or [])
                exp_loss_ctx = build_ex_ante_loss_risk_context(
                    prior_obs,
                    symbol=symbol,
                    timeframe=interval,
                    now_ms=eff_as_of_ms,
                )
            except Exception:
                exp_loss_ctx = None

            pipe = evaluate_integrated_engines(
                timeframe=interval.upper() if interval.startswith(("1m", "5m", "15m")) is False else ("M" + interval[:-1]),
                open_time_ms=np.array([int(c.open_time_ms) for c in frames], dtype=np.int64),
                open_=np.array([float(c.open) for c in frames], dtype=float),
                high=np.array([float(c.high) for c in frames], dtype=float),
                low=np.array([float(c.low) for c in frames], dtype=float),
                close=close_arr,
                ai_prob_up=prob_up,
                min_prob_edge=0.0556,
                hmm_params=exp_hmm,
                meta_label_score=exp_meta_score,
                m1_context=m1_context,
                bar_ms=bar_ms,
                candle_complete=True,
                feed_delay_ms=feed_delay_ms,
                horizon=int(decision.get("horizon") or 1),
                expected_value=ev80,
                sync_guard_result=decision.get("sync_guard_audit"),
                experimental_engines_enabled=True,
                loss_risk_context=exp_loss_ctx,
            )
        else:
            pipe = {
                "decision": "AGUARDAR",
                "allow": False,
                "reason": candle_err or "INVALID_CANDLES",
                "signal_state": "DADOS_INSUFICIENTES",
                "trace": {"stages": {}, "dependencies": {}},
            }

        cal_brier = spec.get("brier") if isinstance(spec, dict) else None
        cal_ece = spec.get("ece") if isinstance(spec, dict) else None
        abstention = evaluate_smart_abstention(
            prob_up=decision.get("p_up"),
            prob_down=decision.get("p_down"),
            direction=original_signal,
            bars_available=len(frames),
            min_bars_required=30,
            candles_valid=candles_valid,
            candle_complete=all(getattr(c, "complete", True) for c in frames) if frames else False,
            feed_delay_ms=feed_delay_ms,
            min_prob_edge=0.0556,
            confidence=decision.get("confidence"),
            calibration_brier=cal_brier,
            calibration_ece=cal_ece,
            pipeline_result=pipe,
            regime_label=pipe.get("regime") or decision.get("regime"),
            expected_value=ev80 if prob_info["valid"] else None,
            horizon_has_edge=(bool(prob_info["valid"]) and ev80 > 0.0),
            sync_guard_result=decision.get("sync_guard_audit"),
        )

        deps = (pipe.get("trace") or {}).get("dependencies") or {}
        decision["engine_pipeline_audit"] = {
            "decision": pipe.get("decision"),
            "allow": bool(pipe.get("allow", False)),
            "reason": pipe.get("reason"),
            "signal_state": pipe.get("signal_state"),
            "regime": pipe.get("regime") or decision.get("regime"),
            "ev80": ev80,
            "volatility_momentum_independent": "2_momentum" not in tuple(deps.get("3_volatility_context", ())),
            "stages_executed": sorted(list(((pipe.get("trace") or {}).get("stages") or {}).keys())),
        }
        decision["abstention_audit"] = abstention

        # Ciclo 19: bloqueio efetivo obrigatório em TODAS as rotas — nunca vazar COMPRA/VENDA com should_abstain=True.
        decision["ev80"] = abstention["ev80"]
        decision["directional_probability"] = abstention["directional_probability"]
        decision["real_orders"] = 0
        decision["live_execution"] = False
        decision["abstention_enforced"] = True
        if abstention["should_abstain"]:
            decision["signal"] = "AGUARDAR"
            decision["approved"] = False
            decision["abstention_reason"] = abstention["primary_trigger"]
            decision["block_reason"] = abstention["primary_trigger"]
            decision["abstention_reasons"] = list(abstention["triggers"])
            if decision.get("justification"):
                if str(abstention["primary_trigger"]) not in str(decision["justification"]):
                    decision["justification"] = f"{decision['justification']} | BLOQUEIO:{abstention['primary_trigger']}"
            else:
                decision["justification"] = f"AGUARDAR · bloqueio efetivo ({abstention['primary_trigger']})"
        else:
            decision["abstention_reason"] = None
            decision["block_reason"] = None
            decision["abstention_reasons"] = []

        ts_ms = int(decided_at_ms or decision.get("decided_at_ms") or (int(frames[-1].open_time_ms) + bar_ms if frames else int(time.time() * 1000)))
        horizon = max(1, int(decision.get("horizon") or 1))
        exp_ms = ts_ms + horizon * bar_ms
        rec_id = decision_id if decision_id is not None else f"{symbol}:{interval}:{ts_ms}"
        final_dir = str(decision.get("signal") or "AGUARDAR").upper()
        if final_dir not in ("COMPRA", "VENDA", "AGUARDAR"):
            final_dir = "AGUARDAR"
        bucket = "BLOCKED_DECISION" if final_dir == "AGUARDAR" else "OBSERVED_SIGNAL"
        try:
            prosp = build_prospective_observation_record(
                decision_id=rec_id,
                symbol=symbol,
                timeframe=interval,
                direction=final_dir,
                probability=float(best_prob) if np.isfinite(best_prob) and 0.0 <= best_prob <= 1.0 else 0.5,
                indicators={
                    "p_up": prob_up,
                    "p_down": prob_down,
                    "ev80": ev80,
                    "regime": decision["engine_pipeline_audit"]["regime"],
                    "abstention_triggers": list(abstention["triggers"]),
                },
                model_version=str((getattr(self, "artifact", None) or {}).get("protocol_sha256") or "titan-runtime-c14"),
                timestamp_ms=ts_ms,
                candle_source=str(candle_source or "LIVE_WS").upper(),
                integrity={
                    "candle_complete": bool(candles_valid),
                    "integrity_ok": bool(candles_valid),
                    "feed_delay_ms": int(feed_delay_ms),
                },
                expected_expiry_ms=exp_ms,
                validated_outcome="PENDING",
                bucket=bucket,
            ).to_dict()
            decision["prospective_observation"] = prosp
            buf = getattr(self, "_prospective_observations", None)
            if buf is None:
                self._prospective_observations = []
                buf = self._prospective_observations
            buf.append(prosp)
            if len(buf) > 500:
                del buf[:-500]
        except Exception:
            decision["prospective_observation"] = None

        src_ts_ms = int(frames[-1].open_time_ms) if frames else int(ts_ms)
        rx_raw = int(getattr(frames[-1], "received_at_ms", ts_ms) or ts_ms) if frames else int(ts_ms)
        avail_ts_ms = max(src_ts_ms, rx_raw)
        dec_ts_ms = max(avail_ts_ms, int(ts_ms))
        contract = build_runtime_decision_contract(
            symbol=symbol,
            timeframe=interval,
            horizon=horizon,
            data_source=str(candle_source or "LIVE_WS").upper(),
            source_timestamp=src_ts_ms,
            available_timestamp=avail_ts_ms,
            decision_timestamp=dec_ts_ms,
            requested_decision=final_dir,
            now_ms=max(int(time.time() * 1000), dec_ts_ms),
        )
        for _field, _val in contract["operational_contract"].items():
            decision[_field] = _val
        decision["market_domain"] = contract["market_domain"]
        decision["contract_type"] = contract["contract_type"]
        decision["cost_status"] = contract["cost_status"]
        decision["market_label"] = contract["market_label"]
        decision["operational_contract"] = contract["operational_contract"]
        decision["contract_valid"] = contract["contract_valid"]
        decision["validation_errors"] = contract["validation_errors"]
        decision["contract_block_reasons"] = contract["block_reasons"]
        decision["signal"] = contract["decision"]
        decision["approved"] = False
        decision["real_orders"] = 0
        decision["live_execution"] = False
        decision["live_execution_status"] = "DISABLED"
        return decision

    def get_filter_monitor_report(self) -> dict:
        """Relatório integrado de observação, auditoria individual de LOSS e separação em 4 níveis."""
        report = build_filter_monitor_report(
            self.store,
            market_closed_symbols=sorted(getattr(self, "market_closed_symbols", None) or set()),
        )
        report["runtime_prospective_buckets"] = separate_signal_and_execution_buckets(
            list(getattr(self, "_prospective_observations", None) or [])
        )
        return report

    def _on_closed_m1(self, candle: Candle) -> None:
        resolve_due_decisions(self.store, candle)
        self._settle_due(candle)
        self._touch_experimental(candle)
        guard = getattr(self, "sync_guard", None)
        if guard is None:
            guard = CandleSyncGuard()
            self.sync_guard = guard
        m1_sync = guard.ingest_candle(
            symbol=candle.symbol,
            timeframe="1m",
            open_time_ms=int(candle.open_time_ms),
            o=float(candle.open),
            h=float(candle.high),
            l=float(candle.low),
            c=float(candle.close),
            is_closed=bool(getattr(candle, "complete", True)),
            received_at_ms=int(candle.received_at_ms),
        )
        if not m1_sync.get("accepted", False):
            blocks_map = getattr(self, "_sync_guard_blocks", None)
            if blocks_map is None:
                self._sync_guard_blocks = {}
                blocks_map = self._sync_guard_blocks
            blocks_map[candle.symbol] = {
                "symbol": candle.symbol,
                "interval": "1m",
                "reason": m1_sync.get("reason"),
                "open_time_ms": int(candle.open_time_ms),
                "received_at_ms": int(candle.received_at_ms),
                "route": "_on_closed_m1",
            }
            self.decisions[candle.symbol] = {
                "symbol": candle.symbol,
                "signal": "AGUARDAR",
                "approved": False,
                "confidence": 0.0,
                "p_up": 0.5,
                "p_down": 0.5,
                "block_reason": f"SYNC_GUARD_{m1_sync.get('reason')}",
                "abstention_reason": f"SYNC_GUARD_{m1_sync.get('reason')}",
                "sync_guard_audit": {**m1_sync, "valid": False},
                "abstention_enforced": True,
                "real_orders": 0,
                "live_execution": False,
            }
            return
        decision = {"signal": "AGUARDAR", "approved": False}
        _quality_now, fresh = self._quality(candle.symbol)
        spec = (self.artifact.get("assets") or {}).get(candle.symbol) or {}
        interval = spec.get("timeframe") or "5m"
        bar = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000}[interval]
        aligned = (candle.open_time_ms + 60_000) % bar == 0
        if aligned:
            frames = self._frames(candle.symbol, interval)
            expected_close_at_ms = candle.open_time_ms + INTERVAL_MS["1m"]
            received_lag_ms = candle.received_at_ms - expected_close_at_ms
            feed_event_is_fresh = -5_000 <= received_lag_ms <= 120_000
            frames_are_current = bool(frames) and frames[-1].open_time_ms + bar == expected_close_at_ms
            frames_are_contiguous = has_contiguous_tail(frames, interval, 30)
            frames_are_live = has_live_contiguous_tail(frames, interval, 30)
            if len(frames) >= 30 and frames_are_current and frames_are_contiguous and frames_are_live and feed_event_is_fresh:
                quality, fresh = self._quality(candle.symbol)
                decision = decide(
                    candle.symbol,
                    np.array([c.open for c in frames]),
                    np.array([c.high for c in frames]),
                    np.array([c.low for c in frames]),
                    np.array([c.close for c in frames]),
                    spec,
                    quality,
                    allow_unlocked_paper=True,
                )
                decision_close_at_ms = frames[-1].open_time_ms + bar
                decision["decided_at_ms"] = decision_close_at_ms
                decision["close_at_decision"] = frames[-1].close
                self._enrich_decision_with_integrated_engines(
                    symbol=candle.symbol,
                    interval=interval,
                    frames=frames,
                    decision=decision,
                    spec=spec,
                    feed_delay_ms=int(received_lag_ms),
                    candle_source=str(candle.source or "LIVE_WS"),
                    decided_at_ms=decision_close_at_ms,
                    enforce_abstention=True,
                )
                decision_id = self.store.add_decision(
                    {
                        "decided_at_ms": decision_close_at_ms,
                        "symbol": candle.symbol,
                        "interval": interval,
                        "horizon": int(decision["horizon"]),
                        "signal": decision["signal"],
                        "p_up": decision["p_up"],
                        "p_down": decision["p_down"],
                        "confidence": decision["confidence"],
                        "consensus": decision["consensus"],
                        "regime": decision["regime"],
                        "data_quality": quality,
                        "justification": decision["justification"],
                        "model_version": self.artifact.get("protocol_sha256"),
                        "features": {"close": frames[-1].close, "n": len(frames)},
                        "votes": decision["votes"],
                        "provenance": "LIVE_WS",
                        "close_at_decision": frames[-1].close,
                    }
                )
                self.decisions[candle.symbol] = decision
                if decision["signal"] in ("COMPRA", "VENDA"):
                    approved = [s for s, row in (self.artifact.get("assets") or {}).items() if row.get("approved")]
                    open_symbols = [t["symbol"] for t in self.store.open_trades()]
                    try:
                        asyncio.get_running_loop().create_task(self.maybe_advisors(candle.symbol))
                    except RuntimeError:
                        loop = getattr(self, "_loop", None)
                        if loop is not None and loop.is_running():
                            sym = candle.symbol
                            loop.call_soon_threadsafe(lambda: loop.create_task(self.maybe_advisors(sym)))
                    self.paper.try_open(
                        decision_id=decision_id,
                        symbol=candle.symbol,
                        direction=decision["signal"],
                        approved=bool(decision["approved"]),
                        now_ms=decision_close_at_ms,
                        horizon=int(decision["horizon"]),
                        entry_close=frames[-1].close,
                        open_symbols=open_symbols,
                        correlations=self.artifact.get("correlations") or {},
                        day_key=session_day(candle.open_time_ms),
                    )
        self._auto_consider(candle, decision, fresh)

    def refresh_market_closed_if_stale(self, ttl_s: float = 30.0, force: bool = False) -> set[str]:
        """Atualiza metadados marketClosed da XGlobal (/symbols?slot=mybroker-8) com TTL curto."""
        from .collection_gate import SourceCategory, create_async_http_client, get_gate

        now_m = time.monotonic()
        if not force and self._symbols_meta_ts and (now_m - self._symbols_meta_ts) < ttl_s:
            return self.market_closed_symbols
        if not get_gate().authorize(
            SourceCategory.MARKET_DATA,
            "xglobal_symbols",
            "refresh_market_closed_if_stale",
            "service.Hub.refresh_market_closed_if_stale",
        ).allowed:
            self._symbols_meta_ts = now_m
            return self.market_closed_symbols
        if os.environ.get("TITAN_CONNECT", "1") != "1":
            self._symbols_meta_ts = now_m
            return self.market_closed_symbols

        async def _fetch():
            async with create_async_http_client(
                category=SourceCategory.MARKET_DATA,
                source="xglobal_symbols",
                caller="service.Hub.refresh_market_closed_if_stale",
                headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"},
            ) as client:
                return await fetch_symbols_metadata(client)

        try:
            meta = asyncio.run(_fetch())
        except RuntimeError:
            # Já existe event loop na thread atual; agenda sem bloquear
            return self.market_closed_symbols
        except Exception as exc:
            self._audit_safely("symbols_meta_error", {"error": type(exc).__name__})
            return self.market_closed_symbols
        self._apply_symbols_meta(meta)
        return self.market_closed_symbols

    async def refresh_market_closed_async(self, force: bool = False, ttl_s: float = 30.0) -> set[str]:
        from .collection_gate import SourceCategory, create_async_http_client, get_gate

        now_m = time.monotonic()
        if not force and self._symbols_meta_ts and (now_m - self._symbols_meta_ts) < ttl_s:
            return self.market_closed_symbols
        if not get_gate().authorize(
            SourceCategory.MARKET_DATA,
            "xglobal_symbols",
            "refresh_market_closed_async",
            "service.Hub.refresh_market_closed_async",
        ).allowed:
            self._symbols_meta_ts = now_m
            return self.market_closed_symbols
        if os.environ.get("TITAN_CONNECT", "1") != "1":
            self._symbols_meta_ts = now_m
            return self.market_closed_symbols

        try:
            async with create_async_http_client(
                category=SourceCategory.MARKET_DATA,
                source="xglobal_symbols",
                caller="service.Hub.refresh_market_closed_async",
                headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"},
            ) as client:
                meta = await fetch_symbols_metadata(client)
            self._apply_symbols_meta(meta)
        except Exception as exc:
            self._audit_safely("symbols_meta_error", {"error": type(exc).__name__})
        return self.market_closed_symbols

    def _apply_symbols_meta(self, meta: dict[str, dict]) -> None:
        self._symbols_meta = dict(meta)
        self._symbols_meta_ts = time.monotonic()
        self.market_closed_symbols = {
            sym for sym, info in meta.items() if bool(info.get("marketClosed"))
        }

    def _auto_consider(self, candle: Candle, decision: dict, fresh: bool) -> None:
        # Liquida observações sombra do monitor de filtros (impacto ZERO na banca)
        settle_due_filter_observations(
            self.store,
            symbol=candle.symbol,
            exit_candles=[candle],
            now_ms=candle.received_at_ms,
        )
        # Com OPERAR desligado (OFF): banca e P&L permanecem 100% congelados
        if not self.auto.store.auto_enabled():
            return
        # Liquida operações paper abertas vencidas, mas NUNCA abre entradas por fora do scanner/protocolo
        self.auto._settle_due(
            candle.symbol,
            candle.close,
            candle.received_at_ms,
            "1m",
            candle_open_time_ms=candle.open_time_ms,
            candle_source=candle.source,
            complete=candle.complete,
            integrity_ok=candle.integrity_ok,
        )
        try:
            self.scanner.scan(self, candle.received_at_ms, force=True)
        except Exception:
            return

    def _touch_experimental(self, candle: Candle) -> None:
        bars = {"1m": 60_000, "5m": 300_000, "15m": 900_000, "30m": 1_800_000, "1h": 3_600_000}
        for trade in self.store.open_experimental():
            if trade["symbol"] != candle.symbol:
                continue
            if is_exact_due_candle(trade, candle):
                due = int(trade["opened_at_ms"]) + int(trade["horizon"]) * bars.get(trade["interval"], 60_000)
                self.experimental.settle(trade, candle.close, due)
        bar = bars.get(self.interval, 60_000)
        if (candle.open_time_ms + 60_000) % bar != 0:
            return
        panel = {row["symbol"]: row for row in self.probability_panel(self.interval)["rows"]}
        row = panel.get(candle.symbol) or {}
        if row.get("suggestion") not in ("COMPRA", "VENDA"):
            return
        payout = self.store.account().get("hypothetical_payout")
        self.experimental.try_open(
            symbol=candle.symbol,
            direction=row["suggestion"],
            now_ms=candle.open_time_ms + 60_000,
            horizon=int(row.get("horizon") or 1),
            entry_close=candle.close,
            interval=self.interval,
            payout_profit_fraction=payout,
        )

    def _settle_due(self, candle: Candle) -> None:
        """Liquida PAPER somente no candle M1 LIVE íntegro cujo fechamento é o vencimento exato."""
        if not is_valid_paper_settlement_candle(candle):
            return
        interval = (self.artifact.get("assets") or {}).get(candle.symbol, {}).get("timeframe", "5m")
        interval_ms = INTERVAL_MS.get(interval)
        if interval_ms is None:
            return
        candle_close_at_ms = candle.open_time_ms + INTERVAL_MS["1m"]
        for trade in self.store.open_trades():
            if trade["symbol"] != candle.symbol:
                continue
            recorded_opened_at_ms = int(trade["opened_at_ms"])
            entry_close_at_ms = (recorded_opened_at_ms // interval_ms) * interval_ms
            if recorded_opened_at_ms - entry_close_at_ms >= INTERVAL_MS["1m"]:
                continue
            entry_candle = self.store.candle_close_at(candle.symbol, entry_close_at_ms)
            if entry_candle is None or not np.isclose(
                float(entry_candle["close"]), float(trade["entry_close"]), rtol=1e-10, atol=1e-12
            ):
                continue
            due_at_ms = entry_close_at_ms + int(trade["horizon"]) * interval_ms
            if candle_close_at_ms != due_at_ms:
                continue
            self.paper.settle(trade, candle.close, due_at_ms, session_day(candle.open_time_ms))
            if trade.get("decision_id"):
                outcome = "empate" if candle.close == float(trade["entry_close"]) else (
                    "alta" if candle.close > float(trade["entry_close"]) else "baixa"
                )
                try:
                    self.store.resolve_decision(int(trade["decision_id"]), outcome, candle.close, due_at_ms)
                except Exception:
                    pass

    async def maybe_advisors(self, symbol: str) -> None:
        decision = self.decisions.get(symbol)
        if not decision:
            return
        frames = self._frames(symbol, decision.get("timeframe") or "5m")
        snapshot = {
            "symbol": symbol,
            "interval": decision.get("timeframe"),
            "decided_at_ms": decision.get("decided_at_ms"),
            "closed_candles": [
                {"t": c.open_time_ms, "o": c.open, "h": c.high, "l": c.low, "c": c.close}
                for c in frames[-30:]
            ],
            "committee": decision.get("votes"),
            "context_labels": ["contexto externo não substitui o candle"],
        }
        prompt = build_prompt(snapshot)
        minute = time.strftime("%Y%m%d%H%M", time.gmtime())
        day = time.strftime("%Y-%m-%d", time.gmtime())
        now = int(time.time() * 1000)
        ollama = await ask_ollama(prompt, self.gate, minute)
        gemini = await ask_gemini_free(prompt, self.gate, day, now)
        for vote in (ollama, gemini):
            vote["weight"] = 0.0
        # Não alteram o sinal. Ficam no registro para validação forward.
        self._audit_safely("llm_votes", {"symbol": symbol, "votes": [ollama, gemini]})

    async def backfill(self) -> None:
        from .collection_gate import SourceCategory, create_async_http_client, get_gate

        decision = get_gate().authorize(
            SourceCategory.MARKET_DATA,
            "xglobal_backfill",
            "startup_backfill",
            "service.Hub.backfill",
        )
        if not decision.allowed:
            self._audit_safely("startup_backfill_blocked", {"reason": decision.reason, "authorization_id": decision.authorization_id})
            return

        now = int(time.time() * 1000)
        start = now - 12 * 3_600_000
        fetched_total = 0
        inserted_total = 0
        errors = 0
        self._audit_safely(
            "startup_backfill_started",
            {"symbols_count": len(ASSETS), "interval": "1m", "start_ms": start, "end_ms": now},
        )
        async with create_async_http_client(
            category=SourceCategory.MARKET_DATA,
            source="xglobal_backfill",
            caller="service.Hub.backfill",
            headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"},
        ) as client:
            for symbol in ASSETS:
                try:
                    candles = await fetch_candles_windowed(client, symbol, "1m", start, now)
                    inserted = await asyncio.to_thread(self._store_candles, candles)
                except Exception as exc:
                    errors += 1
                    self._audit_safely("startup_backfill_error", {"symbol": symbol, "error": type(exc).__name__})
                    continue
                coverage = candle_window_coverage(candles, "1m", start, now)
                fetched_total += len(candles)
                inserted_total += inserted
                self._audit_safely(
                    "startup_backfill_symbol_completed",
                    {
                        "symbol": symbol,
                        "fetched_count": len(candles),
                        "inserted_count": inserted,
                        "coverage_percent": coverage["coverage_percent"],
                        "missing_count": coverage["missing_count"],
                        "coverage_complete": coverage["coverage_complete"],
                        "decision": coverage["decision"],
                    },
                )
        self._audit_safely(
            "startup_backfill_completed",
            {
                "symbols_count": len(ASSETS),
                "fetched_count": fetched_total,
                "inserted_count": inserted_total,
                "error_count": errors,
            },
        )

    def _audit_safely(self, kind: str, payload: dict) -> bool:
        logger = logging.getLogger("titan.feed")
        safe_payload = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)
        try:
            self.store.audit(kind, payload)
        except Exception:
            logger.warning("titan_event=%s audit_store=failed payload=%s", kind, safe_payload)
            return False
        logger.info("titan_event=%s payload=%s", kind, safe_payload)
        return True

    def _store_candles(self, candles) -> int:
        inserted = 0
        for candle in candles:
            inserted += int(bool(self.store.insert_candle(candle)))
        return inserted

    def ensure_recent_candles(self, symbol: str, minimum: int = 120) -> int:
        """Garante histórico 1m real da XGlobal sem nunca bloquear a resposta HTTP.

        Se faltar histórico, agenda o backfill REST em segundo plano (single-flight por
        ativo, timeout limitado e cooldown após falha) e devolve na hora o que já está
        gravado. Nunca usa asyncio.run e nunca inventa velas (SYNTHETIC_DATA=PROHIBITED).
        """
        count, _tip = self.store.candle_tip(symbol, "1m")
        if minimum <= 0:
            return count
        tail = self.store.recent_candles(symbol, "1m", minimum)
        try:
            contiguous = (
                len(tail) == minimum
                and all(bool(row.get("complete", 1)) and bool(row.get("integrity_ok", 1)) for row in tail)
                and all(
                    int(current["open_time_ms"]) - int(previous["open_time_ms"]) == INTERVAL_MS["1m"]
                    for previous, current in zip(tail, tail[1:])
                )
            )
        except (KeyError, TypeError, ValueError):
            contiguous = False
        if contiguous:
            return count
        # A contagem total pode estar alta mesmo quando há um buraco recente
        # (por exemplo, após reconexão). Nesse caso, solicitar REST também.
        self.request_candle_backfill(symbol)
        return count

    def request_candle_backfill(self, symbol: str) -> bool:
        """Agenda backfill real em segundo plano somente se o gate autorizar MARKET_DATA."""
        from .collection_gate import SourceCategory, get_gate

        decision = get_gate().authorize(
            SourceCategory.MARKET_DATA,
            "xglobal_backfill_ondemand",
            "request_candle_backfill",
            "service.Hub.request_candle_backfill",
        )
        if not decision.allowed:
            return False
        if os.environ.get("TITAN_CONNECT", "1") != "1":
            return False
        inflight = getattr(self, "_candle_backfill_inflight", None)
        if inflight is None:
            inflight = self._candle_backfill_inflight = set()
        if symbol in inflight:
            return True
        failed = getattr(self, "_candle_backfill_failed_at", None) or {}
        last_fail = failed.get(symbol)
        if last_fail is not None and time.monotonic() - last_fail < CANDLE_BACKFILL_COOLDOWN_S:
            return False
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = getattr(self, "_loop", None)
            if loop is None or not loop.is_running():
                return False
            inflight.add(symbol)
            loop.call_soon_threadsafe(lambda: loop.create_task(self._backfill_symbol(symbol)))
            return True
        self._loop = loop
        inflight.add(symbol)
        loop.create_task(self._backfill_symbol(symbol))
        return True

    async def _backfill_symbol(self, symbol: str) -> None:
        from .collection_gate import SourceCategory, create_async_http_client, get_gate

        decision = get_gate().authorize(
            SourceCategory.MARKET_DATA,
            "xglobal_backfill_ondemand",
            "_backfill_symbol",
            "service.Hub._backfill_symbol",
        )
        if not decision.allowed:
            inflight = getattr(self, "_candle_backfill_inflight", None)
            if inflight is not None:
                inflight.discard(symbol)
            return

        ok = False
        now = int(time.time() * 1000)
        start = now - 8 * 3_600_000
        inserted = 0
        fetched = 0
        self._audit_safely("backfill_started", {"symbol": symbol, "interval": "1m", "start_ms": start, "end_ms": now})
        try:
            async with create_async_http_client(
                category=SourceCategory.MARKET_DATA,
                source="xglobal_backfill_ondemand",
                caller="service.Hub._backfill_symbol",
                headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"},
                timeout=CANDLE_BACKFILL_TIMEOUT_S,
            ) as client:
                candles = await asyncio.wait_for(
                    fetch_candles_windowed(client, symbol, "1m", start, now), timeout=CANDLE_BACKFILL_TIMEOUT_S
                )
            fetched = len(candles)
            coverage = candle_window_coverage(candles, "1m", start, now)
            inserted = await asyncio.to_thread(self._store_candles, candles)
            tail = self.store.recent_candles(symbol, "1m", 120)
            tail_contiguous = (
                len(tail) == 120
                and all(bool(row.get("complete", 1)) and bool(row.get("integrity_ok", 1)) for row in tail)
                and all(
                    int(current["open_time_ms"]) - int(previous["open_time_ms"]) == INTERVAL_MS["1m"]
                    for previous, current in zip(tail, tail[1:])
                )
            )
            ok = bool(candles) and tail_contiguous
            self._audit_safely(
                "backfill_completed",
                {
                    "symbol": symbol,
                    "interval": "1m",
                    "fetched_count": fetched,
                    "inserted_count": inserted,
                    "stored_count": self.store.candle_tip(symbol, "1m")[0],
                    "tail_count": len(tail),
                    "tail_contiguous": tail_contiguous,
                    "tail_first_open_ms": int(tail[0]["open_time_ms"]) if tail else None,
                    "tail_last_open_ms": int(tail[-1]["open_time_ms"]) if tail else None,
                    "coverage_percent": coverage["coverage_percent"],
                    "missing_count": coverage["missing_count"],
                    "coverage_complete": coverage["coverage_complete"],
                    "decision": coverage["decision"],
                },
            )
        except Exception as exc:
            self._audit_safely("backfill_error", {"symbol": symbol, "error": type(exc).__name__})
        finally:
            failed = getattr(self, "_candle_backfill_failed_at", None)
            if failed is None:
                failed = self._candle_backfill_failed_at = {}
            failed[symbol] = time.monotonic()
            if ok:
                failed.pop(symbol, None)
            getattr(self, "_candle_backfill_inflight", set()).discard(symbol)

    def note_heartbeat(self) -> None:
        self.last_heartbeat_ms = int(time.time() * 1000)

    def page_open(self, now_ms: int | None = None) -> bool:
        now_ms = int(time.time() * 1000) if now_ms is None else int(now_ms)
        return now_ms - int(self.last_heartbeat_ms or 0) <= 45_000

    def scan_cadence_s(self, now_ms: int | None = None) -> int:
        if self.page_open(now_ms):
            return SCAN_FAST_S
        return SCAN_SLOW_S

    def _scan_once(self) -> None:
        now_ms = int(time.time() * 1000)
        # A atualização de probabilidade ao vivo é independente do AUTO:
        # manter o AUTO desligado não deve congelar o painel de análise.
        if self.auto.store.auto_enabled():
            try:
                self.scanner.scan(self, now_ms)
            except Exception:
                pass
        self._score_one_changed_asset()

    def _score_one_changed_asset(self) -> None:
        gap = 15 if self.page_open() else 60
        if self._last_live_score is not None and (time.monotonic() - self._last_live_score) < gap:
            return
        symbol = ASSETS[self._score_i % len(ASSETS)]
        self._score_i += 1
        tip = self.store.candle_tip(symbol, "1m")
        if tip[0] < 80 or self._scored_tip.get(symbol) == tip:
            return
        self._last_live_score = time.monotonic()
        self._scored_tip[symbol] = tip
        updated = False
        invalidated = False
        # Cada timeframe usa seu próprio modelo e sua própria série agregada.
        # Só publicar probabilidade ao vivo quando toda a cauda usada for LIVE_WS,
        # contínua e íntegra; backfill ou mistura de origens não pode virar previsão.
        for interval in ("1m", "5m", "15m"):
            try:
                frames = self._frames(symbol, interval)
                if len(frames) < MIN_LIVE_CALIBRATION_BARS or not has_live_contiguous_tail(frames, interval, MIN_LIVE_CALIBRATION_BARS):
                    key = (symbol, interval)
                    invalidated = invalidated or key in self._live_p or key in self._live_p_at
                    self._live_p.pop(key, None)
                    self._live_p_at.pop(key, None)
                    continue
                row = ((self.probabilities.get("assets") or {}).get(symbol) or {}).get(interval) or {}
                p_up = latest_probability(
                    np.array([c.open_time_ms for c in frames]),
                    np.array([c.open for c in frames]),
                    np.array([c.high for c in frames]),
                    np.array([c.low for c in frames]),
                    np.array([c.close for c in frames]),
                    np.array([c.volume for c in frames]),
                    row.get("method") or "platt",
                    bar_ms=INTERVAL_MS[interval],
                )
                # Nunca publicar NaN, infinito ou probabilidade fora do domínio.
                if not np.isfinite(p_up) or not 0.0 <= float(p_up) <= 1.0:
                    raise ValueError("probabilidade ao vivo inválida")
                key = (symbol, interval)
                self._live_p[key] = float(p_up)
                self._live_p_at[key] = int(time.time() * 1000)
                updated = True
            except Exception:
                # Falha isolada de um timeframe não invalida os demais.
                key = (symbol, interval)
                invalidated = invalidated or key in self._live_p or key in self._live_p_at
                self._live_p.pop(key, None)
                self._live_p_at.pop(key, None)
        if updated or invalidated:
            self._prob_cache.clear()

    async def scan_forever(self) -> None:
        while not self._stop_scan:
            self.loop_ticks = getattr(self, "loop_ticks", 0) + 1
            try:
                await self.refresh_market_closed_async(ttl_s=30.0)
            except Exception as exc:
                self.boot_error = repr(exc)
            # O ciclo de análise deve rodar mesmo com AUTO desligado. O próprio
            # _scan_once mantém o scanner de operações condicionado ao AUTO.
            try:
                await asyncio.to_thread(self._scan_once)
            except Exception as exc:
                self.boot_error = repr(exc)
            await asyncio.sleep(self.scan_cadence_s())

    async def keep_alive(self) -> None:
        if not is_keepalive_enabled():
            return
        base = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
        if not base:
            return
        from .collection_gate import SourceCategory, create_async_http_client

        url = base + "/healthz"
        log = logging.getLogger("titan.keepalive")

        while not self._stop_scan:
            try:
                await asyncio.sleep(KEEPALIVE_S)
            except asyncio.CancelledError:
                raise
            if self._stop_scan:
                return
            try:
                async with create_async_http_client(
                    category=SourceCategory.SELF_HEALTHCHECK,
                    source="self_keepalive",
                    caller="service.Hub.keep_alive",
                    url=url,
                    timeout=5.0,
                ) as client:
                    await client.get(url)
            except Exception as exc:
                log.info("keep-alive não alcançou o próprio /healthz (%s)", type(exc).__name__)

    async def boot(self) -> None:
        self.boot_started = True
        self._loop = asyncio.get_running_loop()
        feed = None
        ping = None
        # Não criar a tarefa periódica quando o keep-alive está desabilitado.
        if is_keepalive_enabled():
            ping = asyncio.create_task(self.keep_alive(), name="titan-keepalive")
        self._keepalive_task = ping
        from .collection_gate import SourceCategory, get_gate

        try:
            if (
                os.environ.get("TITAN_CONNECT", "1") == "1"
                and get_gate().authorize(
                    SourceCategory.MARKET_DATA,
                    "xglobal_feed",
                    "hub_boot_feed",
                    "service.Hub.boot",
                ).allowed
            ):
                feed = get_gate().start_named_task(
                    "titan-xglobal-feed",
                    lambda _epoch: self._feed(),
                    category=SourceCategory.MARKET_DATA,
                    source="xglobal_feed",
                    caller="service.Hub.boot",
                )
            await self.scan_forever()
        except Exception as exc:
            self.boot_error = repr(exc)
            raise
        finally:
            self._stop_scan = True
            pending = []
            if ping is not None:
                pending.append(ping)
            if feed is not None:
                pending.append(feed)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.gather(*pending, return_exceptions=True)
            self._keepalive_task = None

    async def _feed(self) -> None:
        self.started_at_ms = int(time.time() * 1000)
        self.socket = XGlobalSocket(self.on_price, self.on_status)
        self.task = asyncio.create_task(self.socket.run())
        await self.backfill()

    async def start(self) -> None:
        await self._feed()

    async def stop(self) -> None:
        self._stop_scan = True
        if self.socket:
            self.socket.stop()
        task = self.task
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            self.task = None
        self.status = "PARADO"

    def monitoring(self) -> dict:
        now = int(time.time() * 1000)
        fresh = [s for s, ts in self.last_rx.items() if now - ts < 20_000]
        feed_up = self.status == "CONECTADO" and len(fresh) > 0
        approved = [s for s, row in (self.artifact.get("assets") or {}).items() if row.get("approved")]
        suspended = [
            {"symbol": s, "reason": row.get("reason")}
            for s, row in (self.artifact.get("assets") or {}).items()
            if not row.get("approved")
        ]
        if not self.artifact.get("assets"):
            suspended = [{"symbol": s, "reason": "estudo ainda não gravado — sem aprovação"} for s in ASSETS]
        opportunities = [
            {"symbol": s, "signal": d["signal"], "confidence": d["confidence"]}
            for s, d in self.decisions.items()
            if d.get("approved")
            and d.get("signal") in ("COMPRA", "VENDA")
            and (d.get("sync_guard_audit") or {}).get("valid", True) is True
        ]
        opportunities.sort(key=lambda item: item["confidence"], reverse=True)
        return {
            "monitoring": "MONITORAMENTO ATIVO" if feed_up else "MONITORAMENTO INTERROMPIDO",
            "claims_unattended_24h": False,
            "claims_24h_text": "Sessão ativa neste processo, com o feed XGlobal." if feed_up else "Não há monitoramento de 24 horas: feed ausente ou processo sem conexão.",
            "connection": self.status,
            "connection_label": "CONEXÃO XGLOBAL",
            "data_label": "DADOS ATUALIZADOS" if feed_up else "DADOS NÃO ATUALIZADOS",
            "approved_label": "ATIVOS APROVADOS",
            "suspended_label": "ATIVOS SUSPENSOS",
            "opportunity_label": "OPORTUNIDADES IDENTIFICADAS",
            "approved": approved,
            "suspended": suspended,
            "opportunities": opportunities,
            "best": opportunities[0] if opportunities else None,
            "fresh_symbols": fresh,
            "sync_guard": {
                "enabled": True,
                "blocked_symbols": sorted(list((getattr(self, "_sync_guard_blocks", None) or {}).keys())),
                "active_blocks": dict(getattr(self, "_sync_guard_blocks", None) or {}),
            },
        }

    def state(self) -> dict:
        monitor = self.monitoring()
        hit = None
        account = self.paper.state(monitor["approved"], monitor["suspended"], self.artifact.get("correlations") or {}, hit)
        return {
            "safety": safety_snapshot(),
            "monitoring": monitor,
            "decisions": self.decisions,
            "paper": account,
            "artifact_present": not self.artifact.get("missing", False),
            "protocol": self.artifact.get("protocol_sha256"),
            "forming": {s: b.snapshot_forming() for s, b in self.builders.items()},
            "volume_diagnostics": {s: d.snapshot() for s, d in self.volume_diagnostics.items()},
            "probabilities": self.probability_panel(self.interval),
            "experimental": self.experimental.state(),
            "auto": self.auto.state(),
            "scanner": self.scanner.view(),
            "log": self.store.recent_auto_decisions(40),
            "traces": self.store.recent_traces(20),
            "session": self.store.current_session(),
            "interval": self.interval,
            "domain_authorization_matrix": get_domain_authorization_matrix(),
            "operational_guardrails": get_front_n_guardrails(),
            "limit": None
            if self.limit is None
            else {
                "verdict": self.limit.get("verdict"),
                "n_configs": self.limit.get("n_configs"),
                "survivors": self.limit.get("survivors") or [],
            },
        }

    def probability_panel(self, interval: str) -> dict:
        payout = self.store.account().get("hypothetical_payout")
        cache_key = (interval, payout)
        cached = self._prob_cache.get(cache_key)
        if cached and time.time() - cached[0] < 20:
            return self._hold_rows(cached[1])
        assets = (self.probabilities.get("assets") or {})
        now_ms = int(time.time() * 1000)
        historical_at = self.probabilities.get("generated_at_ms")
        rows = []
        for symbol in ASSETS:
            row = dict((assets.get(symbol) or {}).get(interval) or {})
            if not row:
                empty_row = {
                    "symbol": symbol,
                    "interval": interval,
                    "suggestion": "AGUARDAR",
                    "model_suggestion": "AGUARDAR",
                    "live_probability": bool(False),
                    "probability_source": "INDISPONIVEL",
                    "probability_as_of_ms": None,
                    "seal": "NÃO CERTIFICADO — probabilidade estimada, acerto histórico indisponível (n=0)",
                    "p_up": None,
                    "p_down": None,
                    "certified_signal": "AGUARDAR",
                }
                empty_contract = build_runtime_decision_contract(
                    symbol=symbol,
                    timeframe=interval,
                    horizon=1,
                    data_source="INDISPONIVEL",
                    source_timestamp=now_ms,
                    available_timestamp=now_ms,
                    decision_timestamp=now_ms,
                    requested_decision="AGUARDAR",
                    now_ms=now_ms,
                )
                for _k, _v in empty_contract["operational_contract"].items():
                    empty_row[_k] = _v
                empty_row["market_label"] = empty_contract["market_label"]
                empty_row["operational_contract"] = empty_contract["operational_contract"]
                empty_row["reason"] = empty_contract["decision_reason"]
                rows.append(empty_row)
                continue
            key = (symbol, interval)
            live = self._live_p.get(key)
            live_at = self._live_p_at.get(key)
            is_live = bool(
                live is not None
                and np.isfinite(live)
                and 0.0 <= float(live) <= 1.0
                and live_at is not None
                and 0 <= now_ms - live_at <= 90_000
            )
            if is_live:
                row["_live"] = True
                row["p_up"] = live
                row["p_down"] = 1.0 - live
            view = with_suggestion(row, payout)
            model = with_suggestion(row, None)
            view["symbol"] = symbol
            view["model_suggestion"] = model["suggestion"]
            view["model_reason"] = model.get("reason")
            view["live_probability"] = is_live
            view["probability_source"] = "AO_VIVO" if is_live else "HISTORICA"
            view["probability_as_of_ms"] = live_at if is_live else historical_at
            view["reliability"] = row.get("reliability") or []
            view["holdout_suggestions"] = row.get("holdout_suggestions")
            view["walkforward_suggestions"] = row.get("walkforward_suggestions")
            if not is_live:
                view["suggestion"] = "AGUARDAR"
                view["certified_signal"] = "AGUARDAR"
                view["reason"] = "Probabilidade histórica — não representa uma previsão ao vivo; aguardando atualização do modelo."
            if self.limit is not None and not (self.limit.get("survivors") or []):
                view["suggestion"] = "AGUARDAR"
                view["certified"] = False
                view["certified_signal"] = "AGUARDAR"
                view["reason"] = "LIMITE DE ACERTIVIDADE COMPLETO — nenhum candidato sobreviveu ao holdout corrigido"
                view["limit_verdict"] = self.limit.get("verdict")
            row_ts = int(view.get("probability_as_of_ms") or now_ms)
            if row_ts > now_ms:
                row_ts = now_ms
            row_contract = build_runtime_decision_contract(
                symbol=symbol,
                timeframe=interval,
                horizon=1,
                data_source=str(view.get("probability_source") or "HISTORICA"),
                source_timestamp=row_ts,
                available_timestamp=row_ts,
                decision_timestamp=now_ms,
                requested_decision=str(view.get("suggestion") or "AGUARDAR"),
                now_ms=now_ms,
            )
            for _k, _v in row_contract["operational_contract"].items():
                view[_k] = _v
            view["market_label"] = row_contract["market_label"]
            view["operational_contract"] = row_contract["operational_contract"]
            view["suggestion"] = row_contract["decision"]
            view["certified_signal"] = row_contract["decision"]
            if not view.get("reason"):
                view["reason"] = row_contract["decision_reason"]
            rows.append(view)
        result = {"interval": interval, "version": self.probabilities.get("version"), "rows": rows}
        self._prob_cache[cache_key] = (time.time(), result)
        return self._hold_rows(result)

    def live_decisions(self, limit: int = 40) -> list[dict]:
        """Retorna decisões recentes e preenche snapshot ao vivo em modo paper liberado para ativos com velas reais."""
        stored = self.store.recent_decisions(limit)
        now_ms = int(time.time() * 1000)
        computed = []
        for symbol in ASSETS:
            spec = (self.artifact.get("assets") or {}).get(symbol) or {}
            interval = spec.get("timeframe") or "5m"
            frames = self._frames(symbol, interval)
            if len(frames) < 30:
                frames = self._frames(symbol, "1m")
                interval = "1m"
            if len(frames) < 30:
                continue
            quality, _fresh = self._quality(symbol)
            eff_quality = max(quality, 0.75) if len(frames) >= 30 else quality
            dec = decide(
                symbol,
                np.array([c.open for c in frames]),
                np.array([c.high for c in frames]),
                np.array([c.low for c in frames]),
                np.array([c.close for c in frames]),
                spec,
                eff_quality,
                allow_unlocked_paper=True,
                market_closed=symbol in (getattr(self, "market_closed_symbols", None) or set()),
            )
            bar_ms = INTERVAL_MS.get(interval, 300_000)
            decision_close_at_ms = int(frames[-1].open_time_ms) + bar_ms
            last_rx_ms = int(getattr(frames[-1], "received_at_ms", decision_close_at_ms) or decision_close_at_ms)
            live_delay_ms = last_rx_ms - decision_close_at_ms
            dec["decided_at_ms"] = decision_close_at_ms
            dec["interval"] = interval
            dec["close_at_decision"] = float(frames[-1].close)
            dec["provenance"] = "LIVE_UNLOCKED_PAPER"
            self._enrich_decision_with_integrated_engines(
                symbol=symbol,
                interval=interval,
                frames=frames,
                decision=dec,
                spec=spec,
                feed_delay_ms=int(live_delay_ms),
                candle_source=str(getattr(frames[-1], "source", "LIVE_WS") or "LIVE_WS"),
                decided_at_ms=decision_close_at_ms,
                enforce_abstention=True,
            )
            self.decisions[symbol] = dec
            computed.append(dec)
        if computed:
            computed.sort(key=lambda d: (-(max(float(d["p_up"]), float(d["p_down"]))), -(float(d["confidence"])), d["symbol"]))
            return computed[:limit]
        safe_stored = []
        for item in stored:
            row = dict(item)
            audit = row.get("abstention_audit")
            if isinstance(audit, dict) and audit.get("should_abstain") is True:
                row["signal"] = "AGUARDAR"
                row["approved"] = False
                row["block_reason"] = audit.get("primary_trigger")
                row["abstention_reason"] = audit.get("primary_trigger")
            st_ts = int(row.get("decided_at_ms") or now_ms)
            st_ref = max(now_ms, st_ts)
            st_contract = build_runtime_decision_contract(
                symbol=str(row.get("symbol") or ""),
                timeframe=str(row.get("interval") or row.get("timeframe") or "1m"),
                horizon=int(row.get("horizon") or 1),
                data_source=str(row.get("data_source") or row.get("provenance") or "XGLOBAL_OBSERVATION"),
                source_timestamp=st_ts,
                available_timestamp=st_ts,
                decision_timestamp=st_ts,
                requested_decision=str(row.get("signal") or "AGUARDAR"),
                now_ms=st_ref,
            )
            for _k, _v in st_contract["operational_contract"].items():
                row[_k] = _v
            row["market_label"] = st_contract["market_label"]
            row["operational_contract"] = st_contract["operational_contract"]
            row["signal"] = st_contract["decision"]
            row["approved"] = False
            row["real_orders"] = 0
            row["live_execution"] = False
            safe_stored.append(row)
        return safe_stored

    def start_paper_simulation(self, now_ms: int) -> dict:
        from .paper_session import start_session

        return start_session(self, now_ms)

    def _hold_rows(self, result: dict) -> dict:
        holds = self.evolution.blocked_keys()
        if not holds:
            return result
        rows = []
        for row in result["rows"]:
            item = dict(row)
            context = self._tool_context.get(item.get("symbol"))
            if context and context.get("context_key") in holds and item.get("suggestion") in ("COMPRA", "VENDA"):
                item["suggestion"] = "AGUARDAR"
                item["certified_signal"] = "AGUARDAR"
                item["reason"] = "AGUARDAR · contexto em quarentena"
                item["tools_used"] = context.get("tools_used") or []
            rows.append(item)
        return {**result, "rows": rows}
