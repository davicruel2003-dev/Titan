"""Quarentena móvel por bucket (symbol, timeframe, direction).

Bloqueia automaticamente um bucket que vem perdendo nas observações liquidadas
(entradas reais em paper e sombras vetadas, ambas com preço real da XGlobal):
  * >= 3 perdas na janela móvel recente E taxa de acerto móvel < 50%; ou
  * 2 ou mais perdas consecutivas no fim da janela.
A quarentena dura um cooldown mínimo e só libera quando as sombras posteriores
se recuperam. Somente adiciona vetos: nunca afrouxa META_VETO, CERT_LOCK ou SNIPER.
Não usa holdout (somente observações forward já liquidadas).
"""

from __future__ import annotations

from typing import Any

ROLLING_WINDOW = 8
MIN_LOSSES = 3
MIN_ROLLING_WIN_RATE = 0.50
CONSECUTIVE_LOSSES = 2
COOLDOWN_MS = 15 * 60_000
RECOVERY_MIN_SAMPLES = 3
RECOVERY_WIN_RATE = 0.55
BUCKET_QUARANTINE_STAGE = "VETOED_BUCKET"


def bucket_key(symbol: str, timeframe: str, direction: str) -> str:
    return f"{symbol}:{timeframe}:{direction}"


def _decided(rows: list[dict]) -> list[dict]:
    out = [r for r in rows if r.get("result") in ("WIN", "LOSS")]
    out.sort(key=lambda r: (int(r.get("settled_at_ms") or r.get("decided_at_ms") or 0), int(r.get("id") or 0)))
    return out


def _win_rate(rows: list[dict]) -> float | None:
    if not rows:
        return None
    return sum(1 for r in rows if r["result"] == "WIN") / len(rows)


def _trailing_losses(rows: list[dict]) -> int:
    n = 0
    for r in reversed(rows):
        if r["result"] != "LOSS":
            break
        n += 1
    return n


def _trigger(window: list[dict]) -> str | None:
    losses = sum(1 for r in window if r["result"] == "LOSS")
    wr = _win_rate(window)
    if losses >= MIN_LOSSES and wr is not None and wr < MIN_ROLLING_WIN_RATE:
        return f"{losses} perdas na janela móvel de {len(window)} (acerto {wr:.0%} < 50%)"
    streak = _trailing_losses(window)
    if streak >= CONSECUTIVE_LOSSES:
        return f"{streak} perdas consecutivas recentes"
    return None


def _settled_ms(r: dict) -> int:
    return int(r.get("settled_at_ms") or r.get("decided_at_ms") or 0)


def evaluate_bucket(rows: list[dict], now_ms: int) -> dict[str, Any]:
    """Percorre as observações liquidadas do bucket em ordem e devolve o estado atual."""
    decided = _decided(rows)
    active = False
    since_idx = 0  # início da janela válida após a última liberação
    trigger_idx = -1
    trigger_reason = None
    triggered_at = None
    for i in range(len(decided)):
        if not active:
            window = decided[max(since_idx, i + 1 - ROLLING_WINDOW) : i + 1]
            why = _trigger(window)
            if why:
                active = True
                trigger_idx = i
                trigger_reason = why
                triggered_at = _settled_ms(decided[i])
        else:
            later = decided[trigger_idx + 1 : i + 1]
            elapsed_ok = _settled_ms(decided[i]) - int(triggered_at or 0) >= COOLDOWN_MS
            wr = _win_rate(later)
            if (
                elapsed_ok
                and len(later) >= RECOVERY_MIN_SAMPLES
                and wr is not None
                and wr >= RECOVERY_WIN_RATE
                and _trailing_losses(later) == 0
            ):
                active = False
                since_idx = i + 1
    recent = decided[since_idx:][-ROLLING_WINDOW:] if not active else decided[max(0, trigger_idx + 1 - ROLLING_WINDOW + 1) : trigger_idx + 1]
    after = decided[trigger_idx + 1 :] if active else []
    return {
        "quarantined": active,
        "trigger_reason": trigger_reason if active else None,
        "triggered_at_ms": triggered_at if active else None,
        "cooldown_until_ms": (int(triggered_at) + COOLDOWN_MS) if active and triggered_at is not None else None,
        "samples": len(recent),
        "losses": sum(1 for r in recent if r["result"] == "LOSS"),
        "rolling_win_rate": None if _win_rate(recent) is None else round(_win_rate(recent), 4),
        "trailing_losses": _trailing_losses(recent),
        "shadow_after_trigger": len(after),
        "shadow_after_trigger_win_rate": None if _win_rate(after) is None else round(_win_rate(after), 4),
    }


def _by_bucket(rows: list[dict]) -> dict[tuple[str, str, str], list[dict]]:
    grouped: dict[tuple[str, str, str], list[dict]] = {}
    for r in rows:
        d = r.get("direction")
        if d not in ("COMPRA", "VENDA"):
            continue
        grouped.setdefault((str(r.get("symbol")), str(r.get("timeframe")), str(d)), []).append(r)
    return grouped


def bucket_quarantine_gate(store, symbol: str, timeframe: str, direction: str, now_ms: int) -> dict[str, Any]:
    """Gate determinístico para _maybe_open. Falha aberta somente se não houver dados."""
    if direction not in ("COMPRA", "VENDA"):
        return {"quarantined": False, "bucket": None}
    try:
        rows = store.filter_observations(limit=2000)
    except Exception:
        return {"quarantined": False, "bucket": bucket_key(symbol, timeframe, direction)}
    rows = [r for r in rows if str(r.get("symbol")) == symbol and str(r.get("timeframe")) == timeframe and r.get("direction") == direction]
    state = evaluate_bucket(rows, now_ms)
    state["bucket"] = bucket_key(symbol, timeframe, direction)
    if state["quarantined"]:
        state["reason"] = f"BUCKET_QUARANTINE/STREAK_QUARANTINE: {state['bucket']} em quarentena móvel ({state['trigger_reason']})"
    return state


def bucket_quarantine_snapshot(store, now_ms: int) -> dict[str, Any]:
    rows = store.filter_observations(limit=2000)
    buckets = []
    for (sym, tf, d), items in sorted(_by_bucket(rows).items()):
        st = evaluate_bucket(items, now_ms)
        if st["quarantined"]:
            buckets.append({"bucket": bucket_key(sym, tf, d), "symbol": sym, "timeframe": tf, "direction": d, **st})
    blocked = [r for r in rows if r.get("stage") == BUCKET_QUARANTINE_STAGE]
    settled = [r for r in blocked if r.get("result") in ("WIN", "LOSS", "EMPATE")]
    return {
        "enabled": True,
        "rule": (
            f">= {MIN_LOSSES} perdas na janela móvel de {ROLLING_WINDOW} com acerto < 50%, "
            f"ou >= {CONSECUTIVE_LOSSES} perdas consecutivas; cooldown {COOLDOWN_MS // 60000} min e "
            f"liberação só com >= {RECOVERY_MIN_SAMPLES} sombras posteriores e acerto >= {RECOVERY_WIN_RATE:.0%}"
        ),
        "active_count": len(buckets),
        "active_buckets": buckets,
        "blocks": len(blocked),
        "shadow_losses_avoided": sum(1 for r in settled if r["result"] == "LOSS"),
        "shadow_wins_missed": sum(1 for r in settled if r["result"] == "WIN"),
    }
