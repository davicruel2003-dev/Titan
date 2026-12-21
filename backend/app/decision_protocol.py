"""Um protocolo para todos os ativos. Qualquer estágio pode vetar. Nenhum estágio força a entrada."""

from __future__ import annotations

import json
from pathlib import Path

from .auto_paper import ASSUMED_PAYOUT_RATE
from .chart_tools import describe, usefulness
from .desk import adaptive_pause, expectancy, risk_block

CARDS_PATH = Path(__file__).with_name("agents_registry.json")
ORDER = ("a", "b", "c", "d", "e", "f", "g", "h", "i")
EXPIRIES = ("1m", "5m", "15m", "30m")
BUY = "BUY"
SELL = "SELL"
ABSTAIN = "ABSTAIN"


def role_cards() -> list[dict]:
    data = json.loads(CARDS_PATH.read_text(encoding="utf-8"))
    return data if isinstance(data, list) else []


def _card_weight(card: dict, regime: str, stats: dict, expiry: str | None = None) -> float:
    learned = []
    timeframe = str(expiry or "").split(":")[0] or None
    for tool_id in card.get("tools") or []:
        stat = stats.get((tool_id, regime, timeframe)) if timeframe else None
        if stat is None:
            stat = stats.get((tool_id, regime))
        if stat and stat.get("n_oos", 0) >= 20 and stat.get("wilson_lb") is not None:
            lower_bound = float(stat["wilson_lb"])
            learned.append(min(0.5, lower_bound) if stat.get("drift_detected") else lower_bound)
    if learned:
        return sum(learned) / len(learned)
    return float(card.get("default_weight") or 1.0)


def _tool_vote(card: dict, tools: dict, features: dict, regime: str) -> tuple[str, float, str]:
    from .chart_tools import _agrees

    if regime in (card.get("muted_regimes") or []):
        return ABSTAIN, 0.0, f"mudo neste regime: {regime}"
    buy = sell = considered = 0
    for tool_id in card.get("tools") or []:
        if tools.get(tool_id, {}).get("state") == "ignorada":
            continue
        considered += 1
        if _agrees(tool_id, features, "COMPRA", regime):
            buy += 1
        if _agrees(tool_id, features, "VENDA", regime):
            sell += 1
    if not considered or (buy == 0 and sell == 0):
        return ABSTAIN, 0.0, "sem leitura dos instrumentos desta carta"
    if buy > sell:
        return BUY, buy / considered, f"{buy} de {considered} instrumentos a favor de compra"
    if sell > buy:
        return SELL, sell / considered, f"{sell} de {considered} instrumentos a favor de venda"
    return ABSTAIN, 0.0, "instrumentos divididos"


def _agent_votes(cards: list[dict], ctx: dict, stats: dict, wilson_lb, model_side: str | None, p_up: float | None) -> list[dict]:
    features = ctx.get("features") or {}
    regime = ctx.get("regime") or "desconhecido"
    tools = {tool["id"]: tool for tool in ctx.get("tools") or []}
    edge = expectancy(wilson_lb)
    votes = []
    for card in cards:
        weight = _card_weight(card, regime, stats, ctx.get("expiry"))
        agent_id = card["id"]
        if agent_id == "expectativa":
            if edge is None or model_side is None:
                vote, confidence, reason = ABSTAIN, 0.0, "sem limite de Wilson"
            elif edge > 0:
                vote = BUY if model_side == "COMPRA" else SELL
                confidence = min(1.0, edge)
                reason = f"E={edge:.2f} com p no limite inferior"
            else:
                vote, confidence, reason = ABSTAIN, 0.0, "E<=0"
        elif agent_id == "risco":
            vote, confidence, reason = ABSTAIN, 1.0, "o veto de risco é o estágio g"
        elif agent_id == "rede":
            if model_side == "COMPRA":
                vote, confidence, reason = BUY, abs((p_up or 0.5) - 0.5) * 2, "probabilidade calibrada a favor de compra"
            elif model_side == "VENDA":
                vote, confidence, reason = SELL, abs((p_up or 0.5) - 0.5) * 2, "probabilidade calibrada a favor de venda"
            else:
                vote, confidence, reason = ABSTAIN, 0.0, "probabilidade sem lado"
        else:
            vote, confidence, reason = _tool_vote(card, tools, features, regime)
        votes.append({
            "id": agent_id,
            "name": card["name"],
            "vote": vote,
            "confidence": round(confidence, 3),
            "reason": reason,
            "weight": round(weight, 3),
            "mission": card.get("mission"),
        })
    return votes


