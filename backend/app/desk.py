"""Portões do desk e o voto dos 10 agentes. Sem número inventado e sem filtro ao vivo de consenso."""

from __future__ import annotations

from .auto_paper import ASSUMED_PAYOUT_RATE
from .candles import session_day
from .chart_tools import describe

DAY_STOP = 0.03
COOLDOWN_MS = 30 * 60 * 1000
MAX_OPEN = 3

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
    if not row:
        return None
    for key in ("band", "holdout_suggestions", "walkforward_suggestions"):
        src = row.get(key) or {}
        if not int(src.get("n") or 0):
            continue
        interval = src.get("wilson95")
        if interval and interval[0] is not None:
            return float(interval[0])
    return None


def risk_block(symbol: str, now_ms: int, balance: float, settled: list[dict], open_trades: list[dict]) -> str | None:
    today = session_day(int(now_ms))
    pnl_today = 0.0
    for trade in settled:
        closed = int(trade.get("closed_at_ms") or 0)
        if closed and session_day(closed) == today:
            pnl_today += float(trade.get("pnl") or 0)
    start = float(balance) - pnl_today
    if start > 0 and (start - float(balance)) / start >= DAY_STOP:
        return "stop diário 3%"
    last_loss = 0
    for trade in settled:
        if trade.get("symbol") == symbol and trade.get("result") == "LOSS":
            last_loss = max(last_loss, int(trade.get("closed_at_ms") or 0))
    if last_loss and 0 <= int(now_ms) - last_loss < COOLDOWN_MS:
        return "cooldown após loss"
    open_symbols = [trade.get("symbol") for trade in open_trades if trade.get("result") in (None, "")]
    if symbol in open_symbols:
        return "já existe paper aberto neste ativo"
    if len(open_trades) >= MAX_OPEN:
        return "limite de operações abertas"
    return None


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
