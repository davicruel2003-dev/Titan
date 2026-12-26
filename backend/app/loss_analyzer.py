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
