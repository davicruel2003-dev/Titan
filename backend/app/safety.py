"""Controles de segurança. Não há caminho de ordem real neste processo."""

from __future__ import annotations

PAPER_ONLY = "ACTIVE"
XGLOBAL_ONLY = "ACTIVE"
SHADOW_ONLY = True
REAL_ORDERS = 0
LIVE_EXECUTION = "DISABLED"
EXTERNAL_FALLBACKS_DISABLED = True
EXTENSION_TAMPERMONKEY = "DISCONTINUED"
MARTINGALE = "1.0x_HARD_BLOCKED"
KELLY = "LOCKED_PENDING_80PCT_CERTIFICATION"
SYNTHETIC_DATA = "PROHIBITED"
AUTHENTICATED_PAYOUT = None
PAYOUT_LABEL = "NÃO AUTENTICADO"
HYPOTHETICAL_MARK = "HIPOTÉTICO — NÃO AUTENTICADO"
MISSION_1000_UNLOCKED = False

AGGREGATOR_HOST = "symbol-prices-aggregator.mybrokerdev.com"
WS_URL = "wss://symbol-ws.mybrokerdev.com/ws?slot=mybroker-8"
SLOT = "mybroker-8"
MARKET = "otc"
CANDLE_SOURCES = frozenset({"LIVE_WS", "REST_HISTORICAL", "MIXED"})

ASSETS = (
    "ADAUSDT.OTC",
    "BTCUSDT.OTC",
    "ETHUSDT.OTC",
    "SOLUSDT.OTC",
    "XRPUSDT.OTC",
    "EURUSD.OTC",
    "GBPUSD.OTC",
    "EURGBP.OTC",
    "USDJPY.OTC",
    "GOOGLUSDT.OTC",
)

UNKNOWN_ASSET_MESSAGE = "ATIVO NÃO RECONHECIDO — GRÁFICO NÃO ALTERADO."
INSUFFICIENT = "NOT_CERTIFIED — EVIDÊNCIA INSUFICIENTE"


class SafetyError(RuntimeError):
    pass


class MartingaleBlocked(SafetyError):
    pass


class KellyLocked(SafetyError):
    pass


class MissionLocked(SafetyError):
    pass


def safety_snapshot() -> dict:
    return {
        "PAPER_ONLY": PAPER_ONLY,
        "XGLOBAL_ONLY": XGLOBAL_ONLY,
        "SHADOW_ONLY": SHADOW_ONLY,
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "EXTERNAL_FALLBACKS_DISABLED": EXTERNAL_FALLBACKS_DISABLED,
        "EXTENSION_TAMPERMONKEY": EXTENSION_TAMPERMONKEY,
        "MARTINGALE": MARTINGALE,
        "KELLY": KELLY,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "payout_autenticado": PAYOUT_LABEL,
        "mission_1000_unlocked": MISSION_1000_UNLOCKED,
        "context_is_not_a_price_source": True,
    }


def assert_candle_source(source: str) -> None:
    if source not in CANDLE_SOURCES:
        raise SafetyError(f"fonte de candle recusada: {source}")


def kelly_fraction(*_args, **_kwargs):
    raise KellyLocked(KELLY)


def assert_no_stake_increase_after_loss(previous: float, proposed: float, last_was_loss: bool) -> float:
    if proposed < 0:
        raise SafetyError("stake negativa")
    if last_was_loss and proposed > previous + 1e-9:
        raise MartingaleBlocked(MARTINGALE)
    if proposed > previous + 1e-9 and last_was_loss:
        raise MartingaleBlocked(MARTINGALE)
    return proposed
