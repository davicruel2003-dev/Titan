"""Certificado por ativo. 80% só com IC, amostra e payout autenticado — que não existe."""

from __future__ import annotations

from .safety import INSUFFICIENT, PAYOUT_LABEL
from .stats import binomial_vs_half, wilson_interval


def asset_certificate(symbol: str, hits: int | None, n: int | None, *, payout_authenticated: bool = False, positive_authenticated_ev: bool = False, chronological: bool = True) -> dict:
    block = "EV E CERTIFICAÇÃO DE LUCRO BLOQUEADOS — PAYOUT NÃO AUTENTICADO"
    if n is None or n <= 0 or hits is None:
        return {
            "symbol": symbol,
            "status": INSUFFICIENT,
            "approved_for_paper": False,
            "payout": PAYOUT_LABEL,
            "blocked": block,
            "hit_rate": None,
            "reason": "sem amostra fora da amostra",
        }
    interval = wilson_interval(hits, n)
    point = hits / n
    evidence_ok = interval is not None and interval[0] >= 0.80 and n >= 200 and chronological
    # Aprovação operacional é outro critério e vem de fora (holdout + Bonferroni).
    status = INSUFFICIENT
    if evidence_ok and not (payout_authenticated and positive_authenticated_ev):
        status = "NOT_CERTIFIED — PAYOUT NÃO AUTENTICADO"
    elif evidence_ok and payout_authenticated and positive_authenticated_ev:
        status = "NOT_CERTIFIED — PAYOUT NÃO AUTENTICADO"
    return {
        "symbol": symbol,
        "status": status if not evidence_ok else "NOT_CERTIFIED — PAYOUT NÃO AUTENTICADO",
        "evidence_phrase": INSUFFICIENT if not evidence_ok else "taxa de acerto com IC acima de 80% ainda não certifica lucro",
        "approved_for_paper": False,
        "payout": PAYOUT_LABEL,
        "blocked": block,
        "hit_rate": {
            "hits": hits,
            "n": n,
            "point": point,
            "wilson95": interval,
            "label": "TAXA DE ACERTO — não é lucratividade e não é certificação",
        },
        "vs_half": binomial_vs_half(hits, n),
        "payout_authenticated": False,
    }


def approve_asset(confirm: dict, n_assets: int) -> dict:
    """Aprovação de papel só com holdout confirmatório e Bonferroni entre os 10 ativos."""
    n = int(confirm.get("n") or 0)
    hits = int(confirm.get("hits") or 0)
    lb = confirm.get("wilson_lb")
    coverage = float(confirm.get("coverage") or 0)
    test = binomial_vs_half(hits, n) if n else {"p_value": None}
    alpha = 0.05 / max(n_assets, 1)
    passed = (
        n >= 30
        and lb is not None
        and lb > 0.50
        and coverage <= 0.40
        and test.get("p_value") is not None
        and test["p_value"] < alpha
    )
    return {
        "approved": bool(passed),
        "alpha_bonferroni": alpha,
        "p_value": test.get("p_value"),
        "reason": "aprovado no holdout confirmatório" if passed else "NOT_CERTIFIED — EVIDÊNCIA INSUFICIENTE",
    }
