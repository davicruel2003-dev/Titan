"""Motor de análise de LOSS (Seção 4 Ciclo 1 + Seção 5 Ciclo 2 — TITAN VISION AI).

Investiga exclusivamente operações/observações reais registradas no banco.
Nunca fabrica autópsias de operações inexistentes e classifica causas como
HYPOTHESIS quando não há evidência objetiva suficiente para comprovação causal.

Categorias oficiais (Ciclo 2 — 11 causas):
1. entrada_atrasada
2. falso_rompimento
3. reversao
4. mercado_lateral
5. volatilidade_inadequada
6. divergencia_entre_timeframes
7. candle_incompleto
8. problema_de_liquidacao
9. erro_de_classificacao
10. falha_de_dados
11. sinal_sem_vantagem_estatistica
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE
from .stats import wilson_interval

BRT = timezone(timedelta(hours=-3))
MODEL_VERSION_FALLBACK = "titan-live-unspecified"
LATE_SETTLEMENT_THRESHOLD_MS = 5_000
LATE_ENTRY_THRESHOLD_MS = 3_000

LOSS_CATEGORIES: tuple[str, ...] = (
    "entrada_atrasada",
    "falso_rompimento",
    "reversao",
    "mercado_lateral",
    "volatilidade_inadequada",
    "divergencia_entre_timeframes",
    "candle_incompleto",
    "problema_de_liquidacao",
    "erro_de_classificacao",
    "falha_de_dados",
    "sinal_sem_vantagem_estatistica",
)


def _finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return out if math.isfinite(out) else None


def _safe_int(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


def _ms_to_hour_brt(ms: int | None) -> str | None:
    if ms is None:
        return None
    try:
        return datetime.fromtimestamp(ms / 1000.0, tz=BRT).strftime("%H:00 BRT")
    except (OverflowError, OSError, ValueError):
        return None


def classify_loss_causes(obs: dict[str, Any]) -> list[dict[str, str]]:
    """Classifica causas de uma perda real nas 11 categorias oficiais do Ciclo 2.

    Usa `evidence_level="CONFIRMED"` apenas quando há prova objetiva nos campos
    do registro (ex.: atraso medido em ms, preço ausente/NaN, candle incompleto);
    caso contrário classifica como `evidence_level="HYPOTHESIS"`.
    """
    causes: list[dict[str, str]] = []
    seen_cats: set[str] = set()

    def _add(category: str, evidence_level: str, code: str, detail: str) -> None:
        if category not in LOSS_CATEGORIES:
            raise ValueError(f"categoria de perda inválida: {category}")
        if category in seen_cats:
            return
        seen_cats.add(category)
        causes.append({
            "category": category,
            "evidence_level": evidence_level,
            "classification": evidence_level,
            "code": code,
            "detail": detail,
        })

    # 1. falha_de_dados
    entry_close = _finite_float(obs.get("entry_close"))
    exit_close = _finite_float(obs.get("exit_close"))
    feed_source = str(obs.get("candle_source") or obs.get("provenance") or "").strip().upper()
    if entry_close is None or exit_close is None or entry_close <= 0 or exit_close <= 0:
        _add(
            "falha_de_dados",
            "CONFIRMED",
            "MISSING_OR_INVALID_PRICE",
            "Preço de entrada ou saída ausente/inválido no registro da observação",
        )
    elif obs.get("data_gap") is True or (feed_source and feed_source not in ("LIVE_WS", "REST_HISTORICAL")):
        _add(
            "falha_de_dados",
            "CONFIRMED",
            "INVALID_FEED_OR_GAP",
            f"Lacuna ou fonte de dados inadequada ({feed_source or 'gap'})",
        )

    # 2. candle_incompleto
    if obs.get("candle_incomplete") is True or obs.get("candle_closed") is False:
        _add(
            "candle_incompleto",
            "CONFIRMED",
            "INCOMPLETE_CANDLE",
            "Candle ainda aberto/incompleto no momento da decisão ou liquidação",
        )

    # 3. problema_de_liquidacao
    due_ms = _safe_int(obs.get("due_at_ms"))
    settled_ms = _safe_int(obs.get("settled_at_ms"))
    if obs.get("settlement_error"):
        _add(
            "problema_de_liquidacao",
            "CONFIRMED",
            "SETTLEMENT_ERROR",
            f"Erro registrado na liquidação ({obs.get('settlement_error')})",
        )
    elif due_ms is not None and settled_ms is not None and (settled_ms - due_ms) > LATE_SETTLEMENT_THRESHOLD_MS:
        _add(
            "problema_de_liquidacao",
            "CONFIRMED",
            "SETTLEMENT_DELAY",
            f"Liquidação atrasada em {settled_ms - due_ms}ms após o vencimento",
        )
    elif due_ms is not None and settled_ms is not None and settled_ms < due_ms:
        _add(
            "problema_de_liquidacao",
            "CONFIRMED",
            "EARLY_SETTLEMENT_MISMATCH",
            f"Liquidação ocorreu antes do vencimento ({settled_ms - due_ms}ms)",
        )

    # 4. entrada_atrasada
    entry_delay_ms = _safe_int(obs.get("entry_delay_ms"))
    feed_delay_ms = _safe_int(obs.get("feed_delay_ms"))
    delay_val = entry_delay_ms if entry_delay_ms is not None else feed_delay_ms
    if delay_val is not None and delay_val > LATE_ENTRY_THRESHOLD_MS:
        _add(
            "entrada_atrasada",
            "CONFIRMED",
            "LATE_ENTRY_OR_FEED_LAG",
            f"Atraso de entrada/feed medido em {delay_val}ms (> {LATE_ENTRY_THRESHOLD_MS}ms)",
        )

    # 5. falso_rompimento
    if obs.get("false_breakout") is True or obs.get("false_breakout_up") == 1 or obs.get("false_breakout_down") == 1:
        _add(
            "falso_rompimento",
            "HYPOTHESIS",
            "FALSE_BREAKOUT_DETECTED",
            "Sinal ocorreu em rompimento falso (violação de extremo anterior com retorno para dentro da faixa)",
        )

    # 6. mercado_lateral
    regime = str(obs.get("regime_state") or "UNKNOWN").upper()
    trend_eff = _finite_float(obs.get("regime_trend_efficiency"))
    if regime in ("CHOP", "RANGE", "SIDEWAYS", "SIDEWAYS_LOW_VOL", "SIDEWAYS_HIGH_VOL", "NOISE", "VOLATILE_CHOP"):
        _add(
            "mercado_lateral",
            "HYPOTHESIS",
            "SIDEWAYS_REGIME",
            f"Regime lateral ou ruidoso identificado ({regime})",
        )
    elif trend_eff is not None and trend_eff < 0.25:
        _add(
            "mercado_lateral",
            "HYPOTHESIS",
            "LOW_TREND_EFFICIENCY",
            f"Baixa eficiência direcional de mercado ({trend_eff:.3f} < 0.25)",
        )

    # 7. volatilidade_inadequada
    vol_regime = str(obs.get("volatility_regime") or "").upper()
    range_exp = _finite_float(obs.get("range_expansion"))
    if vol_regime in ("EXTREME", "DEAD", "SPIKE", "TOO_LOW", "TOO_HIGH"):
        _add(
            "volatilidade_inadequada",
            "HYPOTHESIS",
            "VOLATILITY_OUT_OF_BOUNDS",
            f"Volatilidade fora da faixa operacional ({vol_regime})",
        )
    elif range_exp is not None and (range_exp > 2.5 or range_exp < 0.35):
        _add(
            "volatilidade_inadequada",
            "HYPOTHESIS",
            "RANGE_EXPANSION_EXTREME",
            f"Expansão/compressão extrema de amplitude (range_expansion={range_exp:.2f})",
        )

    # 8. divergencia_entre_timeframes
    mtf_score = _finite_float(obs.get("mtf_score"))
    direction = str(obs.get("direction") or "").upper()
    if mtf_score is not None:
        if (direction == "COMPRA" and mtf_score < -0.20) or (direction == "VENDA" and mtf_score > 0.20):
            _add(
                "divergencia_entre_timeframes",
                "HYPOTHESIS",
                "MTF_OPPOSING_TREND",
                f"Direção {direction} divergiu da confluência HTF (mtf_score={mtf_score:.3f})",
            )
        elif abs(mtf_score) < 0.30:
            _add(
                "divergencia_entre_timeframes",
                "HYPOTHESIS",
                "WEAK_MTF_COHERENCE",
                f"Divergência ou baixa coerência entre timeframes (mtf_score={mtf_score:.3f})",
            )

    # 9. sinal_sem_vantagem_estatistica
    veto_reason = str(obs.get("veto_reason") or "").strip()
    meta_score = _finite_float(obs.get("meta_label_score"))
    prob_val = _finite_float(obs.get("probability"))
    if obs.get("cert_positive") in (False, 0) or (meta_score is not None and meta_score < 0.55) or bool(veto_reason):
        reasons = []
        if veto_reason:
            reasons.append(f"veto={veto_reason}")
        if obs.get("cert_positive") in (False, 0):
            reasons.append("cert_positive=False")
        if meta_score is not None and meta_score < 0.55:
            reasons.append(f"meta_score={meta_score:.3f}<0.55")
        _add(
            "sinal_sem_vantagem_estatistica",
            "HYPOTHESIS",
            "NO_STATISTICAL_EDGE",
            f"Sinal sem vantagem estatística comprovada ({', '.join(reasons)})",
        )
    elif prob_val is not None and abs(prob_val - 0.5) < 0.03:
        _add(
            "sinal_sem_vantagem_estatistica",
            "HYPOTHESIS",
            "NEAR_COINFLIP_PROBABILITY",
            f"Probabilidade próxima de 50% ({prob_val:.3f}) sem margem estatística",
        )

    # 10. erro_de_classificacao
    if prob_val is not None and abs(prob_val - 0.5) >= 0.10:
        _add(
            "erro_de_classificacao",
            "HYPOTHESIS",
            "HIGH_CONFIDENCE_MISS",
            f"Previsão com alta confiança ({prob_val:.3f}) resultou em perda (possível sobreconfiança/calibração)",
        )

    # 11. reversao
    if entry_close is not None and exit_close is not None and entry_close > 0:
        move_pct = (exit_close - entry_close) / entry_close
        against = (direction == "COMPRA" and move_pct < 0) or (direction == "VENDA" and move_pct > 0)
        if against and (abs(move_pct) >= 0.0005 or not causes):
            _add(
                "reversao",
                "HYPOTHESIS",
                "DIRECTIONAL_REVERSAL",
                f"Reversão direcional contra {direction or 'sinal'} (delta={move_pct * 100:.4f}%)",
            )

    if not causes:
        _add(
            "reversao",
            "HYPOTHESIS",
            "SHORT_HORIZON_REVERSAL_OR_NOISE",
            "Reversão direcional ou ruído de curto prazo (evidência insuficiente para comprovação causal)",
        )

    return causes


def classify_loss_hypotheses(obs: dict[str, Any]) -> list[dict[str, str]]:
    """Compatibilidade com Ciclo 1 + Ciclo 2: retorna hipóteses detalhadas com categoria."""
    hypotheses: list[dict[str, str]] = []
    seen_codes: set[str] = set()

    def _add_h(code: str, category: str, detail: str, classification: str = "HYPOTHESIS") -> None:
        if code in seen_codes:
            return
        seen_codes.add(code)
        hypotheses.append({
            "classification": classification,
            "category": category,
            "code": code,
            "detail": detail,
        })

    veto_reason = str(obs.get("veto_reason") or "").strip()
    if veto_reason:
        _add_h("SERVER_FILTER_VETOED", "sinal_sem_vantagem_estatistica", f"Filtro do servidor já havia vetado a entrada ({veto_reason})")
    if obs.get("cert_positive") in (False, 0):
        _add_h("UNCERTIFIED_BUCKET", "sinal_sem_vantagem_estatistica", "Combinação ativo/timeframe sem certificação positiva (cert_positive=False)")
    meta_score = _finite_float(obs.get("meta_label_score"))
    if meta_score is not None and meta_score < 0.55:
        _add_h("LOW_META_CONFIDENCE", "sinal_sem_vantagem_estatistica", f"Confiança baixa do meta-labeling ({meta_score:.3f} < 0.55)")
    mtf_score = _finite_float(obs.get("mtf_score"))
    if mtf_score is not None and abs(mtf_score) < 0.30:
        _add_h("WEAK_MTF_COHERENCE", "divergencia_entre_timeframes", f"Divergência ou baixa coerência entre timeframes (mtf_score={mtf_score:.3f})")
    regime = str(obs.get("regime_state") or "UNKNOWN").upper()
    if regime in ("CHOP", "RANGE", "SIDEWAYS", "SIDEWAYS_LOW_VOL", "SIDEWAYS_HIGH_VOL", "NOISE", "VOLATILE_CHOP", "UNKNOWN"):
        _add_h("UNFAVORABLE_REGIME", "mercado_lateral", f"Regime lateral, ruidoso ou indefinido ({regime})")
    due_ms = _safe_int(obs.get("due_at_ms"))
    settled_ms = _safe_int(obs.get("settled_at_ms"))
    if due_ms is not None and settled_ms is not None and (settled_ms - due_ms) > LATE_SETTLEMENT_THRESHOLD_MS:
        _add_h("SETTLEMENT_DELAY", "problema_de_liquidacao", f"Liquidação atrasada em {settled_ms - due_ms}ms após o vencimento")

    for c in classify_loss_causes(obs):
        _add_h(c["code"], c["category"], c["detail"], c["evidence_level"])

    return hypotheses


def identify_recurring_loss_patterns(
    observations: list[dict[str, Any]],
    *,
    min_occurrences: int = 2,
) -> list[dict[str, Any]]:
    """Identifica padrões recorrentes de perda por (ativo, timeframe, categoria)."""
    loss_totals: Counter[tuple[str, str]] = Counter()
    pattern_counts: Counter[tuple[str, str, str]] = Counter()

    for obs in observations or []:
        if not isinstance(obs, dict):
            continue
        if str(obs.get("result") or "").upper() != "LOSS":
            continue
        symbol = str(obs.get("symbol") or "UNKNOWN")
        timeframe = str(obs.get("timeframe") or "UNKNOWN")
        loss_totals[(symbol, timeframe)] += 1
        for cause in classify_loss_causes(obs):
            pattern_counts[(symbol, timeframe, cause["category"])] += 1

    patterns: list[dict[str, Any]] = []
    for (symbol, timeframe, category), count in pattern_counts.most_common():
        if count < int(min_occurrences):
            continue
        total_bucket = loss_totals[(symbol, timeframe)]
        patterns.append({
            "symbol": symbol,
            "timeframe": timeframe,
            "category": category,
            "occurrences": int(count),
            "bucket_losses": int(total_bucket),
            "share_of_bucket_losses": round(count / float(max(total_bucket, 1)), 4),
        })
    return patterns


def evaluate_filter_effectiveness(
    observations: list[dict[str, Any]],
    filter_fn: Callable[[dict[str, Any]], bool],
    *,
    payout_rate: float = ASSUMED_PAYOUT_RATE,
) -> dict[str, Any]:
    """Avalia se um filtro reduz perdas sem eliminar indiscriminadamente vitórias válidas.

    `filter_fn(obs)` retorna True quando a entrada é PERMITIDA e False quando é BLOQUEADA.
    """
    before = Counter()
    after = Counter()
    losses_prevented = 0
    wins_blocked = 0

    for obs in observations or []:
        if not isinstance(obs, dict):
            continue
        res = str(obs.get("result") or "PENDING").upper()
        if res not in ("WIN", "LOSS"):
            continue
        before[res] += 1
        allowed = bool(filter_fn(obs))
        if allowed:
            after[res] += 1
        else:
            if res == "LOSS":
                losses_prevented += 1
            elif res == "WIN":
                wins_blocked += 1

    b_stats = _bucket_stats(before, payout_rate)
    a_stats = _bucket_stats(after, payout_rate)
    total_losses = int(before.get("LOSS", 0))
    total_wins = int(before.get("WIN", 0))

    loss_reduction_rate = (losses_prevented / float(total_losses)) if total_losses > 0 else 0.0
    win_retention_rate = (int(after.get("WIN", 0)) / float(total_wins)) if total_wins > 0 else 1.0
    ev_before = b_stats["hypothetical_ev"]
    ev_after = a_stats["hypothetical_ev"]
    ev_delta = (round(ev_after - ev_before, 4) if (ev_after is not None and ev_before is not None) else None)

    if after["WIN"] + after["LOSS"] == 0 and (total_wins + total_losses) > 0:
        verdict = "OVERFILTERING"
    elif ev_delta is not None and ev_delta > 0 and loss_reduction_rate > (1.0 - win_retention_rate):
        verdict = "EFFECTIVE"
    elif win_retention_rate < 0.25 and (ev_delta is None or ev_delta <= 0):
        verdict = "OVERFILTERING"
    else:
        verdict = "INEFFECTIVE"

    return {
        "before": b_stats,
        "after": a_stats,
        "losses_prevented": losses_prevented,
        "wins_blocked": wins_blocked,
        "loss_reduction_rate": round(loss_reduction_rate, 4),
        "win_retention_rate": round(win_retention_rate, 4),
        "net_ev_delta": ev_delta,
        "verdict": verdict,
    }


def _bucket_stats(counts: Counter, payout_rate: float = ASSUMED_PAYOUT_RATE) -> dict[str, Any]:
    wins = int(counts.get("WIN", 0))
    losses = int(counts.get("LOSS", 0))
    ties = int(counts.get("TIE", 0)) + int(counts.get("DRAW", 0))
    pending = int(counts.get("PENDING", 0))
    directional_n = wins + losses
    settled_n = directional_n + ties
    wr = (wins / directional_n) if directional_n > 0 else None
    tie_rate = (ties / settled_n) if settled_n > 0 else None
    ev = ((wins * payout_rate - losses) / directional_n) if directional_n > 0 else None
    ci = wilson_interval(wins, directional_n) if directional_n > 0 else None
    return {
        "wins": wins,
        "losses": losses,
        "ties": ties,
        "pending": pending,
        "directional_n": directional_n,
        "settled_n": settled_n,
        "directional_precision_excl_ties": None if wr is None else round(wr, 4),
        "tie_rate": None if tie_rate is None else round(tie_rate, 4),
        "wilson95": None if ci is None else [round(ci[0], 4), round(ci[1], 4)],
        "hypothetical_ev": None if ev is None else round(ev, 4),
        "breakeven_wr": round(1.0 / (1.0 + payout_rate), 4),
        "payout_label": ASSUMED_PAYOUT_LABEL,
    }


def analyze_recorded_losses(
    observations: list[dict[str, Any]],
    *,
    payout_rate: float = ASSUMED_PAYOUT_RATE,
    model_version: str = MODEL_VERSION_FALLBACK,
    max_autopsies: int = 200,
) -> dict[str, Any]:
    """Audita observações reais registradas; nunca fabrica autópsias inexistentes."""
    overall = Counter()
    by_asset: dict[str, Counter] = defaultdict(Counter)
    by_tf: dict[str, Counter] = defaultdict(Counter)
    by_stage: dict[str, Counter] = defaultdict(Counter)
    by_regime: dict[str, Counter] = defaultdict(Counter)
    by_hour: dict[str, Counter] = defaultdict(Counter)
    hyp_freq = Counter()
    cat_freq = Counter()
    autopsies: list[dict[str, Any]] = []

    for obs in observations or []:
        if not isinstance(obs, dict):
            continue
        result = str(obs.get("result") or "PENDING").upper()
        symbol = str(obs.get("symbol") or "UNKNOWN")
        timeframe = str(obs.get("timeframe") or "UNKNOWN")
        stage = str(obs.get("stage") or "UNKNOWN")
        regime = str(obs.get("regime_state") or "UNKNOWN").upper()
        decided_ms = _safe_int(obs.get("decided_at_ms"))
        hour_brt = _ms_to_hour_brt(decided_ms)

        overall[result] += 1
        by_asset[symbol][result] += 1
        by_tf[timeframe][result] += 1
        by_stage[stage][result] += 1
        by_regime[regime][result] += 1
        if hour_brt:
            by_hour[hour_brt][result] += 1

        if result != "LOSS":
            continue

        entry_close = _finite_float(obs.get("entry_close"))
        exit_close = _finite_float(obs.get("exit_close"))
        price_delta = (
            round(exit_close - entry_close, 8)
            if entry_close is not None and exit_close is not None
            else None
        )
        due_ms = _safe_int(obs.get("due_at_ms"))
        settled_ms = _safe_int(obs.get("settled_at_ms"))
        settlement_delay_ms = (
            (settled_ms - due_ms)
            if due_ms is not None and settled_ms is not None
            else None
        )
        causes = classify_loss_causes(obs)
        hyps = classify_loss_hypotheses(obs)
        for c in causes:
            hyp_freq[c["code"]] += 1
            cat_freq[c["category"]] += 1

        if len(autopsies) < max_autopsies:
            has_confirmed = any(c["evidence_level"] == "CONFIRMED" for c in causes)
            autopsies.append({
                "id": obs.get("id"),
                "symbol": symbol,
                "timeframe": timeframe,
                "direction": obs.get("direction"),
                "stage": stage,
                "entry_close": entry_close,
                "exit_close": exit_close,
                "price_delta": price_delta,
                "decided_at_ms": decided_ms,
                "due_at_ms": due_ms,
                "settled_at_ms": settled_ms,
                "settlement_delay_ms": settlement_delay_ms,
                "regime_state": regime,
                "meta_label_score": _finite_float(obs.get("meta_label_score")),
                "mtf_score": _finite_float(obs.get("mtf_score")),
                "cert_positive": obs.get("cert_positive"),
                "cert_expectancy": _finite_float(obs.get("cert_expectancy")),
                "veto_reason": obs.get("veto_reason"),
                "model_version": str(obs.get("model_version") or model_version),
                "causal_proof": "HYPOTHESIS_ONLY",
                "has_confirmed_anomalies": has_confirmed,
                "categories": [c["category"] for c in causes],
                "causes": causes,
                "hypotheses": hyps,
            })

    return {
        "total_observations": sum(overall.values()),
        "total_losses_analyzed": int(overall.get("LOSS", 0)),
        "overall": _bucket_stats(overall, payout_rate),
        "by_asset": {k: _bucket_stats(v, payout_rate) for k, v in sorted(by_asset.items())},
        "by_timeframe": {k: _bucket_stats(v, payout_rate) for k, v in sorted(by_tf.items())},
        "by_stage": {k: _bucket_stats(v, payout_rate) for k, v in sorted(by_stage.items())},
        "by_regime": {k: _bucket_stats(v, payout_rate) for k, v in sorted(by_regime.items())},
        "by_hour_brt": {k: _bucket_stats(v, payout_rate) for k, v in sorted(by_hour.items())},
        "category_frequency": dict(cat_freq.most_common()),
        "hypothesis_frequency": dict(hyp_freq.most_common()),
        "recurring_patterns": identify_recurring_loss_patterns(observations),
        "loss_autopsies": autopsies,
        "governance_note": (
            "Autópsias geradas exclusivamente a partir de observações reais gravadas; "
            "causas listadas como CONFIRMED apenas com prova objetiva e como HYPOTHESIS "
            "quando não há comprovação causal completa."
        ),
    }


# ---------------------------------------------------------------------------
# Ciclo 5 — Auditoria individual de LOSS (Seção 6: 17 campos + 10 hipóteses)
# ---------------------------------------------------------------------------

SECTION6_FAILURE_HYPOTHESES: tuple[str, ...] = (
    "ENTRADA_ATRASADA",
    "CANDLE_INCOMPLETO",
    "ROMPIMENTO_FALSO",
    "REVERSAO_INESPERADA",
    "VOLATILIDADE_EXCESSIVA",
    "MERCADO_LATERAL",
    "DIVERGENCIA_ENTRE_MOTORES",
    "ERRO_CLASSIFICACAO_DIRECIONAL",
    "EXPIRACAO_INCORRETA",
    "DADOS_FORA_DE_SEQUENCIA",
)

INDIVIDUAL_LOSS_AUDIT_FIELDS: tuple[str, ...] = (
    "decision_id",
    "symbol",
    "timeframe",
    "direction",
    "entry_price",
    "exit_price",
    "decision_time_ms",
    "expiry_time_ms",
    "settlement_time_ms",
    "candle_source",
    "integrity_continuity",
    "feed_age_ms",
    "market_regime",
    "indicators_used",
    "engine_directions",
    "model_version",
    "confirmed_outcome",
)


@dataclass(frozen=True)
class IndividualLossAudit:
    """Registro estruturado de auditoria individual de uma perda real (17 campos).

    Regra de ouro: nunca fabrica valores ausentes e nunca declara causalidade
    sem evidência objetiva; toda hipótese é emitida com `causality_proven=False`.
    """

    decision_id: int | str | None
    symbol: str
    timeframe: str
    direction: str
    entry_price: float | None
    exit_price: float | None
    decision_time_ms: int | None
    expiry_time_ms: int | None
    settlement_time_ms: int | None
    candle_source: str
    integrity_continuity: dict[str, Any]
    feed_age_ms: int | None
    market_regime: str
    indicators_used: list[str]
    engine_directions: dict[str, str]
    model_version: str
    confirmed_outcome: str
    hypotheses: list[dict[str, Any]]
    data_inconsistencies: list[str] = ()  # type: ignore[assignment]
    is_real_execution: bool = False
    record_kind: str = "DECISION_OBSERVATION"

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "direction": self.direction,
            "entry_price": self.entry_price,
            "exit_price": self.exit_price,
            "decision_time_ms": self.decision_time_ms,
            "expiry_time_ms": self.expiry_time_ms,
            "settlement_time_ms": self.settlement_time_ms,
            "candle_source": self.candle_source,
            "integrity_continuity": self.integrity_continuity,
            "feed_age_ms": self.feed_age_ms,
            "market_regime": self.market_regime,
            "indicators_used": self.indicators_used,
            "engine_directions": self.engine_directions,
            "model_version": self.model_version,
            "confirmed_outcome": self.confirmed_outcome,
            "hypotheses": self.hypotheses,
            "data_inconsistencies": list(self.data_inconsistencies),
            "is_real_execution": False,
            "record_kind": self.record_kind,
        }


def _normalize_candle_source(raw: Any) -> str:
    txt = str(raw or "").strip().upper()
    if txt in ("LIVE_WS", "BACKFILL", "REST_HISTORICAL"):
        return txt
    return "UNKNOWN"


def build_individual_loss_audit(obs: dict[str, Any]) -> IndividualLossAudit:
    """Constrói auditoria individual de 17 campos e classifica hipóteses (Seção 6).

    Nunca declara causalidade não comprovada (`causality_proven` é sempre False).
    """
    if not isinstance(obs, dict):
        raise ValueError("registro de perda deve ser um dicionário")

    data_inconsistencies: list[str] = []
    raw_decision_id = obs.get("decision_id")
    if raw_decision_id is None:
        raw_decision_id = obs.get("id")
    if isinstance(raw_decision_id, bool):
        data_inconsistencies.append("INVALID_DECISION_ID_BOOLEAN")
        decision_id: int | str | None = None
    else:
        decision_id = raw_decision_id
    symbol = str(obs.get("symbol") or "INDISPONIVEL")
    timeframe = str(obs.get("timeframe") or obs.get("interval") or "INDISPONIVEL")
    direction = str(obs.get("direction") or obs.get("signal") or "INDISPONIVEL").upper()

    raw_entry = obs.get("entry_price") if obs.get("entry_price") is not None else obs.get("entry_close")
    entry_price = _finite_float(raw_entry)
    if raw_entry is not None and (entry_price is None or entry_price <= 0):
        data_inconsistencies.append("INVALID_ENTRY_PRICE")
        entry_price = None

    raw_exit = obs.get("exit_price") if obs.get("exit_price") is not None else obs.get("exit_close")
    exit_price = _finite_float(raw_exit)
    if raw_exit is not None and (exit_price is None or exit_price <= 0):
        data_inconsistencies.append("INVALID_EXIT_PRICE")
        exit_price = None
    decision_time_ms = _safe_int(
        obs.get("decision_time_ms") if obs.get("decision_time_ms") is not None else obs.get("decided_at_ms")
    )
    expiry_time_ms = _safe_int(
        obs.get("expiry_time_ms") if obs.get("expiry_time_ms") is not None else obs.get("due_at_ms")
    )
    settlement_time_ms = _safe_int(
        obs.get("settlement_time_ms") if obs.get("settlement_time_ms") is not None else obs.get("settled_at_ms")
    )
    candle_source = _normalize_candle_source(obs.get("candle_source") or obs.get("provenance"))

    raw_ic = obs.get("integrity_continuity")
    if isinstance(raw_ic, dict):
        integrity_continuity = dict(raw_ic)
    else:
        integrity_continuity = {
            "candle_complete": obs.get("candle_complete"),
            "integrity_ok": obs.get("integrity_ok"),
            "data_gap": obs.get("data_gap"),
            "out_of_order": obs.get("out_of_order"),
        }

    feed_age_ms = _safe_int(obs.get("feed_age_ms") if obs.get("feed_age_ms") is not None else obs.get("entry_delay_ms"))
    market_regime = str(obs.get("market_regime") or obs.get("regime_state") or obs.get("regime") or "INDISPONIVEL")

    raw_indicators = obs.get("indicators_used")
    if isinstance(raw_indicators, (list, tuple)):
        indicators_used = [str(x) for x in raw_indicators if x is not None]
    else:
        indicators_used = []
        for k in ("meta_label_score", "mtf_score", "atr_ratio", "prob_up", "cert_expectancy"):
            if obs.get(k) is not None:
                indicators_used.append(k)

    raw_dirs = obs.get("engine_directions")
    engine_directions: dict[str, str] = {}
    if isinstance(raw_dirs, dict):
        for k, v in raw_dirs.items():
            if v is not None:
                engine_directions[str(k)] = str(v).upper()

    model_version = str(obs.get("model_version") or MODEL_VERSION_FALLBACK)
    confirmed_outcome = str(obs.get("confirmed_outcome") or obs.get("result") or "INDISPONIVEL").upper()

    hypotheses: list[dict[str, Any]] = []
    seen: set[str] = set()

    def _add_hyp(code: str, evidence: str) -> None:
        if code not in SECTION6_FAILURE_HYPOTHESES:
            raise ValueError(f"hipótese inválida da Seção 6: {code}")
        if code in seen:
            return
        seen.add(code)
        hypotheses.append({
            "code": code,
            "evidence": evidence,
            "causality_proven": False,
        })

    # 1. ENTRADA_ATRASADA
    if feed_age_ms is not None and feed_age_ms > LATE_ENTRY_THRESHOLD_MS:
        _add_hyp("ENTRADA_ATRASADA", f"feed_age_ms={feed_age_ms}ms > {LATE_ENTRY_THRESHOLD_MS}ms")

    # 2. CANDLE_INCOMPLETO
    if integrity_continuity.get("candle_complete") is False or obs.get("candle_complete") is False:
        _add_hyp("CANDLE_INCOMPLETO", "candle_complete=False reportado no registro")

    # 3. ROMPIMENTO_FALSO
    if obs.get("false_breakout") is True or "FALSE_BREAKOUT" in str(obs.get("veto_reason") or "").upper():
        _add_hyp("ROMPIMENTO_FALSO", "Sinalização de falso rompimento (false_breakout/veto_reason)")

    # 4. REVERSAO_INESPERADA
    if entry_price is not None and exit_price is not None and entry_price > 0:
        delta_pct = (exit_price - entry_price) / entry_price
        against = (direction == "COMPRA" and delta_pct < 0) or (direction == "VENDA" and delta_pct > 0)
        if against:
            _add_hyp("REVERSAO_INESPERADA", f"Movimento contrário à direção {direction} (delta={delta_pct * 100:.4f}%)")

    # 5. VOLATILIDADE_EXCESSIVA
    atr_ratio = _finite_float(obs.get("atr_ratio"))
    regime_upper = market_regime.upper()
    if (
        (atr_ratio is not None and atr_ratio > 2.0)
        or "HIGH_VOL" in regime_upper
        or "VOL_SPREAD_STRETCHED" in str(obs.get("veto_reason") or "").upper()
    ):
        _add_hyp("VOLATILIDADE_EXCESSIVA", f"Regime={market_regime}, atr_ratio={atr_ratio}")

    # 6. MERCADO_LATERAL
    if any(tok in regime_upper for tok in ("SIDEWAYS", "CHOP", "RANGE", "LATERAL")):
        _add_hyp("MERCADO_LATERAL", f"Regime lateral/ruidoso detectado ({market_regime})")

    # 7. DIVERGENCIA_ENTRE_MOTORES
    dir_values = {v for v in engine_directions.values() if v in ("COMPRA", "VENDA")}
    mtf_score = _finite_float(obs.get("mtf_score"))
    if len(dir_values) > 1:
        _add_hyp("DIVERGENCIA_ENTRE_MOTORES", f"Motores em direções opostas: {engine_directions}")
    elif mtf_score is not None and abs(mtf_score) < 0.30:
        _add_hyp("DIVERGENCIA_ENTRE_MOTORES", f"Baixa coerência MTF (mtf_score={mtf_score:.3f})")

    # 8. ERRO_CLASSIFICACAO_DIRECIONAL
    prob_val = _finite_float(obs.get("prob_up") if obs.get("prob_up") is not None else obs.get("confidence"))
    if confirmed_outcome == "LOSS" and (prob_val is not None and abs(prob_val - 0.5) >= 0.05):
        _add_hyp("ERRO_CLASSIFICACAO_DIRECIONAL", f"Sinal {direction} com probabilidade {prob_val:.4f} encerrado em LOSS")

    # 9. EXPIRACAO_INCORRETA
    if (
        decision_time_ms is not None
        and expiry_time_ms is not None
        and expiry_time_ms <= decision_time_ms
    ):
        _add_hyp("EXPIRACAO_INCORRETA", f"expiry_time_ms ({expiry_time_ms}) <= decision_time_ms ({decision_time_ms})")
    elif (
        expiry_time_ms is not None
        and settlement_time_ms is not None
        and (settlement_time_ms < expiry_time_ms or (settlement_time_ms - expiry_time_ms) > LATE_SETTLEMENT_THRESHOLD_MS)
    ):
        _add_hyp(
            "EXPIRACAO_INCORRETA",
            f"Desvio entre settlement_time_ms ({settlement_time_ms}) e expiry_time_ms ({expiry_time_ms})",
        )

    # 10. DADOS_FORA_DE_SEQUENCIA
    if (
        integrity_continuity.get("out_of_order") is True
        or integrity_continuity.get("data_gap") is True
        or obs.get("out_of_order") is True
        or obs.get("data_gap") is True
        or (candle_source not in ("LIVE_WS", "REST_HISTORICAL", "UNKNOWN"))
    ):
        _add_hyp(
            "DADOS_FORA_DE_SEQUENCIA",
            f"Anomalia de sequência/lacuna (integrity_continuity={integrity_continuity}, source={candle_source})",
        )

    if not hypotheses:
        _add_hyp(
            "ERRO_CLASSIFICACAO_DIRECIONAL",
            "Perda registrada sem anomalia operacional explícita; evidência insuficiente para causa específica",
        )

    # Detecção explícita de contradições internas nos dados (Seção 4 — Ciclo 11)
    if (
        decision_time_ms is not None
        and expiry_time_ms is not None
        and expiry_time_ms < decision_time_ms
    ):
        data_inconsistencies.append("EXPIRY_BEFORE_DECISION")
    if (
        decision_time_ms is not None
        and settlement_time_ms is not None
        and settlement_time_ms < decision_time_ms
    ):
        data_inconsistencies.append("SETTLEMENT_BEFORE_DECISION")
    if (
        confirmed_outcome == "LOSS"
        and entry_price is not None
        and exit_price is not None
        and direction in ("COMPRA", "VENDA")
    ):
        favorable = (direction == "COMPRA" and exit_price > entry_price) or (
            direction == "VENDA" and exit_price < entry_price
        )
        if favorable:
            data_inconsistencies.append("OUTCOME_CONTRADICTS_PRICE_DIRECTION")
    if obs.get("is_real_execution") is True:
        data_inconsistencies.append("DECISION_MISLABELED_AS_REAL_EXECUTION")

    return IndividualLossAudit(
        decision_id=decision_id,
        symbol=symbol,
        timeframe=timeframe,
        direction=direction,
        entry_price=entry_price,
        exit_price=exit_price,
        decision_time_ms=decision_time_ms,
        expiry_time_ms=expiry_time_ms,
        settlement_time_ms=settlement_time_ms,
        candle_source=candle_source,
        integrity_continuity=integrity_continuity,
        feed_age_ms=feed_age_ms,
        market_regime=market_regime,
        indicators_used=indicators_used,
        engine_directions=engine_directions,
        model_version=model_version,
        confirmed_outcome=confirmed_outcome,
        hypotheses=hypotheses,
        data_inconsistencies=data_inconsistencies,
        is_real_execution=False,
        record_kind="DECISION_OBSERVATION",
    )


def audit_individual_losses(observations: list[dict[str, Any]]) -> dict[str, Any]:
    """Executa auditoria individual de cada LOSS real em uma lista de registros."""
    records: list[dict[str, Any]] = []
    by_hypothesis: Counter[str] = Counter()
    by_symbol: Counter[str] = Counter()
    by_timeframe: Counter[str] = Counter()

    for obs in observations or []:
        if not isinstance(obs, dict):
            continue
        outcome = str(obs.get("confirmed_outcome") or obs.get("result") or "").upper()
        if outcome != "LOSS":
            continue
        audit = build_individual_loss_audit(obs)
        d = audit.to_dict()
        records.append(d)
        by_symbol[audit.symbol] += 1
        by_timeframe[audit.timeframe] += 1
        for h in audit.hypotheses:
            by_hypothesis[h["code"]] += 1

    return {
        "total_losses_audited": len(records),
        "causality_policy": "HYPOTHESIS_ONLY_UNLESS_OBJECTIVELY_PROVEN",
        "by_hypothesis": dict(by_hypothesis.most_common()),
        "by_symbol": dict(by_symbol.most_common()),
        "by_timeframe": dict(by_timeframe.most_common()),
        "records": records,
    }


# ---------------------------------------------------------------------------
# Ciclo 67 — Evolução do Motor de Aprendizado de Perdas (10 categorias verificáveis)
# ---------------------------------------------------------------------------

CYCLE67_LOSS_CATEGORIES: tuple[str, ...] = (
    "entrada_atrasada",
    "falso_rompimento",
    "reversao",
    "regime_lateral",
    "volatilidade_inadequada",
    "feed_atrasado",
    "candle_invalido",
    "erro_de_sincronizacao",
    "erro_de_classificacao",
    "causa_desconhecida",
)

EX_ANTE_DETECTABLE_CATEGORIES: frozenset[str] = frozenset({
    "entrada_atrasada",
    "falso_rompimento",
    "regime_lateral",
    "volatilidade_inadequada",
    "feed_atrasado",
    "candle_invalido",
    "erro_de_sincronizacao",
})


def classify_loss_verifiable(obs: dict[str, Any]) -> dict[str, Any]:
    """Classifica um LOSS nas 10 categorias verificáveis do Ciclo 67.

    Separa estritamente:
    - fatos_observados: evidências objetivas extraídas de timestamps, OHLC, sync guard e métricas.
    - hipoteses: interpretações causais não comprovadas por si sós.
    """
    if not isinstance(obs, dict):
        return {
            "category": "causa_desconhecida",
            "fatos_observados": ["registro_invalido_ou_ausente"],
            "hipoteses": ["evidencia_insuficiente_para_classificacao"],
            "ex_ante_detectable": False,
        }

    fatos: list[str] = []
    hipoteses: list[str] = []

    candle_valid = obs.get("candle_complete")
    candles_valid_flag = obs.get("candles_valid")
    integrity_ok = obs.get("integrity_ok")
    sync_audit = obs.get("sync_guard_audit") if isinstance(obs.get("sync_guard_audit"), dict) else {}
    sync_valid = sync_audit.get("valid", True)
    sync_reason = str(sync_audit.get("reason") or "")

    feed_delay = _finite_float(obs.get("feed_delay_ms"))
    if feed_delay is None:
        feed_delay = _finite_float(obs.get("feed_age_ms"))

    decided_ms = _safe_int(obs.get("decided_at_ms") or obs.get("decision_time_ms"))
    candle_open_ms = _safe_int(obs.get("candle_open_ms") or obs.get("open_time_ms"))
    bar_ms = _safe_int(obs.get("bar_ms")) or 60_000
    entry_offset_ms = _finite_float(obs.get("entry_offset_ms"))
    if entry_offset_ms is None and decided_ms is not None and candle_open_ms is not None:
        expected_boundary = candle_open_ms + bar_ms
        entry_offset_ms = float(abs(decided_ms - expected_boundary))

    due_ms = _safe_int(obs.get("due_at_ms") or obs.get("expiry_time_ms"))
    settled_ms = _safe_int(obs.get("settled_at_ms") or obs.get("settlement_time_ms"))
    settlement_lag_ms = (
        float(settled_ms - due_ms)
        if (settled_ms is not None and due_ms is not None)
        else _finite_float(obs.get("settlement_lag_ms"))
    )

    regime = str(obs.get("regime_label") or obs.get("regime_state") or obs.get("market_regime") or "").upper()
    atr_ratio = _finite_float(obs.get("atr_ratio"))
    vol_instab = _finite_float(obs.get("vol_instability_prob"))
    false_bo_up = _finite_float(obs.get("false_breakout_up"))
    false_bo_dn = _finite_float(obs.get("false_breakout_down"))
    pat_rev = _finite_float(obs.get("pat_reversal"))
    prob_dir = _finite_float(obs.get("directional_probability"))
    if prob_dir is None:
        pu = _finite_float(obs.get("p_up") or obs.get("prob_up"))
        if pu is not None:
            prob_dir = max(pu, 1.0 - pu)

    category: str | None = None

    # 1. candle_invalido (fato objetivo)
    if candle_valid is False or candles_valid_flag is False or integrity_ok is False:
        fatos.append("candle_incompleto_ou_integridade_falhou")
        category = "candle_invalido"

    # 2. erro_de_sincronizacao (fato objetivo)
    if sync_valid is False or (due_ms is not None and bar_ms > 0 and (due_ms % bar_ms) != 0):
        fatos.append(f"dessincronizacao_detectada:{sync_reason or 'DUE_AT_DESALINHADO'}")
        if category is None:
            category = "erro_de_sincronizacao"

    # 3. feed_atrasado (fato objetivo)
    if feed_delay is not None and feed_delay > 15_000.0:
        fatos.append(f"feed_delay_ms={round(feed_delay, 1)}")
        if category is None:
            category = "feed_atrasado"

    # 4. entrada_atrasada (fato objetivo)
    if entry_offset_ms is not None and entry_offset_ms > float(LATE_ENTRY_THRESHOLD_MS):
        fatos.append(f"entry_offset_ms={round(entry_offset_ms, 1)}")
        if category is None:
            category = "entrada_atrasada"
    if settlement_lag_ms is not None and settlement_lag_ms > float(LATE_SETTLEMENT_THRESHOLD_MS):
        fatos.append(f"settlement_lag_ms={round(settlement_lag_ms, 1)}")

    # 5. falso_rompimento (fato estrutural + hipótese)
    if (false_bo_up is not None and false_bo_up >= 0.5) or (false_bo_dn is not None and false_bo_dn >= 0.5):
        fatos.append("violacao_canal_com_fechamento_interno_detectada")
        hipoteses.append("falso_rompimento_pode_ter_induzido_entrada_contra_fluxo")
        if category is None:
            category = "falso_rompimento"

    # 6. regime_lateral
    if any(tok in regime for tok in ("LATERAL", "CHOP", "RANGE", "SIDEWAYS")):
        fatos.append(f"regime_registrado={regime}")
        hipoteses.append("regime_lateral_reduz_persistencia_direcional")
        if category is None:
            category = "regime_lateral"

    # 7. volatilidade_inadequada
    if (atr_ratio is not None and (atr_ratio < 0.55 or atr_ratio > 1.85)) or (vol_instab is not None and vol_instab > 0.70):
        fatos.append(f"volatilidade_extrema:atr_ratio={atr_ratio},instab={vol_instab}")
        hipoteses.append("volatilidade_inadequada_para_horizonte_fixo")
        if category is None:
            category = "volatilidade_inadequada"

    # 8. reversao
    if pat_rev is not None and abs(pat_rev) >= 0.35:
        fatos.append(f"pat_reversal={round(pat_rev, 4)}")
        hipoteses.append("reversao_curto_prazo_contra_direcao_prevista")
        if category is None:
            category = "reversao"

    # 9. erro_de_classificacao
    if category is None and prob_dir is not None:
        fatos.append(f"probabilidade_direcional_prevista={round(prob_dir, 4)}")
        hipoteses.append("modelo_superestimou_probabilidade_sem_vantagem_estrutural")
        category = "erro_de_classificacao"

    # 10. causa_desconhecida
    if category is None:
        fatos.append("sem_evidencia_objetiva_suficiente_no_registro")
        hipoteses.append("causa_nao_identificavel_com_dados_disponiveis")
        category = "causa_desconhecida"

    return {
        "category": category,
        "fatos_observados": fatos,
        "hipoteses": hipoteses,
        "ex_ante_detectable": category in EX_ANTE_DETECTABLE_CATEGORIES,
    }


def build_ex_ante_loss_risk_context(
    settled_observations: list[dict[str, Any]] | tuple[dict[str, Any], ...],
    *,
    symbol: str,
    timeframe: str,
    now_ms: int,
    lookback_n: int = 20,
    max_recent_loss_rate: float = 0.85,
    min_samples_to_block: int = 10,
) -> dict[str, Any]:
    """Constrói contexto de risco ex-ante estritamente causal a partir de observações JÁ liquidadas.

    Regra anti-leakage absoluta: considera somente registros com settled_at_ms <= now_ms.
    """
    prior: list[dict[str, Any]] = []
    for obs in settled_observations or []:
        if not isinstance(obs, dict):
            continue
        if str(obs.get("symbol") or "") != str(symbol):
            continue
        tf = str(obs.get("timeframe") or obs.get("interval") or "")
        if tf and tf != str(timeframe):
            continue
        settled_ms = _safe_int(obs.get("settled_at_ms") or obs.get("settlement_time_ms") or obs.get("due_at_ms"))
        if settled_ms is None or settled_ms > int(now_ms):
            continue
        res = str(obs.get("confirmed_outcome") or obs.get("result") or "").upper()
        if res not in ("WIN", "LOSS", "TIE", "EMPATE"):
            continue
        prior.append(obs)

    prior.sort(key=lambda r: _safe_int(r.get("settled_at_ms") or r.get("settlement_time_ms") or r.get("due_at_ms")) or 0)
    window = prior[-max(1, int(lookback_n)) :]
    n_obs = len(window)
    losses = [r for r in window if str(r.get("confirmed_outcome") or r.get("result") or "").upper() == "LOSS"]
    n_loss = len(losses)
    loss_rate = (n_loss / float(n_obs)) if n_obs > 0 else 0.0

    cat_counts: Counter[str] = Counter()
    for r in losses:
        cat_counts[classify_loss_verifiable(r)["category"]] += 1

    block = (n_obs >= int(min_samples_to_block)) and (loss_rate >= float(max_recent_loss_rate))
    return {
        "causal_ex_ante": True,
        "experimental": True,
        "auto_approved": False,
        "symbol": str(symbol),
        "timeframe": str(timeframe),
        "as_of_ms": int(now_ms),
        "prior_settled_count": n_obs,
        "recent_loss_count": n_loss,
        "recent_loss_rate": round(loss_rate, 4),
        "dominant_loss_category": cat_counts.most_common(1)[0][0] if cat_counts else None,
        "loss_category_counts": dict(cat_counts),
        "block": block,
        "reason": "EX_ANTE_LOSS_CLUSTER_VETO" if block else "OK",
    }