def _consensus(votes: list[dict]) -> tuple[str | None, float | None]:
    buy = sum(item["weight"] * item["confidence"] for item in votes if item["vote"] == BUY)
    sell = sum(item["weight"] * item["confidence"] for item in votes if item["vote"] == SELL)
    total = buy + sell
    if total <= 0:
        return None, None
    if buy >= sell:
        return "COMPRA", buy / total
    return "VENDA", sell / total


def _model_side(p_up: float | None, threshold: float) -> str | None:
    if p_up is None:
        return None
    if float(p_up) >= threshold:
        return "COMPRA"
    if 1.0 - float(p_up) >= threshold:
        return "VENDA"
    return None


def _expiry(probs: dict | None, side: str | None) -> str:
    from .probability import expected_value

    best = "1m"
    best_ev = None
    if not side:
        return best
    for interval in EXPIRIES:
        p_up = None if not probs else probs.get(interval)
        if p_up is None:
            continue
        p_side = float(p_up) if side == "COMPRA" else 1.0 - float(p_up)
        ev = expected_value(p_side, ASSUMED_PAYOUT_RATE)
        if best_ev is None or ev > best_ev:
            best = interval
            best_ev = ev
    return best


def _stage(stage_id: str, name: str, ok: bool, detail: str, **extra) -> dict:
    row = {"id": stage_id, "name": name, "pass": bool(ok), "detail": detail}
    row.update(extra)
    return row


