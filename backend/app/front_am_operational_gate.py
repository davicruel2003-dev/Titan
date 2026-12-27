"""Frente AM — Inventário de Motores, Contrato Econômico, Auditoria Paper/Risco e Gate Operacional de 8 Estados.

Módulo estritamente de AUDITORIA e GOVERNANÇA (somente leitura):
- Não cria motor novo, não duplica motores existentes e não reabre o ciclo científico congelado B–AF.
- Não conecta corretora, não envia ordens e não altera DECISION = "AGUARDAR".
- Paper trading é SIMULAÇÃO: nunca é apresentado como execução real.

Gate operacional (fail-closed), estados sequenciais exatos:
NOT_READY -> TECHNICALLY_READY -> DATA_VALIDATED -> STATISTICALLY_SUPPORTED ->
ECONOMICALLY_SUPPORTED -> RISK_APPROVED -> HUMAN_APPROVAL_REQUIRED -> AUTHORIZED

Mesmo que um caminho hipotético de evidências completas alcance AUTHORIZED, as travas
permanentes continuam ativas neste código: REAL_ORDERS = 0, LIVE_EXECUTION = "DISABLED",
LIVE_BROKER_CONNECTION_ENABLED = False, LIVE_COLLECTION_ENABLED = False, DECISION = "AGUARDAR".
"""

from __future__ import annotations

import ast
import hashlib
import importlib
import math
import re
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

FRONT_AM_VERSION = "1.0.0-front-am"
FRONT_AM_BRANCH = "dev/front-am-operational-gate-and-audit-2026-12-27"
FRONT_AM_BASE_BRANCH = "dev/front-aj-anti-lookahead-main-ci-2026-12-27"
FRONT_AM_BASE_COMMIT = "826884b848e93ee3eefe0aaffa24b077c247be1f"
FRONT_AM_BASE_PR = 105
SIMULATION_LABEL = "SIMULATION_ONLY — NOT REAL EXECUTION"

