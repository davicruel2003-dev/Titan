"""Observação somente leitura do campo volume recebido no WebSocket.

Não classifica a semântica do provedor e não altera o volume usado nas velas.
"""
from __future__ import annotations

from collections import deque
from math import isfinite


class VolumeDiagnostics:
    """Mantém uma janela limitada de amostras brutas por ativo."""

    def __init__(self, max_samples: int = 1200):
        if max_samples < 1:
            raise ValueError("max_samples deve ser positivo")
        self._samples = deque(maxlen=max_samples)
        self.invalid_samples = 0

    def observe(self, time_ms: int, volume: float, received_at_ms: int) -> None:
        try:
            value = float(volume or 0)
        except (TypeError, ValueError):
            self.invalid_samples += 1
            return
        if not isfinite(value) or value < 0:
            self.invalid_samples += 1
            return
        bucket = (int(time_ms) // 60_000) * 60_000
        self._samples.append((bucket, value, int(received_at_ms)))

    def snapshot(self, minutes: int = 5) -> dict:
        buckets: dict[int, list[tuple[float, int]]] = {}
        for bucket, value, received in self._samples:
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
            "sample_count": len(self._samples),
            "invalid_sample_count": self.invalid_samples,
            "window_limit": self._samples.maxlen,
            "minutes": rows,
            "last_samples": [
                {"minute_open_ms": bucket, "volume": value, "received_at_ms": received}
                for bucket, value, received in list(self._samples)[-12:]
            ],
        }
