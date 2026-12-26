"""Ciclo 12 — Contrato de Observação Prospectiva e Separação em 4 Níveis (Seção 10).

Módulo puro, sem efeitos colaterais em produção:
- Valida e estrutura registros prospectivos com todos os 12 campos obrigatórios da Seção 10.
- Separa rigorosamente: sinais observados, decisões bloqueadas, operações PAPER e operações reais.
- Mantém REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, HOLDOUT=FROZEN_AND_UNTOUCHED e
  live_collection_enabled=False até autorização específica do usuário.
"""

from __future__ import annotations

import hashlib
import json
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


PROSPECTIVE_CHAIN_LINKS: tuple[str, ...] = (
    "1_original_decision",
    "2_final_signal",
    "3_abstention_blocks",
    "4_prospective_observation",
    "5_entry_candle",
    "6_expiry_candle",
    "7_validated_outcome",
    "8_individual_loss_audit",
)


def _valid_candle_dict(candle: Mapping[str, Any] | None) -> tuple[bool, list[str]]:
    errs: list[str] = []
    if not isinstance(candle, Mapping):
        return False, ["candle_missing"]
    if candle.get("complete") is not True or candle.get("integrity_ok") is not True:
        errs.append("candle_incomplete_or_unverified")
    ts = candle.get("open_time_ms")
    if isinstance(ts, bool) or ts is None:
        errs.append("candle_invalid_timestamp")
    else:
        try:
            if int(ts) < 0:
                errs.append("candle_negative_timestamp")
        except (TypeError, ValueError):
            errs.append("candle_invalid_timestamp")
    vals: list[float] = []
    for k in ("open", "high", "low", "close"):
        v = candle.get(k)
        if isinstance(v, bool) or v is None:
            errs.append(f"candle_invalid_{k}")
            continue
        try:
            fv = float(v)
        except (TypeError, ValueError):
            errs.append(f"candle_invalid_{k}")
            continue
        if not math.isfinite(fv) or fv <= 0.0:
            errs.append(f"candle_non_positive_or_non_finite_{k}")
        else:
            vals.append(fv)
    if len(vals) == 4:
        o, h, l, c = vals
        if h < max(o, c) or l > min(o, c):
            errs.append("candle_invalid_ohlc_geometry")
    return len(errs) == 0, errs