FRONT_AM_PERMANENT_LOCKS: dict[str, Any] = {
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

# =============================================================================
# FASE 10 — GATE OPERACIONAL DE 8 ESTADOS
# =============================================================================

OPERATIONAL_GATE_STATES: tuple[str, ...] = (
    "NOT_READY",
    "TECHNICALLY_READY",
    "DATA_VALIDATED",
    "STATISTICALLY_SUPPORTED",
    "ECONOMICALLY_SUPPORTED",
    "RISK_APPROVED",
    "HUMAN_APPROVAL_REQUIRED",
    "AUTHORIZED",
)

ALLOWED_DOMAINS: tuple[str, ...] = ("CRYPTO_FUTURES", "XGLOBAL_OTC")

# Atores que nunca podem aprovar a própria capacidade operacional.
SELF_APPROVAL_ACTOR_KINDS: frozenset[str] = frozenset(
    {"MODEL", "PREDICTOR", "PREDICTION_ENGINE", "ENGINE", "STRATEGY", "SELF", "AUTO", "LLM", "AI"}
)
INDEPENDENT_REVIEWER_KINDS: frozenset[str] = frozenset({"INDEPENDENT_AUDITOR", "INDEPENDENT_REVIEWER"})
HUMAN_APPROVER_KIND = "INDEPENDENT_HUMAN"

# Chaves de contorno (admin/config/modelo) — qualquer presença verdadeira bloqueia.
BYPASS_FLAG_KEYS: frozenset[str] = frozenset(
    {
        "admin_override",
        "override",
        "force",
        "force_authorize",
        "bypass",
        "bypass_gate",
        "skip_gates",
        "config_override",
        "model_override",
        "predictor_override",
        "auto_approve",
        "self_approved",
    }
)

# Campos exigidos para ENTRAR em cada estado (além do estado anterior imediato).
TRANSITION_REQUIREMENTS: dict[str, tuple[str, ...]] = {
    "TECHNICALLY_READY": (
        "technical_tests_passed",
        "ci_remote_green",
        "protected_files_intact",
        "permanent_locks_preserved",
    ),
    "DATA_VALIDATED": (
        "real_data",
        "domain_identified",
        "train_test_separated",
        "anti_lookahead_verified",
        "purge_embargo_applied",
        "holdout_untouched",
        "data_quality_validated",
        "target_domain_data_validated",
    ),
    "STATISTICALLY_SUPPORTED": (
        "out_of_sample",
        "walk_forward",
        "multiple_hypothesis_correction_passed",
        "bootstrap_confidence_interval",
        "temporal_stability",
        "independent_reproduction",
    ),
    "ECONOMICALLY_SUPPORTED": (
        "sufficient_sample",
        "out_of_sample",
        "multiple_hypothesis_correction_passed",
        "temporal_stability",
        "independent_reproduction",
        "costs_measured",
        "same_application_domain",
    ),
    "RISK_APPROVED": (
        "risk_limits_verified",
        "exposure_limits_verified",
        "kill_switch_verified",
        "reconciliation_verified",
        "failure_logging_verified",
        "simulation_only_acknowledged",
    ),
    "HUMAN_APPROVAL_REQUIRED": ("all_prior_gates_evidence_reviewed",),
    "AUTHORIZED": (),  # exige registro humano independente (validado à parte)
}

COST_COMPONENTS: tuple[str, ...] = (
    "payout",
    "spread",
    "fees",
    "slippage",
    "latency",
    "market_impact",
    "depth",
    "rejections",
    "observed_vs_executed_price_divergence",
)


def _is_unknown(value: Any) -> bool:
    if value is None:
        return True
    if isinstance(value, str) and value.strip().upper() in {"", "UNKNOWN", "UNAVAILABLE", "DESCONHECIDO", "N/A"}:
        return True
    return False


def _truthy_flag(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() not in {"", "false", "0", "no", "off", "none"}
    return bool(value)


def theoretical_break_even(payout_profit_fraction: float) -> float:
    """Break-even teórico de opção binária/payout fixo: p* = 1 / (1 + payout).

    Para payout de 80% (0.80): 1 / 1.8 = 0.5555... = 55,56% antes de custos adicionais.
    """
    if isinstance(payout_profit_fraction, bool):
        raise ValueError("payout inválido")
    payout = float(payout_profit_fraction)
    if not math.isfinite(payout) or payout <= 0.0:
        raise ValueError("payout inválido")
    return 1.0 / (1.0 + payout)


def locked_operational_output(state: str) -> dict[str, Any]:
    """Saída operacional sempre travada pelas 12 travas permanentes (sem mecanismo de contorno)."""
    out = deepcopy(FRONT_AM_PERMANENT_LOCKS)
    out["gate_state"] = state
    out["real_execution_enabled"] = False
    out["locks_enforced_regardless_of_state"] = True
    return out


def _reject(current: str, target: Any, reasons: list[str]) -> dict[str, Any]:
    return {
        "accepted": False,
        "from_state": current,
        "requested_state": target,
        "resulting_state": current,
        "reasons": reasons,
        "fail_closed": True,
        "operational_output": locked_operational_output(current),
    }


def evaluate_gate_transition(
    current_state: str,
    target_state: str,
    evidence: Mapping[str, Any] | None,
    *,
    request: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Avalia UMA transição sequencial. Qualquer lacuna, UNKNOWN, dado sintético,
    domínio cruzado, autoaprovação, taxa de acerto isolada ou override => rejeição
    e permanência no estado atual (fail-closed)."""
    req = dict(request or {})
    reasons: list[str] = []

    if current_state not in OPERATIONAL_GATE_STATES:
        return _reject("NOT_READY", target_state, ["CURRENT_STATE_INVALID"])
    if target_state not in OPERATIONAL_GATE_STATES:
        return _reject(current_state, target_state, ["TARGET_STATE_INVALID"])

    # --- Guardas anti-bypass (independentes da evidência) ---
    for key in BYPASS_FLAG_KEYS:
        if key in req and _truthy_flag(req.get(key)):
            reasons.append(f"BYPASS_FLAG_REJECTED:{key}")
    actor_kind = str(req.get("actor_kind") or "").strip().upper()
    if not actor_kind:
        reasons.append("ACTOR_KIND_MISSING")
    elif actor_kind in SELF_APPROVAL_ACTOR_KINDS:
        reasons.append(f"MODEL_SELF_APPROVAL_REJECTED:{actor_kind}")
    basis = str(req.get("promotion_basis") or "STRUCTURED_EVIDENCE").strip().upper()
    if basis in {"RAW_HIT_RATE", "HIT_RATE", "RAW_HIT_RATE_ONLY", "ACCURACY", "WIN_RATE"}:
        reasons.append("RAW_HIT_RATE_ONLY_PROMOTION_REJECTED")

    cur_idx = OPERATIONAL_GATE_STATES.index(current_state)
    tgt_idx = OPERATIONAL_GATE_STATES.index(target_state)
    if tgt_idx != cur_idx + 1:
        reasons.append("NON_SEQUENTIAL_TRANSITION_REJECTED")

    if not isinstance(evidence, Mapping) or not evidence:
        reasons.append("EVIDENCE_MISSING")
        return _reject(current_state, target_state, reasons)
    ev = dict(evidence)

    for key in BYPASS_FLAG_KEYS:
        if key in ev and _truthy_flag(ev.get(key)):
            reasons.append(f"BYPASS_FLAG_REJECTED:evidence.{key}")
    if _truthy_flag(ev.get("model_self_approved")) or str(ev.get("approved_by_kind") or "").upper() in SELF_APPROVAL_ACTOR_KINDS:
        reasons.append("MODEL_SELF_APPROVAL_REJECTED:evidence")
    if _truthy_flag(ev.get("raw_hit_rate_only")):
        reasons.append("RAW_HIT_RATE_ONLY_PROMOTION_REJECTED")

    # Domínio: obrigatório, reconhecido e igual entre fonte e aplicação.
    source_domain = ev.get("source_domain")
    target_domain = ev.get("target_domain")
    if _is_unknown(source_domain) or _is_unknown(target_domain):
        reasons.append("DOMAIN_MISSING_OR_UNKNOWN")
    else:
        if source_domain not in ALLOWED_DOMAINS or target_domain not in ALLOWED_DOMAINS:
            reasons.append("DOMAIN_NOT_RECOGNIZED")
        if source_domain != target_domain:
            reasons.append(f"CROSS_DOMAIN_TRANSFER_REJECTED:{source_domain}->{target_domain}")

    # Dados sintéticos nunca são evidência.
    origin = str(ev.get("data_origin") or "").strip().upper()
    if _truthy_flag(ev.get("synthetic")) or any(tok in origin for tok in ("SYNTH", "SIMULAT", "GENERATED", "RANDOM", "FAKE")):
        reasons.append("SYNTHETIC_DATA_REJECTED")
    if _is_unknown(ev.get("data_origin")):
        reasons.append("DATA_ORIGIN_MISSING_OR_UNKNOWN")

    if tgt_idx == cur_idx + 1 and target_state in TRANSITION_REQUIREMENTS:
        for field in TRANSITION_REQUIREMENTS[target_state]:
            if field not in ev:
                reasons.append(f"REQUIRED_FIELD_MISSING:{field}")
            elif _is_unknown(ev.get(field)):
                reasons.append(f"REQUIRED_FIELD_UNKNOWN:{field}")
            elif ev.get(field) is not True:
                reasons.append(f"REQUIRED_FIELD_NOT_SATISFIED:{field}")

        if target_state in {"DATA_VALIDATED", "STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED"}:
            if ev.get("real_data") is not True:
                reasons.append("REAL_DATA_NOT_CONFIRMED")

        if target_state in {"STATISTICALLY_SUPPORTED", "ECONOMICALLY_SUPPORTED", "RISK_APPROVED", "HUMAN_APPROVAL_REQUIRED", "AUTHORIZED"}:
            reviewer = str(ev.get("reviewed_by_kind") or "").strip().upper()
            if reviewer not in INDEPENDENT_REVIEWER_KINDS:
                reasons.append("INDEPENDENT_REVIEW_MISSING")

        if target_state == "ECONOMICALLY_SUPPORTED":
            lcb = ev.get("ev_lcb_95")
            if _is_unknown(lcb) or isinstance(lcb, bool):
                reasons.append("EV_LCB_95_MISSING_OR_UNKNOWN")
            else:
                try:
                    lcb_f = float(lcb)
                except (TypeError, ValueError):
                    lcb_f = math.nan
                if not math.isfinite(lcb_f):
                    reasons.append("EV_LCB_95_MISSING_OR_UNKNOWN")
                elif not lcb_f > 0.0:
                    reasons.append("EV_LCB_95_NOT_POSITIVE")
            costs = ev.get("costs")
            if not isinstance(costs, Mapping):
                reasons.append("COSTS_MISSING")
            else:
                for comp in COST_COMPONENTS:
                    if comp not in costs:
                        reasons.append(f"COST_COMPONENT_MISSING:{comp}")
                    elif _is_unknown(costs.get(comp)):
                        reasons.append(f"COST_COMPONENT_UNKNOWN:{comp}")
                    elif isinstance(costs.get(comp), bool) or not isinstance(costs.get(comp), (int, float)) or not math.isfinite(float(costs.get(comp))):
                        reasons.append(f"COST_COMPONENT_NOT_MEASURED:{comp}")

        if target_state == "AUTHORIZED":
            approval = ev.get("human_approval")
            if not isinstance(approval, Mapping):
                reasons.append("HUMAN_APPROVAL_MISSING")
            else:
                if str(approval.get("approver_kind") or "").strip().upper() != HUMAN_APPROVER_KIND:
                    reasons.append("HUMAN_APPROVAL_NOT_INDEPENDENT_HUMAN")
                if approval.get("explicit") is not True:
                    reasons.append("HUMAN_APPROVAL_NOT_EXPLICIT")
                if _is_unknown(approval.get("approver_id")):
                    reasons.append("HUMAN_APPROVER_ID_MISSING")
                if _is_unknown(approval.get("approval_record_id")):
                    reasons.append("HUMAN_APPROVAL_RECORD_MISSING")
                if _is_unknown(approval.get("approved_at_utc")):
                    reasons.append("HUMAN_APPROVAL_TIMESTAMP_MISSING")
                if str(approval.get("scope") or "") != "OPERATIONAL_AUTHORIZATION":
                    reasons.append("HUMAN_APPROVAL_SCOPE_INVALID")
                passed = approval.get("prior_gates_passed")
                expected_prior = list(OPERATIONAL_GATE_STATES[1:7])
                if not isinstance(passed, (list, tuple)) or list(passed) != expected_prior:
                    reasons.append("HUMAN_APPROVAL_PRIOR_GATES_NOT_CONFIRMED")
            if current_state != "HUMAN_APPROVAL_REQUIRED":
                reasons.append("HUMAN_APPROVAL_BEFORE_PRIOR_GATES_REJECTED")

    if reasons:
        return _reject(current_state, target_state, reasons)
    return {
        "accepted": True,
        "from_state": current_state,
        "requested_state": target_state,
        "resulting_state": target_state,
        "reasons": [],
        "fail_closed": True,
        "operational_output": locked_operational_output(target_state),
        "note": (
            "Transição de contrato aceita apenas para fins de auditoria; as travas permanentes "
            "continuam impondo REAL_ORDERS=0 e DECISION=AGUARDAR."
        ),
    }


def evaluate_gate_path(steps: Sequence[Mapping[str, Any]], start_state: str = "NOT_READY") -> dict[str, Any]:
    """Aplica transições em sequência; para na primeira rejeição."""
    state = start_state
    history = []
    for step in steps:
        res = evaluate_gate_transition(state, step.get("to_state"), step.get("evidence"), request=step.get("request"))
        history.append(res)
        state = res["resulting_state"]
        if not res["accepted"]:
            break
    return {"final_state": state, "history": history, "operational_output": locked_operational_output(state)}


# =============================================================================
# FASE 7–8 — CONTRATO IMUTÁVEL DE VALIDAÇÃO CIENTÍFICA E ECONÔMICA
# =============================================================================

ECONOMIC_VALIDATION_CONTRACT: dict[str, Any] = {
    "contract_id": "TITAN-FRONT-AM-ECONOMIC-VALIDATION-V1",
    "immutable": True,
    "reference_payout_profit_fraction": 0.80,
    "theoretical_break_even_fraction": 1.0 / 1.8,
    "theoretical_break_even_pct": round(100.0 / 1.8, 2),
    "break_even_formula": "p* = 1 / (1 + payout)",
    "break_even_note": "55,56% é o break-even teórico ANTES de custos adicionais; payout assumido e NÃO autenticado.",
    "cost_accounting_components": list(COST_COMPONENTS),
    "unknown_cost_policy": "UNKNOWN permanece UNKNOWN; nunca convertido para 0.",
    "domain_isolation": {
        "domains": list(ALLOWED_DOMAINS),
        "rule": "Evidência de CRYPTO_FUTURES nunca valida XGLOBAL_OTC e vice-versa.",
    },
    "minimum_approval_criterion": "EV_LCB_95 > 0",
    "additional_required_criteria": [
        "sufficient_sample",
        "out_of_sample",
        "multiple_hypothesis_correction",
        "temporal_stability",
        "independent_reproduction",
        "measured_costs",
        "same_application_domain",
    ],
    "raw_hit_rate_alone_approves": False,
    "scientific_requirements": [
        "real_data_identified_by_domain",
        "strict_train_test_separation",
        "anti_lookahead",
        "purge_and_embargo",
        "walk_forward",
        "holdout_untouched",
        "multiple_hypothesis_control",
        "adequate_bootstrap",
        "confidence_intervals",
        "independent_reproduction",
    ],
    "frozen_cycle": "TITAN-PREDICTIVE-CYCLE-B-TO-AF",
    "frozen_cycle_reopened": False,
    "new_hypothesis_introduced": False,
}


def evaluate_economic_candidate(candidate: Mapping[str, Any] | None) -> dict[str, Any]:
    """Avalia um candidato contra o contrato econômico. Nunca aprova por taxa de acerto bruta."""
    reasons: list[str] = []
    c = dict(candidate or {})
    src, tgt = c.get("source_domain"), c.get("target_domain")
    if _is_unknown(src) or _is_unknown(tgt):
        reasons.append("DOMAIN_MISSING_OR_UNKNOWN")
    elif src != tgt or src not in ALLOWED_DOMAINS:
        reasons.append("CROSS_DOMAIN_OR_UNRECOGNIZED_DOMAIN")
    origin = str(c.get("data_origin") or "").upper()
    if _is_unknown(c.get("data_origin")):
        reasons.append("DATA_ORIGIN_MISSING_OR_UNKNOWN")
    if _truthy_flag(c.get("synthetic")) or "SYNTH" in origin:
        reasons.append("SYNTHETIC_DATA_REJECTED")
    lcb = c.get("ev_lcb_95")
    if _is_unknown(lcb) or isinstance(lcb, bool):
        reasons.append("EV_LCB_95_MISSING_OR_UNKNOWN")
    else:
        try:
            if not float(lcb) > 0.0:
                reasons.append("EV_LCB_95_NOT_POSITIVE")
        except (TypeError, ValueError):
            reasons.append("EV_LCB_95_MISSING_OR_UNKNOWN")
    for crit in ("sufficient_sample", "out_of_sample", "multiple_hypothesis_correction_passed", "temporal_stability", "independent_reproduction", "costs_measured", "same_application_domain"):
        if c.get(crit) is not True:
            reasons.append(f"CRITERION_NOT_SATISFIED:{crit}")
    costs = c.get("costs")
    unknown_costs: list[str] = []
    for comp in COST_COMPONENTS:
        v = costs.get(comp) if isinstance(costs, Mapping) else None
        if _is_unknown(v):
            unknown_costs.append(comp)
    if unknown_costs:
        reasons.append("COSTS_UNKNOWN:" + ",".join(unknown_costs))
    return {
        "economically_approved": not reasons,
        "reasons": reasons,
        "unknown_costs_preserved_as_unknown": unknown_costs,
        "raw_hit_rate_considered_for_approval": False,
        "decision": "AGUARDAR",
    }


def audited_front_ae_af_economic_status() -> dict[str, Any]:
    """Lê (sem recalcular) as 5 configurações C0–C4 consolidadas pela Frente AG a partir de AE/AF."""
    from .front_ag_scientific_freeze import CONSOLIDATED_CONFIG_CLASSIFICATIONS as C

    rows = {}
    for name, v in C.items():
        rows[name] = {
            "classification": v["classification"],
            "decided_signals": v["decided_signals"],
            "hit_rate_pct": v["hit_rate_pct"],
            "ev_net_bps": v["ev_net_bps"],
            "ev_net_lcb95_bps": v["ev_net_lcb95_bps"],
            "ev_lcb_95_positive": bool(v["ev_net_lcb95_bps"] > 0),
            "economically_approved": False,
        }
    approved = sum(1 for r in rows.values() if r["ev_lcb_95_positive"])
    return {
        "configurations": rows,
        "total": len(rows),
        "ev_lcb_95_positive_count": approved,
        "summary": f"{approved}/{len(rows)} configurações com EV_LCB_95 > 0",
        "source": "front_ag_scientific_freeze.CONSOLIDATED_CONFIG_CLASSIFICATIONS (AE PR #100 / AF PR #101)",
    }


# =============================================================================
# FASE 6 — INVENTÁRIO DOS MOTORES EXISTENTES (descoberto do disco, sem duplicar)
# =============================================================================

_CATEGORY_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("VISUAL_DESCRIPTIVE", ("chart_tools", "front_r_visual_predictive_layer", "scanner", "analysis")),
    ("PAPER_SIMULATION", ("paper", "auto_paper", "experimental", "paper_session", "simulation", "goal", "planner")),
    ("RISK_SAFETY", ("safety", "desk", "quarantine", "bucket_quarantine", "decision_protocol", "committee", "http_auth")),
    ("DATA_QUALITY_SETTLEMENT", ("candles", "candle_quality_gate", "store", "neon_persistence_guard", "settlement_sync_audit", "settlement_verification", "volume_diagnostics", "quote_tick_contract", "market_data_infra", "bucket")),
    ("STATISTICAL_VALIDATION", ("stats", "walkforward", "limit_stats", "protocol", "certify", "probability", "stratified_calibration", "triple_barrier")),
    ("AUDIT_GOVERNANCE", ("front_", "architecture_registry", "research_reopening_gate", "forensic_audit", "broker_evidence_manifest", "evidence_acquisition_protocol", "prospective_", "market_source_qualification", "provider_qualification_matrix", "independent_sandbox_ingestion", "frontier_signal_investigation")),
    ("INFRA_INTERFACE", ("main", "service", "bridge_routes", "context_sources", "xglobal", "llm_advisors")),
)

_PIPELINE_ROLE: dict[str, list[str]] = {}


def _category(stem: str) -> str:
    for cat, keys in _CATEGORY_RULES:
        for k in keys:
            if stem == k or (k.endswith("_") and stem.startswith(k)):
                return cat
    return "PREDICTIVE_OR_FEATURE_ENGINE"


def _pipeline_roles() -> dict[str, list[str]]:
    roles: dict[str, list[str]] = {}
    try:
        from .engine_pipeline import ENGINE_RUNTIME_MAP

        for eng, meta in ENGINE_RUNTIME_MAP.items():
            stem = Path(str(meta.get("module", ""))).stem
            roles.setdefault(stem, []).append(f"{eng} ({meta.get('runtime_status')})")
    except Exception:  # pragma: no cover - inventário nunca derruba a Central
        pass
    return roles


def _local_imports(path: Path) -> list[str]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8"))
    except Exception:
        return []
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level == 1:
            if node.module:
                out.add(node.module.split(".")[0])
            else:
                out.update(a.name for a in node.names)
    return sorted(out)


def _docline(path: Path) -> str:
    try:
        doc = ast.get_docstring(ast.parse(path.read_text(encoding="utf-8"))) or ""
    except Exception:
        return ""
    lines = [ln.strip() for ln in doc.strip().splitlines() if ln.strip()]
    return lines[0] if lines else ""


def build_engine_inventory(repo_root: Path | str | None = None, *, verify_imports: bool = False) -> dict[str, Any]:
    """Inventaria TODOS os módulos existentes em backend/app (exceto __init__), lidos do disco."""
    app_dir = Path(__file__).resolve().parent
    root = Path(repo_root) if repo_root is not None else app_dir.parents[1]
    tests_dir = root / "backend" / "tests"
    test_texts: dict[str, str] = {}
    if tests_dir.is_dir():
        for tp in sorted(tests_dir.glob("test_*.py")):
            test_texts[tp.name] = tp.read_text(encoding="utf-8", errors="ignore")
    roles = _pipeline_roles()
    entries: list[dict[str, Any]] = []
    for path in sorted(app_dir.glob("*.py")):
        stem = path.stem
        if stem == "__init__":
            continue
        cat = _category(stem)
        covering = [t for t, txt in test_texts.items() if re.search(r"\b" + re.escape(stem) + r"\b", txt)]
        visual = cat == "VISUAL_DESCRIPTIVE" or stem == "front_r_visual_predictive_layer"
        entry: dict[str, Any] = {
            "name": stem,
            "module": f"backend/app/{path.name}",
            "category": cat,
            "function": _docline(path),
            "inputs": "Candles/observações reais persistidos e artefatos auditados (ver docstring do módulo).",
            "outputs": "Leituras, diagnósticos, registros de auditoria ou decisões internas em modo paper/sombra.",
            "dependencies": [f"backend/app/{d}.py" for d in _local_imports(path)],
            "data_used": "Dados reais do domínio próprio do módulo; domínios CRYPTO_FUTURES e XGLOBAL_OTC não são intercambiáveis.",
            "limitations": "Sem capacidade preditiva ou vantagem econômica comprovada; ciclo B–AF congelado.",
            "tests": covering,
            "tests_referencing_count": len(covering),
            "evidences": "Coberto pela suíte de testes listada e pelos registros das frentes na Central de Evidências." if covering else "Sem teste que referencie o módulo diretamente; sem evidência de edge.",
            "potential_conflicts": "Sobreposição funcional com motores correlatos deve ser resolvida por consolidação, nunca por duplicação.",
            "decision_impact": "NONE — não altera DECISION = AGUARDAR.",
            "pipeline_14_roles": roles.get(stem, []),
            "descriptive_visual_only": bool(visual),
            "predictive_capability_proven": False,
            "duplicates_existing_engine": False,
        }
        if stem == "front_r_visual_predictive_layer":
            entry["overlays"] = ["R1 Médias móveis", "R2 Canal de tendência", "R3 Topos e fundos", "R4 Scanner gráfico interno", "R5 Explicação visual"]
            entry["limitations"] = "Overlays R1–R5 são ferramentas visuais estritamente descritivas até demonstração independente de benefício."
        if stem == "front_am_operational_gate":
            entry["category"] = "AUDIT_GOVERNANCE"
            entry["function"] = "Frente AM — inventário, contrato econômico, auditoria paper/risco e gate operacional de 8 estados (somente leitura)."
        if verify_imports:
            try:
                importlib.import_module(f"app.{stem}")
                entry["imports_cleanly"] = True
            except Exception as exc:  # pragma: no cover
                entry["imports_cleanly"] = False
                entry["import_error"] = repr(exc)[:200]
        entries.append(entry)
    cats: dict[str, int] = {}
    for e in entries:
        cats[e["category"]] = cats.get(e["category"], 0) + 1
    return {
        "inventory_version": FRONT_AM_VERSION,
        "module_count": len(entries),
        "categories": cats,
        "no_engine_duplicated": True,
        "overlays_r1_to_r5_descriptive_only": True,
        "predictive_capability_attributed": False,
        "engines": entries,
    }


# =============================================================================
# FASE 9 — AUDITORIA PAPER TRADING / RISCO / RECONCILIAÇÃO
# =============================================================================

PHASE9_REQUIREMENTS: tuple[dict[str, Any], ...] = (
    {"requirement": "registro_de_sinais", "status": "EXISTS", "implementation": ["backend/app/store.py: decisions, auto_decisions, decision_traces, filter_observations"]},
    {"requirement": "timestamp_de_decisao", "status": "EXISTS", "implementation": ["store.decisions.decided_at_ms", "store.auto_decisions.decided_at_ms", "store.decision_traces.decided_at_ms"]},
    {"requirement": "snapshot_dos_dados", "status": "EXISTS", "implementation": ["store.decisions.features_json", "store.decisions.votes_json", "store.decisions.provenance", "store.decision_traces.trace_json"]},
    {"requirement": "preco_de_referencia", "status": "EXISTS", "implementation": ["store.decisions.close_at_decision", "store.paper_trades.entry_close", "store.auto_trades.entry_close"]},
    {"requirement": "resultado_observado", "status": "EXISTS", "implementation": ["store.decisions.outcome", "store.paper_trades.result/pnl", "store.auto_trades.result/exit_close"]},
    {"requirement": "auditoria_de_divergencias", "status": "EXISTS", "implementation": ["settlement_sync_audit.SettlementDivergenceAuditor", "front_am_operational_gate.audit_paper_divergences (snapshot diário somente leitura)"]},
    {"requirement": "registro_de_falhas", "status": "EXISTS", "implementation": ["store.audit (kind/payload_json)", "auto_paper.AutoPaper._audit_skip -> store.audit('auto_skip')"]},
    {"requirement": "controle_de_risco", "status": "EXISTS", "implementation": ["desk.risk_block", "desk.adaptive_pause", "safety.assert_no_stake_increase_after_loss"]},
    {"requirement": "limites_de_exposicao_simulada", "status": "EXISTS", "implementation": ["desk.MAX_OPEN=3", "desk.DAY_STOP=0.03", "auto_paper stake fixa", "auto_paper.bankroll_asset_cap"]},
    {"requirement": "kill_switch", "status": "EXISTS_PARTIAL", "implementation": ["auto_paper.AutoPaper.set_enabled(False) via POST /api/auto (paper automático)", "safety.LIVE_EXECUTION=DISABLED e REAL_ORDERS=0 permanentes"], "note": "Não existe kill switch global nomeado; a execução real é inexistente por construção."},
    {"requirement": "monitoramento", "status": "EXISTS", "implementation": ["service.py (monitoramento contínuo)", "GET /healthz", "GET /api/diagnostics/persistence", "filter_monitor.py"]},
    {"requirement": "relatorio_diario", "status": "ADDED_READ_ONLY_HELPER", "implementation": ["front_am_operational_gate.build_daily_reconciliation_snapshot"], "note": "Não havia relatório diário consolidado de paper; helper puro, sem escrita e sem execução."},
    {"requirement": "reconciliacao_de_resultados", "status": "EXISTS", "implementation": ["settlement_verification.SettlementReconciler (não destrutivo)", "front_am_operational_gate.build_daily_reconciliation_snapshot"]},
)


def audit_paper_trading_and_risk(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Confere no disco/código que cada requisito da Fase 9 existe, sem alterar nada."""
    app_dir = Path(__file__).resolve().parent
    checks: dict[str, bool] = {}
    store_src = (app_dir / "store.py").read_text(encoding="utf-8")
    for table in ("decisions", "paper_trades", "audit", "auto_trades", "auto_decisions", "decision_traces"):
        checks[f"store_table_{table}"] = f"CREATE TABLE IF NOT EXISTS {table} (" in store_src
    from . import desk, safety
    from .auto_paper import AutoPaper

    checks["desk_risk_block"] = callable(getattr(desk, "risk_block", None))
    checks["desk_max_open_3"] = getattr(desk, "MAX_OPEN", None) == 3
    checks["desk_day_stop_3pct"] = getattr(desk, "DAY_STOP", None) == 0.03
    checks["auto_paper_disable_switch"] = callable(getattr(AutoPaper, "set_enabled", None))
    checks["safety_real_orders_zero"] = safety.REAL_ORDERS == 0
    checks["safety_live_execution_disabled"] = safety.LIVE_EXECUTION == "DISABLED"
    checks["safety_martingale_blocked"] = safety.MARTINGALE == "1.0x_HARD_BLOCKED"
    from .settlement_sync_audit import SettlementDivergenceAuditor
    from .settlement_verification import SettlementReconciler

    checks["divergence_auditor"] = hasattr(SettlementDivergenceAuditor, "audit_record")
    checks["settlement_reconciler"] = hasattr(SettlementReconciler, "reconcile")
    return {
        "label": SIMULATION_LABEL,
        "paper_trading_is_real_execution": False,
        "requirements": deepcopy(list(PHASE9_REQUIREMENTS)),
        "code_checks": checks,
        "all_code_checks_passed": all(checks.values()),
        "broker_connection": False,
        "real_orders": 0,
    }


def _day_utc(ms: Any) -> str | None:
    try:
        return datetime.fromtimestamp(int(ms) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d")
    except (TypeError, ValueError, OverflowError, OSError):
        return None


def _recompute_result(direction: Any, entry: Any, exit_: Any) -> str | None:
    try:
        e, x = float(entry), float(exit_)
    except (TypeError, ValueError):
        return None
    if not (math.isfinite(e) and math.isfinite(x)):
        return None
    d = str(direction or "").upper()
    if d not in {"UP", "DOWN", "CALL", "PUT"}:
        return None
    if x == e:
        return "DRAW"
    up = d in {"UP", "CALL"}
    return "WIN" if ((x > e) == up) else "LOSS"


def build_daily_reconciliation_snapshot(
    trades: Iterable[Mapping[str, Any]],
    day_utc: str,
    *,
    audit_events: Iterable[Mapping[str, Any]] = (),
    max_exposure_open: int = 3,
) -> dict[str, Any]:
    """Snapshot diário de reconciliação de PAPER (função pura, não destrutiva, somente leitura).

    Compara o resultado registrado com o resultado recalculado a partir de entry_close/exit_close,
    lista divergências, trades sem preço de saída, falhas registradas em auditoria e exposição
    simulada. Nunca representa execução real.
    """
    rows = [dict(t) for t in trades if _day_utc(t.get("opened_at_ms")) == day_utc]
    divergences: list[dict[str, Any]] = []
    missing: list[dict[str, Any]] = []
    counts = {"WIN": 0, "LOSS": 0, "DRAW": 0, "OPEN": 0, "OTHER": 0}
    pnl_sum = 0.0
    pnl_known = True
    stake_sum = 0.0
    max_concurrent = 0
    events: list[tuple[int, int]] = []
    for t in rows:
        res = str(t.get("result") or "").upper()
        if res in counts:
            counts[res] += 1
        elif not res or str(t.get("status") or "").upper() == "OPEN":
            counts["OPEN"] += 1
        else:
            counts["OTHER"] += 1
        try:
            stake_sum += float(t.get("stake") or 0.0)
        except (TypeError, ValueError):
            pass
        if t.get("pnl") is None:
            if res in {"WIN", "LOSS", "DRAW"}:
                pnl_known = False
        else:
            try:
                pnl_sum += float(t["pnl"])
            except (TypeError, ValueError):
                pnl_known = False
        if t.get("opened_at_ms") is not None:
            events.append((int(t["opened_at_ms"]), 1))
            events.append((int(t["closed_at_ms"]) if t.get("closed_at_ms") else 2**62, -1))
        if res in {"WIN", "LOSS", "DRAW"}:
            recomputed = _recompute_result(t.get("direction"), t.get("entry_close"), t.get("exit_close"))
            if recomputed is None:
                missing.append({"id": t.get("id"), "reason": "EXIT_OR_ENTRY_PRICE_MISSING_OR_DIRECTION_INVALID"})
            elif recomputed != res:
                divergences.append({"id": t.get("id"), "recorded": res, "recomputed": recomputed, "entry_close": t.get("entry_close"), "exit_close": t.get("exit_close")})
        if t.get("decided_at_ms") is None and t.get("decision_id") is None and t.get("opened_at_ms") is None:
            missing.append({"id": t.get("id"), "reason": "DECISION_TIMESTAMP_MISSING"})
    cur = 0
    for _, delta in sorted(events, key=lambda x: (x[0], x[1])):
        cur += delta
        max_concurrent = max(max_concurrent, cur)
    failures = [dict(a) for a in audit_events if _day_utc(a.get("ts_ms")) == day_utc and re.search(r"fail|error|skip|reject|diverg", str(a.get("kind") or ""), re.I)]
    snapshot = {
        "label": SIMULATION_LABEL,
        "day_utc": day_utc,
        "trades_in_day": len(rows),
        "result_counts": counts,
        "simulated_stake_total": round(stake_sum, 8),
        "simulated_pnl_total": round(pnl_sum, 8) if pnl_known else "UNKNOWN",
        "max_concurrent_open_simulated": max_concurrent,
        "exposure_limit_simulated": int(max_exposure_open),
        "exposure_limit_breached": max_concurrent > int(max_exposure_open),
        "divergences": divergences,
        "divergence_count": len(divergences),
        "missing_data": missing,
        "failure_events": failures,
        "failure_count": len(failures),
        "reconciled": not divergences and not missing,
        "real_execution": False,
        "decision": "AGUARDAR",
    }
    snapshot["snapshot_sha256"] = hashlib.sha256(repr(sorted(snapshot.items(), key=lambda kv: kv[0])).encode("utf-8")).hexdigest()
    return snapshot


# =============================================================================
# ESTADO ATUAL HONESTO + REGISTRO PARA A CENTRAL DE EVIDÊNCIAS
# =============================================================================

LIVE_AUDITED_FACTS: dict[str, Any] = {
    "technical_tests": "PR #105 CI remoto verde (run 52161319062) + suíte local",
    "technical_ready": True,
    "data_readiness": "PARTIAL_CRYPTO_FUTURES_Q1_2024 (Frente AA); domínio-alvo operacional XGLOBAL_OTC sem cobertura validada",
    "data_validated": False,
    "statistical_support": "0/24 hipóteses (B–Z) e 0/5 configurações AE/AF aprovadas após correção múltipla",
    "statistically_supported": False,
    "economic_support": "0/5 configurações AE/AF com EV_LCB_95 > 0; todas com EV líquido negativo",
    "economically_supported": False,
    "execution_costs": "slippage, latência sub-barra, impacto, L2+ e fills reais = UNKNOWN",
    "risk_approved": False,
    "human_approval": "AUSENTE",
    "public_render": "titan-vision-ai suspenso por billing (Monthly Quota Exceeded); URL pública HTTP 503",
    "production_validated": False,
}


def compute_current_operational_state() -> dict[str, Any]:
    state = "TECHNICALLY_READY" if LIVE_AUDITED_FACTS["technical_ready"] else "NOT_READY"
    blockers = {
        "DATA_VALIDATED": LIVE_AUDITED_FACTS["data_readiness"],
        "STATISTICALLY_SUPPORTED": LIVE_AUDITED_FACTS["statistical_support"],
        "ECONOMICALLY_SUPPORTED": LIVE_AUDITED_FACTS["economic_support"] + "; custos de execução UNKNOWN",
        "RISK_APPROVED": "Risco simulado existe, mas não há aprovação independente de risco nem gates anteriores cumpridos.",
        "HUMAN_APPROVAL_REQUIRED": "Gates anteriores não cumpridos.",
        "AUTHORIZED": "Sem aprovação humana independente; travas permanentes ativas.",
    }
    return {
        "current_state": state,
        "state_order": list(OPERATIONAL_GATE_STATES),
        "next_state": "DATA_VALIDATED",
        "blocking_reasons_by_state": blockers,
        "audited_facts": deepcopy(LIVE_AUDITED_FACTS),
        "production_validated": False,
        "operational_output": locked_operational_output(state),
    }


def build_front_am_evidence_record(repo_root: Path | str | None = None) -> dict[str, Any]:
    """Registro somente leitura exposto em GET /api/evidence-center."""
    return {
        "front": "AM",
        "version": FRONT_AM_VERSION,
        "branch": FRONT_AM_BRANCH,
        "base_branch": FRONT_AM_BASE_BRANCH,
        "base_commit": FRONT_AM_BASE_COMMIT,
        "base_pr": FRONT_AM_BASE_PR,
        "read_only": True,
        "lock_state": deepcopy(FRONT_AM_PERMANENT_LOCKS),
        "decision": "AGUARDAR",
        "operational_gate": {
            "states": list(OPERATIONAL_GATE_STATES),
            "transition_requirements": {k: list(v) for k, v in TRANSITION_REQUIREMENTS.items()},
            "anti_bypass_guards": [
                "MODEL_SELF_APPROVAL_REJECTED",
                "RAW_HIT_RATE_ONLY_PROMOTION_REJECTED",
                "BYPASS_FLAG_REJECTED (admin/config/model override)",
                "NON_SEQUENTIAL_TRANSITION_REJECTED",
                "UNKNOWN cost/field rejected",
                "SYNTHETIC_DATA_REJECTED",
                "CROSS_DOMAIN_TRANSFER_REJECTED",
                "EV_LCB_95 > 0 required",
                "Independent explicit human approval only after HUMAN_APPROVAL_REQUIRED",
            ],
            "fail_closed": True,
            "current": compute_current_operational_state(),
        },
        "economic_validation_contract": deepcopy(ECONOMIC_VALIDATION_CONTRACT),
        "audited_economic_status": audited_front_ae_af_economic_status(),
        "paper_trading_and_risk_audit": audit_paper_trading_and_risk(repo_root),
        "engine_inventory": build_engine_inventory(repo_root),
        "scientific_cycle": {"cycle": "TITAN-PREDICTIVE-CYCLE-B-TO-AF", "status": "FROZEN_FORMALLY_CLOSED", "reopened": False, "new_hypothesis": False},
        "simulation_label": SIMULATION_LABEL,
    }
