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
from .candles import Candle, MinuteBuilder, aggregate, check_integrity, has_contiguous_tail, session_day
from .engine import decide
from .experimental import ExperimentalLedger
from .llm_advisors import AdvisorGate, ask_gemini_free, ask_ollama, build_prompt
from .paper import PaperEngine
from .protocol import INTERVAL_MS
from .probability import latest_probability, with_suggestion
from .safety import ASSETS, safety_snapshot
from .evolution import Evolution
from .scanner import Scanner
from .filter_monitor import settle_due_filter_observations
from .xglobal import XGlobalSocket, fetch_candles, fetch_symbols_metadata
from .volume_diagnostics import VolumeDiagnostics

SCAN_FAST_S = 3
SCAN_SLOW_S = 12
KEEPALIVE_S = 600
CANDLE_BACKFILL_TIMEOUT_S = 8.0
CANDLE_BACKFILL_COOLDOWN_S = 30.0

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


def _audit_candle_stage_error(store, stage: str, candle: Candle, exc: Exception, **extra) -> None:
    """Registra falhas isoladas do pipeline sem incluir dados sensíveis."""
    payload = {
        "stage": stage,
        "symbol": candle.symbol,
        "interval": candle.interval,
        "open_time_ms": int(candle.open_time_ms),
        "error": type(exc).__name__,
    }
    payload.update(extra)
    try:
        store.audit("candle_pipeline_stage_error", payload)
    except Exception:
        logging.getLogger("titan.candle_pipeline").exception(
            "Não foi possível persistir a auditoria da etapa %s (%s)",
            stage, candle.symbol,
        )


def _run_candle_stage(store, stage: str, candle: Candle, callback):
    """Executa uma etapa independente; falha registrada não interrompe as próximas."""
    try:
        return callback()
    except Exception as exc:
        _audit_candle_stage_error(store, stage, candle, exc)
        return None


def resolve_due_decisions(store, candle: Candle) -> int:
    """Rotula previsões com candles exatos; falha em uma decisão não bloqueia as demais."""
    resolved = 0
    try:
        rows = store.pending_decisions(candle.symbol)
    except Exception as exc:
        _audit_candle_stage_error(store, "load_pending_decisions", candle, exc)
        return 0
    for row in rows:
        decision_id = row.get("id")
        try:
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
        except Exception as exc:
            _audit_candle_stage_error(
                store, "resolve_pending_decision", candle, exc, decision_id=decision_id
            )
    return resolved