def verify_prospective_chain_consistency(
    *,
    original_decision: Mapping[str, Any],
    final_decision: Mapping[str, Any],
    abstention_audit: Mapping[str, Any],
    prospective_observation: Mapping[str, Any],
    entry_candle: Mapping[str, Any],
    expiry_candle: Mapping[str, Any] | None = None,
    validated_outcome: str = "PENDING",
    individual_loss_audit: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Ciclo 23: audita a consistência ponta a ponta nos 8 elos da cadeia prospectiva."""
    violations: list[str] = []

    # Travas globais obrigatórias
    if REAL_ORDERS_LIMIT != 0 or LIVE_EXECUTION_MODE != "DISABLED" or HOLDOUT_STATUS != "FROZEN_AND_UNTOUCHED" or LIVE_COLLECTION_ENABLED is not False:
        violations.append("GOVERNANCE_LOCK_VIOLATION")

    # Elo 1: decisão original
    orig_sig = str(original_decision.get("signal") or original_decision.get("original_signal") or "").strip().upper()
    orig_sym = str(original_decision.get("symbol") or "").strip()
    if orig_sig not in ALLOWED_DIRECTIONS:
        violations.append("LINK1_INVALID_ORIGINAL_SIGNAL")
    if not orig_sym:
        violations.append("LINK1_MISSING_SYMBOL")

    # Elo 2 & 3: sinal final vs bloqueios de abstenção
    final_sig = str(final_decision.get("signal") or "").strip().upper()
    final_approved = final_decision.get("approved")
    should_abstain = abstention_audit.get("should_abstain")
    triggers = list(abstention_audit.get("triggers") or [])

    if final_sig not in ALLOWED_DIRECTIONS:
        violations.append("LINK2_INVALID_FINAL_SIGNAL")
    if not isinstance(should_abstain, bool):
        violations.append("LINK3_INVALID_SHOULD_ABSTAIN")
    if should_abstain is True:
        if final_sig != "AGUARDAR":
            violations.append("LINK2_ABSTENTION_BYPASS_SIGNAL_NOT_AGUARDAR")
        if final_approved is not False:
            violations.append("LINK2_ABSTENTION_BYPASS_APPROVED_NOT_FALSE")
        if len(triggers) == 0:
            violations.append("LINK3_ABSTENTION_WITHOUT_TRIGGERS")
        if not final_decision.get("block_reason") and not final_decision.get("abstention_reason"):
            violations.append("LINK3_MISSING_EXPLICIT_BLOCK_REASON")
    if final_decision.get("real_orders", 0) != 0 or final_decision.get("live_execution", False) is True:
        violations.append("LINK2_REAL_EXECUTION_FORBIDDEN")

    # Elo 4: registro prospectivo (12 campos obrigatórios + não-execução real)
    for field in PROSPECTIVE_OBSERVATION_FIELDS:
        if field not in prospective_observation:
            violations.append(f"LINK4_MISSING_FIELD:{field}")
    if prospective_observation.get("is_real_execution") is not False:
        violations.append("LINK4_MARKED_AS_REAL_EXECUTION")
    if prospective_observation.get("real_orders") != 0:
        violations.append("LINK4_NON_ZERO_REAL_ORDERS")
    if str(prospective_observation.get("direction") or "").upper() != final_sig:
        violations.append("LINK4_DIRECTION_MISMATCH_FINAL_SIGNAL")
    if orig_sym and str(prospective_observation.get("symbol") or "").strip() != orig_sym:
        violations.append("LINK4_SYMBOL_MISMATCH")
    bucket = str(prospective_observation.get("bucket") or "").upper()
    if final_sig == "AGUARDAR" and bucket != "BLOCKED_DECISION":
        violations.append("LINK4_BLOCKED_SIGNAL_WRONG_BUCKET")
    if final_sig in ("COMPRA", "VENDA") and bucket not in ("OBSERVED_SIGNAL", "PAPER_OPERATION"):
        violations.append("LINK4_ACTIVE_SIGNAL_WRONG_BUCKET")

    # Elo 5: candle de entrada
    entry_ok, entry_errs = _valid_candle_dict(entry_candle)
    if not entry_ok:
        violations.extend(f"LINK5_{e.upper()}" for e in entry_errs)

    # Elo 6 & 7: candle de expiração e resultado validado
    outcome_norm = str(validated_outcome or "PENDING").strip().upper()
    if outcome_norm not in ALLOWED_OUTCOMES:
        violations.append("LINK7_INVALID_VALIDATED_OUTCOME")
    if str(prospective_observation.get("validated_outcome") or "PENDING").strip().upper() != outcome_norm:
        violations.append("LINK7_PROSPECTIVE_OUTCOME_MISMATCH")

    if outcome_norm != "PENDING":
        if expiry_candle is None:
            violations.append("LINK6_SETTLED_WITHOUT_EXPIRY_CANDLE")
        else:
            exp_ok, exp_errs = _valid_candle_dict(expiry_candle)
            if not exp_ok:
                violations.extend(f"LINK6_{e.upper()}" for e in exp_errs)
            exp_src = str(expiry_candle.get("source") or "").strip().upper()
            if exp_src != "LIVE_WS":
                violations.append("LINK6_EXPIRY_NOT_LIVE_WS")
            if entry_ok and exp_ok:
                entry_ts = int(entry_candle["open_time_ms"])
                exp_ts = int(expiry_candle["open_time_ms"])
                if exp_ts <= entry_ts:
                    violations.append("LINK6_EXPIRY_NOT_AFTER_ENTRY")
                entry_close = float(entry_candle["close"])
                exp_close = float(expiry_candle["close"])
                if final_sig == "COMPRA":
                    expected_out = "WIN" if exp_close > entry_close else ("LOSS" if exp_close < entry_close else "EMPATE")
                elif final_sig == "VENDA":
                    expected_out = "WIN" if exp_close < entry_close else ("LOSS" if exp_close > entry_close else "EMPATE")
                else:
                    expected_out = "PENDING"
                    violations.append("LINK7_AGUARDAR_CANNOT_SETTLE_DIRECTIONAL")
                if expected_out != "PENDING" and outcome_norm != expected_out:
                    violations.append(f"LINK7_OUTCOME_PRICE_MISMATCH:got={outcome_norm},expected={expected_out}")

    # Elo 8: auditoria individual de LOSS (17 campos, não-causal, não-execução real)
    if outcome_norm == "LOSS":
        if not isinstance(individual_loss_audit, Mapping):
            violations.append("LINK8_MISSING_INDIVIDUAL_LOSS_AUDIT")
        else:
            if individual_loss_audit.get("is_real_execution") is not False:
                violations.append("LINK8_LOSS_AUDIT_REAL_EXECUTION_FORBIDDEN")
            hyps = individual_loss_audit.get("hypotheses")
            top_causal = individual_loss_audit.get("causality_proven")
            if top_causal is True or (isinstance(hyps, list) and any(isinstance(h, Mapping) and h.get("causality_proven") is not False for h in hyps)):
                violations.append("LINK8_CAUSALITY_PROVEN_MUST_BE_FALSE")
            if str(individual_loss_audit.get("decision_id")) != str(prospective_observation.get("decision_id")):
                violations.append("LINK8_DECISION_ID_MISMATCH")
            if orig_sym and str(individual_loss_audit.get("symbol") or "").strip() != orig_sym:
                violations.append("LINK8_SYMBOL_MISMATCH")

    return {
        "consistent": len(violations) == 0,
        "violations": violations,
        "checked_links": list(PROSPECTIVE_CHAIN_LINKS),
        "governance": {
            "real_orders_limit": REAL_ORDERS_LIMIT,
            "live_execution_mode": LIVE_EXECUTION_MODE,
            "holdout_status": HOLDOUT_STATUS,
            "live_collection_enabled": LIVE_COLLECTION_ENABLED,
        },
    }


class ProspectiveEvaluationWindow:
    """Janela controlada de observação prospectiva com modelo congelado (Ciclo 49).

    - Proíbe alteração de modelo (model_version_hash) durante a janela.
    - Mantém REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, HOLDOUT=FROZEN_AND_UNTOUCHED
      e LIVE_COLLECTION_ENABLED=False.
    - Exige autorização explícita documentada para qualquer coleta experimental externa.
    """

    def __init__(
        self,
        *,
        window_id: str,
        model_version_hash: str,
        external_collection_authorized: bool = False,
        authorization_reference: str | None = None,
    ) -> None:
        if not window_id or not str(window_id).strip():
            raise ValueError("INVALID_WINDOW_ID")
        if not model_version_hash or not str(model_version_hash).strip():
            raise ValueError("INVALID_MODEL_VERSION_HASH")
        if LIVE_COLLECTION_ENABLED is not False or REAL_ORDERS_LIMIT != 0 or LIVE_EXECUTION_MODE != "DISABLED":
            raise RuntimeError("SAFETY_GUARDRAIL_VIOLATION")
        if external_collection_authorized and (not authorization_reference or not str(authorization_reference).strip()):
            raise ValueError("AUTHORIZATION_REFERENCE_REQUIRED")
        self.window_id = str(window_id).strip()
        self.frozen_model_hash = str(model_version_hash).strip()
        self.external_collection_authorized = bool(external_collection_authorized)
        self.authorization_reference = str(authorization_reference).strip() if authorization_reference else None
        self.records: list[dict[str, Any]] = []

    @staticmethod
    def _compute_record_hash(entry: Mapping[str, Any], prev_hash: str) -> str:
        payload = {
            "seq": entry["seq"],
            "window_id": entry["window_id"],
            "model_version_hash": entry["model_version_hash"],
            "symbol": entry["symbol"],
            "timeframe": entry["timeframe"],
            "decided_at_ms": entry["decided_at_ms"],
            "theoretical_entry_ms": entry["theoretical_entry_ms"],
            "expected_expiry_ms": entry["expected_expiry_ms"],
            "decision": entry["decision"],
            "probability_up": entry["probability_up"],
            "abstention_reasons": entry["abstention_reasons"],
            "source_id": entry["source_id"],
            "real_orders": entry["real_orders"],
            "prev_record_sha256": prev_hash,
        }
        raw = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    def record_decision(
        self,
        *,
        model_version_hash: str,
        symbol: str,
        timeframe: str,
        decided_at_ms: int,
        decision: str,
        probability_up: float | None,
        abstention_reasons: list[str] | None = None,
        theoretical_entry_ms: int | None = None,
        expected_expiry_ms: int | None = None,
        source_id: str = "XGLOBAL_EXPERIMENTAL_ISOLATED",
    ) -> dict[str, Any]:
        if str(model_version_hash).strip() != self.frozen_model_hash:
            raise ValueError("MODEL_MUTATION_FORBIDDEN_DURING_EVAL_WINDOW")
        dec = str(decision or "").strip().upper()
        if dec not in ("COMPRA", "VENDA", "AGUARDAR"):
            raise ValueError("INVALID_DECISION")
        dec_ms = int(decided_at_ms)
        if self.records and dec_ms < int(self.records[-1]["decided_at_ms"]):
            raise ValueError("NON_CHRONOLOGICAL_PROSPECTIVE_RECORD")
        if probability_up is not None:
            if isinstance(probability_up, bool) or not math.isfinite(float(probability_up)) or not (0.0 <= float(probability_up) <= 1.0):
                raise ValueError("INVALID_PROBABILITY_UP")
        t_entry = int(theoretical_entry_ms) if theoretical_entry_ms is not None else dec_ms
        t_exp = int(expected_expiry_ms) if expected_expiry_ms is not None else None
        if t_exp is not None and t_exp <= t_entry:
            raise ValueError("INVALID_EXPIRY_TIMESTAMP")
        prev_hash = self.records[-1]["record_sha256"] if self.records else ("0" * 64)
        entry = {
            "seq": len(self.records) + 1,
            "window_id": self.window_id,
            "model_version_hash": self.frozen_model_hash,
            "symbol": str(symbol),
            "timeframe": str(timeframe),
            "decided_at_ms": dec_ms,
            "theoretical_entry_ms": t_entry,
            "expected_expiry_ms": t_exp,
            "decision": dec,
            "probability_up": float(probability_up) if probability_up is not None else None,
            "abstention_reasons": list(abstention_reasons or []),
            "source_id": str(source_id or "XGLOBAL_EXPERIMENTAL_ISOLATED").strip(),
            "outcome": "PENDING",
            "settled_at_ms": None,
            "real_orders": REAL_ORDERS_LIMIT,
            "live_execution": LIVE_EXECUTION_MODE,
            "live_collection_enabled": LIVE_COLLECTION_ENABLED,
            "prev_record_sha256": prev_hash,
        }
        entry["record_sha256"] = self._compute_record_hash(entry, prev_hash)
        self.records.append(entry)
        return entry

    def verify_integrity(self) -> dict[str, Any]:
        """Verifica integridade criptográfica SHA-256, ordem cronológica e congelamento do modelo (Ciclo 59)."""
        errors: list[str] = []
        prev_hash = "0" * 64
        prev_ts: int | None = None
        for idx, rec in enumerate(self.records):
            if rec.get("seq") != idx + 1:
                errors.append(f"SEQ_MISMATCH_AT_{idx}")
            if rec.get("model_version_hash") != self.frozen_model_hash:
                errors.append(f"MODEL_HASH_MISMATCH_AT_{idx}")
            if rec.get("real_orders") != 0 or rec.get("live_collection_enabled") is not False:
                errors.append(f"GUARDRAIL_VIOLATION_AT_{idx}")
            ts = int(rec.get("decided_at_ms", -1))
            if prev_ts is not None and ts < prev_ts:
                errors.append(f"CHRONOLOGY_VIOLATION_AT_{idx}")
            prev_ts = ts
            if rec.get("prev_record_sha256") != prev_hash:
                errors.append(f"CHAIN_LINK_BROKEN_AT_{idx}")
            expected_h = self._compute_record_hash(rec, prev_hash)
            if rec.get("record_sha256") != expected_h:
                errors.append(f"HASH_TAMPERED_AT_{idx}")
            prev_hash = expected_h
        return {
            "intact": len(errors) == 0,
            "total_records": len(self.records),
            "head_sha256": prev_hash,
            "errors": errors,
        }

    def settle_decision(self, seq: int, *, outcome: str, settled_at_ms: int) -> dict[str, Any]:
        out = str(outcome or "").strip().upper()
        if out not in ("WIN", "LOSS", "EMPATE", "ABSTAINED"):
            raise ValueError("INVALID_OUTCOME")
        if seq < 1 or seq > len(self.records):
            raise IndexError("INVALID_SEQ")
        rec = self.records[seq - 1]
        if rec["outcome"] != "PENDING":
            raise ValueError("ALREADY_SETTLED")
        rec["outcome"] = out
        rec["settled_at_ms"] = int(settled_at_ms)
        return rec

    def summary(self) -> dict[str, Any]:
        total = len(self.records)
        abstained = sum(1 for r in self.records if r["decision"] == "AGUARDAR")
        wins = sum(1 for r in self.records if r["outcome"] == "WIN")
        losses = sum(1 for r in self.records if r["outcome"] == "LOSS")
        ties = sum(1 for r in self.records if r["outcome"] == "EMPATE")
        decided = wins + losses
        return {
            "window_id": self.window_id,
            "frozen_model_hash": self.frozen_model_hash,
            "total_records": total,
            "abstained": abstained,
            "called": total - abstained,
            "wins": wins,
            "losses": losses,
            "ties": ties,
            "win_rate": round(wins / float(decided), 5) if decided > 0 else None,
            "external_collection_authorized": self.external_collection_authorized,
            "authorization_reference": self.authorization_reference,
            "guardrails": {
                "REAL_ORDERS": REAL_ORDERS_LIMIT,
                "LIVE_EXECUTION": LIVE_EXECUTION_MODE,
                "HOLDOUT": HOLDOUT_STATUS,
                "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
            },
        }
