"""Motor de análise de LOSS (Seção 4 do Prompt Mestre — TITAN VISION AI).

Investiga exclusivamente operações/observações reais registradas no banco.
Nunca fabrica autópsias de operações inexistentes e classifica causas como
HIPÓTESE quando não há evidência suficiente para comprovação causal.
"""

from __future__ import annotations

import math
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE
from .stats import wilson_interval

BRT = timezone(timedelta(hours=-3))
MODEL_VERSION_FALLBACK = "titan-live-unspecified"
LATE_SETTLEMENT_THRESHOLD_MS = 5_000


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


def classify_loss_hypotheses(obs: dict[str, Any]) -> list[dict[str, str]]:
    """Classifica possíveis causas de uma perda real como hipóteses auditáveis."""
    hypotheses: list[dict[str, str]] = []

    veto_reason = str(obs.get("veto_reason") or "").strip()
    if veto_reason:
        hypotheses.append({
            "classification": "HYPOTHESIS",
            "code": "SERVER_FILTER_VETOED",
            "detail": f"Filtro do servidor já havia vetado a entrada ({veto_reason})",
        })

    if obs.get("cert_positive") in (False, 0):
        hypotheses.append({
            "classification": "HYPOTHESIS",
            "code": "UNCERTIFIED_BUCKET",
            "detail": "Combinação ativo/timeframe sem certificação positiva (cert_positive=False)",
        })

    meta_score = _finite_float(obs.get("meta_label_score"))
    if meta_score is not None and meta_score < 0.55:
        hypotheses.append({
            "classification": "HYPOTHESIS",
            "code": "LOW_META_CONFIDENCE",
            "detail": f"Confiança baixa do meta-labeling ({meta_score:.3f} < 0.55)",
        })

    mtf_score = _finite_float(obs.get("mtf_score"))
    if mtf_score is not None and abs(mtf_score) < 0.30:
        hypotheses.append({
            "classification": "HYPOTHESIS",
            "code": "WEAK_MTF_COHERENCE",
            "detail": f"Divergência ou baixa coerência entre timeframes (mtf_score={mtf_score:.3f})",
        })

    regime = str(obs.get("regime_state") or "UNKNOWN").upper()
    if regime in ("CHOP", "RANGE", "SIDEWAYS", "NOISE", "VOLATILE_CHOP", "UNKNOWN"):
        hypotheses.append({
            "classification": "HYPOTHESIS",
            "code": "UNFAVORABLE_REGIME",
            "detail": f"Regime lateral, ruidoso ou indefinido ({regime})",
        })

    due_ms = _safe_int(obs.get("due_at_ms"))
    settled_ms = _safe_int(obs.get("settled_at_ms"))
    if due_ms is not None and settled_ms is not None and (settled_ms - due_ms) > LATE_SETTLEMENT_THRESHOLD_MS:
        hypotheses.append({
            "classification": "HYPOTHESIS",
            "code": "SETTLEMENT_DELAY",
            "detail": f"Liquidação atrasada em {settled_ms - due_ms}ms após o vencimento",
        })

    if not hypotheses:
        hypotheses.append({
            "classification": "HYPOTHESIS",
            "code": "SHORT_HORIZON_REVERSAL_OR_NOISE",
            "detail": "Reversão direcional ou ruído de curto prazo (evidência insuficiente para comprovação causal)",
        })

    return hypotheses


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
        hyps = classify_loss_hypotheses(obs)
        for h in hyps:
            hyp_freq[h["code"]] += 1

        if len(autopsies) < max_autopsies:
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
        "hypothesis_frequency": dict(hyp_freq.most_common()),
        "loss_autopsies": autopsies,
        "governance_note": (
            "Autópsias geradas exclusivamente a partir de observações reais gravadas; "
            "causas listadas como HIPÓTESES quando não há prova causal completa."
        ),
    }
