"""Quarentena de um contexto de perda. Um loss etiqueta. A recorrência segura em AGUARDAR."""

from __future__ import annotations

from .stats import wilson_interval

BREAK_EVEN = 1.0 / 1.8


def _groups(samples: list[dict]) -> dict[str, list[dict]]:
    grouped: dict[str, list[dict]] = {}
    for sample in samples:
        key = sample.get("context_key")
        if not key:
            continue
        grouped.setdefault(key, []).append(sample)
    return grouped


def release_decision(later: list[str]) -> tuple[str, str]:
    """Liberar só com o portão. Sem amostra bastante, a quarentena continua."""
    from .evolution import MIN_SHADOW

    decided = [item for item in later if item in ("WIN", "LOSS")]
    if len(decided) < MIN_SHADOW:
        return "bloqueado", f"quarentena segue: amostra fora da amostra n<{MIN_SHADOW}"
    wins = sum(1 for item in decided if item == "WIN")
    losses = sum(1 for item in decided if item == "LOSS")
    win_interval = wilson_interval(wins, len(decided))
    loss_interval = wilson_interval(losses, len(decided))
    if win_interval and win_interval[0] > BREAK_EVEN:
        return "liberado", "método passou no portão: limite inferior do acerto acima do break-even"
    if loss_interval and loss_interval[1] <= 0.5:
        return "liberado", "as perdas parecem ruído: o teto do intervalo de Wilson não passa de 50%"
    return "bloqueado", "o portão ainda não libera este contexto"


def quarantine_rows(samples: list[dict]) -> list[dict]:
    rows = []
    for key, group in _groups(samples).items():
        losses = [item for item in group if item.get("result") == "LOSS"]
        if not losses:
            continue
        sample = losses[-1]
        if len(losses) == 1:
            status, evidence = "em análise", "uma perda etiquetada; ainda não houve recorrência"
        else:
            second = int(losses[1].get("recorded_at_ms") or 0)
            later = [
                item.get("result")
                for item in group
                if int(item.get("recorded_at_ms") or 0) > second and item.get("result") in ("WIN", "LOSS")
            ]
            status, evidence = release_decision(later)
        parts = key.split("|")
        rows.append(
            {
                "context_key": key,
                "symbol": sample.get("symbol") or (parts[0] if parts else ""),
                "expiry": sample.get("expiry") or (parts[1] if len(parts) > 1 else ""),
                "method": sample.get("method") or (parts[2] if len(parts) > 2 else ""),
                "regime": sample.get("regime") or (parts[3] if len(parts) > 3 else ""),
                "pattern": sample.get("pattern") or (parts[4] if len(parts) > 4 else ""),
                "losses": len(losses),
                "status": status,
                "evidence": evidence,
            }
        )
    return rows


def blocked_contexts(samples: list[dict]) -> set[str]:
    return {row["context_key"] for row in quarantine_rows(samples) if row["status"] == "bloqueado"}
