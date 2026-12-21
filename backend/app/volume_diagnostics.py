"""Observação somente leitura do campo volume recebido no WebSocket.

Não classifica a semântica do provedor e não altera o volume usado nas velas.
"""
from __future__ import annotations

from collections import deque
from math import isfinite
from threading import Lock


class VolumeDiagnostics:
    """Mantém uma janela limitada de amostras brutas por ativo, com leitura segura."""

    def __init__(self, max_samples: int = 1200):
        if max_samples < 1:
            raise ValueError("max_samples deve ser positivo")
        self._samples = deque(maxlen=max_samples)
        self.invalid_samples = 0
        self.dropped_samples = 0
        self._lock = Lock()

    def observe(self, time_ms: int, volume: float, received_at_ms: int, provider: str | None = None) -> None:
        try:
            value = float(volume)
        except (TypeError, ValueError):
            with self._lock:
                self.invalid_samples += 1
            return
        if not isfinite(value) or value < 0:
            with self._lock:
                self.invalid_samples += 1
            return
        bucket = (int(time_ms) // 60_000) * 60_000
        source = str(provider)[:128] if provider is not None else None
        sample = (bucket, int(time_ms), value, int(received_at_ms), source)
        with self._lock:
            if len(self._samples) == self._samples.maxlen:
                self.dropped_samples += 1
            self._samples.append(sample)

    def snapshot(self, minutes: int = 5) -> dict:
        # Copia a janela sob lock; cálculos e serialização não bloqueiam o feed.
        with self._lock:
            samples_snapshot = tuple(self._samples)
            invalid_samples = self.invalid_samples
            window_limit = self._samples.maxlen

        buckets: dict[int, list[tuple[float, int]]] = {}
        for bucket, _sample_time, value, received, _provider in samples_snapshot:
            buckets.setdefault(bucket, []).append((value, received))
        recent = sorted(buckets.items())[-max(1, int(minutes)):]
        rows = []
        for bucket, samples in recent:
            values = [item[0] for item in samples]
            deltas = [values[i] - values[i - 1] for i in range(1, len(values))]
            rows.append({
                "minute_open_ms": bucket,
                "updates": len(values),
                "sum_received": sum(values),
                "first_received": values[0],
                "last_received": values[-1],
                "net_change": values[-1] - values[0],
                "positive_delta_sum": sum(max(delta, 0.0) for delta in deltas),
                "decrease_count": sum(delta < 0 for delta in deltas),
                "repeat_count": sum(delta == 0 for delta in deltas),
                "monotonic_non_decreasing": all(delta >= 0 for delta in deltas),
            })
        return {
            "semantics": "UNKNOWN — não inferir incremental ou acumulado sem contrato/amostra validada",
            "sample_count": len(samples_snapshot),
            "invalid_sample_count": invalid_samples,
            "window_limit": window_limit,
            "minutes": rows,
            "last_samples": [
                {"minute_open_ms": bucket, "volume": value, "received_at_ms": received}
                for bucket, _sample_time, value, received, _provider in samples_snapshot[-12:]
            ],
        }


    def export_snapshot(self, symbol: str, captured_at_ms: int) -> dict:
        """Cópia limitada de amostras brutas para auditoria; não interpreta nem altera volume."""
        with self._lock:
            samples = tuple(self._samples)
            invalid_samples = self.invalid_samples
            window_limit = self._samples.maxlen
            dropped_samples = self.dropped_samples
        return {
            "symbol": str(symbol),
            "source_transport": "XGlobal WebSocket",
            "semantics": "UNKNOWN — não inferir incremental ou acumulado sem contrato/amostra validada",
            "captured_at_ms": int(captured_at_ms),
            "sample_count": len(samples),
            "invalid_sample_count": invalid_samples,
            "dropped_sample_count": dropped_samples,
            "window_limit": window_limit,
            "truncated": dropped_samples > 0,
            "samples": [
                {
                    "symbol": str(symbol),
                    "sample_time_ms": sample_time,
                    "minute_open_ms": bucket,
                    "volume": value,
                    "received_at_ms": received,
                    "provider": provider,
                    "source_transport": "XGlobal WebSocket",
                }
                for bucket, sample_time, value, received, provider in samples
            ],
        }
