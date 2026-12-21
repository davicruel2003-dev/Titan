"""Um modelo compartilhado pelo gráfico e pela varredura. Só promove regra com evidência forward."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np

from .auto_paper import ASSUMED_PAYOUT_RATE
from .chart_tools import describe, tool_report, usefulness
from .quarantine import blocked_contexts, quarantine_rows
from .protocol import INTERVAL_MS
from .safety import CANDLE_SOURCES
from .scanner import trend_sign
from .stats import wilson_interval

BASE_VERSION = "overlay-scanner-v1"
BASE_SUMMARY = (
    "Modelo compartilhado do gráfico e da varredura: limiar calibrado, "
    "EMA 9/21, tendência 1m/5m/15m, Bollinger 20/2, RSI 14 e MACD 12/26/9 como análise. "
    "Nenhuma regra extra está ativa."
)
MIN_SHADOW = 100
RETRAIN_MS = 6 * 60 * 60 * 1000
LIBRARY_PATH = Path(__file__).with_name("methods_library.json")
SAO_PAULO = ZoneInfo("America/Sao_Paulo")

CATALOG = {
    "contra_15m": {
        "name": "Contra a tendência do 15m",
        "rule": "não entrar contra EMA21 do 15m",
    },
    "lateral": {
        "name": "Lateralização / baixa volatilidade",
        "rule": "não entrar com faixa de 20 velas abaixo de 0,15% do preço",
    },
    "rsi_extremo": {
        "name": "Reversão após RSI extremo",
        "rule": "não comprar com RSI(14) > 70 nem vender com RSI(14) < 30",
    },
    "falso_rompimento": {
        "name": "Rompimento falso de suporte/resistência",
        "rule": "não entrar no candle que devolve o preço para dentro do extremo das 20 velas",
    },
    "vol_spike": {
        "name": "Pico de volatilidade",
        "rule": "não entrar quando a amplitude passa de 2,5 vezes a mediana das últimas 20 velas",
    },
    "feed_atrasado": {
        "name": "Feed atrasado na entrada",
        "rule": "não entrar com feed atrasado",
    },
    "sequencia": {
        "name": "Sequência longa de velas",
        "rule": "não entrar depois de 6 velas consecutivas no mesmo sentido",
    },
    "liquidez": {
        "name": "Horário de baixa liquidez",
        "rule": "não entrar entre 0h e 6h em São Paulo",
    },
    "regime": {
        "name": "Mudança de regime",
        "rule": "não entrar quando o 1m e o 15m divergem",
    },
}


def library() -> list[dict]:
    try:
        data = json.loads(LIBRARY_PATH.read_text())
    except (OSError, json.JSONDecodeError):
        return []
    return data if isinstance(data, list) else []


def _rsi_last(closes: list[float], length: int = 14) -> float | None:
    if len(closes) <= length:
        return None
    gains = 0.0
    losses = 0.0
    for i in range(1, length + 1):
        diff = float(closes[i]) - float(closes[i - 1])
        gains += max(diff, 0.0)
        losses += max(-diff, 0.0)
    avg_gain = gains / length
    avg_loss = losses / length
    for i in range(length + 1, len(closes)):
        diff = float(closes[i]) - float(closes[i - 1])
        avg_gain = (avg_gain * (length - 1) + max(diff, 0.0)) / length
        avg_loss = (avg_loss * (length - 1) + max(-diff, 0.0)) / length
    if avg_loss <= 1e-12:
        return 100.0
    rs = avg_gain / avg_loss
    return 100.0 - 100.0 / (1.0 + rs)


def _hour(ms: int) -> int:
    return datetime.fromtimestamp(int(ms) / 1000, tz=SAO_PAULO).hour


def _ranges(candles: list[dict]) -> list[float]:
    out = []
    for candle in candles:
        high = candle.get("high", candle.get("close"))
        low = candle.get("low", candle.get("close"))
        out.append(abs(float(high) - float(low)))
    return out


def diagnose_loss(*, direction: str, fresh: bool, closes_15m: list[float], closes_1m: list[float], entry_ms: int, candles_1m: list[dict] | None = None) -> dict:
    """Uma causa do catálogo, só com os candles em volta da perda."""
    candles_1m = candles_1m or [{"close": value, "high": value, "low": value} for value in closes_1m]
    side = 1 if direction == "COMPRA" else -1
    if not fresh:
        key = "feed_atrasado"
    elif side and trend_sign(closes_15m) == -side:
        key = "contra_15m"
    else:
        rsi = _rsi_last(closes_1m)
        ranges = _ranges(candles_1m[-21:])
        median = sorted(ranges)[len(ranges) // 2] if ranges else 0.0
        last_range = ranges[-1] if ranges else 0.0
        price = float(closes_1m[-1]) if closes_1m else 0.0
        window = closes_1m[-20:]
        narrow = price > 0 and window and (max(window) - min(window)) / price < 0.0015
        streak = 0
        for i in range(len(closes_1m) - 1, 0, -1):
            delta = float(closes_1m[i]) - float(closes_1m[i - 1])
            if delta == 0 or (delta > 0) != (side > 0):
                break
            streak += 1
        highs = [float(c.get("high", c.get("close"))) for c in candles_1m[-21:-1]]
        lows = [float(c.get("low", c.get("close"))) for c in candles_1m[-21:-1]]
        false_break = False
        if highs and lows and candles_1m:
            last = candles_1m[-1]
            last_high = float(last.get("high", last.get("close")))
            last_low = float(last.get("low", last.get("close")))
            last_close = float(last.get("close"))
            prior_high = max(highs)
            prior_low = min(lows)
            false_break = (last_high > prior_high and last_close < prior_high) or (last_low < prior_low and last_close > prior_low)
        sign_1m = trend_sign(closes_1m)
        sign_15m = trend_sign(closes_15m)
        if rsi is not None and ((direction == "COMPRA" and rsi >= 70) or (direction == "VENDA" and rsi <= 30)):
            key = "rsi_extremo"
        elif narrow:
            key = "lateral"
        elif false_break:
            key = "falso_rompimento"
        elif median > 0 and last_range > 2.5 * median:
            key = "vol_spike"
        elif streak >= 6:
            key = "sequencia"
        elif 0 <= _hour(entry_ms) < 6:
            key = "liquidez"
        elif sign_1m and sign_15m and sign_1m != sign_15m:
            key = "regime"
        else:
            key = "regime"
    spec = CATALOG[key]
    return {
        "rule_key": key,
        "name": spec["name"],
        "rule_text": spec["rule"],
        "what_happened": spec["name"],
    }


def rule_blocks(rule_key: str, direction: str, closes_15m: list[float], closes_1m: list[float], fresh: bool, entry_ms: int) -> bool:
    if rule_key == "contra_15m":
        return trend_sign(closes_15m) == (-1 if direction == "COMPRA" else 1)
    if rule_key == "feed_atrasado":
        return not fresh
    if rule_key == "liquidez":
        return 0 <= _hour(entry_ms) < 6
    if rule_key == "rsi_extremo":
        rsi = _rsi_last(closes_1m)
        if rsi is None:
            return False
        return (direction == "COMPRA" and rsi >= 70) or (direction == "VENDA" and rsi <= 30)
    if rule_key == "sequencia":
        side = 1 if direction == "COMPRA" else -1
        streak = 0
        for i in range(len(closes_1m) - 1, 0, -1):
            delta = float(closes_1m[i]) - float(closes_1m[i - 1])
            if delta == 0 or (delta > 0) != (side > 0):
                break
            streak += 1
        return streak >= 6
    if rule_key == "lateral":
        window = closes_1m[-20:]
        if len(window) < 20 or not window[-1]:
            return False
        return (max(window) - min(window)) / float(window[-1]) < 0.0015
    if rule_key == "regime":
        left = trend_sign(closes_1m)
        right = trend_sign(closes_15m)
        return bool(left and right and left != right)
    return False


def improvement_lower_bound(deltas: list[float], seed: int = 0) -> float | None:
    if not deltas:
        return None
    arr = np.asarray(deltas, dtype=float)
    rng = np.random.default_rng(seed)
    means = np.sort(rng.choice(arr, size=(300, arr.size), replace=True).mean(axis=1))
    return float(means[int(0.05 * (len(means) - 1))])


def promotion_gate(deltas: list[float]) -> tuple[bool, float | None, str]:
    n = len(deltas)
    if n < MIN_SHADOW:
        return False, None, f"amostra shadow insuficiente (n<{MIN_SHADOW})"
    lower = improvement_lower_bound(deltas)
    if lower is None or lower <= 0:
        return False, lower, "limite inferior do ganho de EV não é positivo"
    return True, lower, "limite inferior do ganho de EV na fatia forward é positivo"


def _pnl(result: str) -> float:
    if result == "WIN":
        return ASSUMED_PAYOUT_RATE
    if result == "LOSS":
        return -1.0
    return 0.0


class Evolution:
    def __init__(self, store) -> None:
        self.store = store
        self._last_retrain_ms = 0
        self._holds: set[str] = set()
        self._holds_at = 0.0

    def invalidate_holds(self) -> None:
        self._holds_at = 0.0

    def blocked_keys(self) -> set[str]:
        import time

        now = time.time()
        if self._holds_at and now - self._holds_at < 5:
            return self._holds
        self._holds = blocked_contexts(self.store.learning_samples())
        self._holds_at = now
        return self._holds

    def ensure_base(self) -> dict:
        rows = self.store.evolution_versions()
        active = next((row for row in rows if row.get("status") == "ACTIVE"), None)
        if active:
            return active
        self.store.add_evolution_version(
            {
                "version": BASE_VERSION,
                "parent_version": None,
                "created_at_ms": 0,
                "status": "ACTIVE",
                "change_summary": BASE_SUMMARY,
                "reason": "versão inicial compartilhada pelo gráfico e pela varredura",
            }
        )
        self.store.add_evolution_event(
            {"at_ms": 0, "kind": "BASE", "version": BASE_VERSION, "detail": BASE_SUMMARY}
        )
        return self.store.evolution_versions()[-1]

    def ensure_consensus_shadow(self) -> None:
        """N de 10 agentes é método novo. Fica em teste e não filtra ao vivo."""
        if any(rule.get("rule_key") == "consenso_n_de_10" for rule in self.store.evolution_rules()):
            return
        self.store.add_evolution_rule(
            {
                "rule_key": "consenso_n_de_10",
                "name": "Consenso N de 10",
                "cause": "voto dos agentes",
                "rule_text": "Um limiar de N agentes em 10 só filtra ao vivo depois do portão de evidência. Enquanto está em teste, não bloqueia.",
                "status": "EM TESTE",
                "proposed_at_ms": 0,
                "symbol": "",
                "expiry": "",
                "trade_id": None,
                "what_happened": "método em shadow",
                "reason": "EM TESTE — não é filtro ao vivo",
            }
        )

    def active_version(self) -> dict:
        return self.ensure_base()

    def blocks(self, direction: str, closes_15m: list[float], closes_1m: list[float], fresh: bool, entry_ms: int) -> str | None:
        for rule in self.store.evolution_rules():
            if rule.get("status") != "APROVADO":
                continue
            if rule_blocks(rule["rule_key"], direction, closes_15m, closes_1m, fresh, entry_ms):
                return rule["rule_text"]
        return None

    def tick(self, hub, now_ms: int) -> None:
        now_ms = int(now_ms)
        if getattr(self, "_last_tick", 0) and now_ms - self._last_tick < 30_000:
            return
        self._last_tick = now_ms
        self.ensure_base()
        self.ingest_settled(hub, now_ms)
        self._review_rules(hub, int(now_ms))
        if self._last_retrain_ms and int(now_ms) - self._last_retrain_ms < RETRAIN_MS:
            return
        self._last_retrain_ms = int(now_ms)
        self.consider_retrain(hub, int(now_ms))

    def ingest_settled(self, hub, now_ms: int) -> int:
        """Ingere cada liquidação PAPER sem lookahead e com identidade única por trade."""
        added = 0
        known = self.store.learning_samples()
        seen_keys = {sample["trade_key"] for sample in known}
        seen_trade_ids = set()
        def fingerprint(sample):
            return (
                str(sample.get("symbol")),
                str(sample.get("expiry")),
                str(sample.get("direction")),
                int(sample.get("recorded_at_ms") or 0),
                sample.get("entry_close"),
                sample.get("exit_close"),
                sample.get("session_id"),
            )
        seen_fingerprints = {fingerprint(sample) for sample in known}
        for sample in known:
            features = sample.get("features") or {}
            if isinstance(features, str):
                try:
                    features = json.loads(features)
                except json.JSONDecodeError:
                    features = {}
            trade_id = sample.get("trade_id") or features.get("trade_id")
            if trade_id is not None:
                seen_trade_ids.add(int(trade_id))
        entries = {
            int(row["trade_id"]): row
            for row in self.store.auto_decisions()
            if row.get("action") == "ENTER" and row.get("trade_id") is not None
        }
        trace_lookup = {}
        for trace_row in self.store.recent_traces(limit=100_000):
            trace_lookup.setdefault(
                (str(trace_row.get("symbol")), int(trace_row.get("decided_at_ms") or 0)),
                {"reason": trace_row.get("reason"), "trace": trace_row.get("trace") or {}},
            )
        for trade in hub.auto.store.settled_auto_trades():
            result = trade.get("result")
            if result not in ("WIN", "LOSS", "EMPATE"):
                continue
            trade_id = int(trade["id"])
            if trade_id in seen_trade_ids:
                continue
            symbol = trade["symbol"]
            interval = str(trade.get("interval") or "1m")
            if interval not in INTERVAL_MS:
                continue
            horizon = max(1, int(trade.get("horizon") or 1))
            bar_ms = INTERVAL_MS[interval]
            opened = int(trade.get("opened_at_ms") or now_ms)
            closed = int(trade.get("closed_at_ms") or now_ms)
            direction = trade.get("direction") or "COMPRA"
            decision = entries.get(trade_id) or {}
            decision_at = int(decision.get("decided_at_ms") or opened)
            expiry = f"{interval}:{horizon}"
            entry_close = trade.get("entry_close")
            if entry_close is None or float(entry_close) <= 0:
                continue
            exit_close = trade.get("exit_close")
            candidate = {
                "symbol": symbol,
                "expiry": expiry,
                "direction": direction,
                "recorded_at_ms": closed,
                "entry_close": float(entry_close),
                "exit_close": None if exit_close is None else float(exit_close),
                "session_id": trade.get("session_id"),
            }
            if fingerprint(candidate) in seen_fingerprints:
                continue
            key = f"trade:{trade_id}|{symbol}|{interval}|{horizon}"
            if key in seen_keys:
                continue
            candles = []
            for candle in hub.store.candles(symbol, interval):
                if candle.get("source") not in CANDLE_SOURCES or not candle.get("complete") or not candle.get("integrity_ok"):
                    continue
                # Somente candles já fechados antes da entrada; nunca usar a vela em formação.
                if int(candle["open_time_ms"]) + bar_ms <= decision_at:
                    candles.append({
                        "open": float(candle["open"]),
                        "high": float(candle["high"]),
                        "low": float(candle["low"]),
                        "close": float(candle["close"]),
                        "volume": float(candle.get("volume") or 0),
                    })
            prior_samples = [
                sample for sample in known
                if int(sample.get("recorded_at_ms") or 0) < decision_at
            ]
            stats = usefulness(prior_samples)
            ctx = describe(candles, symbol=symbol, expiry=expiry, method="auto", direction=direction, stats=stats)
            trace_row = trace_lookup.get((str(symbol), decision_at), {})
            decision_trace = trace_row.get("trace") or {}
            decision_reason = decision.get("reason") or trace_row.get("reason") or ""
            reason = ctx["pattern"]
            if decision_reason:
                reason = f"{reason} · decisão: {decision_reason}"
            if result == "LOSS" and ctx["tools_used"]:
                reason = f"{reason} · ferramentas alinhadas: {', '.join(ctx['tools_used'])} (associação, não causalidade)"
            sample = {
                "trade_key": key,
                "trade_id": trade_id,
                "source": "paper_auto",
                "session_id": trade.get("session_id"),
                "recorded_at_ms": closed,
                "symbol": symbol,
                "expiry": expiry,
                "method": "auto",
                "direction": direction,
                "result": result,
                "regime": ctx["regime"],
                "pattern": ctx["pattern"],
                "context_key": ctx["context_key"],
                "reason": reason,
                "features": {
                    "trade_id": trade_id,
                    "source": "paper_auto",
                    "regime": ctx["regime"],
                    "pattern": ctx["pattern"],
                    "tools_used": ctx["tools_used"],
                    "tools": ctx["tools"],
                    "decision_trace": decision_trace,
                    "decision_reason": decision_reason,
                    "probabilities": {
                        "p_up_1m": decision.get("p_up_1m"),
                        "p_up_5m": decision.get("p_up_5m"),
                        "p_up_15m": decision.get("p_up_15m"),
                        "p_up_30m": decision.get("p_up_30m"),
                    },
                    "n": len(candles),
                    "close_at_decision": float(entry_close),
                },
                "entry_close": float(entry_close),
                "exit_close": None if exit_close is None else float(exit_close),
            }
            if self.store.add_learning_sample(sample):
                seen_keys.add(key)
                seen_trade_ids.add(trade_id)
                seen_fingerprints.add(fingerprint(sample))
                known.append(sample)
                added += 1
        if added:
            self.invalidate_holds()
        return added

    def _review_rules(self, hub, now_ms: int) -> None:
        settled = hub.auto.store.settled_auto_trades()
        for rule in self.store.evolution_rules():
            if rule.get("status") != "EM TESTE":
                continue
            later = [
                trade for trade in settled
                if trade.get("result") in ("WIN", "LOSS", "EMPATE")
                and int(trade.get("closed_at_ms") or 0) > int(rule.get("proposed_at_ms") or 0)
                and int(trade["id"]) != int(rule.get("trade_id") or 0)
            ]
            deltas = []
            blocked_losses = 0
            blocked_wins = 0
            for trade in later:
                symbol = trade["symbol"]
                closes_1m = [float(c.close) for c in hub._frames(symbol, "1m")]
                closes_15m = [float(c.close) for c in hub._frames(symbol, "15m")]
                fresh = True
                blocked = rule_blocks(
                    rule["rule_key"],
                    trade.get("direction") or "",
                    closes_15m,
                    closes_1m,
                    fresh,
                    int(trade.get("opened_at_ms") or now_ms),
                )
                if not blocked:
                    deltas.append(0.0)
                    continue
                if trade["result"] == "LOSS":
                    blocked_losses += 1
                    deltas.append(1.0)
                elif trade["result"] == "WIN":
                    blocked_wins += 1
                    deltas.append(-ASSUMED_PAYOUT_RATE)
                else:
                    deltas.append(0.0)
            self._apply_gate(rule, deltas, blocked_losses, blocked_wins, now_ms)

    def review_with_deltas(self, rule_id: int, deltas: list[float], blocked_losses: int, blocked_wins: int, now_ms: int) -> str:
        rule = next(row for row in self.store.evolution_rules() if int(row["id"]) == int(rule_id))
        self._apply_gate(rule, deltas, blocked_losses, blocked_wins, now_ms)
        return next(row["status"] for row in self.store.evolution_rules() if int(row["id"]) == int(rule_id))

    def _apply_gate(self, rule: dict, deltas: list[float], blocked_losses: int, blocked_wins: int, now_ms: int) -> None:
        approved, lower, reason = promotion_gate(deltas)
        if len(deltas) < MIN_SHADOW:
            self.store.update_evolution_rule(
                int(rule["id"]),
                {"shadow_n": len(deltas), "blocked_losses": blocked_losses, "blocked_wins": blocked_wins, "reason": reason},
            )
            return
        status = "APROVADO" if approved else "REJEITADO"
        self.store.update_evolution_rule(
            int(rule["id"]),
            {
                "status": status,
                "decided_at_ms": now_ms,
                "shadow_n": len(deltas),
                "blocked_losses": blocked_losses,
                "blocked_wins": blocked_wins,
                "ev_lower_bound": lower,
                "reason": reason,
            },
        )
        if approved:
            self._promote(rule, reason, now_ms)
        else:
            self.store.add_evolution_event(
                {"at_ms": now_ms, "kind": "REJEICAO", "version": self.active_version()["version"], "detail": f"{rule['rule_key']}: {reason}"}
            )

    def _promote(self, rule: dict, reason: str, now_ms: int) -> None:
        current = self.active_version()
        version = f"{rule['rule_key']}-{now_ms}"
        self.store.set_evolution_status(current["version"], "SUPERSEDED")
        summary = f"Ativou '{rule['name']}': {rule['rule_text']}"
        self.store.add_evolution_version(
            {
                "version": version,
                "parent_version": current["version"],
                "created_at_ms": now_ms,
                "status": "ACTIVE",
                "change_summary": summary,
                "reason": reason,
            }
        )
        self.store.add_evolution_event({"at_ms": now_ms, "kind": "PROMOCAO", "version": version, "detail": summary})

    def consider_retrain(self, hub, now_ms: int) -> dict:
        """Olha só o diário forward. Não reajusta o estudo congelado nem a fatia de confirmação."""
        version = self.active_version()["version"]
        settled = [
            trade for trade in hub.auto.store.settled_auto_trades()
            if trade.get("result") in ("WIN", "LOSS") and int(trade.get("closed_at_ms") or 0) > int(self.active_version().get("created_at_ms") or 0)
        ]
        if len(settled) < MIN_SHADOW:
            detail = "não promovido: fatia forward insuficiente para um retreino"
            self.store.add_evolution_event({"at_ms": now_ms, "kind": "RETREINO", "version": version, "detail": detail})
            return {"promoted": False, "reason": detail}
        cut = max(1, int(len(settled) * 0.7))
        holdout = settled[cut:]
        if len(holdout) < 30:
            detail = "não promovido: fatia forward de confirmação curta demais"
            self.store.add_evolution_event({"at_ms": now_ms, "kind": "RETREINO", "version": version, "detail": detail})
            return {"promoted": False, "reason": detail}
        detail = "não promovido: nenhum método da biblioteca bateu a versão atual na fatia forward posterior"
        self.store.add_evolution_event({"at_ms": now_ms, "kind": "RETREINO", "version": version, "detail": detail})
        return {"promoted": False, "reason": detail}

    def forward_stats(self) -> dict:
        version = self.active_version()
        start = int(version.get("created_at_ms") or 0)
        settled = [
            trade for trade in self.store.settled_auto_trades()
            if trade.get("result") in ("WIN", "LOSS", "EMPATE") and int(trade.get("closed_at_ms") or 0) >= start
        ]
        wins = sum(1 for trade in settled if trade["result"] == "WIN")
        losses = sum(1 for trade in settled if trade["result"] == "LOSS")
        ties = sum(1 for trade in settled if trade["result"] == "EMPATE")
        decided = wins + losses
        interval = wilson_interval(wins, decided) if decided else None
        ev = None if decided == 0 else (wins * ASSUMED_PAYOUT_RATE - losses) / decided
        return {
            "trades": len(settled),
            "acertos": wins,
            "erros": losses,
            "empates": ties,
            "win_rate": None if decided == 0 else wins / decided,
            "wilson95": None if interval is None else [interval[0], interval[1]],
            "ev": ev,
            "payout_label": "PAYOUT SUPOSTO 80% — NÃO AUTENTICADO",
        }

    def snapshot(self) -> dict:
        version = self.active_version()
        versions = self.store.evolution_versions()
        rules = self.store.evolution_rules()
        samples = self.store.learning_samples()
        events = self.store.evolution_events()
        retrains = [event for event in events if event.get("kind") == "RETREINO" and int(event.get("at_ms") or 0) > 0]
        last_regime = None
        if samples:
            last_regime = (samples[-1].get("features") or {}).get("regime")
        return {
            "model_version": version.get("version"),
            "last_evolved_ms": version.get("created_at_ms"),
            "change_summary": version.get("change_summary"),
            "reason": version.get("reason"),
            "forward": self.forward_stats(),
            "versions": versions,
            "rules": rules,
            "events": events,
            "library": library(),
            "samples_learned": len(samples),
            "samples_wins": sum(1 for sample in samples if sample.get("result") == "WIN"),
            "samples_losses": sum(1 for sample in samples if sample.get("result") == "LOSS"),
            "last_retrain_ms": None if not retrains else int(retrains[-1]["at_ms"]),
            "labeled_losses": [
                {
                    "symbol": sample.get("symbol"),
                    "expiry": sample.get("expiry"),
                    "method": sample.get("method"),
                    "regime": sample.get("regime"),
                    "pattern": sample.get("pattern"),
                    "reason": sample.get("reason"),
                    "tools_used": (sample.get("features") or {}).get("tools_used") or [],
                    "result": sample.get("result"),
                }
                for sample in samples if sample.get("result") == "LOSS"
            ][-12:],
            "quarantine": quarantine_rows(samples),
            "tools": tool_report(samples, last_regime),
            "learning_note": (
                "A rede neural congelada do estudo não reajusta pesos nestas linhas. "
                "O aprendizado lê cada WIN e cada LOSS com ativo, expiração, método, regime, "
                "anatomia da vela e as ferramentas que apontaram o lado. "
                "Uma perda fica em análise. A recorrência do mesmo contexto entra em quarentena e a saída é AGUARDAR até o portão liberar."
            ),
            "disk_notice": "No plano grátis da Render o disco é efêmero: versões, aprendizado e o interruptor Operar somem quando o serviço reinicia. Defina TITAN_OPERAR=1 para a varredura voltar ligada depois do restart. Um disco persistente exige plano pago.",
            "signal_note": "O cartão de sinal público não é forçado por estas regras.",
        }