def run_protocol(snapshot: dict) -> dict:
    """A ordem é fixa. O primeiro veto vira AGUARDAR. Nenhum estágio abre operação sozinho."""
    cards = role_cards()
    symbol = snapshot.get("symbol") or ""
    rows = snapshot.get("rows") or []
    stats = snapshot.get("stats") or {}
    wilson_lb = snapshot.get("wilson_lb")
    p_up = snapshot.get("p_up")
    threshold = float(snapshot.get("threshold") or 0.55)
    model_side = _model_side(p_up, threshold)
    primary_interval = str(snapshot.get("primary_interval") or "1m")
    ctx = describe(rows, symbol=symbol, expiry=primary_interval, method="protocolo", direction=model_side, stats=stats)
    votes = _agent_votes(cards, ctx, stats, wilson_lb, model_side, p_up)
    chart_votes = [item for item in votes if item["id"] not in ("rede", "expectativa", "risco")]
    side, score = _consensus(chart_votes)
    stages = []
    veto = None

    fresh = snapshot.get("fresh", True)
    price = snapshot.get("price")
    market_closed = bool(snapshot.get("market_closed", False))
    if market_closed:
        veto = veto or "mercado fechado"
    elif not snapshot.get("enabled", True):
        veto = veto or "Operar desligado"
    elif not fresh:
        veto = veto or "feed atrasado"
    elif price is None:
        veto = veto or "sem preço real"
    stages.append(_stage("a", "snapshot", veto is None, ctx.get("regime") or "desconhecido", regime=ctx.get("regime"), pattern=ctx.get("pattern")))

    stages.append(_stage("b", "votos", True, f"{sum(1 for item in votes if item['vote'] != ABSTAIN)} votos com lado", votes=votes))
    stages.append(_stage("c", "consenso", side is not None, "sem consenso" if side is None else f"{side} {score:.2f}", consensus=score, side=side))

    disagree = bool(side and model_side and side != model_side)
    if disagree:
        veto = veto or "rede e consenso discordam"
    stages.append(_stage("d", "rede", not disagree, "sem lado da rede" if model_side is None else model_side, p_up=p_up, model=model_side))

    blocked = set(snapshot.get("blocked_keys") or [])
    context_key = ctx.get("context_key")
    quarantined = context_key in blocked
    if quarantined:
        veto = veto or "bloqueado: contexto em quarentena"
    stages.append(_stage("e", "quarentena", not quarantined, context_key or "—"))

    pause_info = adaptive_pause(
        symbol=symbol,
        now_ms=int(snapshot.get("now_ms") or 0),
        settled=snapshot.get("settled") or [],
        wilson_lb=wilson_lb,
        context_key=context_key,
        blocked_keys=blocked,
        loss_context_key=snapshot.get("loss_context_key"),
    )
    if pause_info.get("paused"):
        veto = veto or pause_info["reason"]
    stages.append(_stage("f", "pausa", not pause_info.get("paused"), pause_info.get("reason") or "sem pausa", pause=pause_info))

    risk = risk_block(
        symbol,
        int(snapshot.get("now_ms") or 0),
        float(snapshot.get("balance") or 0),
        snapshot.get("settled") or [],
        snapshot.get("open_trades") or [],
        max_open=int(snapshot["max_open"]) if snapshot.get("max_open") is not None else 3,
    )
    if risk == "stop diário 3%":
        veto = risk
    elif risk:
        veto = veto or risk
    stages.append(_stage("g", "risco", risk is None, risk or "ok"))

    edge = expectancy(wilson_lb)
    margin = float(pause_info.get("margin") or 0.0)
    expectancy_fail = edge is None or edge <= max(0.0, margin)
    if expectancy_fail:
        veto = veto or ("E<=0" if edge is not None else "sem limite de Wilson")
    exp_detail = "sem limite de Wilson" if edge is None else f"E={edge:.2f}"
    stages.append(_stage("h", "expectativa", not expectancy_fail, exp_detail))

    expiry = _expiry(snapshot.get("probs"), side or model_side)
    verdict = "AGUARDAR" if veto or side is None or model_side is None else side
    if verdict not in ("COMPRA", "VENDA"):
        verdict = "AGUARDAR"
    reason = veto or (pause_info["reason"] if pause_info.get("resumed") else f"{verdict} · {expiry}")
    if verdict == "AGUARDAR" and not veto:
        reason = "sem consenso" if side is None else "probabilidade abaixo do limite"
    stages.append(_stage("i", "veredito", verdict in ("COMPRA", "VENDA"), reason, verdict=verdict, expiry=expiry))
    assert [item["id"] for item in stages] == list(ORDER)
    trace = {
        "stages": stages,
        "votes": votes,
        "consensus": score,
        "consensus_side": side,
        "nn_p": p_up,
        "expectancy": edge,
        "final": verdict,
        "reason": reason,
        "expiry": expiry,
        "context_key": context_key,
        "primary_interval": primary_interval,
    }
    return {
        "verdict": verdict,
        "reason": reason,
        "expiry": expiry,
        "primary_interval": primary_interval,
        "pause": pause_info,
        "consensus": score,
        "agreeing": sum(1 for item in votes if item["vote"] != ABSTAIN and ((item["vote"] == BUY and side == "COMPRA") or (item["vote"] == SELL and side == "VENDA"))),
        "votes": [{"id": item["id"], "name": item["name"], "vote": "COMPRA" if item["vote"] == BUY else "VENDA" if item["vote"] == SELL else None, "reason": item["reason"]} for item in votes],
        "trace": trace,
    }


def record_feedback(store, sample: dict) -> dict:
    """O resultado liquidado volta para pesos, ferramentas, amostras, quarentena e pausa."""
    from .quarantine import quarantine_rows

    store.add_learning_sample(sample)
    samples = store.learning_samples()
    settled = store.settled_auto_trades()
    key = sample.get("context_key")
    return {
        "samples": len(samples),
        "usefulness": usefulness(samples),
        "quarantine": quarantine_rows(samples),
        "pause": adaptive_pause(
            symbol=sample.get("symbol") or "",
            now_ms=int(sample.get("recorded_at_ms") or 0),
            settled=settled,
            wilson_lb=None,
            context_key=key,
            blocked_keys={row["context_key"] for row in quarantine_rows(samples) if row["status"] == "bloqueado"},
            loss_context_key=key if sample.get("result") == "LOSS" else None,
        ),
    }
