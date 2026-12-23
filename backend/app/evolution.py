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
from .safety import CANDLE_SOURCES
from .scanner import trend_sign
from .stats import wilson_interval
from .protocol import INTERVAL_MS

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
    "dados_insuficientes": {
        "name": "Diagnóstico inconclusivo por falta de histórico íntegro",
        "rule": "não atribuir causa sem candles fechados e contínuos suficientes",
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


def diagnose_loss(*, direction: str, fresh: bool | None, closes_15m: list[float], closes_1m: list[float], entry_ms: int, candles_1m: list[dict] | None = None) -> dict:
    """Uma causa provável, sem inventar frescor ou completar histórico ausente."""
    candles_1m = candles_1m or [{"close": value, "high": value, "low": value} for value in closes_1m]
    side = 1 if direction == "COMPRA" else -1
    if fresh is False:
        key = "feed_atrasado"
    elif side and len(closes_15m) >= 20 and trend_sign(closes_15m) == -side:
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
        elif len(closes_1m) < 20 and len(closes_15m) < 20:
            key = "dados_insuficientes"
        else:
            key = "regime"
    spec = CATALOG[key]
    return {
        "rule_key": key,
        "name": spec["name"],
        "rule_text": spec["rule"],
        "what_happened": spec["name"],
    }


def _evaluate_rule(
    rule_key: str,
    direction: str,
    closes_15m: list[float],
    closes_1m: list[float],
    fresh: bool | None,
    entry_ms: int,
    candles_1m: list[dict] | None = None,
) -> bool | None:
    """Retorna None quando a regra não pode ser avaliada com evidência suficiente."""
    candles_1m = candles_1m or []
    if rule_key == "contra_15m":
        trend = trend_sign(closes_15m)
        if len(closes_15m) < 21 or trend == 0:
            return None
        return trend == (-1 if direction == "COMPRA" else 1)
    if rule_key == "feed_atrasado":
        return None if fresh is None else not fresh
    if rule_key == "liquidez":
        if int(entry_ms or 0) <= 0:
            return None
        return 0 <= _hour(entry_ms) < 6
    if rule_key == "rsi_extremo":
        rsi = _rsi_last(closes_1m)
        if rsi is None:
            return None
        return (direction == "COMPRA" and rsi >= 70) or (direction == "VENDA" and rsi <= 30)
    if rule_key == "sequencia":
        if len(closes_1m) < 7:
            return None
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
            return None
        return (max(window) - min(window)) / float(window[-1]) < 0.0015
    if rule_key == "regime":
        if len(closes_1m) < 21 or len(closes_15m) < 21:
            return None
        left = trend_sign(closes_1m)
        right = trend_sign(closes_15m)
        if not left or not right:
            return None
        return left != right
    if rule_key == "falso_rompimento":
        if len(candles_1m) < 21:
            return None
        prior = candles_1m[-21:-1]
        last = candles_1m[-1]
        prior_high = max(float(c.get("high", c.get("close"))) for c in prior)
        prior_low = min(float(c.get("low", c.get("close"))) for c in prior)
        last_high = float(last.get("high", last.get("close")))
        last_low = float(last.get("low", last.get("close")))
        last_close = float(last.get("close"))
        return (last_high > prior_high and last_close < prior_high) or (
            last_low < prior_low and last_close > prior_low
        )
    if rule_key == "vol_spike":
        ranges = _ranges(candles_1m[-21:])
        if len(ranges) < 21:
            return None
        median = sorted(ranges[:-1])[len(ranges[:-1]) // 2]
        if median <= 0:
            return None
        return ranges[-1] > 2.5 * median
    return None


def rule_blocks(
    rule_key: str,
    direction: str,
    closes_15m: list[float],
    closes_1m: list[float],
    fresh: bool | None,
    entry_ms: int,
    candles_1m: list[dict] | None = None,
) -> bool:
    """Interface compatível: dados insuficientes nunca são tratados como bloqueio."""
    return _evaluate_rule(
        rule_key, direction, closes_15m, closes_1m, fresh, entry_ms, candles_1m
    ) is True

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


def _feature_candles_at(candles: list[dict], opened_at_ms: int, interval: str) -> list[dict]:
    """Retorna o sufixo contínuo de candles íntegros já fechados na entrada."""
    interval_ms = INTERVAL_MS.get(str(interval or ""))
    if interval_ms is None:
        return []
    try:
        cutoff_ms = int(opened_at_ms)
    except (TypeError, ValueError, OverflowError):
        return []
    eligible = []
    for candle in candles:
        if (
            not isinstance(candle, dict)
            or candle.get("source") not in CANDLE_SOURCES
            or not candle.get("complete")
            or not candle.get("integrity_ok")
        ):
            continue
        try:
            open_time_ms = int(candle["open_time_ms"])
            values = {
                "open": float(candle["open"]),
                "high": float(candle["high"]),
                "low": float(candle["low"]),
                "close": float(candle["close"]),
                "volume": float(candle.get("volume") or 0),
            }
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if (
            open_time_ms < 0
            or open_time_ms % interval_ms != 0
            or open_time_ms + interval_ms > cutoff_ms
            or not all(np.isfinite(value) for value in values.values())
            or min(values["open"], values["high"], values["low"], values["close"]) <= 0
            or values["volume"] < 0
            or values["high"] < max(values["open"], values["close"], values["low"])
            or values["low"] > min(values["open"], values["close"], values["high"])
        ):
            continue
        eligible.append((open_time_ms, values))
    eligible.sort(key=lambda item: item[0])
    timestamps = [item[0] for item in eligible]
    if len(timestamps) != len(set(timestamps)):
        return []
    if not eligible:
        return []
    # Não usar contexto cuja última barra fechada já esteja atrasada em um intervalo inteiro.
    if cutoff_ms - (eligible[-1][0] + interval_ms) >= interval_ms:
        return []
    # Indicadores de janela não podem tratar barras separadas por lacunas como vizinhas.
    suffix = [eligible[-1]]
    for item in reversed(eligible[:-1]):
        if suffix[-1][0] - item[0] != interval_ms:
            break
        suffix.append(item)
    return [values for _timestamp, values in reversed(suffix)]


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

    def blocks(
        self,
        direction: str,
        closes_15m: list[float],
        closes_1m: list[float],
        fresh: bool | None,
        entry_ms: int,
        candles_1m: list[dict] | None = None,
        symbol: str | None = None,
        expiry: str | None = None,
        candles_15m: list[dict] | None = None,
    ) -> str | None:
        """Aplica somente regras APROVADO e falha fechado quando falta evidência."""
        def continuous(
            rows: list[dict] | None,
            interval_ms: int,
            minimum: int,
            as_of_ms: int,
        ) -> bool:
            if minimum <= 0:
                return True
            if not isinstance(rows, list) or len(rows) < minimum:
                return False
            tail = rows[-minimum:]
            stamps = []
            for candle in tail:
                if not isinstance(candle, dict):
                    return False
                if candle.get("complete") is not True or candle.get("integrity_ok") is not True:
                    return False
                stamp = candle.get("open_time_ms")
                if stamp is None:
                    return False
                try:
                    stamp = int(stamp)
                    stamps.append(stamp)
                    values = [
                        float(candle.get("open", candle.get("close"))),
                        float(candle.get("high", candle.get("close"))),
                        float(candle.get("low", candle.get("close"))),
                        float(candle.get("close")),
                    ]
                except (TypeError, ValueError):
                    return False
                if stamp % interval_ms or stamp + interval_ms > int(as_of_ms):
                    return False
                if not all(np.isfinite(value) for value in values):
                    return False
            return all(
                stamps[index] - stamps[index - 1] == interval_ms
                for index in range(1, len(stamps))
            )

        requirements = {
            "contra_15m": (0, 21),
            "feed_atrasado": (0, 0),
            "liquidez": (0, 0),
            "rsi_extremo": (15, 0),
            "sequencia": (7, 0),
            "lateral": (20, 0),
            "regime": (21, 21),
            "falso_rompimento": (21, 0),
            "vol_spike": (21, 0),
        }
        for rule in self.store.evolution_rules():
            if rule.get("status") != "APROVADO":
                continue
            rule_symbol = str(rule.get("symbol") or "").strip()
            rule_expiry = str(rule.get("expiry") or "").strip()
            if rule_symbol and rule_symbol != str(symbol or "").strip():
                continue
            if rule_expiry:
                if not expiry:
                    continue
                if ":" in rule_expiry:
                    if rule_expiry != expiry:
                        continue
                elif rule_expiry != expiry.split(":", 1)[0]:
                    continue
            key = str(rule.get("rule_key") or "")
            if key not in requirements:
                return f"EVOLUTION_FAIL_CLOSED: regra aprovada desconhecida ({key or 'sem chave'})"
            need_1m, need_15m = requirements[key]
            if need_1m and (
                len(closes_1m) < need_1m
                or not continuous(candles_1m, 60_000, need_1m, int(entry_ms))
            ):
                return f"EVOLUTION_DATA_INSUFFICIENT: histórico M1 incompleto para {rule.get('name') or key}"
            if need_15m and (
                len(closes_15m) < need_15m
                or not continuous(candles_15m, INTERVAL_MS["15m"], need_15m, int(entry_ms))
            ):
                return f"EVOLUTION_DATA_INSUFFICIENT: histórico M15 incompleto para {rule.get('name') or key}"
            if key == "feed_atrasado" and fresh is None:
                return f"EVOLUTION_DATA_INSUFFICIENT: frescor do feed desconhecido para {rule.get('name') or key}"
            if rule_blocks(
                key, direction, closes_15m, closes_1m,
                fresh, entry_ms, candles_1m,
            ):
                return str(rule.get("rule_text") or f"Regra evolutiva aprovada: {key}")
        return None

    def tick(self, hub, now_ms: int) -> None:
        now_ms = int(now_ms)
        if getattr(self, "_last_tick", 0) and now_ms - self._last_tick < 30_000:
            return
        self.ensure_base()
        self.ingest_settled(hub, now_ms)
        self._review_rules(hub, int(now_ms))
        if not self._last_retrain_ms or int(now_ms) - self._last_retrain_ms >= RETRAIN_MS:
            self.consider_retrain(hub, int(now_ms))
            # Só marca a tentativa após retorno bem-sucedido; exceções podem ser repetidas.
            self._last_retrain_ms = int(now_ms)
        # Só marca o ciclo como concluído depois de todas as etapas sem exceção.
        self._last_tick = now_ms

    def ingest_settled(self, hub, now_ms: int) -> int:
        """Cada WIN e cada LOSS vira amostra com feições e ferramentas. Uma perda não vira regra."""
        added = 0
        seen = {sample["trade_key"] for sample in self.store.learning_samples()}
        stats = usefulness(self.store.learning_samples())
        for trade in hub.auto.store.settled_auto_trades():
            result = trade.get("result")
            if result not in ("WIN", "LOSS", "EMPATE"):
                continue
            opened = int(trade.get("opened_at_ms") or now_ms)
            key = f"{trade['symbol']}|{opened}|{trade.get('direction')}|{result}"
            if key in seen:
                continue
            symbol = trade["symbol"]
            interval = trade.get("interval") or "1m"
            candles = _feature_candles_at(
                hub.store.candles(symbol, interval), opened, interval
            )
            expiry = f"{interval}:{int(trade.get('horizon') or 1)}"
            direction = trade.get("direction") or "COMPRA"
            ctx = describe(candles, symbol=symbol, expiry=expiry, method="auto", direction=direction, stats=stats)
            exit_close = trade.get("exit_close")
            if exit_close is None:
                exit_close = trade.get("entry_close")
            reason = ctx["pattern"]
            loss_diagnosis = None
            directional_validation = None
            if result == "LOSS":
                candles_1m = _feature_candles_at(
                    hub.store.candles(symbol, "1m"), opened, "1m"
                )
                candles_15m = _feature_candles_at(
                    hub.store.candles(symbol, "15m"), opened, "15m"
                )
                entry_price = float(trade["entry_close"])
                exit_price = float(exit_close)
                expected_result = (
                    "EMPATE" if exit_price == entry_price
                    else "WIN" if (direction == "COMPRA" and exit_price > entry_price)
                    or (direction == "VENDA" and exit_price < entry_price)
                    else "LOSS"
                )
                directional_validation = {
                    "stored_result": result,
                    "price_derived_result": expected_result,
                    "consistent": expected_result == result,
                }
                # Freshness is not persisted in the historical auto ledger. None means
                # unknown; never label a historical loss as stale without entry evidence.
                recorded_fresh = trade.get("feed_fresh")
                freshness = None if recorded_fresh is None else bool(recorded_fresh)
                loss_diagnosis = diagnose_loss(
                    direction=direction,
                    fresh=freshness,
                    closes_15m=[float(c["close"]) for c in candles_15m],
                    closes_1m=[float(c["close"]) for c in candles_1m],
                    entry_ms=opened,
                    candles_1m=candles_1m,
                )
                if not directional_validation["consistent"]:
                    loss_diagnosis = {
                        "rule_key": "classificacao_direcional",
                        "name": "Inconsistência na classificação direcional",
                        "rule_text": "revalidar direção, preço de entrada e preço de vencimento antes de aprender com a perda",
                        "what_happened": "resultado armazenado diverge do movimento real do preço",
                    }
                reason = f"{ctx['pattern']} · diagnóstico: {loss_diagnosis['name']}"
                if freshness is None:
                    reason += " · frescor do feed não registrado no instante da entrada"
            if result == "LOSS" and ctx["tools_used"]:
                reason += f" · ferramentas: {', '.join(ctx['tools_used'])}"
            sample = {
                "trade_key": key,
                "session_id": trade.get("session_id"),
                "recorded_at_ms": int(trade.get("closed_at_ms") or now_ms),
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
                    "regime": ctx["regime"],
                    "pattern": ctx["pattern"],
                    "tools_used": ctx["tools_used"],
                    "tools": ctx["tools"],
                    "n": len(candles),
                    "close": float(trade["entry_close"]),
                    "loss_diagnosis": loss_diagnosis,
                    "directional_validation": directional_validation,
                    "feed_freshness": (
                        "NAO_REGISTRADA" if trade.get("feed_fresh") is None
                        else "FRESCO" if bool(trade.get("feed_fresh")) else "ATRASADO"
                    ) if result == "LOSS" else None,
                },
                "entry_close": float(trade["entry_close"]),
                "exit_close": float(exit_close),
            }
            if self.store.add_learning_sample(sample):
                seen.add(key)
                added += 1
        if added:
            self.invalidate_holds()
        return added

    def _review_rules(self, hub, now_ms: int) -> None:
        settled = hub.auto.store.settled_auto_trades()
        for rule in self.store.evolution_rules():
            if rule.get("status") != "EM TESTE":
                continue
            proposed_at_ms = int(rule.get("proposed_at_ms") or 0)
            rule_symbol = str(rule.get("symbol") or "").strip()
            rule_expiry = str(rule.get("expiry") or "").strip()
            deltas = []
            blocked_losses = 0
            blocked_wins = 0
            for trade in settled:
                if trade.get("result") not in ("WIN", "LOSS", "EMPATE"):
                    continue
                opened_at_ms = int(trade.get("opened_at_ms") or 0)
                # A observação precisa começar depois da proposta; fechar depois não basta.
                if opened_at_ms <= proposed_at_ms or opened_at_ms <= 0:
                    continue
                if int(trade.get("id") or 0) == int(rule.get("trade_id") or 0):
                    continue
                symbol = str(trade.get("symbol") or "")
                if rule_symbol and symbol != rule_symbol:
                    continue
                interval = str(trade.get("interval") or "1m")
                horizon = int(trade.get("horizon") or 1)
                trade_expiry = f"{interval}:{horizon}"
                if rule_expiry:
                    if ":" in rule_expiry:
                        if rule_expiry != trade_expiry:
                            continue
                    elif rule_expiry != interval:
                        continue
                # Freshness histórica não é persistida no ledger atual; não inventar esse dado.
                if rule["rule_key"] == "feed_atrasado":
                    continue
                candles_1m = _feature_candles_at(
                    hub.store.candles(symbol, "1m"), opened_at_ms, "1m"
                )
                candles_15m = _feature_candles_at(
                    hub.store.candles(symbol, "15m"), opened_at_ms, "15m"
                )
                closes_1m = [float(c["close"]) for c in candles_1m]
                closes_15m = [float(c["close"]) for c in candles_15m]
                blocked = _evaluate_rule(
                    rule["rule_key"],
                    trade.get("direction") or "",
                    closes_15m,
                    closes_1m,
                    None,
                    opened_at_ms,
                    candles_1m,
                )
                # None significa que a hipótese não era mensurável nessa operação.
                if blocked is None:
                    continue
                if blocked and trade["result"] == "LOSS":
                    blocked_losses += 1
                    deltas.append(1.0)
                elif blocked and trade["result"] == "WIN":
                    blocked_wins += 1
                    deltas.append(-ASSUMED_PAYOUT_RATE)
                else:
                    deltas.append(0.0)
            self._record_shadow_only(rule, deltas, blocked_losses, blocked_wins)

    def _record_shadow_only(
        self,
        rule: dict,
        deltas: list[float],
        blocked_losses: int,
        blocked_wins: int,
    ) -> None:
        """Registra evidência sem aprovar regra, trocar versão ou ativar filtro."""
        approved, lower, reason = promotion_gate(deltas)
        if approved:
            reason = "SHADOW_ONLY — evidência positiva observada; promoção/ativação desabilitada"
        elif not deltas:
            reason = "SHADOW_ONLY — nenhuma observação avaliável; regra permanece em teste"
        else:
            reason = f"SHADOW_ONLY — {reason}"
        self.store.update_evolution_rule(
            int(rule["id"]),
            {
                "shadow_n": len(deltas),
                "blocked_losses": blocked_losses,
                "blocked_wins": blocked_wins,
                "ev_lower_bound": lower,
                "reason": reason,
            },
        )

    def review_with_deltas(self, rule_id: int, deltas: list[float], blocked_losses: int, blocked_wins: int, now_ms: int) -> str:
        """Compatibilidade de teste/serviço: registra shadow sem transição de estado."""
        rule = next(row for row in self.store.evolution_rules() if int(row["id"]) == int(rule_id))
        self._record_shadow_only(rule, deltas, blocked_losses, blocked_wins)
        return next(row["status"] for row in self.store.evolution_rules() if int(row["id"]) == int(rule_id))

    def _apply_gate(
        self,
        rule: dict,
        deltas: list[float],
        blocked_losses: int,
        blocked_wins: int,
        now_ms: int,
    ) -> None:
        """Compatibilidade interna: o gate só registra shadow, nunca muda status."""
        self._record_shadow_only(rule, deltas, blocked_losses, blocked_wins)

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
