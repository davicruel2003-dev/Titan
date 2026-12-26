"""Ciclo 12 — Contrato de Observação Prospectiva e Separação em 4 Níveis (Seção 10).

Módulo puro, sem efeitos colaterais em produção:
- Valida e estrutura registros prospectivos com todos os 12 campos obrigatórios da Seção 10.
- Separa rigorosamente: sinais observados, decisões bloqueadas, operações PAPER e operações reais.
- Mantém REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, HOLDOUT=FROZEN_AND_UNTOUCHED e
  live_collection_enabled=False até autorização específica do usuário.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping

PROSPECTIVE_OBSERVATION_FIELDS: tuple[str, ...] = (
    "decision_id",
    "symbol",
    "timeframe",
    "direction",
    "probability",
    "indicators",
    "model_version",
    "timestamp_ms",
    "candle_source",
    "integrity",
    "expected_expiry_ms",
    "validated_outcome",
)

ALLOWED_DIRECTIONS: tuple[str, ...] = ("COMPRA", "VENDA", "AGUARDAR")
ALLOWED_OUTCOMES: tuple[str, ...] = ("PENDING", "WIN", "LOSS", "EMPATE")
LIVE_COLLECTION_ENABLED: bool = False
REAL_ORDERS_LIMIT: int = 0
LIVE_EXECUTION_MODE: str = "DISABLED"
HOLDOUT_STATUS: str = "FROZEN_AND_UNTOUCHED"


@dataclass(frozen=True)
class ProspectiveObservationRecord:
    """Registro prospectivo imutável com os 12 campos obrigatórios (Seção 10)."""

    decision_id: int | str
    symbol: str
    timeframe: str
    direction: str
    probability: float
    indicators: dict[str, Any]
    model_version: str
    timestamp_ms: int
    candle_source: str
    integrity: dict[str, Any]
    expected_expiry_ms: int
    validated_outcome: str = "PENDING"
    bucket: str = "OBSERVED_SIGNAL"
    is_real_execution: bool = False
    real_orders: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "decision_id": self.decision_id,
            "symbol": self.symbol,
            "timeframe": self.timeframe,
            "direction": self.direction,
            "probability": self.probability,
            "indicators": dict(self.indicators),
            "model_version": self.model_version,
            "timestamp_ms": self.timestamp_ms,
            "candle_source": self.candle_source,
            "integrity": dict(self.integrity),
            "expected_expiry_ms": self.expected_expiry_ms,
            "validated_outcome": self.validated_outcome,
            "bucket": self.bucket,
            "is_real_execution": False,
            "real_orders": 0,
        }


def build_prospective_observation_record(
    *,
    decision_id: int | str,
    symbol: str,
    timeframe: str,
    direction: str,
    probability: float,
    indicators: Mapping[str, Any] | None,
    model_version: str,
    timestamp_ms: int,
    candle_source: str,
    integrity: Mapping[str, Any] | None,
    expected_expiry_ms: int,
    validated_outcome: str = "PENDING",
    bucket: str = "OBSERVED_SIGNAL",
) -> ProspectiveObservationRecord:
    """Valida estritamente um registro prospectivo de 12 campos antes da persistência."""
    if isinstance(decision_id, bool) or decision_id is None or str(decision_id).strip() == "":
        raise ValueError("decision_id obrigatório e não-booleano")
    sym = str(symbol or "").strip()
    tf = str(timeframe or "").strip()
    if not sym or not tf:
        raise ValueError("symbol e timeframe são obrigatórios")

    dir_norm = str(direction or "").strip().upper()
    if dir_norm not in ALLOWED_DIRECTIONS:
        raise ValueError(f"direction inválida: {direction}")

    if isinstance(probability, bool) or not math.isfinite(float(probability)):
        raise ValueError("probability deve ser finita e não-booleana")
    prob_val = float(probability)
    if not (0.0 <= prob_val <= 1.0):
        raise ValueError(f"probability fora de [0, 1]: {prob_val}")

    if isinstance(timestamp_ms, bool) or isinstance(expected_expiry_ms, bool):
        raise ValueError("timestamps não podem ser booleanos")
    ts_val = int(timestamp_ms)
    exp_val = int(expected_expiry_ms)
    if ts_val <= 0 or exp_val <= ts_val:
        raise ValueError("expected_expiry_ms deve ser estritamente maior que timestamp_ms positivo")

    src = str(candle_source or "").strip().upper()
    if not src:
        raise ValueError("candle_source obrigatório")

    outcome = str(validated_outcome or "PENDING").strip().upper()
    if outcome not in ALLOWED_OUTCOMES:
        raise ValueError(f"validated_outcome inválido: {validated_outcome}")
    # Regra estrita da Seção 10: liquidação validada somente com LIVE_WS íntegro;
    # qualquer outra origem deve permanecer PENDING.
    integ = dict(integrity or {})
    if outcome != "PENDING":
        if src != "LIVE_WS" or integ.get("candle_complete") is not True or integ.get("integrity_ok") is not True:
            raise ValueError("validated_outcome diferente de PENDING exige candle_source=LIVE_WS completo e íntegro")

    bucket_norm = str(bucket or "OBSERVED_SIGNAL").strip().upper()
    if bucket_norm not in ("OBSERVED_SIGNAL", "BLOCKED_DECISION", "PAPER_OPERATION"):
        raise ValueError(f"bucket não permitido no modo observação/paper: {bucket_norm}")

    return ProspectiveObservationRecord(
        decision_id=decision_id,
        symbol=sym,
        timeframe=tf,
        direction=dir_norm,
        probability=round(prob_val, 6),
        indicators=dict(indicators or {}),
        model_version=str(model_version or "titan-unspecified"),
        timestamp_ms=ts_val,
        candle_source=src,
        integrity=integ,
        expected_expiry_ms=exp_val,
        validated_outcome=outcome,
        bucket=bucket_norm,
        is_real_execution=False,
        real_orders=0,
    )


def separate_signal_and_execution_buckets(records: list[Mapping[str, Any]]) -> dict[str, Any]:
    """Separa rigorosamente sinais observados, decisões bloqueadas, operações PAPER e operações reais."""
    observed_signals: list[dict[str, Any]] = []
    blocked_decisions: list[dict[str, Any]] = []
    paper_operations: list[dict[str, Any]] = []
    real_operations: list[dict[str, Any]] = []
    governance_violations: list[str] = []

    for rec in records or []:
        if not isinstance(rec, Mapping):
            continue
        item = dict(rec)
        bucket = str(item.get("bucket") or "").strip().upper()
        stage = str(item.get("stage") or "").strip().upper()
        direction = str(item.get("direction") or "").strip().upper()

        if item.get("is_real_execution") is True or bucket == "REAL_OPERATION":
            governance_violations.append(
                f"REAL_EXECUTION_FORBIDDEN: decision_id={item.get('decision_id')}"
            )
            real_operations.append(item)
            continue

        if bucket == "PAPER_OPERATION" or stage == "ENTERED":
            paper_operations.append(item)
        elif bucket == "BLOCKED_DECISION" or stage.startswith("VETOED_") or direction == "AGUARDAR":
            blocked_decisions.append(item)
        else:
            observed_signals.append(item)

    return {
        "governance": {
            "REAL_ORDERS": REAL_ORDERS_LIMIT,
            "LIVE_EXECUTION": LIVE_EXECUTION_MODE,
            "HOLDOUT": HOLDOUT_STATUS,
            "live_collection_enabled": LIVE_COLLECTION_ENABLED,
            "governance_ok": len(real_operations) == 0 and len(governance_violations) == 0,
            "violations": governance_violations,
        },
        "counts": {
            "observed_signals": len(observed_signals),
            "blocked_decisions": len(blocked_decisions),
            "paper_operations": len(paper_operations),
            "real_operations": len(real_operations),
        },
        "observed_signals": observed_signals,
        "blocked_decisions": blocked_decisions,
        "paper_operations": paper_operations,
        "real_operations": real_operations,
    }
