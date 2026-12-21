"""Portões do desk e o voto dos 10 agentes. Sem número inventado e sem filtro ao vivo de consenso."""

from __future__ import annotations

from .auto_paper import ASSUMED_PAYOUT_RATE
from .candles import session_day
from .chart_tools import describe
from .protocol import INTERVAL_MS

DAY_STOP = 0.03
MAX_OPEN = 3
MARGIN_STEP = 0.01

AGENTS = (
    ("tendencia", "Tendência", ("trendline", "ema", "sma", "macd", "adx", "channel")),
    ("sr", "S/R", ("sr", "fibonacci", "pivots", "donchian")),
    ("anatomia", "Anatomia de vela", ("anatomy",)),
    ("padroes", "Padrões", ("engulfing", "pin_bar", "doji", "hammer", "shooting_star", "inside_bar", "outside_bar", "three_soldiers", "three_crows")),
    ("momentum", "Momentum", ("rsi", "stoch")),
    ("volatilidade", "Volatilidade", ("atr", "bollinger", "keltner", "volume")),
    ("regime", "Regime", ("regime",)),
    ("expectativa", "Expectativa", ()),
    ("risco", "Portão de risco", ()),
    ("rede", "Rede neural", ()),
)


def expectancy(lower: float | None, payout: float | None = ASSUMED_PAYOUT_RATE) -> float | None:
    """E = p·payout − (1−p). p é o limite inferior de Wilson. Sem p, não há E."""
    if lower is None or payout is None:
        return None
    p = float(lower)
    b = float(payout)
    return p * b - (1.0 - p)


def wilson_lower(row: dict | None) -> float | None:
    """Limite inferior do acerto direcional no holdout independente.

    Não usa band (frequência de alta em uma faixa de probabilidade) nem
    walk-forward agregado como substituto do holdout. O holdout já contabiliza
    corretamente acertos de COMPRA e VENDA; se não houver amostra, não há edge.
    """
    if not row:
        return None
    source = row.get("holdout_suggestions") or {}
    if int(source.get("n") or 0) <= 0:
        return None
    interval = source.get("wilson95")
    if not interval or interval[0] is None:
        return None
    return float(interval[0])


def risk_block(
    symbol: str,
    now_ms: int,
    balance: float,
    settled: list[dict],
    open_trades: list[dict],
    max_open: int = MAX_OPEN,
) -> str | None:
    today = session_day(int(now_ms))
    pnl_today = 0.0
    for trade in settled:
        closed = int(trade.get("closed_at_ms") or 0)
        if closed and session_day(closed) == today:
            pnl_today += float(trade.get("pnl") or 0)
    start = float(balance) - pnl_today
    if start > 0 and (start - float(balance)) / start >= DAY_STOP:
        return "stop diário 3%"
    open_symbols = [trade.get("symbol") for trade in open_trades if trade.get("result") in (None, "")]
    if symbol in open_symbols:
        return "já existe paper aberto neste ativo"
    limit = max(0, int(max_open))
    if len(open_trades) >= limit:
        return "limite de operações abertas"
    return None


def _symbol_rows(settled: list[dict], symbol: str) -> list[dict]:
    rows = [
        trade for trade in settled
        if trade.get("symbol") == symbol and trade.get("result") in ("WIN", "LOSS") and trade.get("closed_at_ms")
    ]
    rows.sort(key=lambda trade: int(trade["closed_at_ms"]))
    return rows


def loss_streak(settled: list[dict], symbol: str) -> int:
    streak = 0
    for trade in reversed(_symbol_rows(settled, symbol)):
        if trade["result"] != "LOSS":
            break
        streak += 1
    return streak


def adaptive_pause(
    *,
    symbol: str,
    now_ms: int,
    settled: list[dict],
    wilson_lb: float | None,
    context_key: str | None,
    blocked_keys: set[str] | None = None,
    loss_context_key: str | None = None,
    payout: float = ASSUMED_PAYOUT_RATE,
) -> dict:
    """Pausa depois de um loss e solta quando a borda, o contexto e uma vela fechada permitem."""
    rows = _symbol_rows(settled, symbol)
    if not rows or rows[-1]["result"] != "LOSS":
        return {"paused": False, "resumed": False, "label": None, "remaining_ms": 0, "reason": None}
    loss = rows[-1]
    closed = int(loss["closed_at_ms"])
    bar = INTERVAL_MS.get(loss.get("interval") or "1m", 60_000) * max(1, int(loss.get("horizon") or 1))
    remaining = max(0, closed + bar - int(now_ms))
    floor_ok = remaining == 0
    streak = loss_streak(settled, symbol)
    margin = MARGIN_STEP * max(streak, 1)
    edge = expectancy(wilson_lb, payout)
    edge_ok = edge is not None and edge > margin
    same = bool(loss_context_key and context_key and loss_context_key == context_key)
    quarantined = bool(same and loss_context_key in (blocked_keys or set()))
    context_ok = not quarantined
    if floor_ok and edge_ok and context_ok:
        return {
            "paused": False,
            "resumed": True,
            "label": None,
            "remaining_ms": 0,
            "margin": margin,
            "reason": f"RETORNO: chance alta (p_lb={float(wilson_lb):.2f}, E={float(edge):.2f})",
        }
    label = f"{max(1, int(remaining / 1000))}s" if remaining else "pausado"
    return {
        "paused": True,
        "resumed": False,
        "label": label,
        "remaining_ms": remaining,
        "margin": margin,
        "reason": f"PAUSA: loss em {symbol}",
    }


def _family_vote(tool_ids: tuple[str, ...], tools: dict, features: dict, regime: str) -> str | None:
    from .chart_tools import _agrees

    buy = sell = 0
    for tool_id in tool_ids:
        if tools.get(tool_id, {}).get("state") == "ignorada":
            continue
        if _agrees(tool_id, features, "COMPRA", regime):
            buy += 1
        if _agrees(tool_id, features, "VENDA", regime):
            sell += 1
    if buy > sell and buy:
        return "COMPRA"
    if sell > buy and sell:
        return "VENDA"
    return None


def agent_votes(rows: list[dict], *, wilson: float | None, model_suggestion: str | None, risk_ok: bool) -> dict:
    ctx = describe(rows, symbol="", expiry="1m", method="scanner")
    features = ctx["features"]
    regime = ctx["regime"]
    tools = {tool["id"]: tool for tool in ctx["tools"]}
    edge = expectancy(wilson)
    model = model_suggestion if model_suggestion in ("COMPRA", "VENDA") else None
    votes = []
    for agent_id, name, tool_ids in AGENTS:
        if agent_id == "expectativa":
            vote = model if edge is not None and edge > 0 else None
        elif agent_id == "risco":
            vote = model if risk_ok and model else None
        elif agent_id == "rede":
            vote = model
        else:
            vote = _family_vote(tool_ids, tools, features, regime)
        votes.append({"id": agent_id, "name": name, "vote": vote})
    buy = sum(1 for item in votes if item["vote"] == "COMPRA")
    sell = sum(1 for item in votes if item["vote"] == "VENDA")
    if buy == 0 and sell == 0:
        consensus = None
        side = None
    elif buy >= sell:
        consensus = buy / 10.0
        side = "COMPRA"
    else:
        consensus = sell / 10.0
        side = "VENDA"
    return {
        "votes": votes,
        "consensus": consensus,
        "consensus_side": side,
        "agreeing": max(buy, sell),
        "expectancy": edge,
        "regime": regime,
        "pattern": ctx["pattern"],
    }
