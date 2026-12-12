"""Leitura do modelo já validado, por expiração. Não cria um sinal novo."""

from __future__ import annotations

from .auto_paper import ASSUMED_PAYOUT_LABEL, ASSUMED_PAYOUT_RATE
from .probability import expected_value
from .safety import ASSETS

INTERVALS = ("1m", "5m", "15m", "30m")
NOTE = (
    "Análise. Não é sinal certificado. "
    "O sinal só sai de AGUARDAR se o critério já validado liberar. "
    "A maior EV estimada não força COMPRA nem VENDA."
)


def build_analysis(hub, symbol: str) -> dict:
    if symbol not in ASSETS:
        raise ValueError("ativo não autorizado")
    rows = []
    best = None
    validated = "AGUARDAR"
    for interval in INTERVALS:
        panel = hub.probability_panel(interval)
        found = next((row for row in panel.get("rows") or [] if row.get("symbol") == symbol), {})
        suggestion = found.get("suggestion") or "AGUARDAR"
        if suggestion not in ("COMPRA", "VENDA", "AGUARDAR"):
            suggestion = "AGUARDAR"
        if interval == "1m":
            validated = suggestion
        p_up = found.get("p_up")
        p_down = found.get("p_down")
        ev_up = None if p_up is None else expected_value(float(p_up), ASSUMED_PAYOUT_RATE)
        ev_down = None if p_down is None else expected_value(float(p_down), ASSUMED_PAYOUT_RATE)
        tradable = suggestion in ("COMPRA", "VENDA")
        if tradable:
            side, ev = suggestion, ev_up if suggestion == "COMPRA" else ev_down
        else:
            options = [(name, value) for name, value in (("COMPRA", ev_up), ("VENDA", ev_down)) if value is not None]
            side, ev = max(options, key=lambda item: item[1]) if options else ("AGUARDAR", None)
        item = {
            "interval": interval,
            "p_up": p_up,
            "p_down": p_down,
            "suggestion": suggestion,
            "ev_up": ev_up,
            "ev_down": ev_down,
            "estimated_side": side,
            "estimated_ev": ev,
            "tradable": tradable,
        }
        rows.append(item)
        if ev is not None and (best is None or ev > best["estimated_ev"]):
            best = {
                "interval": interval,
                "estimated_side": side,
                "estimated_ev": ev,
                "tradable": tradable,
            }
    return {
        "symbol": symbol,
        "signal": validated,
        "label": "análise — não é sinal certificado",
        "payout_label": ASSUMED_PAYOUT_LABEL,
        "payout_profit_fraction": ASSUMED_PAYOUT_RATE,
        "intervals": rows,
        "best_expiry": best,
        "note": NOTE,
    }
