"""Candles, integridade, agregação e dia civil em America/Sao_Paulo."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import asdict, dataclass
from datetime import datetime
from numbers import Integral
from zoneinfo import ZoneInfo

from .protocol import INTERVAL_MS
from .safety import SafetyError, assert_candle_source

SAO_PAULO = ZoneInfo("America/Sao_Paulo")


@dataclass
class Candle:
    symbol: str
    interval: str
    open_time_ms: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    source: str
    received_at_ms: int
    complete: bool = True
    integrity_ok: bool = True
    issues: tuple[str, ...] = ()

    def content_sha256(self) -> str:
        payload = {
            "symbol": self.symbol,
            "interval": self.interval,
            "open_time_ms": self.open_time_ms,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
            "source": self.source,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()

    def market_content_sha256(self) -> str:
        """Hash dos dados de mercado, sem misturar a proveniência da vela."""
        payload = {
            "symbol": self.symbol,
            "interval": self.interval,
            "open_time_ms": self.open_time_ms,
            "open": self.open,
            "high": self.high,
            "low": self.low,
            "close": self.close,
            "volume": self.volume,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        return hashlib.sha256(raw).hexdigest()

    def domain_metadata(self) -> dict[str, str]:
        """Resolve explicit domain/contract provenance without inferring a valid domain from symbol alone."""
        sym = str(self.symbol or "").strip().upper()
        src = str(self.source or "").strip().upper()
        xglobal_sources = ("LIVE_WS", "REST_HISTORY", "XGLOBAL_WS", "XGLOBAL_REST", "XGLOBAL_OTC", "XGLOBAL_OBSERVATION")
        if sym.endswith(".OTC") and any(tok in src for tok in xglobal_sources):
            return {
                "market_domain": "XGLOBAL_OTC",
                "contract_type": "OTC_BINARY_OPTION",
                "data_source": src or "XGLOBAL_OBSERVATION",
            }
        return {
            "market_domain": "UNKNOWN",
            "contract_type": "UNKNOWN_CONTRACT",
            "data_source": src or "UNKNOWN",
        }

    def to_dict(self) -> dict:
        data = asdict(self)
        data["issues"] = list(self.issues)
        data["sha256"] = self.content_sha256()
        meta = self.domain_metadata()
        data["market_domain"] = meta["market_domain"]
        data["contract_type"] = meta["contract_type"]
        data["data_source"] = meta["data_source"]
        return data


def check_integrity(candle: Candle, *, now_ms: int | None = None) -> Candle:
    issues: list[str] = []
    try:
        assert_candle_source(candle.source)
    except SafetyError as exc:
        issues.append(str(exc))
    bar = INTERVAL_MS.get(candle.interval)
    if bar is None:
        issues.append("intervalo desconhecido")
    else:
        if candle.open_time_ms % bar != 0:
            issues.append("timestamp fora da grade")
        if now_ms is not None and candle.open_time_ms + bar > now_ms:
            issues.append("candle incompleto")
    prices = (candle.open, candle.high, candle.low, candle.close)
    if not all(_finite_positive(p) for p in prices):
        issues.append("preço inválido")
    else:
        if candle.high + 1e-9 < max(candle.open, candle.close, candle.low):
            issues.append("high inconsistente")
        if candle.low - 1e-9 > min(candle.open, candle.close, candle.high):
            issues.append("low inconsistente")
        if candle.high + 1e-9 < candle.low:
            issues.append("high < low")
    if not _finite_nonnegative(candle.volume):
        issues.append("volume inválido")
    ok = not issues
    return Candle(
        symbol=candle.symbol,
        interval=candle.interval,
        open_time_ms=candle.open_time_ms,
        open=candle.open,
        high=candle.high,
        low=candle.low,
        close=candle.close,
        volume=candle.volume,
        source=candle.source,
        received_at_ms=candle.received_at_ms,
        complete="candle incompleto" not in issues,
        integrity_ok=ok,
        issues=tuple(issues),
    )


def _finite_positive(value: float) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number > 0


def _finite_nonnegative(value: float) -> bool:
    try:
        number = float(value)
    except (TypeError, ValueError, OverflowError):
        return False
    return math.isfinite(number) and number >= 0


def session_day(open_time_ms: int) -> str:
    moment = datetime.fromtimestamp(open_time_ms / 1000, tz=SAO_PAULO)
    return moment.date().isoformat()


def has_contiguous_tail(candles: list[Candle], interval: str, count: int) -> bool:
    """Exige uma sequência temporal contínua no final da série, sem atravessar lacunas."""
    bar = INTERVAL_MS.get(interval)
    if bar is None or count <= 0 or len(candles) < count:
        return False
    tail = candles[-count:]
    for previous, current in zip(tail, tail[1:]):
        if current.symbol != previous.symbol or current.interval != interval:
            return False
        if current.open_time_ms - previous.open_time_ms != bar:
            return False
    for item in tail:
        if item.interval != interval or not item.complete or not item.integrity_ok:
            return False
        # Flags persistidos não substituem a validação dos dados e do horário
        # efetivo de recebimento no momento em que a vela foi observada.
        checked = check_integrity(item, now_ms=item.received_at_ms)
        if not checked.complete or not checked.integrity_ok:
            return False
    return True


def has_live_contiguous_tail(candles: list[Candle], interval: str, count: int) -> bool:
    """Exige cauda temporal contínua composta exclusivamente por candles LIVE_WS."""
    if not has_contiguous_tail(candles, interval, count):
        return False
    return all(c.source == "LIVE_WS" for c in candles[-count:])


def has_xglobal_observed_contiguous_tail(candles: list[Candle], interval: str, count: int) -> bool:
    """Cauda contínua de candles reais da X Global: LIVE_WS ou REST_HISTORICAL fechado.

    REST_HISTORICAL não é reclassificado como LIVE_WS. Fontes desconhecidas ou mistas
    com origem não observada continuam recusadas.
    """
    if not has_contiguous_tail(candles, interval, count):
        return False
    return all(c.source in ("LIVE_WS", "REST_HISTORICAL") for c in candles[-count:])


def aggregate(candles: list[Candle], target: str) -> list[Candle]:
    """Agrega M1 fechados e íntegros. Baldes incompletos são descartados."""
    if target not in INTERVAL_MS:
        raise SafetyError("intervalo alvo inválido")
    bar = INTERVAL_MS[target]
    base = INTERVAL_MS["1m"]
    need = bar // base
    usable: list[Candle] = []
    for candle in candles:
        if (
            candle.interval != "1m"
            or not candle.complete
            or not candle.integrity_ok
            or candle.open_time_ms % base != 0
        ):
            continue
        # Não confiar apenas nos flags persistidos: revalidar OHLCV, origem,
        # alinhamento e fechamento de cada M1 antes de compor um timeframe maior.
        checked = check_integrity(candle, now_ms=candle.received_at_ms)
        if checked.complete and checked.integrity_ok:
            usable.append(checked)
    usable.sort(key=lambda c: (c.symbol, c.open_time_ms))
    # Separar por ativo e início do intervalo: uma lista contendo vários
    # símbolos deve gerar agregações independentes, nunca misturar nem descartar
    # um ativo válido por causa de outro.
    buckets: dict[tuple[str, int], list[Candle]] = {}
    for candle in usable:
        start = (candle.open_time_ms // bar) * bar
        buckets.setdefault((candle.symbol, start), []).append(candle)
    out: list[Candle] = []
    for (symbol, start), group in sorted(buckets.items()):
        expected = [start + i * base for i in range(need)]
        have = {c.open_time_ms for c in group}
        if have != set(expected) or len(group) != need:
            continue
        group.sort(key=lambda c: c.open_time_ms)
        sources = {c.source for c in group}
        source = ("LIVE_WS" if sources == {"LIVE_WS"} else
                  "REST_HISTORICAL" if sources == {"REST_HISTORICAL"} else "MIXED")
        merged = Candle(
            symbol=group[0].symbol,
            interval=target,
            open_time_ms=start,
            open=group[0].open,
            high=max(c.high for c in group),
            low=min(c.low for c in group),
            close=group[-1].close,
            volume=sum(c.volume for c in group),
            source=source,
            received_at_ms=max(c.received_at_ms for c in group),
            complete=True,
        )
        checked = check_integrity(merged, now_ms=merged.received_at_ms)
        if checked.integrity_ok:
            out.append(checked)
    return out


class MinuteBuilder:
    """Acumula microbarras do WebSocket numa vela M1. Não inventa minutos faltantes."""

    def __init__(self, symbol: str):
        self.symbol = symbol
        self.current: dict | None = None
        self.gaps: list[int] = []
        self._discard_bucket: int | None = None
        self._last_event_time_ms: int | None = None
        self._last_bucket_ms: int | None = None
        # Reentregas idênticas podem chegar fora de ordem dentro do mesmo minuto.
        # Guardar fingerprints do balde inteiro evita somar volume duplicado.
        self._seen_event_fingerprints: set[tuple] = set()
        self.last_update_accepted = False

    def discard_forming_after_disconnect(self) -> None:
        """Descarta a barra parcial e impede completá-la com dados pós-reconexão."""
        if self.current is not None:
            self._discard_bucket = int(self.current["open_time_ms"])
            self._last_bucket_ms = self._discard_bucket if self._last_bucket_ms is None else max(self._last_bucket_ms, self._discard_bucket)
            self.gaps.append(self._discard_bucket)
            self.current = None

    def update(self, micro: dict, received_at_ms: int) -> list[Candle]:
        self.last_update_accepted = False
        try:
            raw_event_time_ms = micro["time_ms"]
            if isinstance(raw_event_time_ms, bool) or not isinstance(raw_event_time_ms, Integral):
                return []
            event_time_ms = int(raw_event_time_ms)
            open_px = float(micro["open"])
            high_px = float(micro["high"])
            low_px = float(micro["low"])
            close_px = float(micro["close"])
            if micro.get("volume_present", True) is False or micro.get("volume") is None:
                return []
            volume = float(micro["volume"])
        except (KeyError, TypeError, ValueError, OverflowError):
            return []
        if event_time_ms < 0 or not all(math.isfinite(v) and v > 0 for v in (open_px, high_px, low_px, close_px)):
            return []
        if high_px < max(open_px, close_px) or low_px > min(open_px, close_px) or high_px < low_px:
            return []
        if not math.isfinite(volume) or volume < 0:
            return []
        fingerprint = (event_time_ms, open_px, high_px, low_px, close_px, volume)
        bucket = (event_time_ms // 60_000) * 60_000
        closed: list[Candle] = []
        # Watermarks persistem mesmo quando current é encerrado ou descartado.
        # Eventos antigos não podem reabrir um minuto anterior nem reescrever OHLCV.
        if self._last_event_time_ms is not None and event_time_ms < self._last_event_time_ms:
            return closed
        if self._last_bucket_ms is not None and bucket < self._last_bucket_ms:
            return closed
        # Uma retransmissão idêntica não pode somar volume, mesmo se outro
        # evento do mesmo minuto tiver chegado entre a primeira cópia e a repetição.
        if fingerprint in self._seen_event_fingerprints:
            return closed
        if self._discard_bucket is not None:
            if bucket <= self._discard_bucket:
                return closed
            step = self._discard_bucket + 60_000
            while step < bucket:
                self.gaps.append(step)
                step += 60_000
            self._discard_bucket = None
        if self.current is not None and bucket > self.current["open_time_ms"]:
            current_bucket = int(self.current["open_time_ms"])
            if bucket == current_bucket + 60_000:
                closed.append(self._finish(received_at_ms))
            else:
                # A barra anterior ficou parcial durante a interrupção: não rotular
                # como candle completo nem persistir OHLC incompleto.
                self.gaps.append(current_bucket)
                step = current_bucket + 60_000
                while step < bucket:
                    self.gaps.append(step)
                    step += 60_000
            self.current = None
        if bucket < (self.current["open_time_ms"] if self.current else bucket):
            return closed
        if self.current is None or self.current["open_time_ms"] != bucket:
            self._seen_event_fingerprints.clear()
            self.current = {
                "open_time_ms": bucket,
                "open": open_px,
                "high": high_px,
                "low": low_px,
                "close": close_px,
                "volume": volume,
            }
        else:
            cur = self.current
            cur["high"] = max(cur["high"], high_px)
            cur["low"] = min(cur["low"], low_px)
            cur["close"] = close_px
            cur["volume"] += volume
        self._seen_event_fingerprints.add(fingerprint)
        self.last_update_accepted = True
        self._last_event_time_ms = event_time_ms
        self._last_bucket_ms = bucket if self._last_bucket_ms is None else max(self._last_bucket_ms, bucket)
        return closed

    def _finish(self, received_at_ms: int) -> Candle:
        cur = self.current
        assert cur is not None
        candle = Candle(
            symbol=self.symbol,
            interval="1m",
            open_time_ms=cur["open_time_ms"],
            open=cur["open"],
            high=cur["high"],
            low=cur["low"],
            close=cur["close"],
            volume=cur["volume"],
            source="LIVE_WS",
            received_at_ms=received_at_ms,
            complete=True,
        )
        return check_integrity(candle, now_ms=received_at_ms)

    def snapshot_forming(self) -> dict | None:
        if not self.current:
            return None
        return {"symbol": self.symbol, "interval": "1m", "forming": True, **self.current}
