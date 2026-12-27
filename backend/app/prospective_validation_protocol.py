"""Ciclos 137-138: Protocolo de prontidao para validacao prospectiva independente.

Define, de forma estritamente offline:
  - protocolo de inicio de coleta futura AUTORIZADA (validate_prospective_readiness);
  - requisitos minimos de cobertura;
  - criterios de rejeicao de dados;
  - separacao cronologica estrita desenvolvimento < calibracao < avaliacao, com embargo,
    e bloqueio de qualquer uso do holdout congelado (2026-12-19-holdout-freeze.json,
    dev < 43586, DEV_CUTOFF_MS = 1797021420000);
  - as 8 metricas exigidas (win_rate, net_expectancy, ev_lcb, brier_score,
    calibration_ece, max_drawdown, coverage, stability_by_asset_and_tf);
  - trava anti-selecao posterior: hipoteses pre-registradas com SHA-256 travado ANTES
    da avaliacao; todas avaliadas juntas com correcao BH/FDR.

Nenhuma coleta e iniciada por este modulo. Fixtures de teste sao fixtures de contrato,
nunca evidencia. A decisao operacional permanece AGUARDAR.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

import numpy as np
from scipy.stats import binomtest

from .frontier_signal_investigation import apply_multiple_testing_corrections
from .market_source_qualification import (
    STATUS_QUALIFIED as SOURCE_STATUS_QUALIFIED,
    canonical_sha256,
    guardrails_snapshot,
    is_valid_sha256,
    protected_path_violation,
)

REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
DEV_CUTOFF_MS: int = 1797021420000
DEV_CUT_INDEX: int = 43586
DAY_MS: int = 86_400_000
PROSPECTIVE_ORIGIN: str = "AUTHORIZED_FUTURE_PROSPECTIVE_COLLECTION"

STATUS_READY = "READY_FOR_AUTHORIZED_PROSPECTIVE_COLLECTION"
STATUS_NOT_READY = "NOT_READY_BLOCKED_AGUARDAR"
STATUS_BLOCKED = "BLOCKED_AGUARDAR"

REASON_BASELINE_LIVE_COLLECTION = "BASELINE_LIVE_COLLECTION_MUST_REMAIN_DISABLED"
REASON_AUTH_MISSING = "EXPLICIT_AUTHORIZATION_RECORD_MISSING"
REASON_AUTH_INVALID = "AUTHORIZATION_RECORD_INVALID_OR_WITHOUT_PROVENANCE"
REASON_SOURCE_NOT_QUALIFIED = "SOURCE_NOT_QUALIFIED"
REASON_SANDBOX = "SANDBOX_INTEGRITY_CHECKS_NOT_PASSED"
REASON_REAL_ORDERS = "REAL_ORDERS_MUST_BE_ZERO"
REASON_LIVE_EXECUTION = "LIVE_EXECUTION_MUST_BE_DISABLED"
REASON_BROKER_CONN = "LIVE_BROKER_CONNECTION_MUST_BE_DISABLED"

REASON_SPLIT_INVALID = "CHRONOLOGICAL_SPLIT_INVALID"
REASON_SPLIT_ORDER = "CHRONOLOGICAL_ORDER_VIOLATION"
REASON_EMBARGO = "EMBARGO_GAP_VIOLATION"
REASON_HOLDOUT_TOUCH = "FROZEN_HOLDOUT_TOUCHED_OR_CUTOFF_MISUSE"
REASON_HOLDOUT_PATH = "FROZEN_HOLDOUT_OR_BASELINE_PATH_REFERENCED"

REASON_DUPLICATE = "DUPLICATE_RECORDS"
REASON_OUT_OF_ORDER = "OUT_OF_ORDER_TIMESTAMPS"
REASON_LATENCY = "EXCESSIVE_LATENCY"
REASON_GAPS = "EXCESSIVE_GAPS"
REASON_PROVENANCE = "PROVENANCE_SHA256_MISSING_OR_INVALID"
REASON_SYNTHETIC = "SYNTHETIC_DATA_FLAG"
REASON_RECORD_INVALID = "RECORD_FIELDS_INVALID"

REASON_COVERAGE_TRADES = "MIN_TRADES_NOT_MET"
REASON_COVERAGE_RATE = "MIN_COVERAGE_RATE_NOT_MET"
REASON_COVERAGE_DAYS = "MIN_DAYS_NOT_MET"
REASON_COVERAGE_ASSETS = "MIN_ASSETS_NOT_MET"
REASON_COVERAGE_FOLDS = "MIN_FOLDS_NOT_MET"

REASON_PREREG_MISSING = "PRE_REGISTERED_HYPOTHESIS_MANIFEST_MISSING"
REASON_PREREG_HASH = "PRE_REGISTERED_SHA256_MISMATCH"
REASON_PREREG_AFTER = "PRE_REGISTRATION_NOT_BEFORE_EVALUATION"
REASON_POST_HOC = "POST_HOC_SUBSET_SELECTION_BLOCKED"
REASON_UNREGISTERED = "UNREGISTERED_HYPOTHESIS_PRESENT"

REQUIRED_METRICS: tuple[str, ...] = (
    "win_rate",
    "net_expectancy",
    "ev_lcb",
    "brier_score",
    "calibration_ece",
    "max_drawdown",
    "coverage",
    "stability_by_asset_and_tf",
)


def _int(v: Any) -> bool:
    return isinstance(v, (int, np.integer)) and not isinstance(v, bool)


def _finite(v: Any) -> bool:
    return isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool) and math.isfinite(float(v))


# =====================================================================
# ESTRUTURAS
# =====================================================================


@dataclass(frozen=True)
class ProspectiveCollectionProtocol:
    protocol_id: str = "TITAN-PROSPECTIVE-COLLECTION-V1"
    min_trades: int = 300
    min_coverage_rate: float = 0.01
    min_days: int = 20
    min_assets: int = 3
    min_folds: int = 3
    max_latency_ms: int = 2_000
    max_gap_ms: int = 3 * DAY_MS  # lacuna maxima entre registros da janela prospectiva por ativo/timeframe
    embargo_ms: int = 900_000
    breakeven_payout: float | None = None  # payout efetivo verificado; None => payout nao documentado
    fdr_alpha: float = 0.05
    bootstrap_block: int = 20
    bootstrap_n: int = 400
    seed: int = 137

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class PreRegisteredHypothesis:
    hypothesis_id: str
    description: str
    assets: tuple[str, ...]
    timeframes: tuple[str, ...]
    decision_rule: str
    registered_at_ms: int
    locked_sha256: str | None = None
    pre_registered_before_eval: bool = False

    def content(self) -> dict[str, Any]:
        return {
            "hypothesis_id": self.hypothesis_id,
            "description": self.description,
            "assets": list(self.assets),
            "timeframes": list(self.timeframes),
            "decision_rule": self.decision_rule,
            "registered_at_ms": self.registered_at_ms,
        }

    def compute_locked_sha256(self) -> str:
        return canonical_sha256(self.content())

    def lock(self) -> "PreRegisteredHypothesis":
        return PreRegisteredHypothesis(
            hypothesis_id=self.hypothesis_id,
            description=self.description,
            assets=tuple(self.assets),
            timeframes=tuple(self.timeframes),
            decision_rule=self.decision_rule,
            registered_at_ms=self.registered_at_ms,
            locked_sha256=self.compute_locked_sha256(),
            pre_registered_before_eval=True,
        )

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["assets"] = list(self.assets)
        d["timeframes"] = list(self.timeframes)
        return d

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "PreRegisteredHypothesis":
        kwargs = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        for k in ("assets", "timeframes"):
            if isinstance(kwargs.get(k), list):
                kwargs[k] = tuple(kwargs[k])
        return cls(**kwargs)


@dataclass(frozen=True)
class ChronologicalSplitSpec:
    development_start_ms: int
    development_end_ms: int
    calibration_start_ms: int
    calibration_end_ms: int
    evaluation_start_ms: int
    evaluation_end_ms: int
    embargo_ms: int = 900_000
    source_paths: tuple[str, ...] = field(default_factory=tuple)
    uses_frozen_holdout: bool = False
    evaluation_data_origin: str = "UNSPECIFIED"

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["source_paths"] = list(self.source_paths)
        return d

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "ChronologicalSplitSpec":
        kwargs = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if isinstance(kwargs.get("source_paths"), list):
            kwargs["source_paths"] = tuple(kwargs["source_paths"])
        return cls(**kwargs)


@dataclass(frozen=True)
class ProspectiveEvaluationResult:
    status: str
    decision: str
    accepted: bool
    metrics: dict[str, Any]
    hypotheses: list[dict[str, Any]]
    rejection_reasons: tuple[str, ...]
    post_hoc_selection_blocked: bool
    pre_registration_valid: bool
    details: dict[str, Any]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["rejection_reasons"] = list(self.rejection_reasons)
        return d


# =====================================================================
# SEPARACAO CRONOLOGICA E HOLDOUT
# =====================================================================


def _path_violation(path: Any) -> str | None:
    v = protected_path_violation(str(path))
    if v:
        return v
    name = Path(str(path)).name.lower()
    if "holdout-freeze" in name or name == "union_obs.json":
        return REASON_HOLDOUT_PATH
    return None


def validate_chronological_split(split: ChronologicalSplitSpec | Mapping[str, Any]) -> dict[str, Any]:
    reasons: list[str] = []
    if isinstance(split, Mapping):
        try:
            split = ChronologicalSplitSpec.from_mapping(split)
        except TypeError:
            split = None  # type: ignore[assignment]
    if not isinstance(split, ChronologicalSplitSpec):
        return {"valid": False, "reasons": [REASON_SPLIT_INVALID]}
    vals = [
        split.development_start_ms, split.development_end_ms, split.calibration_start_ms,
        split.calibration_end_ms, split.evaluation_start_ms, split.evaluation_end_ms, split.embargo_ms,
    ]
    if not all(_int(v) for v in vals) or split.embargo_ms < 0:
        return {"valid": False, "reasons": [REASON_SPLIT_INVALID]}
    if not (split.development_start_ms <= split.development_end_ms):
        reasons.append(REASON_SPLIT_ORDER)
    ordered = (
        split.development_end_ms < split.calibration_start_ms
        and split.calibration_start_ms <= split.calibration_end_ms
        and split.calibration_end_ms < split.evaluation_start_ms
        and split.evaluation_start_ms <= split.evaluation_end_ms
    )
    if not ordered:
        reasons.append(REASON_SPLIT_ORDER)
    elif (
        split.calibration_start_ms - split.development_end_ms < split.embargo_ms
        or split.evaluation_start_ms - split.calibration_end_ms < split.embargo_ms
    ):
        reasons.append(REASON_EMBARGO)
    # Holdout congelado: o trecho >= DEV_CUTOFF_MS do arquivo historico nunca pode ser
    # usado. Janelas prospectivas posteriores ao corte so sao aceitas se declaradas como
    # coleta prospectiva futura autorizada (nunca o holdout congelado).
    if split.uses_frozen_holdout or split.evaluation_data_origin == "FROZEN_HOLDOUT":
        reasons.append(REASON_HOLDOUT_TOUCH)
    elif max(vals[:6]) >= DEV_CUTOFF_MS and split.evaluation_data_origin != PROSPECTIVE_ORIGIN:
        reasons.append(REASON_HOLDOUT_TOUCH)
    if split.development_end_ms >= DEV_CUTOFF_MS or split.calibration_end_ms >= DEV_CUTOFF_MS:
        if REASON_HOLDOUT_TOUCH not in reasons:
            reasons.append(REASON_HOLDOUT_TOUCH)
    for p in split.source_paths:
        if _path_violation(p):
            reasons.append(REASON_HOLDOUT_PATH)
            break
    seen: set[str] = set()
    ordered_r = [r for r in reasons if not (r in seen or seen.add(r))]
    return {
        "valid": not ordered_r,
        "reasons": ordered_r,
        "split": split.to_dict(),
        "dev_cutoff_ms": DEV_CUTOFF_MS,
    }


# =====================================================================
# PRONTIDAO PARA INICIO DE COLETA FUTURA AUTORIZADA
# =====================================================================


def validate_prospective_readiness(
    *,
    protocol: ProspectiveCollectionProtocol | None = None,
    authorization_record: Mapping[str, Any] | None = None,
    source_qualification_status: str | None = None,
    sandbox_report: Mapping[str, Any] | Any | None = None,
    split: ChronologicalSplitSpec | Mapping[str, Any] | None = None,
    preregistered: Sequence[PreRegisteredHypothesis | Mapping[str, Any]] | None = None,
    baseline_live_collection_enabled: bool = LIVE_COLLECTION_ENABLED,
    real_orders: int = REAL_ORDERS,
    live_execution: str = LIVE_EXECUTION,
    live_broker_connection_enabled: bool = LIVE_BROKER_CONNECTION_ENABLED,
) -> dict[str, Any]:
    protocol = protocol or ProspectiveCollectionProtocol()
    reasons: list[str] = []
    checks: dict[str, bool] = {}

    checks["baseline_live_collection_disabled"] = baseline_live_collection_enabled is False
    if not checks["baseline_live_collection_disabled"]:
        reasons.append(REASON_BASELINE_LIVE_COLLECTION)

    auth_ok = False
    if authorization_record is None:
        reasons.append(REASON_AUTH_MISSING)
    elif isinstance(authorization_record, Mapping):
        auth_ok = (
            authorization_record.get("authorized") is True
            and bool(str(authorization_record.get("authorized_by") or "").strip())
            and _int(authorization_record.get("authorized_at_ms"))
            and is_valid_sha256(authorization_record.get("authorization_sha256"))
            and authorization_record.get("scope") == "OFFLINE_PROSPECTIVE_DATA_COLLECTION_ONLY"
            and authorization_record.get("financial_execution_authorized", False) is False
        )
        if not auth_ok:
            reasons.append(REASON_AUTH_INVALID)
    else:
        reasons.append(REASON_AUTH_INVALID)
    checks["explicit_authorization_record"] = bool(auth_ok)

    checks["source_qualified"] = source_qualification_status == SOURCE_STATUS_QUALIFIED
    if not checks["source_qualified"]:
        reasons.append(REASON_SOURCE_NOT_QUALIFIED)

    sb = sandbox_report.to_dict() if hasattr(sandbox_report, "to_dict") else sandbox_report
    sb_ok = (
        isinstance(sb, Mapping)
        and sb.get("accepted") is True
        and isinstance(sb.get("checks"), Mapping)
        and len(sb["checks"]) >= 6
        and all(bool(v) for v in sb["checks"].values())
        and sb.get("financial_execution_connected", False) is False
    )
    checks["sandbox_integrity_checks_passed"] = bool(sb_ok)
    if not sb_ok:
        reasons.append(REASON_SANDBOX)

    checks["real_orders_zero"] = real_orders == 0 and not isinstance(real_orders, bool)
    if not checks["real_orders_zero"]:
        reasons.append(REASON_REAL_ORDERS)
    checks["live_execution_disabled"] = live_execution == "DISABLED"
    if not checks["live_execution_disabled"]:
        reasons.append(REASON_LIVE_EXECUTION)
    checks["live_broker_connection_disabled"] = live_broker_connection_enabled is False
    if not checks["live_broker_connection_disabled"]:
        reasons.append(REASON_BROKER_CONN)

    split_res = None
    if split is not None:
        split_res = validate_chronological_split(split)
        checks["chronological_split_valid"] = bool(split_res["valid"])
        reasons.extend(split_res["reasons"])
    else:
        checks["chronological_split_valid"] = False
        reasons.append(REASON_SPLIT_INVALID)

    prereg_res = validate_preregistration(preregistered, evaluation_start_ms=(split_res or {}).get("split", {}).get("evaluation_start_ms") if split_res else None)
    checks["hypotheses_pre_registered"] = prereg_res["valid"]
    reasons.extend(prereg_res["reasons"])

    ready = all(checks.values()) and not reasons
    core = {
        "mode": "OFFLINE_DIAGNOSTIC_ONLY",
        "protocol": protocol.to_dict(),
        "status": STATUS_READY if ready else STATUS_NOT_READY,
        "ready": ready,
        "checks": checks,
        "blocking_reasons": reasons,
        "chronological_split": split_res,
        "preregistration": prereg_res,
        "collection_started": False,
        "decision": "AGUARDAR",
        "real_orders": REAL_ORDERS,
        "live_execution_authorized": False,
        "guardrails": guardrails_snapshot(),
    }
    return {**core, "readiness_sha256": canonical_sha256(core)}


def validate_preregistration(
    preregistered: Sequence[PreRegisteredHypothesis | Mapping[str, Any]] | None,
    *,
    evaluation_start_ms: int | None = None,
) -> dict[str, Any]:
    reasons: list[str] = []
    ids: list[str] = []
    if not preregistered:
        return {"valid": False, "reasons": [REASON_PREREG_MISSING], "hypothesis_ids": []}
    for h in preregistered:
        if isinstance(h, Mapping):
            try:
                h = PreRegisteredHypothesis.from_mapping(h)
            except TypeError:
                reasons.append(REASON_PREREG_HASH)
                continue
        if not isinstance(h, PreRegisteredHypothesis):
            reasons.append(REASON_PREREG_HASH)
            continue
        ids.append(h.hypothesis_id)
        if h.pre_registered_before_eval is not True or not is_valid_sha256(h.locked_sha256) or str(h.locked_sha256).lower() != h.compute_locked_sha256():
            reasons.append(REASON_PREREG_HASH)
        if evaluation_start_ms is not None and _int(evaluation_start_ms) and (not _int(h.registered_at_ms) or h.registered_at_ms >= evaluation_start_ms):
            reasons.append(REASON_PREREG_AFTER)
    if len(set(ids)) != len(ids):
        reasons.append(REASON_PREREG_HASH)
    seen: set[str] = set()
    out = [r for r in reasons if not (r in seen or seen.add(r))]
    return {"valid": not out, "reasons": out, "hypothesis_ids": ids}


# =====================================================================
# CRITERIOS DE REJEICAO DE DADOS
# =====================================================================


def check_prospective_records(
    records: Sequence[Mapping[str, Any]],
    *,
    protocol: ProspectiveCollectionProtocol | None = None,
    source_paths: Iterable[Any] = (),
) -> dict[str, Any]:
    protocol = protocol or ProspectiveCollectionProtocol()
    reasons: list[str] = []
    dup = ooo = lat = gaps = invalid = holdout = synth = prov = 0
    seen: set[tuple[Any, ...]] = set()
    prev_ts_by_stream: dict[Any, int] = {}
    prev_by_key: dict[tuple[Any, Any], int] = {}
    for rec in records:
        ts = rec.get("timestamp_ms")
        if not _int(ts):
            invalid += 1
            continue
        key = (rec.get("hypothesis_id"), rec.get("asset"), rec.get("timeframe"), int(ts))
        if key in seen:
            dup += 1
        seen.add(key)
        stream = rec.get("hypothesis_id")
        if stream in prev_ts_by_stream and int(ts) < prev_ts_by_stream[stream]:
            ooo += 1
        prev_ts_by_stream[stream] = int(ts)
        rcv = rec.get("received_at_ms")
        if rcv is not None:
            if not _int(rcv) or int(rcv) - int(ts) > protocol.max_latency_ms or int(rcv) < int(ts):
                lat += 1
        sk = (rec.get("asset"), rec.get("timeframe"))
        if sk in prev_by_key and int(ts) - prev_by_key[sk] > protocol.max_gap_ms:
            gaps += 1
        prev_by_key[sk] = int(ts)
        if rec.get("from_frozen_holdout") is True or rec.get("data_origin") == "FROZEN_HOLDOUT":
            holdout += 1
        elif int(ts) >= DEV_CUTOFF_MS and rec.get("data_origin") != PROSPECTIVE_ORIGIN:
            holdout += 1
        idx = rec.get("archive_index")
        if _int(idx) and int(idx) >= DEV_CUT_INDEX:
            holdout += 1
        if rec.get("synthetic") is True or rec.get("synthetic_data") is True:
            synth += 1
        if not is_valid_sha256(rec.get("provenance_sha256")):
            prov += 1
        for p in rec.get("source_paths", ()) or ():
            if _path_violation(p):
                holdout += 1
    for p in source_paths:
        if _path_violation(p):
            holdout += 1
    if dup:
        reasons.append(REASON_DUPLICATE)
    if ooo:
        reasons.append(REASON_OUT_OF_ORDER)
    if lat:
        reasons.append(REASON_LATENCY)
    if gaps:
        reasons.append(REASON_GAPS)
    if prov:
        reasons.append(REASON_PROVENANCE)
    if synth:
        reasons.append(REASON_SYNTHETIC)
    if invalid:
        reasons.append(REASON_RECORD_INVALID)
    if holdout:
        reasons.append(REASON_HOLDOUT_TOUCH)
    return {
        "accepted": not reasons,
        "n_records": len(records),
        "duplicate_count": dup,
        "out_of_order_count": ooo,
        "latency_violation_count": lat,
        "gap_count": gaps,
        "missing_provenance_count": prov,
        "synthetic_count": synth,
        "invalid_count": invalid,
        "holdout_touch_count": holdout,
        "rejection_reasons": reasons,
    }


# =====================================================================
# METRICAS
# =====================================================================


def _pnl(rec: Mapping[str, Any], default_payout: float | None) -> float | None:
    if "pnl" in rec and _finite(rec["pnl"]):
        return float(rec["pnl"])
    win = rec.get("win")
    if not isinstance(win, (bool, np.bool_)):
        return None
    payout = rec.get("payout", default_payout)
    cost = rec.get("cost", 0.0)
    if not _finite(payout) or not _finite(cost):
        return None
    return float(payout) - float(cost) if bool(win) else -1.0 - float(cost)


def block_bootstrap_lcb(values: np.ndarray, *, block: int = 20, n_boot: int = 400, alpha: float = 0.05, seed: int = 137) -> float | None:
    v = np.asarray(values, dtype=float)
    n = len(v)
    if n == 0:
        return None
    if n < 5:
        return float(np.mean(v) - 1.0)
    blk = max(1, min(int(block), max(1, n // 3)))
    n_blocks = int(math.ceil(n / blk))
    max_start = max(1, n - blk + 1)
    rng = np.random.default_rng(int(seed))
    starts = rng.integers(0, max_start, size=(int(n_boot), n_blocks))
    means = np.empty(int(n_boot))
    for i in range(int(n_boot)):
        idx = (starts[i][:, None] + np.arange(blk)[None, :]).ravel()[:n]
        idx = np.minimum(idx, n - 1)
        means[i] = float(np.mean(v[idx]))
    return float(np.quantile(means, alpha))


def expected_calibration_error(probs: np.ndarray, labels: np.ndarray, n_bins: int = 10) -> float | None:
    if len(probs) == 0:
        return None
    edges = np.linspace(0.0, 1.0, n_bins + 1)
    ece = 0.0
    n = len(probs)
    for b in range(n_bins):
        lo, hi = edges[b], edges[b + 1]
        mask = (probs >= lo) & ((probs < hi) if b < n_bins - 1 else (probs <= hi))
        if not mask.any():
            continue
        ece += (mask.sum() / n) * abs(float(np.mean(probs[mask])) - float(np.mean(labels[mask])))
    return float(ece)


def max_drawdown_from_pnl(pnl: np.ndarray) -> float:
    if len(pnl) == 0:
        return 0.0
    equity = np.concatenate([[0.0], np.cumsum(pnl)])
    peak = np.maximum.accumulate(equity)
    return float(np.max(peak - equity))


def compute_prospective_metrics(
    trades: Sequence[Mapping[str, Any]],
    *,
    n_opportunities: int | None = None,
    protocol: ProspectiveCollectionProtocol | None = None,
) -> dict[str, Any]:
    protocol = protocol or ProspectiveCollectionProtocol()
    taken = [t for t in trades if t.get("taken", True) is not False]
    wins = np.asarray([1.0 if bool(t.get("win")) else 0.0 for t in taken], dtype=float)
    pnl = np.asarray([_pnl(t, protocol.breakeven_payout) if _pnl(t, protocol.breakeven_payout) is not None else np.nan for t in taken], dtype=float)
    n = len(taken)
    probs = np.asarray([float(t["probability"]) if _finite(t.get("probability")) else np.nan for t in taken], dtype=float)
    pmask = np.isfinite(probs)
    opp = n_opportunities if _int(n_opportunities) and n_opportunities > 0 else len(trades)

    groups: dict[str, dict[str, Any]] = {}
    for t, w in zip(taken, wins):
        k = f"{t.get('asset')}|{t.get('timeframe')}"
        g = groups.setdefault(k, {"asset": t.get("asset"), "timeframe": t.get("timeframe"), "n": 0, "wins": 0})
        g["n"] += 1
        g["wins"] += int(w)
    for g in groups.values():
        g["win_rate"] = round(g["wins"] / g["n"], 6) if g["n"] else None
    wrs = [g["win_rate"] for g in groups.values() if g["n"] >= 1]
    stability = {
        "groups": dict(sorted(groups.items())),
        "n_groups": len(groups),
        "min_group_win_rate": min(wrs) if wrs else None,
        "max_group_win_rate": max(wrs) if wrs else None,
        "win_rate_dispersion_std": round(float(np.std(wrs)), 6) if len(wrs) >= 2 else None,
    }
    pnl_ok = pnl[np.isfinite(pnl)]
    return {
        "n_trades": n,
        "n_opportunities": int(opp),
        "win_rate": float(np.mean(wins)) if n else None,
        "net_expectancy": float(np.mean(pnl_ok)) if len(pnl_ok) else None,
        "net_expectancy_computable": bool(len(pnl_ok) == n and n > 0),
        "ev_lcb": block_bootstrap_lcb(pnl_ok, block=protocol.bootstrap_block, n_boot=protocol.bootstrap_n, seed=protocol.seed) if len(pnl_ok) == n and n else None,
        "brier_score": float(np.mean((probs[pmask] - wins[pmask]) ** 2)) if pmask.any() else None,
        "calibration_ece": expected_calibration_error(probs[pmask], wins[pmask]) if pmask.any() else None,
        "max_drawdown": max_drawdown_from_pnl(pnl_ok) if len(pnl_ok) else None,
        "coverage": float(n / opp) if opp else 0.0,
        "stability_by_asset_and_tf": stability,
    }


# =====================================================================
# AVALIACAO DA JANELA PROSPECTIVA
# =====================================================================


def evaluate_prospective_window(
    records: Sequence[Mapping[str, Any]],
    *,
    preregistered: Sequence[PreRegisteredHypothesis | Mapping[str, Any]] | None,
    split: ChronologicalSplitSpec | Mapping[str, Any],
    protocol: ProspectiveCollectionProtocol | None = None,
    evaluated_hypothesis_ids: Sequence[str] | None = None,
    n_folds: int | None = None,
    source_paths: Iterable[Any] = (),
    synthetic_fixture: bool = False,
) -> ProspectiveEvaluationResult:
    """Avalia TODAS as hipoteses pre-registradas juntas (BH/FDR). Nunca promove fixture a evidencia."""
    protocol = protocol or ProspectiveCollectionProtocol()
    reasons: list[str] = []

    split_res = validate_chronological_split(split)
    reasons.extend(split_res["reasons"])
    eval_start = (split_res.get("split") or {}).get("evaluation_start_ms")
    eval_end = (split_res.get("split") or {}).get("evaluation_end_ms")

    prereg = validate_preregistration(preregistered, evaluation_start_ms=eval_start)
    reasons.extend(prereg["reasons"])
    registered_ids = list(prereg["hypothesis_ids"])

    post_hoc_blocked = True
    if evaluated_hypothesis_ids is not None and sorted(set(evaluated_hypothesis_ids)) != sorted(set(registered_ids)):
        reasons.append(REASON_POST_HOC)

    data_check = check_prospective_records(records, protocol=protocol, source_paths=source_paths)
    reasons.extend(data_check["rejection_reasons"])

    # registros fora da janela de avaliacao
    outside = 0
    if _int(eval_start) and _int(eval_end):
        for r in records:
            ts = r.get("timestamp_ms")
            if _int(ts) and not (eval_start <= int(ts) <= eval_end):
                outside += 1
    if outside:
        reasons.append("RECORDS_OUTSIDE_EVALUATION_WINDOW")

    present_ids = {r.get("hypothesis_id") for r in records}
    if any(h not in registered_ids for h in present_ids if h is not None):
        reasons.append(REASON_UNREGISTERED)

    hyp_rows: list[dict[str, Any]] = []
    pvals: list[float] = []
    for hid in registered_ids:
        sub = [r for r in records if r.get("hypothesis_id") == hid]
        opp = len(sub)
        m = compute_prospective_metrics(sub, n_opportunities=opp, protocol=protocol)
        taken = [r for r in sub if r.get("taken", True) is not False]
        wins = int(sum(1 for r in taken if bool(r.get("win"))))
        payout = protocol.breakeven_payout
        if payout is not None and taken:
            be = 1.0 / (1.0 + float(payout))
            p = float(binomtest(wins, len(taken), be, alternative="greater").pvalue)
        else:
            be = None
            p = 1.0
        pvals.append(p)
        ts_taken = [int(r["timestamp_ms"]) for r in taken if _int(r.get("timestamp_ms"))]
        days = (len({t // DAY_MS for t in ts_taken})) if ts_taken else 0
        assets = len({r.get("asset") for r in taken})
        cov_reasons = []
        if len(taken) < protocol.min_trades:
            cov_reasons.append(REASON_COVERAGE_TRADES)
        if m["coverage"] < protocol.min_coverage_rate:
            cov_reasons.append(REASON_COVERAGE_RATE)
        if days < protocol.min_days:
            cov_reasons.append(REASON_COVERAGE_DAYS)
        if assets < protocol.min_assets:
            cov_reasons.append(REASON_COVERAGE_ASSETS)
        if not _int(n_folds) or n_folds < protocol.min_folds:
            cov_reasons.append(REASON_COVERAGE_FOLDS)
        hyp_rows.append({
            "hypothesis_id": hid,
            "metrics": m,
            "n_days": days,
            "n_assets": assets,
            "breakeven_win_rate": be,
            "payout_documented": payout is not None,
            "p_value_vs_breakeven": p,
            "coverage_requirements_met": not cov_reasons,
            "coverage_rejection_reasons": cov_reasons,
        })

    corrections = apply_multiple_testing_corrections(pvals, alpha=protocol.fdr_alpha) if pvals else []
    for row, c in zip(hyp_rows, corrections):
        row["multiple_testing"] = c
        row["bh_survivor"] = bool(
            c["bh_significant"]
            and row["coverage_requirements_met"]
            and row["metrics"]["ev_lcb"] is not None
            and row["metrics"]["ev_lcb"] > 0
        )

    for row in hyp_rows:
        for cr in row["coverage_rejection_reasons"]:
            if cr not in reasons:
                reasons.append(cr)

    seen: set[str] = set()
    reasons = [r for r in reasons if not (r in seen or seen.add(r))]
    accepted = not reasons
    survivors = [r["hypothesis_id"] for r in hyp_rows if r["bh_survivor"]] if accepted else []
    core_metrics = {r["hypothesis_id"]: r["metrics"] for r in hyp_rows}
    return ProspectiveEvaluationResult(
        status="PROSPECTIVE_WINDOW_EVALUATED_OFFLINE" if accepted else STATUS_BLOCKED,
        decision="AGUARDAR",
        accepted=accepted,
        metrics=core_metrics,
        hypotheses=hyp_rows,
        rejection_reasons=tuple(reasons),
        post_hoc_selection_blocked=post_hoc_blocked,
        pre_registration_valid=bool(prereg["valid"]),
        details={
            "split": split_res,
            "preregistration": prereg,
            "data_checks": data_check,
            "records_outside_evaluation_window": outside,
            "n_preregistered_hypotheses": len(registered_ids),
            "bh_survivors": survivors,
            "bh_survivor_count": len(survivors),
            "required_metrics": list(REQUIRED_METRICS),
            "synthetic_fixture": bool(synthetic_fixture),
            "experimental_evidence": False if synthetic_fixture else accepted,
            "independent_prospective_validation_completed": False,
            "win_rate_improvement_claimed": False,
            "real_orders": REAL_ORDERS,
            "guardrails": guardrails_snapshot(),
        },
    )