def load_artifact() -> dict:
    if not ARTIFACT.exists():
        return {"assets": {}, "approved": [], "correlations": {}, "ranking": [], "missing": True}
    return json.loads(ARTIFACT.read_text())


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
        self._frame_cache: dict[tuple, list] = {}
        self._live_p: dict[tuple, float] = {}
        self._live_p_at: dict[tuple, int] = {}
        self._scored_tip: dict[str, tuple[int, int]] = {}
        self._score_i = 0
        self._last_live_score = 0.0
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

    def on_status(self, status: str) -> None:
        self.status = status
        self.store.audit("ws_status", {"status": status})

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
            "volume": float(micro.get("volume") or 0),
            "received_at_ms": int(received_at_ms),
            "forming": self.builders[symbol].snapshot_forming(),
        }
        for fn in list(self._tick_listeners):
            try:
                fn(event)
            except Exception as exc:
                self.store.audit("tick_listener_error", {
                    "symbol": event.get("symbol"), "error": type(exc).__name__
                })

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
        self.last_rx[symbol] = received_at_ms
        self.volume_diagnostics[symbol].observe(
            int(micro["time_ms"]),
            micro.get("volume") if micro.get("volume_present", True) else None,
            int(received_at_ms)
        )
        closed = self.builders[symbol].update(micro, received_at_ms)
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
        age_ms = None if last is None else int(time.time() * 1000) - int(last)
        fresh = age_ms is not None and 0 <= age_ms < 15_000
        frames = self._frames(symbol, "1m")
        continuous = has_contiguous_tail(frames, "1m", 30)
        latest_close_at_ms = frames[-1].open_time_ms + INTERVAL_MS["1m"] if frames else None
        candle_age_ms = None if latest_close_at_ms is None else int(time.time() * 1000) - latest_close_at_ms
        current_candle = candle_age_ms is not None and -5_000 <= candle_age_ms <= 120_000
        live_provenance = bool(frames) and frames[-1].source == "LIVE_WS"
        fresh = fresh and continuous and current_candle and live_provenance
        connected = self.status == "CONECTADO" and fresh
        builder = getattr(self, "builders", {}).get(symbol)
        gaps = len(builder.gaps[-30:]) if builder is not None else 0
        score = 1.0
        if self.status != "CONECTADO":
            score -= 0.45
        if not fresh:
            score -= 0.25
        if not continuous:
            score -= 0.30
        score -= min(0.3, gaps * 0.02)
        return max(0.0, score), connected

    def _on_closed_m1(self, candle: Candle) -> None:
        # Liquidações, previsões e módulo experimental são etapas independentes:
        # uma falha não pode impedir as demais nem a análise do candle.
        _run_candle_stage(
            self.store, "resolve_due_decisions", candle,
            lambda: resolve_due_decisions(self.store, candle),
        )
        _run_candle_stage(
            self.store, "settle_paper", candle,
            lambda: self._settle_due(candle),
        )
        _run_candle_stage(
            self.store, "touch_experimental", candle,
            lambda: self._touch_experimental(candle),
        )
        decision = {"signal": "AGUARDAR", "approved": False}
        fresh = False

        def analyze_closed_candle():
            nonlocal decision, fresh
            _quality_now, fresh = self._quality(candle.symbol)
            spec = (self.artifact.get("assets") or {}).get(candle.symbol) or {}
            interval = spec.get("timeframe") or "5m"
            bar = INTERVAL_MS.get(interval)
            aligned = bar is not None and (candle.open_time_ms + INTERVAL_MS["1m"]) % bar == 0
            if aligned:
                frames = self._frames(candle.symbol, interval)
                expected_close_at_ms = candle.open_time_ms + INTERVAL_MS["1m"]
                received_lag_ms = candle.received_at_ms - expected_close_at_ms
                feed_event_is_fresh = -5_000 <= received_lag_ms <= 120_000
                frames_are_current = bool(frames) and frames[-1].open_time_ms + bar == expected_close_at_ms
                frames_are_contiguous = has_contiguous_tail(frames, interval, 30)
                if len(frames) >= 30 and frames_are_current and frames_are_contiguous and feed_event_is_fresh and fresh:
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

        _run_candle_stage(
            self.store, "market_analysis", candle, analyze_closed_candle,
        )
        _run_candle_stage(
            self.store, "auto_consider", candle,
            lambda: self._auto_consider(candle, decision, fresh),
        )

    def refresh_market_closed_if_stale(self, ttl_s: float = 30.0, force: bool = False) -> set[str]:
        """Atualiza metadados marketClosed da XGlobal (/symbols?slot=mybroker-8) com TTL curto."""
        now_m = time.monotonic()
        if not force and self._symbols_meta_ts and (now_m - self._symbols_meta_ts) < ttl_s:
            return self.market_closed_symbols
        if os.environ.get("TITAN_CONNECT", "1") != "1":
            self._symbols_meta_ts = now_m
            return self.market_closed_symbols
        import httpx

        async def _fetch():
            async with httpx.AsyncClient(headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}) as client:
                return await fetch_symbols_metadata(client)

        try:
            meta = asyncio.run(_fetch())
        except RuntimeError:
            # Já existe event loop na thread atual; agenda sem bloquear
            return self.market_closed_symbols
        except Exception as exc:
            self.store.audit("symbols_meta_error", {"error": type(exc).__name__})
            return self.market_closed_symbols
        self._apply_symbols_meta(meta)
        return self.market_closed_symbols

    async def refresh_market_closed_async(self, force: bool = False, ttl_s: float = 30.0) -> set[str]:
        now_m = time.monotonic()
        if not force and self._symbols_meta_ts and (now_m - self._symbols_meta_ts) < ttl_s:
            return self.market_closed_symbols
        if os.environ.get("TITAN_CONNECT", "1") != "1":
            self._symbols_meta_ts = now_m
            return self.market_closed_symbols
        import httpx

        try:
            async with httpx.AsyncClient(headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}) as client:
                meta = await fetch_symbols_metadata(client)
            self._apply_symbols_meta(meta)
        except Exception as exc:
            self.store.audit("symbols_meta_error", {"error": type(exc).__name__})
        return self.market_closed_symbols

    def _apply_symbols_meta(self, meta: dict[str, dict]) -> None:
        self._symbols_meta = dict(meta)
        self._symbols_meta_ts = time.monotonic()
        self.market_closed_symbols = {
            sym for sym, info in meta.items() if bool(info.get("marketClosed"))
        }

    def _auto_consider(self, candle: Candle, decision: dict, fresh: bool) -> None:
        # Observações sombra usam somente candle M1 fechado e íntegro no horário nominal.
        if candle.interval == "1m" and candle.complete and candle.integrity_ok:
            try:
                settle_due_filter_observations(
                    self.store,
                    symbol=candle.symbol,
                    now_ms=int(candle.open_time_ms) + INTERVAL_MS["1m"],
                )
            except Exception as exc:
                self.store.audit("filter_monitor_settlement_error", {
                    "symbol": candle.symbol, "error": type(exc).__name__
                })
        # Com OPERAR desligado (OFF): banca e P&L permanecem 100% congelados
        if not self.auto.store.auto_enabled():
            return
        # Liquida operações paper abertas vencidas, mas NUNCA abre entradas por fora do scanner/protocolo
        self.auto._settle_due(candle.symbol, candle, "1m")
        try:
            self.scanner.scan(self, candle.received_at_ms, force=True)
        except Exception as exc:
            self.store.audit("scanner_closed_candle_error", {
                "symbol": candle.symbol, "error": type(exc).__name__
            })
            return

    def _touch_experimental(self, candle: Candle) -> None:
        self.experimental.settle_due_candle(candle)
        # O horário de referência é o fechamento nominal da vela M1, não o recebimento.
        candle_close_at_ms = int(candle.open_time_ms) + INTERVAL_MS["1m"]
        bar = INTERVAL_MS.get(self.interval, INTERVAL_MS["1m"])
        if candle_close_at_ms % bar != 0:
            return
        _quality, feed_fresh = self._quality(candle.symbol)
        if not feed_fresh:
            return
        frames = self._frames(candle.symbol, self.interval)
        if not has_contiguous_tail(frames, self.interval, min(30, len(frames))) or len(frames) < 30:
            return
        panel = {row["symbol"]: row for row in self.probability_panel(self.interval)["rows"]}
        row = panel.get(candle.symbol) or {}
        if row.get("suggestion") not in ("COMPRA", "VENDA"):
            return
        payout = self.store.account().get("hypothetical_payout")
        self.experimental.try_open(
            symbol=candle.symbol,
            direction=row["suggestion"],
            now_ms=candle_close_at_ms,
            horizon=int(row.get("horizon") or 1),
            entry_close=candle.close,
            interval=self.interval,
            payout_profit_fraction=payout,
        )

    def _settle_due(self, candle: Candle) -> None:
        """Liquida PAPER somente no candle M1 íntegro cujo fechamento é o vencimento exato."""
        if candle.interval != "1m" or not candle.complete or not candle.integrity_ok:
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
            entry_close_at_ms = (recorded_opened_at_ms // INTERVAL_MS["1m"]) * INTERVAL_MS["1m"]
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
            try:
                self.paper.settle(trade, candle.close, due_at_ms, session_day(candle.open_time_ms))
            except Exception as exc:
                _audit_candle_stage_error(
                    self.store, "paper_trade_settlement", candle, exc,
                    trade_id=trade.get("id"), decision_id=trade.get("decision_id"),
                )
            if trade.get("decision_id"):
                outcome = "empate" if candle.close == float(trade["entry_close"]) else (
                    "alta" if candle.close > float(trade["entry_close"]) else "baixa"
                )
                try:
                    self.store.resolve_decision(int(trade["decision_id"]), outcome, candle.close, due_at_ms)
                except Exception as exc:
                    _audit_candle_stage_error(
                        self.store, "paper_decision_resolution", candle, exc,
                        decision_id=int(trade["decision_id"]),
                    )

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
        self.store.audit("llm_votes", {"symbol": symbol, "votes": [ollama, gemini]})

    async def backfill(self) -> None:
        import httpx

        now = int(time.time() * 1000)
        start = now - 12 * 3_600_000
        async with httpx.AsyncClient(headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"}) as client:
            for symbol in ASSETS:
                try:
                    candles = await fetch_candles(client, symbol, "1m", start, now)
                except Exception as exc:
                    self.store.audit("backfill_error", {"symbol": symbol, "error": type(exc).__name__})
                    continue
                await asyncio.to_thread(self._store_candles, candles)

    def _store_candles(self, candles) -> None:
        for candle in candles:
            self.store.insert_candle(candle)

    def ensure_recent_candles(self, symbol: str, minimum: int = 120) -> int:
        """Garante histórico 1m real da XGlobal sem nunca bloquear a resposta HTTP.

        Se faltar histórico, agenda o backfill REST em segundo plano (single-flight por
        ativo, timeout limitado e cooldown após falha) e devolve na hora o que já está
        gravado. Nunca usa asyncio.run e nunca inventa velas (SYNTHETIC_DATA=PROHIBITED).
        """
        count, _tip = self.store.candle_tip(symbol, "1m")
        if count >= minimum:
            return count
        self.request_candle_backfill(symbol)
        return count

    def request_candle_backfill(self, symbol: str) -> bool:
        """Agenda backfill real em segundo plano. Retorna True se há/foi agendado um."""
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
        import httpx

        ok = False
        try:
            now = int(time.time() * 1000)
            start = now - 8 * 3_600_000
            async with httpx.AsyncClient(
                headers={"User-Agent": "TitanVisionAI/1.0", "Accept": "application/json"},
                timeout=CANDLE_BACKFILL_TIMEOUT_S,
            ) as client:
                candles = await asyncio.wait_for(
                    fetch_candles(client, symbol, "1m", start, now), timeout=CANDLE_BACKFILL_TIMEOUT_S
                )
            await asyncio.to_thread(self._store_candles, candles)
            ok = bool(candles)
        except Exception as exc:
            self.store.audit("backfill_error", {"symbol": symbol, "error": type(exc).__name__})
        finally:
            failed = getattr(self, "_candle_backfill_failed_at", None)
            if failed is None:
                failed = self._candle_backfill_failed_at = {}
            # Cooldown após qualquer tentativa que não completou o histórico evita repetir REST a cada request.
            failed[symbol] = time.monotonic()
            if ok:
                count, _tip = self.store.candle_tip(symbol, "1m")
                if count >= 120:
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
        if not self.auto.store.auto_enabled():
            return
        try:
            self.scanner.scan(self, now_ms)
        except Exception as exc:
            self.store.audit("scanner_scheduled_error", {"error": type(exc).__name__})
            return
        self._score_one_changed_asset()

    def _score_one_changed_asset(self) -> None:
        symbol = None
        try:
            gap = 15 if self.page_open() else 60
            if time.monotonic() - self._last_live_score < gap:
                return
            symbol = ASSETS[self._score_i % len(ASSETS)]
            self._score_i += 1
            tip = self.store.candle_tip(symbol, "1m")
            if tip[0] < 80 or self._scored_tip.get(symbol) == tip:
                return
            self._last_live_score = time.monotonic()
            self._scored_tip[symbol] = tip
            frames = self._frames(symbol, "1m")
            if len(frames) < 80 or not has_contiguous_tail(frames, "1m", 80):
                return
            row = ((self.probabilities.get("assets") or {}).get(symbol) or {}).get("1m") or {}
            p_up = latest_probability(
                np.array([c.open_time_ms for c in frames]),
                np.array([c.open for c in frames]),
                np.array([c.high for c in frames]),
                np.array([c.low for c in frames]),
                np.array([c.close for c in frames]),
                np.array([c.volume for c in frames]),
                row.get("method") or "platt",
            )
            key = (symbol, "1m")
            self._live_p[key] = float(p_up)
            self._live_p_at[key] = int(time.time() * 1000)
            self._prob_cache.clear()
        except Exception as exc:
            try:
                self.store.audit("live_probability_score_error", {
                    "symbol": symbol, "error": type(exc).__name__,
                })
            except Exception:
                logging.getLogger("titan.candle_pipeline").exception(
                    "Falha ao registrar erro de probabilidade ao vivo (%s)", symbol,
                )
            return

    async def scan_forever(self) -> None:
        while not self._stop_scan:
            self.loop_ticks = getattr(self, "loop_ticks", 0) + 1
            try:
                await self.refresh_market_closed_async(ttl_s=30.0)
                if self.auto.store.auto_enabled():
                    await asyncio.to_thread(self._scan_once)
                    await asyncio.sleep(self.scan_cadence_s())
                    continue
            except Exception as exc:
                self.boot_error = repr(exc)
            await asyncio.sleep(min(self.scan_cadence_s(), SCAN_FAST_S))

    async def keep_alive(self) -> None:
        base = os.environ.get("RENDER_EXTERNAL_URL", "").strip().rstrip("/")
        if not base:
            return
        url = base + "/healthz"
        log = logging.getLogger("titan.keepalive")
        import httpx

        while not self._stop_scan:
            try:
                await asyncio.sleep(KEEPALIVE_S)
            except asyncio.CancelledError:
                raise
            if self._stop_scan:
                return
            try:
                async with httpx.AsyncClient(timeout=5.0) as client:
                    await client.get(url)
            except Exception as exc:
                log.info("keep-alive não alcançou o próprio /healthz (%s)", type(exc).__name__)

    async def boot(self) -> None:
        self.boot_started = True
        self._loop = asyncio.get_running_loop()
        feed = None
        ping = asyncio.create_task(self.keep_alive())
        try:
            if os.environ.get("TITAN_CONNECT", "1") == "1":
                feed = asyncio.create_task(self._feed())
            await self.scan_forever()
        except Exception as exc:
            self.boot_error = repr(exc)
            raise
        finally:
            self._stop_scan = True
            pending = [ping]
            if feed is not None:
                pending.append(feed)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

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
            if d.get("approved") and d.get("signal") in ("COMPRA", "VENDA")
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
                rows.append({
                    "symbol": symbol,
                    "interval": interval,
                    "suggestion": "AGUARDAR",
                    "model_suggestion": "AGUARDAR",
                    "live_probability": False,
                    "probability_source": "INDISPONIVEL",
                    "probability_as_of_ms": None,
                    "seal": "NÃO CERTIFICADO — probabilidade estimada, acerto histórico indisponível (n=0)",
                    "p_up": None,
                    "p_down": None,
                    "certified_signal": "AGUARDAR",
                })
                continue
            key = (symbol, interval)
            live = self._live_p.get(key)
            live_at = self._live_p_at.get(key)
            is_live = (
                live is not None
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
            if len(frames) < 30 or not has_contiguous_tail(frames, interval, 30):
                continue
            quality, fresh = self._quality(symbol)
            if not fresh:
                continue
            dec = decide(
                symbol,
                np.array([c.open for c in frames]),
                np.array([c.high for c in frames]),
                np.array([c.low for c in frames]),
                np.array([c.close for c in frames]),
                spec,
                quality,
                allow_unlocked_paper=True,
                market_closed=symbol in (getattr(self, "market_closed_symbols", None) or set()),
            )
            dec["decided_at_ms"] = now_ms
            dec["interval"] = interval
            dec["close_at_decision"] = float(frames[-1].close)
            dec["provenance"] = "LIVE_UNLOCKED_PAPER"
            self.decisions[symbol] = dec
            computed.append(dec)
        if computed:
            computed.sort(key=lambda d: (-(max(float(d["p_up"]), float(d["p_down"]))), -(float(d["confidence"])), d["symbol"]))
            return computed[:limit]
        return stored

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
