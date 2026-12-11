"""Planejamento de 24h, estágios e correlação. Sem martingale e sem Kelly."""

from __future__ import annotations

import numpy as np

from .protocol import PROTOCOL
from .safety import MISSION_1000_UNLOCKED, PAYOUT_LABEL, assert_no_stake_increase_after_loss


def pearson(a: np.ndarray, b: np.ndarray) -> float | None:
    mask = np.isfinite(a) & np.isfinite(b)
    if int(mask.sum()) < 20:
        return None
    x = a[mask]
    y = b[mask]
    if np.std(x) == 0 or np.std(y) == 0:
        return None
    return float(np.corrcoef(x, y)[0, 1])


def stake_for(balance: float, previous_stake: float, last_was_loss: bool) -> tuple[float, str]:
    cap = float(PROTOCOL["stake_cap"])
    minimum = float(PROTOCOL["min_stake"])
    fraction = balance * float(PROTOCOL["max_stake_fraction"])
    if fraction + 1e-9 < minimum:
        return 0.0, "capital abaixo do risco mínimo aceitável — entradas suspensas"
    proposed = min(cap, fraction)
    if last_was_loss:
        proposed = min(proposed, previous_stake)
    assert_no_stake_increase_after_loss(previous_stake, proposed, last_was_loss)
    return float(proposed), "stake plana, sem aumento depois de perda"


def capital_to_run(n_assets: int, stake: float) -> float:
    if n_assets <= 0 or stake <= 0:
        return float(PROTOCOL["start_balance"])
    reserve = float(PROTOCOL["reserve_fraction"])
    # Exposição máxima é uma fração do saldo; o saldo precisa cobrir reserva + exposição.
    exposure = n_assets * stake
    # saldo * (1 - reserva) * exposição_fracção >= exposure não é o critério.
    # Queremos reserva de 30% e exposição <= 20% do saldo, então n*stake <= 0.20*saldo.
    by_exposure = exposure / float(PROTOCOL["max_exposure_fraction"])
    by_reserve = exposure / (1.0 - reserve)
    return max(by_exposure, by_reserve)


def stage_name(balance: float, n_approved: int, stake: float) -> dict:
    goal1 = float(PROTOCOL["goal_stage1"])
    goal4 = float(PROTOCOL["goal_stage4"])
    needed = capital_to_run(n_approved, stake if stake > 0 else float(PROTOCOL["stake_cap"]))
    if n_approved <= 0:
        code = "ETAPA_1_SEM_OPERACAO"
        text = "Etapa 1 — nenhum ativo com vantagem comprovada. Não operar."
    elif balance < goal1:
        code = "ETAPA_1"
        text = "Etapa 1 — capital inicial, somente ativos aprovados."
    elif n_approved >= 2 and balance + 1e-9 >= needed:
        code = "ETAPA_3"
        text = "Etapa 3 — distribuição entre os ativos que passaram na validação individual."
    else:
        code = "ETAPA_2"
        text = "Etapa 2 — expansão só até onde o capital e a validação individual permitem."
    stage4 = {
        "unlocked": False,
        "reason": "Etapa 4 (US$ 1.000) bloqueada: falta comprovação e autorização humana.",
        "goal": goal4,
        "human_authorization": MISSION_1000_UNLOCKED,
    }
    return {
        "code": code,
        "text": text,
        "goal_120": goal1,
        "goal_1000": goal4,
        "progress_120": balance / goal1,
        "progress_1000": balance / goal4,
        "capital_needed_for_approved": needed,
        "stage4": stage4,
    }


