"""Infraestrutura experimental de dados e pesquisa de microestrutura (Ciclos 36-39).

Regras inegociáveis:
- Não conecta à corretora, não utiliza credenciais, não ativa coleta em produção.
- Reutiliza o contrato estrito de quote_tick_contract.py sem duplicá-lo.
- Nunca fabrica ticks de mercado para validação preditiva; o simulador incluso
  é explicitamente rotulado como SYNTHETIC_TEST_ONLY para testes unitários.
- Nunca infere volume negociado a partir do campo volume da XGlobal (semântica desconhecida).
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import math
from typing import Any, Mapping, Sequence

import numpy as np

from .prospective_observation import (
    HOLDOUT_STATUS,
    LIVE_COLLECTION_ENABLED,
    LIVE_EXECUTION_MODE,
    REAL_ORDERS_LIMIT,
)
from .quote_tick_contract import QuoteTick, parse_quote_tick

VOLUME_SEMANTICS_STATUS = "UNKNOWN_DO_NOT_INFER_TRADED_VOLUME"
XGLOBAL_OFFICIAL_TICK_API_DOCUMENTED = False


def canonical_payload_sha256(payload: Mapping[str, Any]) -> str:
    """Calcula SHA-256 determinístico sobre JSON canônico sem mutar o payload."""
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


@dataclass(frozen=True)
class RawMarketEventEnvelope:
    """Envelope imutável de evento bruto de mercado (Ciclo 38)."""

    symbol: str
    source_id: str
    event_kind: str
    sequence: int
    provider_time_ms: int
    received_at_ms: int
    raw_payload: dict[str, Any]
    payload_sha256: str
    is_synthetic_test_only: bool = False

    @property
    def latency_ms(self) -> int:
        return self.received_at_ms - self.provider_time_ms


def build_raw_event_envelope(
    raw_payload: Mapping[str, Any],
    *,
    symbol: str,
    source_id: str,
    event_kind: str,
    sequence: int,
    provider_time_ms: int,
    received_at_ms: int,
    is_synthetic_test_only: bool = False,
) -> RawMarketEventEnvelope:
    """Cria envelope imutável preservando payload bruto, timestamps e hash SHA-256."""
    if not isinstance(raw_payload, Mapping):
        raise ValueError("INVALID_RAW_PAYLOAD")
    if not isinstance(symbol, str) or not symbol.strip():
        raise ValueError("INVALID_SYMBOL")
    if not isinstance(source_id, str) or not source_id.strip():
        raise ValueError("INVALID_SOURCE_ID")
    if not isinstance(event_kind, str) or not event_kind.strip():
        raise ValueError("INVALID_EVENT_KIND")
    for name, val in (
        ("sequence", sequence),
        ("provider_time_ms", provider_time_ms),
        ("received_at_ms", received_at_ms),
    ):
        if isinstance(val, bool) or not isinstance(val, int) or val < 0:
            raise ValueError(f"INVALID_{name.upper()}")

    frozen_payload = json.loads(json.dumps(dict(raw_payload), ensure_ascii=True))
    digest = canonical_payload_sha256(frozen_payload)
    return RawMarketEventEnvelope(
        symbol=symbol.strip(),
        source_id=source_id.strip(),
        event_kind=event_kind.strip(),
        sequence=sequence,
        provider_time_ms=provider_time_ms,
        received_at_ms=received_at_ms,
        raw_payload=frozen_payload,
        payload_sha256=digest,
        is_synthetic_test_only=bool(is_synthetic_test_only),
    )


@dataclass
class ExperimentalDataCollector:
    """Coletor experimental isolado em memória (Ciclo 38).

    - Nunca modifica dados originais.
    - Detecta duplicações (sequência/hash), lacunas de sequência, lacunas temporais,
      latência e desconexões/reconexões.
    - Exige allow_synthetic_for_tests=True para aceitar eventos de simulador de teste.
    """

    expected_interval_ms: int = 1_000
    max_gap_ms: int = 5_000
    allow_synthetic_for_tests: bool = False
    events: list[RawMarketEventEnvelope] = field(default_factory=list)
    duplicates: list[dict[str, Any]] = field(default_factory=list)
    gaps: list[dict[str, Any]] = field(default_factory=list)
    disconnects: list[dict[str, Any]] = field(default_factory=list)
    _seen_keys: set[tuple[str, int, str]] = field(default_factory=set)
    _last_by_symbol: dict[str, RawMarketEventEnvelope] = field(default_factory=dict)

    def record_disconnect(self, *, at_ms: int, reason: str, reconnected_at_ms: int | None = None) -> None:
        if isinstance(at_ms, bool) or not isinstance(at_ms, int) or at_ms < 0:
            raise ValueError("INVALID_DISCONNECT_TIME")
        downtime_ms = None
        if reconnected_at_ms is not None:
            if isinstance(reconnected_at_ms, bool) or not isinstance(reconnected_at_ms, int) or reconnected_at_ms < at_ms:
                raise ValueError("INVALID_RECONNECT_TIME")
            downtime_ms = reconnected_at_ms - at_ms
        self.disconnects.append(
            {
                "at_ms": at_ms,
                "reason": str(reason or "UNKNOWN"),
                "reconnected_at_ms": reconnected_at_ms,
                "downtime_ms": downtime_ms,
            }
        )

    def ingest(self, envelope: RawMarketEventEnvelope) -> dict[str, Any]:
        if envelope.is_synthetic_test_only and not self.allow_synthetic_for_tests:
            raise ValueError("SYNTHETIC_EVENTS_PROHIBITED_IN_NON_TEST_COLLECTOR")

        key = (envelope.symbol, envelope.sequence, envelope.payload_sha256)
        if key in self._seen_keys:
            dup = {
                "symbol": envelope.symbol,
                "sequence": envelope.sequence,
                "payload_sha256": envelope.payload_sha256,
                "reason": "EXACT_DUPLICATE",
            }
            self.duplicates.append(dup)
            return {"accepted": False, "status": "DUPLICATE", "detail": dup}

        prev = self._last_by_symbol.get(envelope.symbol)
        detected_gaps: list[dict[str, Any]] = []
        if prev is not None:
            if envelope.sequence <= prev.sequence:
                dup = {
                    "symbol": envelope.symbol,
                    "sequence": envelope.sequence,
                    "previous_sequence": prev.sequence,
                    "reason": "DUPLICATE_OR_REGRESSIVE_SEQUENCE",
                }
                self.duplicates.append(dup)
                return {"accepted": False, "status": "DUPLICATE_OR_OUT_OF_ORDER", "detail": dup}
            if envelope.sequence > prev.sequence + 1:
                g = {
                    "symbol": envelope.symbol,
                    "kind": "SEQUENCE_GAP",
                    "missing_count": envelope.sequence - prev.sequence - 1,
                    "from_sequence": prev.sequence,
                    "to_sequence": envelope.sequence,
                }
                self.gaps.append(g)
                detected_gaps.append(g)
            dt = envelope.provider_time_ms - prev.provider_time_ms
            if dt < 0:
                dup = {
                    "symbol": envelope.symbol,
                    "provider_time_ms": envelope.provider_time_ms,
                    "previous_time_ms": prev.provider_time_ms,
                    "reason": "TIMESTAMP_REGRESSION",
                }
                self.duplicates.append(dup)
                return {"accepted": False, "status": "TIMESTAMP_REGRESSION", "detail": dup}
            if dt > self.max_gap_ms:
                g = {
                    "symbol": envelope.symbol,
                    "kind": "TIME_GAP",
                    "gap_ms": dt,
                    "from_ms": prev.provider_time_ms,
                    "to_ms": envelope.provider_time_ms,
                }
                self.gaps.append(g)
                detected_gaps.append(g)

        self._seen_keys.add(key)
        self._last_by_symbol[envelope.symbol] = envelope
        self.events.append(envelope)
        return {"accepted": True, "status": "ACCEPTED", "gaps": detected_gaps, "latency_ms": envelope.latency_ms}

    def integrity_summary(self) -> dict[str, Any]:
        latencies = [e.latency_ms for e in self.events]
        if latencies:
            arr = np.asarray(latencies, dtype=float)
            lat_stats = {
                "min_ms": int(np.min(arr)),
                "p50_ms": float(np.percentile(arr, 50)),
                "p95_ms": float(np.percentile(arr, 95)),
                "max_ms": int(np.max(arr)),
                "negative_skew_count": int(np.sum(arr < 0)),
            }
        else:
            lat_stats = {"min_ms": None, "p50_ms": None, "p95_ms": None, "max_ms": None, "negative_skew_count": 0}
        return {
            "accepted_count": len(self.events),
            "duplicate_or_rejected_count": len(self.duplicates),
            "gap_count": len(self.gaps),
            "disconnect_count": len(self.disconnects),
            "latency": lat_stats,
            "guardrails": {
                "REAL_ORDERS": REAL_ORDERS_LIMIT,
                "LIVE_EXECUTION": LIVE_EXECUTION_MODE,
                "HOLDOUT": HOLDOUT_STATUS,
                "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
            },
        }


class DeterministicQuoteTestSimulator:
    """Simulador determinístico ESTRITAMENTE para testes unitários de contrato (Ciclo 38).

    NUNCA usar como dado de mercado nem para certificação preditiva.
    """

    SYNTHETIC_TEST_ONLY = True

    def __init__(self, *, symbol: str = "EURUSD.OTC", source_id: str = "UNIT_TEST_SIMULATOR_ONLY"):
        self.symbol = symbol
        self.source_id = source_id

    def generate_envelopes(
        self,
        *,
        count: int = 10,
        start_ms: int = 1_700_000_000_000,
        step_ms: int = 1_000,
        base_bid: float = 1.1000,
        spread: float = 0.0002,
        latency_ms: int = 15,
    ) -> list[RawMarketEventEnvelope]:
        out: list[RawMarketEventEnvelope] = []
        for i in range(int(count)):
            t_ms = start_ms + i * step_ms
            bid = round(base_bid + 0.0001 * math.sin(i * 0.5), 6)
            ask = round(bid + spread, 6)
            payload = {
                "symbol": self.symbol,
                "event_time_ms": t_ms,
                "received_at_ms": t_ms + latency_ms,
                "bid": bid,
                "ask": ask,
                "sequence": i + 1,
                "source_id": self.source_id,
            }
            parse_quote_tick(payload, expected_symbol=self.symbol)
            out.append(
                build_raw_event_envelope(
                    payload,
                    symbol=self.symbol,
                    source_id=self.source_id,
                    event_kind="quote.tick.test_only",
                    sequence=i + 1,
                    provider_time_ms=t_ms,
                    received_at_ms=t_ms + latency_ms,
                    is_synthetic_test_only=True,
                )
            )
        return out


def extract_quote_microstructure(ticks: Sequence[QuoteTick]) -> dict[str, Any]:
    """Extrai métricas causais de microestrutura quando houver QuoteTicks reais bid/ask.

    Não infere volume negociado nem profundidade L2 (ausentes em QuoteTick L1).
    """
    n = len(ticks)
    if n < 3:
        return {
            "available": False,
            "reason": "INSUFFICIENT_TICKS",
            "count": n,
            "volume_semantics": VOLUME_SEMANTICS_STATUS,
            "order_book_depth_available": False,
        }
    mids = np.array([t.midpoint for t in ticks], dtype=float)
    spreads = np.array([t.spread for t in ticks], dtype=float)
    times = np.array([t.event_time_ms for t in ticks], dtype=float)
    dt_s = np.maximum(np.diff(times) / 1000.0, 1e-3)
    dmid = np.diff(mids)
    vel = dmid / dt_s
    accel = np.diff(vel) / dt_s[1:] if len(vel) >= 2 else np.array([0.0])

    up_ticks = int(np.sum(dmid > 0))
    dn_ticks = int(np.sum(dmid < 0))
    denom = max(up_ticks + dn_ticks, 1)
    directional_pressure = (up_ticks - dn_ticks) / float(denom)

    total_span_s = max((times[-1] - times[0]) / 1000.0, 1e-3)
    tick_rate_hz = (n - 1) / total_span_s

    mean_spread = float(np.mean(spreads))
    spread_change = float((spreads[-1] - spreads[0]) / max(mean_spread, 1e-12))
    sign_flips = int(np.sum((dmid[1:] * dmid[:-1]) < 0)) if len(dmid) >= 2 else 0
    rapid_reversal_ratio = sign_flips / float(max(len(dmid) - 1, 1))

    return {
        "available": True,
        "count": n,
        "mean_spread": mean_spread,
        "spread_change_rel": spread_change,
        "tick_rate_hz": float(tick_rate_hz),
        "price_velocity_last": float(vel[-1]),
        "price_acceleration_last": float(accel[-1]),
        "directional_quote_pressure": float(directional_pressure),
        "rapid_reversal_ratio": float(rapid_reversal_ratio),
        "volume_semantics": VOLUME_SEMANTICS_STATUS,
        "order_book_depth_available": False,
    }


OHLCV_MICROSTRUCTURE_PROXY_NAMES: tuple[str, ...] = (
    "ms_clv_pressure",
    "ms_wick_asymmetry",
    "ms_body_efficiency",
    "ms_range_compression_5_20",
    "ms_price_accel_3",
    "ms_reversal_whipsaw_5",
    "ms_false_breakout_sweep_up",
    "ms_false_breakout_sweep_dn",
    "ms_gap_continuity",
)


def extract_ohlcv_microstructure_proxies(
    o: np.ndarray,
    h: np.ndarray,
    l: np.ndarray,
    c: np.ndarray,
) -> tuple[np.ndarray, tuple[str, ...]]:
    """Extrai proxies causais de microestrutura estritamente a partir de OHLC real.

    - 100% causal: a linha t usa exclusivamente barras <= t.
    - Ignora propositalmente o campo volume (semântica desconhecida na XGlobal).
    """
    o = np.asarray(o, dtype=float)
    h = np.asarray(h, dtype=float)
    l = np.asarray(l, dtype=float)
    c = np.asarray(c, dtype=float)
    n = len(c)
    out = np.zeros((n, len(OHLCV_MICROSTRUCTURE_PROXY_NAMES)), dtype=float)
    if n == 0:
        return out, OHLCV_MICROSTRUCTURE_PROXY_NAMES

    rng = np.maximum(h - l, 1e-12)
    body = c - o
    upper_wick = np.maximum(h - np.maximum(o, c), 0.0)
    lower_wick = np.maximum(np.minimum(o, c) - l, 0.0)

    clv = ((c - l) - (h - c)) / rng
    wick_asym = (lower_wick - upper_wick) / rng
    body_eff = body / rng

    cs = np.cumsum(np.insert(rng, 0, 0.0))
    rm5 = np.empty(n, dtype=float)
    rm20 = np.empty(n, dtype=float)
    idx = np.arange(n)
    for w, dst in ((5, rm5), (20, rm20)):
        lo = np.maximum(0, idx - w + 1)
        dst[:] = (cs[idx + 1] - cs[lo]) / np.maximum(idx - lo + 1, 1)
    rng_comp = (rm5 / np.maximum(rm20, 1e-12)) - 1.0

    ret1 = np.zeros(n, dtype=float)
    ret1[1:] = (c[1:] - c[:-1]) / np.maximum(c[:-1], 1e-12)
    accel = np.zeros(n, dtype=float)
    accel[2:] = (ret1[2:] - ret1[1:-1]) / np.maximum(rm20[2:] / np.maximum(c[2:], 1e-12), 1e-9)
    accel = np.clip(accel, -5.0, 5.0)

    flips = np.zeros(n, dtype=float)
    flips[2:] = ((ret1[2:] * ret1[1:-1]) < 0).astype(float)
    fcs = np.cumsum(np.insert(flips, 0, 0.0))
    lo5 = np.maximum(0, idx - 4)
    whipsaw = (fcs[idx + 1] - fcs[lo5]) / np.maximum(idx - lo5 + 1, 1)

    sweep_up = np.zeros(n, dtype=float)
    sweep_dn = np.zeros(n, dtype=float)
    for i in range(10, n):
        prior_hi = float(np.max(h[i - 10 : i]))
        prior_lo = float(np.min(l[i - 10 : i]))
        if h[i] > prior_hi and c[i] < prior_hi:
            sweep_up[i] = min((h[i] - c[i]) / rng[i], 1.0)
        if l[i] < prior_lo and c[i] > prior_lo:
            sweep_dn[i] = min((c[i] - l[i]) / rng[i], 1.0)

    gap = np.zeros(n, dtype=float)
    gap[1:] = np.clip((o[1:] - c[:-1]) / np.maximum(rm20[1:], 1e-12), -5.0, 5.0)

    out[:, 0] = clv
    out[:, 1] = wick_asym
    out[:, 2] = body_eff
    out[:, 3] = np.clip(rng_comp, -3.0, 3.0)
    out[:, 4] = accel
    out[:, 5] = whipsaw
    out[:, 6] = sweep_up
    out[:, 7] = sweep_dn
    out[:, 8] = gap
    return out, OHLCV_MICROSTRUCTURE_PROXY_NAMES