def build_plan(
    balance: float,
    previous_stake: float,
    last_was_loss: bool,
    approved: list[str],
    suspended: list[dict],
    correlations: dict,
    day_pnl: float,
    peak: float,
    hypothetical_payout: float | None,
    observed_hit_rate: float | None,
) -> dict:
    stake, stake_note = stake_for(balance, previous_stake, last_was_loss)
    reserved = balance * float(PROTOCOL["reserve_fraction"])
    tradable = max(0.0, balance - reserved)
    exposure_cap = balance * float(PROTOCOL["max_exposure_fraction"])
    daily_limit = -abs(balance * float(PROTOCOL["daily_loss_fraction"])) if False else -float(PROTOCOL["start_balance"]) * float(PROTOCOL["daily_loss_fraction"])
    # O limite diário é sobre o capital inicial da etapa, não cresce para perseguir meta.
    halted = []
    drawdown = 0.0 if peak <= 0 else max(0.0, (peak - balance) / peak)
    if drawdown >= float(PROTOCOL["max_drawdown"]):
        halted.append("drawdown máximo")
    if day_pnl <= daily_limit:
        halted.append("perda diária máxima")
    if stake <= 0:
        halted.append(stake_note)
    max_positions = 0 if stake <= 0 or not approved else int(exposure_cap // stake)
    ev = hypothetical_ev(observed_hit_rate, hypothetical_payout, stake)
    return {
        "balance": balance,
        "reserved": reserved,
        "tradable": tradable,
        "stake": 0.0 if halted or not approved else stake,
        "stake_note": stake_note,
        "approved": list(approved),
        "suspended": suspended,
        "n_approved": len(approved),
        "exposure_cap": exposure_cap,
        "max_positions": max_positions if not halted else 0,
        "correlation_block": float(PROTOCOL["correlation_block"]),
        "correlations": correlations,
        "day_pnl": day_pnl,
        "daily_loss_limit": daily_limit,
        "drawdown": drawdown,
        "halted": halted,
        "equal_split": False,
        "ev": ev,
        "stage": stage_name(balance, len(approved), stake),
        "goal_not_guaranteed": "A meta não é resultado garantido. Se o risco aceitável não a alcança, ela não foi alcançada.",
    }


def hypothetical_ev(hit_rate: float | None, payout_profit_fraction: float | None, stake: float) -> dict:
    """payout_profit_fraction é o lucro sobre o stake em caso de acerto (0.80 = 80%)."""
    base = {
        "label": "HIPOTÉTICO — NÃO AUTENTICADO",
        "used_for_certification": False,
        "used_for_approval": False,
        "costs": "custos autenticados desconhecidos; o cálculo hipotético usa custo 0",
        "ties": "empate devolve o stake, pnl 0",
    }
    if hit_rate is None or payout_profit_fraction is None or stake <= 0:
        base["value"] = None
        base["note"] = "EV autenticado bloqueado. Informe um payout para ver apenas o cálculo hipotético."
        return base
    if payout_profit_fraction <= 0:
        base["value"] = None
        base["note"] = "payout hipotético inválido"
        return base
    # EV = p * stake * b - (1-p) * stake, ignorando empates na taxa informada.
    ev = stake * (hit_rate * payout_profit_fraction - (1.0 - hit_rate))
    breakeven = 1.0 / (1.0 + payout_profit_fraction)
    base.update(
        {
            "value": ev,
            "hit_rate_used": hit_rate,
            "payout_profit_fraction": payout_profit_fraction,
            "stake": stake,
            "breakeven_hit_rate": breakeven,
            "positive": ev > 0,
            "note": "Não é lucro comprovado e não certifica os 80%.",
        }
    )
    return base


def correlated_block(symbol: str, open_symbols: list[str], correlations: dict, threshold: float) -> str | None:
    for other in open_symbols:
        if other == symbol:
            continue
        key = tuple(sorted((symbol, other)))
        rho = correlations.get(key) if not isinstance(correlations, dict) else correlations.get("|".join(key))
        if rho is None:
            rho = correlations.get("|".join(sorted((symbol, other))))
        if rho is not None and rho >= threshold:
            return f"correlação {rho:.2f} com {other} — entrada simultânea bloqueada"
    return None
