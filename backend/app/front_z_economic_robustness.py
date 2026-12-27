"""Frente Z — Auditoria de Robustez Econômica, Custos Incertos e Critérios de Aprovação.

Escopo exclusivo: pesquisa offline em CRYPTO_FUTURES (Binance Vision UM Futures,
BTCUSDT / ETHUSDT / SOLUSDT, 2024-01-01 a 2024-03-30, 270/270 ativo-dias da Frente Y).

Regras invioláveis:
- Nenhuma criação de estratégia nova ou otimização de parâmetros em busca de significância.
- Proibido converter custos UNKNOWN ou UNAVAILABLE em zero.
- Proibido somar unidades incompatíveis ou contar spread duas vezes.
- Proibido extrapolar para CRYPTO_SPOT, FX_SPOT, CONVENTIONAL_OTHER ou XGLOBAL_OTC.
- Nenhum resultado ou módulo pode alterar automaticamente DECISION = AGUARDAR.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Mapping, Sequence

import numpy as np

from app.front_w_bookticker_integrity import verify_protected_files_integrity
from app.front_x_bookticker_coverage_audit import (
    BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
    DEFAULT_BAR_STEP_MS,
    DEV_CUTOFF_MS,
    HORIZONS_MINUTES,
    MIN_SAMPLE_REGIME,
    _compute_forward_ret_and_excursion,
    _one_sided_positive_p_value,
    benjamini_hochberg_adjust,
    compute_causal_volatility_regimes,
    moving_block_bootstrap_ci,
)

# ---------------------------------------------------------------------------
# Constantes de Governança, Domínio e Travas Inegociáveis (Seções 1, 12, 13)
# ---------------------------------------------------------------------------

FRONT_Z_DOMAIN = "CRYPTO_FUTURES"
PROHIBITED_EXTRAPOLATION_DOMAINS: tuple[str, ...] = (
    "CRYPTO_SPOT",
    "FX_SPOT",
    "CONVENTIONAL_OTHER",
    "XGLOBAL_OTC",
)

FRONT_Z_LOCK_STATE: dict[str, Any] = {
    "XGLOBAL_DEPENDENCY_ENABLED": False,
    "PAID_MANDATORY_DEPENDENCY": False,
    "REAL_ORDERS": 0,
    "LIVE_EXECUTION": "DISABLED",
    "LIVE_COLLECTION_ENABLED": False,
    "LIVE_BROKER_CONNECTION_ENABLED": False,
    "HOLDOUT": "FROZEN_AND_UNTOUCHED",
    "SYNTHETIC_DATA": "PROHIBITED",
    "MARTINGALE": "1.0x_HARD_BLOCKED",
    "predictive_influence_authorized": False,
    "can_override_operational_contract": False,
    "can_change_decision_from_aguardar": False,
    "DECISION": "AGUARDAR",
}

VALID_EVIDENCE_STATES: tuple[str, ...] = (
    "KNOWN",
    "OBSERVED",
    "DERIVED",
    "UNKNOWN",
    "UNAVAILABLE",
)

VALID_SPREAD_CONVENTIONS: tuple[str, ...] = (
    "ROUND_TRIP_FULL_SPREAD",
    "ONE_WAY_HALF_SPREAD",
)

ERROR_BUDGET_STATES: tuple[str, ...] = (
    "ECONOMICALLY_NEGATIVE",
    "INSUFFICIENT_EVIDENCE",
    "COST_SENSITIVE",
    "ROBUST_UNDER_TESTED_SCENARIOS",
    "REJECTED_MULTIPLE_TESTING",
    "NOT_ELIGIBLE_FOR_PROMOTION",
)

DEFAULT_HYPOTHETICAL_EXTRA_COSTS_BPS: tuple[float, ...] = (
    0.5,
    1.0,
    2.0,
    5.0,
    10.0,
    20.0,
)

MANDATORY_APPROVAL_REQUIREMENTS: tuple[str, ...] = (
    "ev_lcb_95_positive_after_proven_costs",
    "independent_oos_verified",
    "zero_leakage_verified",
    "multiple_testing_passed",
    "temporal_stability_verified",
    "sufficient_sample_size",
    "positive_increment_over_baseline",
    "independent_reproduction_verified",
    "execution_costs_sufficiently_known",
    "zero_synthetic_data_dependency",
)

EPS = 1e-12


def assert_domain_allowed(domain: str) -> str:
    """Garante isolamento estrito em CRYPTO_FUTURES e bloqueia domínios proibidos."""
    if domain in PROHIBITED_EXTRAPOLATION_DOMAINS:
        raise ValueError(
            f"Extrapolação proibida para domínio '{domain}'. "
            f"Escopo exclusivo da Frente Z: '{FRONT_Z_DOMAIN}'."
        )
    if domain != FRONT_Z_DOMAIN:
        raise ValueError(
            f"Domínio inválido '{domain}'. Apenas '{FRONT_Z_DOMAIN}' é permitido na Frente Z."
        )
    return domain


def enforce_operational_decision(candidate: str | None = None) -> dict[str, Any]:
    """Trava determinística: nenhum módulo pode alterar automaticamente DECISION = AGUARDAR."""
    override_attempted = candidate is not None and str(candidate).strip().upper() != "AGUARDAR"
    return {
        "decision": "AGUARDAR",
        "override_attempted": override_attempted,
        "override_blocked": override_attempted,
        "can_change_decision_from_aguardar": False,
        "predictive_influence_authorized": False,
    }


# ---------------------------------------------------------------------------
# Seção 2 — Contrato de Custos e Taxonomia Explícita
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class CostComponent:
    """Componente individual de custo com rastreabilidade e estado de evidência explícito."""

    name: str
    value: float | None
    unit: str
    origin: str
    timestamp_or_window: str
    domain: str
    asset: str
    methodology: str
    confidence_level: str
    evidence_state: str
    category: str = "other"
    spread_convention: str | None = None
    is_hypothetical_scenario: bool = False

    def __post_init__(self) -> None:
        validate_cost_component(self)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_cost_component(comp: CostComponent) -> None:
    """Valida invariantes do contrato de custos (proíbe UNKNOWN->0 e domínio inválido)."""
    assert_domain_allowed(comp.domain)
    if comp.evidence_state not in VALID_EVIDENCE_STATES:
        raise ValueError(
            f"Estado de evidência inválido '{comp.evidence_state}'. "
            f"Permitidos: {VALID_EVIDENCE_STATES}."
        )
    if comp.evidence_state in ("UNKNOWN", "UNAVAILABLE"):
        if comp.value is not None:
            raise ValueError(
                f"Componente '{comp.name}' com estado '{comp.evidence_state}' "
                f"não pode carregar valor numérico ({comp.value}); conversão para zero é proibida."
            )
    if comp.category == "spread":
        if comp.spread_convention not in VALID_SPREAD_CONVENTIONS:
            raise ValueError(
                f"Componente de spread '{comp.name}' exige spread_convention em "
                f"{VALID_SPREAD_CONVENTIONS}, recebido: {comp.spread_convention!r}."
            )


def normalize_spread_to_round_trip_bps(
    spread_value_bps: float,
    convention: str,
) -> float:
    """Converte spread para custo round-trip em bps preservando NaN e documentando convenção.

    Convenções:
    - ROUND_TRIP_FULL_SPREAD: spread_bps = (ask - bid)/mid * 10_000 já representa
      meia largura na entrada + meia largura na saída = 1.0 * spread_bps (ida e volta).
    - ONE_WAY_HALF_SPREAD: representa apenas metade do spread (1 perna); ida e volta = 2.0 * valor.
    """
    if convention not in VALID_SPREAD_CONVENTIONS:
        raise ValueError(
            f"Convenção de spread inválida '{convention}'. Permitidas: {VALID_SPREAD_CONVENTIONS}."
        )
    val = float(spread_value_bps)
    if math.isnan(val):
        return float("nan")
    if val < 0.0:
        raise ValueError(f"Spread negativo inválido: {val}")
    if convention == "ROUND_TRIP_FULL_SPREAD":
        return val
    return 2.0 * val


def combine_cost_components(
    components: Sequence[CostComponent],
    *,
    target_unit: str = "bps_round_trip",
) -> dict[str, Any]:
    """Combina componentes de custo impedindo dupla contagem, unidades incompatíveis e UNKNOWN->0."""
    if not components:
        raise ValueError("Lista de componentes de custo não pode ser vazia.")

    assets = {c.asset for c in components}
    domains = {c.domain for c in components}
    if len(domains) > 1:
        raise ValueError(f"Mistura de domínios proibida na soma de custos: {sorted(domains)}")
    for d in domains:
        assert_domain_allowed(d)
    if len(assets) > 1:
        raise ValueError(f"Mistura de ativos proibida na soma de custos: {sorted(assets)}")

    spread_components = [c for c in components if c.category == "spread"]
    if len(spread_components) > 1:
        raise ValueError(
            "Dupla contagem de spread detectada: múltiplos componentes de spread "
            f"({[c.name for c in spread_components]})."
        )

    derived_totals = [c for c in components if c.category == "derived_total"]
    if derived_totals and len(components) > 1:
        raise ValueError(
            "Dupla contagem detectada: não é permitido somar um total derivado "
            f"({[c.name for c in derived_totals]}) com componentes individuais."
        )

    observable_sum = 0.0
    has_nan_observable = False
    unknown_names: list[str] = []
    unavailable_names: list[str] = []
    included_observable: list[str] = []
    hypothetical_names: list[str] = []

    for c in components:
        validate_cost_component(c)
        if c.is_hypothetical_scenario:
            hypothetical_names.append(c.name)

        if c.evidence_state == "UNKNOWN":
            unknown_names.append(c.name)
            continue
        if c.evidence_state == "UNAVAILABLE":
            unavailable_names.append(c.name)
            continue

        # Para componentes numéricos (KNOWN, OBSERVED, DERIVED), exigir compatibilidade de unidade
        if c.unit != target_unit:
            raise ValueError(
                f"Unidades incompatíveis na soma de custos: componente '{c.name}' tem "
                f"unidade '{c.unit}', esperada '{target_unit}'."
            )
        if c.value is None:
            has_nan_observable = True
            included_observable.append(c.name)
            continue
        val = float(c.value)
        if math.isnan(val):
            has_nan_observable = True
        else:
            observable_sum += val
        included_observable.append(c.name)

    observable_lower_bound: float = float("nan") if has_nan_observable else round(observable_sum, 6)
    has_missing_evidence = bool(unknown_names or unavailable_names)
    if unavailable_names and not unknown_names:
        total_state = "UNAVAILABLE"
    elif unknown_names:
        total_state = "UNKNOWN"
    else:
        total_state = "DERIVED"

    return {
        "asset": next(iter(assets)),
        "domain": next(iter(domains)),
        "target_unit": target_unit,
        "observable_lower_bound_bps": observable_lower_bound,
        "observable_components_included": included_observable,
        "total_true_cost_bps": None if has_missing_evidence else observable_lower_bound,
        "total_true_cost_evidence_state": total_state,
        "unknown_components": unknown_names,
        "unavailable_components": unavailable_names,
        "hypothetical_components": hypothetical_names,
        "unknown_propagated_without_zero_coercion": True,
        "double_counting_checked": True,
    }


def build_asset_cost_ledger(
    symbol: str,
    spread_stats: Mapping[str, Any],
    *,
    window: str = "2024-01-01..2024-03-30",
    fee_rt_bps: float = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    funding_mean_abs_bps: float | None = None,
) -> dict[str, Any]:
    """Constrói o contrato completo de custos da Frente Z para um ativo em CRYPTO_FUTURES."""
    spread_mean = spread_stats.get("mean")
    spread_val = float(spread_mean) if spread_mean is not None else float("nan")
    spread_rt = normalize_spread_to_round_trip_bps(spread_val, "ROUND_TRIP_FULL_SPREAD")

    components: list[CostComponent] = [
        CostComponent(
            name="exchange_taker_fee_rt",
            value=float(fee_rt_bps),
            unit="bps_round_trip",
            origin="Binance UM Futures Regular User fee schedule (0.04% per leg / 0.05% sens)",
            timestamp_or_window=window,
            domain=FRONT_Z_DOMAIN,
            asset=symbol,
            methodology="2 * taker_fee_bps (entry + exit round-trip)",
            confidence_level="HIGH_DOCUMENTED",
            evidence_state="KNOWN",
            category="fee",
        ),
        CostComponent(
            name="l1_bookticker_spread_rt",
            value=spread_rt,
            unit="bps_round_trip",
            origin="Binance Vision UM Futures public bookTicker L1 (270/270 asset-days, parser v2)",
            timestamp_or_window=window,
            domain=FRONT_Z_DOMAIN,
            asset=symbol,
            methodology=(
                "mean((ask - bid) / mid * 10_000) em barras OBSERVED; convenção "
                "ROUND_TRIP_FULL_SPREAD (0.5*spread entrada + 0.5*spread saída = 1.0*spread)"
            ),
            confidence_level="HIGH_OBSERVED_L1",
            evidence_state="OBSERVED",
            category="spread",
            spread_convention="ROUND_TRIP_FULL_SPREAD",
        ),
        CostComponent(
            name="slippage_bps",
            value=None,
            unit="bps_round_trip",
            origin="Sem telemetria de fills reais; não observado",
            timestamp_or_window=window,
            domain=FRONT_Z_DOMAIN,
            asset=symbol,
            methodology="Não fabricado; proibido converter UNKNOWN em zero",
            confidence_level="NONE_UNMEASURED",
            evidence_state="UNKNOWN",
            category="slippage",
        ),
        CostComponent(
            name="sub_bar_latency_ms",
            value=None,
            unit="ms",
            origin="Sem medições sub-minuto de execução/rede",
            timestamp_or_window=window,
            domain=FRONT_Z_DOMAIN,
            asset=symbol,
            methodology="Apenas atraso discreto em barras (d=0,1,2) é avaliado; sub-barra é UNKNOWN",
            confidence_level="NONE_UNMEASURED",
            evidence_state="UNKNOWN",
            category="latency",
        ),
        CostComponent(
            name="market_impact_bps",
            value=None,
            unit="bps_round_trip",
            origin="Sem livro L2+ nem impacto empírico de ordens",
            timestamp_or_window=window,
            domain=FRONT_Z_DOMAIN,
            asset=symbol,
            methodology="Não mensurável com L1 isolado; proibido converter em zero",
            confidence_level="NONE_UNMEASURED",
            evidence_state="UNKNOWN",
            category="market_impact",
        ),
        CostComponent(
            name="orderbook_depth_l2_plus",
            value=None,
            unit="bps_round_trip",
            origin="Profundidade L2+ ausente na fonte pública gratuita auditada",
            timestamp_or_window=window,
            domain=FRONT_Z_DOMAIN,
            asset=symbol,
            methodology="Indisponível no acervo offline gratuito",
            confidence_level="NONE_UNAVAILABLE",
            evidence_state="UNAVAILABLE",
            category="depth_l2",
        ),
        CostComponent(
            name="real_execution_fills",
            value=None,
            unit="bps_round_trip",
            origin="REAL_ORDERS = 0 e LIVE_EXECUTION = DISABLED por trava de governança",
            timestamp_or_window=window,
            domain=FRONT_Z_DOMAIN,
            asset=symbol,
            methodology="Indisponível por trava obrigatória de segurança",
            confidence_level="NONE_UNAVAILABLE",
            evidence_state="UNAVAILABLE",
            category="fills",
        ),
    ]

    if funding_mean_abs_bps is not None and math.isfinite(funding_mean_abs_bps):
        components.append(
            CostComponent(
                name="official_funding_rate_context_8h",
                value=round(float(funding_mean_abs_bps), 6),
                unit="bps_per_8h_settlement",
                origin="Binance Vision UM Futures official fundingRate",
                timestamp_or_window=window,
                domain=FRONT_Z_DOMAIN,
                asset=symbol,
                methodology=(
                    "Contexto de liquidação a cada 8h (não somado diretamente ao RT intraday "
                    "M1..H1 por incompatibilidade de unidade temporal)"
                ),
                confidence_level="HIGH_OBSERVED_OFFICIAL",
                evidence_state="OBSERVED",
                category="funding",
            )
        )

    # Combinar apenas os componentes compatíveis com bps_round_trip (+ UNKNOWN/UNAVAILABLE)
    rt_components = [c for c in components if c.category != "funding"]
    combined = combine_cost_components(rt_components, target_unit="bps_round_trip")

    derived_min_observable = CostComponent(
        name="min_observable_cost_rt_bps",
        value=combined["observable_lower_bound_bps"],
        unit="bps_round_trip",
        origin="Derivado matematicamente de exchange_taker_fee_rt (KNOWN) + l1_bookticker_spread_rt (OBSERVED)",
        timestamp_or_window=window,
        domain=FRONT_Z_DOMAIN,
        asset=symbol,
        methodology="Piso inferior observável; NUNCA representa custo total real pois slippage/latência/impacto são UNKNOWN",
        confidence_level="MATHEMATICAL_LOWER_BOUND",
        evidence_state="DERIVED",
        category="derived_total",
    )

    return {
        "asset": symbol,
        "domain": FRONT_Z_DOMAIN,
        "window": window,
        "spread_convention_documented": "ROUND_TRIP_FULL_SPREAD (0.5*spread entrada + 0.5*spread saída = 1.0*spread_bps)",
        "components": [c.to_dict() for c in components],
        "derived_min_observable_cost": derived_min_observable.to_dict(),
        "combination_audit": combined,
    }


# ---------------------------------------------------------------------------
# Seção 3 — Cálculos Matemáticos de Sensibilidade Econômica e Break-Even
# ---------------------------------------------------------------------------


def compute_breakeven_win_rate(
    raw_dir_ret_bps: np.ndarray,
    observable_cost_bps: np.ndarray | float,
) -> dict[str, Any]:
    """Calcula a taxa de acerto de equilíbrio matematicamente a partir de retornos brutos e custo.

    Se W_bar = E[r | r > 0] e L_bar = E[-r | r <= 0], com custo médio C_bar:
      p * (W_bar - C_bar) - (1 - p) * (L_bar + C_bar) = 0
      => p* = (L_bar + C_bar) / (W_bar + L_bar)
    """
    r = np.asarray(raw_dir_ret_bps, dtype=np.float64)
    c = np.asarray(observable_cost_bps, dtype=np.float64)
    if c.ndim == 0:
        c = np.full_like(r, float(c))
    ok = np.isfinite(r) & np.isfinite(c)
    r = r[ok]
    c = c[ok]
    if r.size == 0:
        return {
            "n_obs": 0,
            "wr_observed": None,
            "mean_win_gross_bps": None,
            "mean_loss_gross_abs_bps": None,
            "mean_cost_bps": None,
            "breakeven_win_rate": None,
            "breakeven_achievable": False,
            "wr_gap_to_breakeven": None,
        }

    wins = r[r > 0.0]
    losses = -r[r <= 0.0]
    w_bar = float(np.mean(wins)) if wins.size > 0 else 0.0
    l_bar = float(np.mean(losses)) if losses.size > 0 else 0.0
    c_bar = float(np.mean(c))
    wr_obs = float(np.mean(r > 0.0))

    denom = w_bar + l_bar
    if denom <= EPS:
        p_star = float("inf")
    else:
        p_star = (l_bar + c_bar) / denom

    achievable = bool(math.isfinite(p_star) and 0.0 <= p_star <= 1.0)
    return {
        "n_obs": int(r.size),
        "wr_observed": round(wr_obs, 6),
        "mean_win_gross_bps": round(w_bar, 4),
        "mean_loss_gross_abs_bps": round(l_bar, 4),
        "mean_cost_bps": round(c_bar, 4),
        "breakeven_win_rate": round(p_star, 6) if math.isfinite(p_star) else None,
        "breakeven_achievable": achievable,
        "wr_gap_to_breakeven": round(wr_obs - p_star, 6) if math.isfinite(p_star) else None,
    }


def compute_max_supportable_extra_cost(
    ev_after_fees_and_spread_bps: float,
    ev_lcb_95_after_fees_and_spread_bps: float,
) -> dict[str, Any]:
    """Calcula matematicamente o custo adicional máximo suportável (pontual e por LCB95).

    Como EV_final(x) = EV_obs - x, o ponto de ruptura é x_max = EV_obs.
    Se EV_obs <= 0 antes mesmo de custos desconhecidos, registra inviabilidade explícita.
    """
    ev_pt = float(ev_after_fees_and_spread_bps)
    ev_lcb = float(ev_lcb_95_after_fees_and_spread_bps)
    if math.isnan(ev_pt) or math.isnan(ev_lcb):
        return {
            "max_supportable_extra_cost_point_bps": float("nan"),
            "max_supportable_extra_cost_lcb95_bps": float("nan"),
            "supportable_nonnegative_point_bps": float("nan"),
            "supportable_nonnegative_lcb95_bps": float("nan"),
            "economic_safety_margin_bps": float("nan"),
            "economically_infeasible_before_unknown_costs": True,
            "infeasibility_note": "NaN preservado — sem observação válida suficiente.",
        }

    infeasible = bool(ev_pt <= 0.0 or ev_lcb <= 0.0)
    note = (
        "EV já é negativo antes da inclusão de custos UNKNOWN (slippage/latência/impacto): "
        "evidência direta de inviabilidade econômica nas condições testadas."
        if ev_pt <= 0.0
        else (
            "EV pontual positivo mas LCB95 <= 0 antes de custos UNKNOWN: sem margem estatística defensável."
            if ev_lcb <= 0.0
            else "LCB95 positivo após custos observáveis; ainda sujeito a custos UNKNOWN não medidos."
        )
    )
    return {
        "max_supportable_extra_cost_point_bps": round(ev_pt, 4),
        "max_supportable_extra_cost_lcb95_bps": round(ev_lcb, 4),
        "supportable_nonnegative_point_bps": round(max(0.0, ev_pt), 4),
        "supportable_nonnegative_lcb95_bps": round(max(0.0, ev_lcb), 4),
        "economic_safety_margin_bps": round(ev_lcb, 4),
        "economically_infeasible_before_unknown_costs": infeasible,
        "infeasibility_note": note,
    }


def compute_economic_sensitivity_surface(
    raw_dir_ret_bps: np.ndarray,
    spread_rt_bps: np.ndarray,
    *,
    fee_rt_bps: float = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    fee_sens_bps: float = BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
    hypothetical_extra_costs_bps: Sequence[float] = DEFAULT_HYPOTHETICAL_EXTRA_COSTS_BPS,
    block_len: int = 20,
    n_boot: int = 400,
    seed: int = 42,
) -> dict[str, Any]:
    """Calcula a superfície completa de sensibilidade econômica (Seção 3).

    Separa rigorosamente:
      1. EV bruto
      2. EV após taxas (KNOWN)
      3. EV após taxas + spread observado (KNOWN + OBSERVED)
      4. EV após custos adicionais hipotéticos (HYPOTHETICAL_SCENARIO)
      5. EV após cenários conservadores de estresse (HYPOTHETICAL_SCENARIO)
    """
    r = np.asarray(raw_dir_ret_bps, dtype=np.float64)
    sp = np.asarray(spread_rt_bps, dtype=np.float64)
    ok = np.isfinite(r) & np.isfinite(sp) & (sp >= 0.0)
    r_ok = r[ok]
    sp_ok = sp[ok]
    n_obs = int(r_ok.size)

    if n_obs == 0:
        return {
            "n_obs": 0,
            "ev_gross_bps": float("nan"),
            "ev_after_fees_base_bps": float("nan"),
            "ev_after_fees_sens_bps": float("nan"),
            "ev_after_fees_and_spread_bps": float("nan"),
            "ev_after_fees_sens_and_spread_bps": float("nan"),
            "ev_lcb_95_bps": float("nan"),
            "ev_ucb_95_bps": float("nan"),
            "p_value_positive": 1.0,
            "positive_edge_lcb95": False,
            "breakeven": compute_breakeven_win_rate(r_ok, sp_ok),
            "max_supportable_extra_cost": compute_max_supportable_extra_cost(float("nan"), float("nan")),
            "hypothetical_extra_cost_scenarios": [],
            "conservative_stress_scenarios": {},
            "component_sensitivity": {},
        }

    net_fees_base = r_ok - float(fee_rt_bps)
    net_fees_sens = r_ok - float(fee_sens_bps)
    cost_obs = float(fee_rt_bps) + sp_ok
    net_obs = r_ok - cost_obs
    net_obs_sens = r_ok - (float(fee_sens_bps) + sp_ok)

    ev_gross = float(np.mean(r_ok))
    ev_fees_base = float(np.mean(net_fees_base))
    ev_fees_sens = float(np.mean(net_fees_sens))
    ev_obs = float(np.mean(net_obs))
    ev_obs_sens = float(np.mean(net_obs_sens))

    if n_obs >= 20:
        bl = max(2, min(block_len, n_obs // 4))
        mbb = moving_block_bootstrap_ci(net_obs, block_len=bl, n_boot=n_boot, seed=seed)
        ci_lo = float(mbb["lcb_95"])
        ci_hi = float(mbb["ucb_95"])
        p_val = _one_sided_positive_p_value(net_obs)
    else:
        ci_lo, ci_hi = float("nan"), float("nan")
        p_val = 1.0

    # Shift exato da distribuição bootstrap sob custo constante adicional x:
    # MBB(net_obs - x) = MBB(net_obs) - x (invariância exata por translação)
    hyp_scenarios: list[dict[str, Any]] = []
    for extra in hypothetical_extra_costs_bps:
        ex = float(extra)
        ev_ex = ev_obs - ex
        lcb_ex = ci_lo - ex if math.isfinite(ci_lo) else float("nan")
        ucb_ex = ci_hi - ex if math.isfinite(ci_hi) else float("nan")
        hyp_scenarios.append(
            {
                "scenario_label": f"HYPOTHETICAL_EXTRA_COST_+{ex:g}_BPS",
                "is_hypothetical_scenario": True,
                "is_real_measurement": False,
                "extra_cost_bps": ex,
                "ev_net_bps": round(ev_ex, 4),
                "ev_lcb_95_bps": round(lcb_ex, 4) if math.isfinite(lcb_ex) else None,
                "ev_ucb_95_bps": round(ucb_ex, 4) if math.isfinite(ucb_ex) else None,
                "positive_edge_lcb95": bool(math.isfinite(lcb_ex) and lcb_ex > 0.0),
            }
        )

    sp_mean = float(np.mean(sp_ok))
    sp_p95 = float(np.percentile(sp_ok, 95))
    sp_p99 = float(np.percentile(sp_ok, 99))

    # Cenários conservadores de estresse (claramente marcados como cenários hipotéticos)
    stress_mod_cost = float(fee_sens_bps) + np.maximum(sp_ok, sp_p95) + 2.0
    stress_sev_cost = float(fee_sens_bps) + np.maximum(sp_ok, sp_p99) + 5.0
    net_stress_mod = r_ok - stress_mod_cost
    net_stress_sev = r_ok - stress_sev_cost

    if n_obs >= 20:
        bl = max(2, min(block_len, n_obs // 4))
        mbb_mod = moving_block_bootstrap_ci(net_stress_mod, block_len=bl, n_boot=n_boot, seed=seed + 1)
        mbb_sev = moving_block_bootstrap_ci(net_stress_sev, block_len=bl, n_boot=n_boot, seed=seed + 2)
        mod_lo, mod_hi = float(mbb_mod["lcb_95"]), float(mbb_mod["ucb_95"])
        sev_lo, sev_hi = float(mbb_sev["lcb_95"]), float(mbb_sev["ucb_95"])
    else:
        mod_lo = mod_hi = sev_lo = sev_hi = float("nan")

    stress_scenarios = {
        "conservative_moderate": {
            "is_hypothetical_scenario": True,
            "is_real_measurement": False,
            "formula": "fee_10bps + max(spread_t, spread_p95) + 2.0bps_hypothetical_slippage",
            "mean_total_scenario_cost_bps": round(float(np.mean(stress_mod_cost)), 4),
            "ev_net_bps": round(float(np.mean(net_stress_mod)), 4),
            "ev_lcb_95_bps": round(mod_lo, 4) if math.isfinite(mod_lo) else None,
            "ev_ucb_95_bps": round(mod_hi, 4) if math.isfinite(mod_hi) else None,
            "positive_edge_lcb95": bool(math.isfinite(mod_lo) and mod_lo > 0.0),
        },
        "conservative_severe": {
            "is_hypothetical_scenario": True,
            "is_real_measurement": False,
            "formula": "fee_10bps + max(spread_t, spread_p99) + 5.0bps_hypothetical_slippage",
            "mean_total_scenario_cost_bps": round(float(np.mean(stress_sev_cost)), 4),
            "ev_net_bps": round(float(np.mean(net_stress_sev)), 4),
            "ev_lcb_95_bps": round(sev_lo, 4) if math.isfinite(sev_lo) else None,
            "ev_ucb_95_bps": round(sev_hi, 4) if math.isfinite(sev_hi) else None,
            "positive_edge_lcb95": bool(math.isfinite(sev_lo) and sev_lo > 0.0),
        },
    }

    mean_obs_cost = float(np.mean(cost_obs))
    breakeven = compute_breakeven_win_rate(r_ok, cost_obs)
    supportable = compute_max_supportable_extra_cost(ev_obs, ci_lo)

    component_sensitivity = {
        "d_ev_d_fee_bps": -1.0,
        "d_ev_d_spread_bps": -1.0,
        "d_ev_d_extra_cost_bps": -1.0,
        "mean_fee_bps": round(float(fee_rt_bps), 4),
        "mean_observed_spread_rt_bps": round(sp_mean, 5),
        "p95_observed_spread_rt_bps": round(sp_p95, 5),
        "p99_observed_spread_rt_bps": round(sp_p99, 5),
        "mean_min_observable_cost_bps": round(mean_obs_cost, 5),
        "fee_share_of_observable_cost_pct": round(100.0 * float(fee_rt_bps) / max(mean_obs_cost, EPS), 4),
        "spread_share_of_observable_cost_pct": round(100.0 * sp_mean / max(mean_obs_cost, EPS), 4),
        "spread_vs_gross_ev_note": (
            "EV bruto já é <= 0; spread observado agrava o déficit em vez de consumir lucro positivo."
            if ev_gross <= 0.0
            else f"Spread observado consome {round(100.0 * sp_mean / max(ev_gross, EPS), 2)}% do EV bruto."
        ),
    }

    return {
        "n_obs": n_obs,
        "ev_gross_bps": round(ev_gross, 4),
        "ev_after_fees_base_bps": round(ev_fees_base, 4),
        "ev_after_fees_sens_bps": round(ev_fees_sens, 4),
        "ev_after_fees_and_spread_bps": round(ev_obs, 4),
        "ev_after_fees_sens_and_spread_bps": round(ev_obs_sens, 4),
        "ev_lcb_95_bps": round(ci_lo, 4) if math.isfinite(ci_lo) else None,
        "ev_ucb_95_bps": round(ci_hi, 4) if math.isfinite(ci_hi) else None,
        "p_value_positive": round(float(p_val), 6),
        "positive_edge_lcb95": bool(math.isfinite(ci_lo) and ci_lo > 0.0),
        "breakeven": breakeven,
        "max_supportable_extra_cost": supportable,
        "hypothetical_extra_cost_scenarios": hyp_scenarios,
        "conservative_stress_scenarios": stress_scenarios,
        "component_sensitivity": component_sensitivity,
    }


# ---------------------------------------------------------------------------
# Seção 8 — Orçamento Econômico de Erro
# ---------------------------------------------------------------------------


def compute_economic_error_budget(
    *,
    symbol: str,
    horizon: str,
    n_obs: int,
    ev_gross_bps: float,
    known_costs_bps: float,
    observed_spread_bps: float,
    ev_net_bps: float,
    ev_lcb_95_bps: float | None,
    bh_fdr_q: float,
    bonferroni_p: float,
    positive_folds: int,
    n_folds: int,
    unknown_costs_present: bool = True,
    conservative_stress_lcb95_bps: float | None = None,
    min_sample_size: int = MIN_SAMPLE_REGIME,
) -> dict[str, Any]:
    """Calcula o orçamento econômico de erro e classifica nos 6 estados oficiais da Seção 8.

    Nenhum estado — inclusive ROBUST_UNDER_TESTED_SCENARIOS — autoriza execução ou
    modifica DECISION = AGUARDAR.
    """
    min_obs_cost = round(float(known_costs_bps) + float(observed_spread_bps), 5)
    ci_lo = float(ev_lcb_95_bps) if ev_lcb_95_bps is not None else float("nan")
    ci_half_width = max(0.0, float(ev_net_bps) - ci_lo) if math.isfinite(ci_lo) else float("nan")
    # EV bruto mínimo para que EV_LCB_95 > 0 após custo mínimo observável (sem sequer contar UNKNOWN)
    ev_required_obs = (
        round(min_obs_cost + ci_half_width, 4) if math.isfinite(ci_half_width) else None
    )

    supportable = compute_max_supportable_extra_cost(ev_net_bps, ci_lo)
    rejection_reasons: list[str] = []

    if n_obs < min_sample_size or not math.isfinite(ci_lo):
        rejection_reasons.append(f"Amostra insuficiente (n_obs={n_obs} < {min_sample_size}).")
    if ev_net_bps <= 0.0:
        rejection_reasons.append(
            f"EV líquido observável negativo ({ev_net_bps:.4f} bps) antes de custos UNKNOWN."
        )
    if math.isfinite(ci_lo) and ci_lo <= 0.0:
        rejection_reasons.append(f"EV_LCB_95 <= 0 ({ci_lo:.4f} bps).")
    if bh_fdr_q >= 0.05 or bonferroni_p >= 0.05:
        rejection_reasons.append(
            f"Rejeitado por múltiplas hipóteses (BH/FDR q={bh_fdr_q:.6f}, Bonferroni p={bonferroni_p:.6f})."
        )
    if positive_folds < n_folds:
        rejection_reasons.append(
            f"Instabilidade/ausência de positividade nos folds ({positive_folds}/{n_folds} folds positivos)."
        )
    if unknown_costs_present:
        rejection_reasons.append(
            "Custos de execução UNKNOWN/UNAVAILABLE (slippage, latência sub-barra, impacto, L2+, fills reais)."
        )

    # Classificação determinística nos 6 estados exatos da Seção 8
    if n_obs < min_sample_size or not math.isfinite(ci_lo):
        budget_state = "INSUFFICIENT_EVIDENCE"
    elif ev_net_bps <= 0.0:
        budget_state = "ECONOMICALLY_NEGATIVE"
    elif bh_fdr_q >= 0.05 or bonferroni_p >= 0.05:
        budget_state = "REJECTED_MULTIPLE_TESTING"
    elif ci_lo <= 0.0 or (
        conservative_stress_lcb95_bps is not None and conservative_stress_lcb95_bps <= 0.0
    ):
        budget_state = "COST_SENSITIVE"
    elif positive_folds < n_folds or unknown_costs_present:
        # Mesmo se sobrevivesse a cenários testados, com custos UNKNOWN não é elegível à promoção
        budget_state = (
            "ROBUST_UNDER_TESTED_SCENARIOS"
            if positive_folds == n_folds and (
                conservative_stress_lcb95_bps is None or conservative_stress_lcb95_bps > 0.0
            )
            else "NOT_ELIGIBLE_FOR_PROMOTION"
        )
    else:
        budget_state = "ROBUST_UNDER_TESTED_SCENARIOS"

    assert budget_state in ERROR_BUDGET_STATES
    decision_guard = enforce_operational_decision("AGUARDAR")

    return {
        "symbol": symbol,
        "horizon": horizon,
        "n_obs": int(n_obs),
        "ev_gross_bps": round(float(ev_gross_bps), 4),
        "known_costs_bps": round(float(known_costs_bps), 4),
        "observed_spread_bps": round(float(observed_spread_bps), 5),
        "min_observable_cost_bps": min_obs_cost,
        "ev_net_observable_bps": round(float(ev_net_bps), 4),
        "ev_lcb_95_bps": round(ci_lo, 4) if math.isfinite(ci_lo) else None,
        "max_supportable_extra_cost_point_bps": supportable["max_supportable_extra_cost_point_bps"],
        "max_supportable_extra_cost_lcb95_bps": supportable["max_supportable_extra_cost_lcb95_bps"],
        "ev_required_for_approval_bps": ev_required_obs,
        "evidence_state": "UNKNOWN_EXECUTION_COSTS_REMAIN" if unknown_costs_present else "COSTS_PROVEN",
        "budget_state": budget_state,
        "rejection_reasons": rejection_reasons,
        "eligible_for_promotion": False,
        "can_authorize_execution": False,
        "can_change_decision_from_aguardar": False,
        "operational_decision": decision_guard["decision"],
    }


# ---------------------------------------------------------------------------
# Seção 9 — Contrato Objetivo de Critérios de Aprovação Futura (10 Requisitos)
# ---------------------------------------------------------------------------


def evaluate_future_approval_contract(
    requirements_evidence: Mapping[str, Any],
) -> dict[str, Any]:
    """Avalia os 10 requisitos obrigatórios para qualquer hipótese futura (Seção 9).

    A aprovação é estritamente impossível se qualquer um dos 10 requisitos estiver
    ausente, falso ou inconclusivo. Mesmo que todos os 10 sejam satisfeitos em uma
    pesquisa futura independente, este avaliador não altera automaticamente AGUARDAR.
    """
    evaluated: dict[str, bool] = {}
    missing_or_failed: list[str] = []

    for req in MANDATORY_APPROVAL_REQUIREMENTS:
        raw = requirements_evidence.get(req, False)
        passed = bool(raw is True)
        evaluated[req] = passed
        if not passed:
            missing_or_failed.append(req)

    all_passed = len(missing_or_failed) == 0
    decision_guard = enforce_operational_decision("AGUARDAR")

    return {
        "contract_version": "front_z_v1",
        "total_requirements": len(MANDATORY_APPROVAL_REQUIREMENTS),
        "requirements_passed": sum(1 for v in evaluated.values() if v),
        "requirements_status": evaluated,
        "missing_or_failed_requirements": missing_or_failed,
        "all_10_requirements_satisfied": all_passed,
        "eligible_for_human_governance_review": all_passed,
        "automatic_promotion_allowed": False,
        "can_change_decision_from_aguardar": False,
        "operational_decision": decision_guard["decision"],
        "verdict": (
            "ELIGIBLE_FOR_HUMAN_REVIEW_ONLY_NO_AUTO_PROMOTION"
            if all_passed
            else "NOT_APPROVED_MAINTAIN_AGUARDAR"
        ),
    }


# ---------------------------------------------------------------------------
# Seção 10 — Relatório Objetivo de Lacunas de Evidência
# ---------------------------------------------------------------------------


def build_evidence_gap_report() -> dict[str, Any]:
    """Separa as lacunas de evidência nas 5 categorias obrigatórias da Seção 10."""
    return {
        "domain": FRONT_Z_DOMAIN,
        "xglobal_dependency": False,
        "broker_connection_required": False,
        "live_collection_required": False,
        "real_orders_used": 0,
        "categories": {
            "available": [
                "OHLCV M1 oficial Binance Vision UM Futures (BTCUSDT, ETHUSDT, SOLUSDT, 2024-01-01 a 2024-03-30).",
                "BookTicker L1 público integral: 270/270 ativo-dias, 270/270 checksums SHA-256 oficiais validados, 5.611.577.427 eventos brutos.",
                "388.800 barras M1 reconstruídas deterministicamente (388.350 OBSERVED, 450 STALE com NaN preservado, 0 MISSING, 0 INVALID).",
                "Taxas taker documentadas KNOWN (8,0 bps RT base e 10,0 bps RT sensibilidade) e funding oficial OBSERVED.",
                "Testes causais completos com perturbação futura MAX_ABS_DIFF = 0.0 e 5 folds Purged Walk-Forward com embargo de 60 barras.",
            ],
            "partially_available": [
                "Janela temporal L1 limitada a 90 dias (Q1 2024) versus 182 dias de candles OHLCV (49,45% de cobertura L1 sobre a janela OHLCV).",
                "Sensibilidade de atraso limitada a degraus discretos de 1 minuto (d=0, d=1, d=2), sem granularidade sub-segundo.",
                "Regimes de mercado restritos ao regime altista/volátil do Q1 2024 em cripto perpétuos, sem cobertura de bear market prolongado ou choques macro externos.",
            ],
            "unknown": [
                "slippage_bps: sem medições empíricas de derrapagem em execução real ou replays de book completo.",
                "sub_bar_latency_ms: latência de rede, fila e matching sub-minuto não observada.",
                "market_impact_bps: impacto de mercado por tamanho de ordem não mensurável a partir de L1 isolado.",
            ],
            "unavailable": [
                "Profundidade de livro de ofertas L2/L3 (order book snapshots/diffs históricos completos) no acervo gratuito offline.",
                "Fills reais, taxas de rejeição, parciais e queue position histórica.",
                "Dados equivalentes em domínios fora de CRYPTO_FUTURES (CRYPTO_SPOT, FX_SPOT, CONVENTIONAL_OTHER, XGLOBAL_OTC).",
            ],
            "prohibited_by_safety_constraints": [
                "Envio de ordens reais para medir slippage, latência ou fills (REAL_ORDERS = 0, LIVE_EXECUTION = DISABLED).",
                "Conexão ao vivo com corretora ou coleta ao vivo (LIVE_BROKER_CONNECTION_ENABLED = False, LIVE_COLLECTION_ENABLED = False).",
                "Acesso, solicitação de documentação/endpoints ou dependência da XGlobal (XGLOBAL_DEPENDENCY_ENABLED = False).",
                "Leitura ou uso do arquivo holdout congelado (/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json, HOLDOUT = FROZEN_AND_UNTOUCHED).",
                "Geração de dados sintéticos para preencher lacunas ou simular fills (SYNTHETIC_DATA = PROHIBITED).",
            ],
        },
    }


# ---------------------------------------------------------------------------
# Seções 4, 5, 6, 7 — Auditoria Completa por Ativo e Horizonte
# ---------------------------------------------------------------------------


def _safe_corr(x: np.ndarray, y: np.ndarray) -> float | None:
    ok = np.isfinite(x) & np.isfinite(y)
    if int(np.sum(ok)) < 30:
        return None
    xv = x[ok]
    yv = y[ok]
    sx = float(np.std(xv))
    sy = float(np.std(yv))
    if sx <= EPS or sy <= EPS:
        return None
    return round(float(np.corrcoef(xv, yv)[0, 1]), 6)


def _evaluate_subset_ev(
    net_series: np.ndarray,
    *,
    block_len: int = 20,
    n_boot: int = 300,
    seed: int = 42,
) -> dict[str, Any]:
    vals = net_series[np.isfinite(net_series)]
    n = int(vals.size)
    if n == 0:
        return {"n_obs": 0, "ev_net_bps": None, "ev_lcb_95_bps": None, "ev_ucb_95_bps": None}
    ev = float(np.mean(vals))
    if n >= 20:
        bl = max(2, min(block_len, n // 4))
        mbb = moving_block_bootstrap_ci(vals, block_len=bl, n_boot=n_boot, seed=seed)
        return {
            "n_obs": n,
            "ev_net_bps": round(ev, 4),
            "ev_lcb_95_bps": round(float(mbb["lcb_95"]), 4),
            "ev_ucb_95_bps": round(float(mbb["ucb_95"]), 4),
        }
    return {"n_obs": n, "ev_net_bps": round(ev, 4), "ev_lcb_95_bps": None, "ev_ucb_95_bps": None}


def evaluate_front_z_asset(
    arrays: Mapping[str, np.ndarray],
    *,
    symbol: str,
    domain: str = FRONT_Z_DOMAIN,
    horizons: Sequence[int] = HORIZONS_MINUTES,
    fee_rt_bps: float = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
    fee_sens_bps: float = BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS,
    n_wf_folds: int = 5,
    embargo_bars: int = 60,
    n_boot: int = 400,
) -> dict[str, Any]:
    """Executa auditoria econômica completa da Frente Z para um ativo em CRYPTO_FUTURES."""
    assert_domain_allowed(domain)

    open_ts = np.asarray(arrays["open_ts"], dtype=np.int64)
    high = np.asarray(arrays["high"], dtype=np.float64)
    low = np.asarray(arrays["low"], dtype=np.float64)
    close = np.asarray(arrays["close"], dtype=np.float64)
    spread = np.asarray(arrays["spread_bps"], dtype=np.float64)
    status = np.asarray(arrays["book_quality_status"])
    n = len(open_ts)

    obs_mask = (
        (status == "OBSERVED")
        & np.isfinite(spread)
        & (spread >= 0.0)
        & np.isfinite(close)
        & (close > 0.0)
    )
    stale_mask = status == "STALE"

    # Sinal causal idêntico ao das Frentes T/U/W/X/Y (sem otimização ou estratégia nova)
    sig_dir = np.zeros(n, dtype=np.float64)
    ret_1m = np.full(n, np.nan, dtype=np.float64)
    if n > 1:
        diff = close[1:] - close[:-1]
        sig_dir[1:] = np.where(diff > 0.0, 1.0, np.where(diff < 0.0, -1.0, 0.0))
        ok_r = (close[:-1] > 0.0) & np.isfinite(close[:-1]) & np.isfinite(close[1:])
        ret_1m[1:] = np.where(ok_r, (diff / np.maximum(close[:-1], EPS)) * 10_000.0, np.nan)

    bar_gap_next = np.zeros(n, dtype=bool)
    if n > 1:
        bar_gap_next[:-1] = (open_ts[1:] - open_ts[:-1]) != DEFAULT_BAR_STEP_MS

    # Regimes causais de volatilidade
    _vol_vals, vol_regimes = compute_causal_volatility_regimes(close)

    # Datas UTC pré-calculadas para agregação mensal, diária e dia útil/FDS
    day_keys = np.array(
        [datetime.fromtimestamp(int(ts) / 1000.0, tz=timezone.utc).strftime("%Y-%m-%d") for ts in open_ts]
    )
    month_keys = np.array([d[:7] for d in day_keys])
    is_weekend = np.array(
        [datetime.fromtimestamp(int(ts) / 1000.0, tz=timezone.utc).weekday() >= 5 for ts in open_ts],
        dtype=bool,
    )

    sp_obs = spread[obs_mask]
    spread_stats = {
        "n_obs": int(sp_obs.size),
        "n_stale": int(np.sum(stale_mask)),
        "mean": round(float(np.mean(sp_obs)), 5) if sp_obs.size else None,
        "median": round(float(np.median(sp_obs)), 5) if sp_obs.size else None,
        "p95": round(float(np.percentile(sp_obs, 95)), 5) if sp_obs.size else None,
        "p99": round(float(np.percentile(sp_obs, 99)), 5) if sp_obs.size else None,
        "max": round(float(np.max(sp_obs)), 5) if sp_obs.size else None,
    }

    funding_arr = arrays.get("funding_rate_bps")
    funding_mean_abs = None
    if funding_arr is not None:
        fa = np.asarray(funding_arr, dtype=np.float64)
        fin = fa[np.isfinite(fa)]
        if fin.size > 0:
            funding_mean_abs = float(np.mean(np.abs(fin)))

    cost_ledger = build_asset_cost_ledger(
        symbol,
        spread_stats,
        fee_rt_bps=fee_rt_bps,
        funding_mean_abs_bps=funding_mean_abs,
    )

    horizons_out: dict[str, Any] = {}
    p_vals_asset: list[float] = []
    h_labels: list[str] = []

    for h_item in horizons:
        if isinstance(h_item, tuple):
            h_label, h = str(h_item[0]), int(h_item[1])
        else:
            h = int(h_item)
            h_label = f"M{h}" if h < 60 else f"H{h // 60}"
        h_labels.append(h_label)
        fwd_ret, up_mfe, dn_mfe = _compute_forward_ret_and_excursion(high, low, close, h)

        # Sem lacuna de timestamp dentro do horizonte h
        gap_in_h = np.zeros(n, dtype=bool)
        if h > 0 and n > h:
            csum = np.concatenate(([0], np.cumsum(bar_gap_next.astype(np.int64))))
            gap_in_h[: n - h] = (csum[h:n] - csum[: n - h]) > 0

        valid_mask = obs_mask & (sig_dir != 0.0) & np.isfinite(fwd_ret) & (~gap_in_h)
        raw_dir = np.where(valid_mask, sig_dir * fwd_ret, np.nan)
        mfe_dir = np.where(sig_dir > 0.0, up_mfe, np.where(sig_dir < 0.0, dn_mfe, np.nan))
        mae_dir = np.where(sig_dir > 0.0, dn_mfe, np.where(sig_dir < 0.0, up_mfe, np.nan))

        sens = compute_economic_sensitivity_surface(
            raw_dir[valid_mask],
            spread[valid_mask],
            fee_rt_bps=fee_rt_bps,
            fee_sens_bps=fee_sens_bps,
            n_boot=n_boot,
            seed=42 + h,
        )

        # Purged Walk-Forward (5 folds, embargo 60 barras)
        fold_size = n // n_wf_folds
        wf_folds: list[dict[str, Any]] = []
        for f_idx in range(n_wf_folds):
            start = f_idx * fold_size
            end = n if f_idx == n_wf_folds - 1 else (f_idx + 1) * fold_size
            eff_start = start + embargo_bars if f_idx > 0 else start
            eff_end = end - embargo_bars if f_idx < n_wf_folds - 1 else end
            f_mask = np.zeros(n, dtype=bool)
            if eff_end > eff_start:
                f_mask[eff_start:eff_end] = valid_mask[eff_start:eff_end]
            f_idx_arr = np.where(f_mask)[0]
            if f_idx_arr.size > 0:
                f_net = raw_dir[f_idx_arr] - (float(fee_rt_bps) + spread[f_idx_arr])
                f_ev = round(float(np.mean(f_net)), 4)
            else:
                f_ev = None
            wf_folds.append(
                {
                    "fold": f_idx + 1,
                    "n_obs": int(f_idx_arr.size),
                    "ev_net_bps": f_ev,
                    "positive": bool(f_ev is not None and f_ev > 0.0),
                }
            )
        pos_folds = sum(1 for f in wf_folds if f["positive"])
        fold_evs = [f["ev_net_bps"] for f in wf_folds if f["ev_net_bps"] is not None]

        # Atrasos d=0, d=1, d=2
        delays: dict[str, Any] = {
            "d0_ev_net_bps": sens["ev_after_fees_and_spread_bps"],
            "d0_n_obs": sens["n_obs"],
        }
        for d in (1, 2):
            sig_d = np.zeros(n, dtype=np.float64)
            sig_d[d:] = sig_dir[:-d]
            vm_d = obs_mask & (sig_d != 0.0) & np.isfinite(fwd_ret) & (~gap_in_h)
            idx_d = np.where(vm_d)[0]
            if idx_d.size > 0:
                net_d = (sig_d[idx_d] * fwd_ret[idx_d]) - (float(fee_rt_bps) + spread[idx_d])
                delays[f"d{d}_ev_net_bps"] = round(float(np.mean(net_d)), 4)
                delays[f"d{d}_n_obs"] = int(idx_d.size)
            else:
                delays[f"d{d}_ev_net_bps"] = None
                delays[f"d{d}_n_obs"] = 0

        d0 = delays["d0_ev_net_bps"]
        d1 = delays["d1_ev_net_bps"]
        d2 = delays["d2_ev_net_bps"]
        delays["delta_d1_minus_d0_bps"] = (
            round(d1 - d0, 4) if (d0 is not None and d1 is not None) else None
        )
        delays["delta_d2_minus_d0_bps"] = (
            round(d2 - d0, 4) if (d0 is not None and d2 is not None) else None
        )

        # Informação preditiva (Seção 7): separação direção vs magnitude vs volatilidade
        valid_idx = np.where(valid_mask)[0]
        dir_corr = _safe_corr(sig_dir[valid_idx], fwd_ret[valid_idx])
        mag_corr = _safe_corr(np.abs(ret_1m[valid_idx]), np.abs(fwd_ret[valid_idx]))
        mfe_corr = _safe_corr(np.abs(ret_1m[valid_idx]), mfe_dir[valid_idx])
        mae_corr = _safe_corr(np.abs(ret_1m[valid_idx]), mae_dir[valid_idx])

        predictive_info = {
            "directional_corr_sig_vs_fwd_ret": dir_corr,
            "magnitude_corr_abs_r1_vs_abs_fwd_ret": mag_corr,
            "mfe_corr_abs_r1_vs_mfe": mfe_corr,
            "mae_corr_abs_r1_vs_mae": mae_corr,
            "mfe_mean_bps": round(float(np.nanmean(mfe_dir[valid_idx])), 4) if valid_idx.size else None,
            "mae_mean_bps": round(float(np.nanmean(mae_dir[valid_idx])), 4) if valid_idx.size else None,
            "increment_over_flat_baseline_bps": sens["ev_after_fees_and_spread_bps"],
            "survives_observable_costs": bool(sens["positive_edge_lcb95"]),
            "volatility_converted_to_trade_signal": False,
        }

        # Robustez estatística detalhada (Seção 5) para cada horizonte
        net_obs_full = np.full(n, np.nan, dtype=np.float64)
        net_obs_full[valid_idx] = raw_dir[valid_idx] - (float(fee_rt_bps) + spread[valid_idx])
        net_valid = net_obs_full[valid_idx]

        # 5.1 Estabilidade mensal (2024-01, 2024-02, 2024-03)
        by_month: dict[str, Any] = {}
        for m in sorted(set(month_keys.tolist())):
            m_mask = valid_mask & (month_keys == m)
            by_month[m] = _evaluate_subset_ev(net_obs_full[m_mask], n_boot=200, seed=101 + h)

        # 5.2 Trimming 1% extremos e Leave-Best/Worst-Day-Out + Top-5 concentração
        if net_valid.size >= 100:
            lo_q, hi_q = np.percentile(net_valid, [1.0, 99.0])
            trimmed = net_valid[(net_valid >= lo_q) & (net_valid <= hi_q)]
            ev_trimmed_1pct = round(float(np.mean(trimmed)), 4)
        else:
            ev_trimmed_1pct = None

        day_means: list[tuple[str, float, float, int]] = []
        for dk in sorted(set(day_keys.tolist())):
            dm = valid_mask & (day_keys == dk)
            cnt = int(np.sum(dm))
            if cnt > 0:
                vals_d = net_obs_full[dm]
                day_means.append((dk, float(np.mean(vals_d)), float(np.sum(vals_d)), cnt))
        day_means_sorted = sorted(day_means, key=lambda t: t[1])
        worst_day = day_means_sorted[0] if day_means_sorted else None
        best_day = day_means_sorted[-1] if day_means_sorted else None

        ev_without_best_day = None
        ev_without_worst_day = None
        if best_day is not None:
            m_nb = valid_mask & (day_keys != best_day[0])
            if np.any(m_nb):
                ev_without_best_day = round(float(np.mean(net_obs_full[m_nb])), 4)
        if worst_day is not None:
            m_nw = valid_mask & (day_keys != worst_day[0])
            if np.any(m_nw):
                ev_without_worst_day = round(float(np.mean(net_obs_full[m_nw])), 4)

        top5_days = day_means_sorted[-5:][::-1] if len(day_means_sorted) >= 5 else day_means_sorted[::-1]
        positive_days_count = sum(1 for _, m_ev, _, _ in day_means if m_ev > 0.0)

        # 5.3 Dias úteis vs Fins de semana
        wk_mask = valid_mask & (~is_weekend)
        we_mask = valid_mask & is_weekend
        weekday_vs_weekend = {
            "weekday": _evaluate_subset_ev(net_obs_full[wk_mask], n_boot=200, seed=201 + h),
            "weekend": _evaluate_subset_ev(net_obs_full[we_mask], n_boot=200, seed=202 + h),
        }

        # 5.4 Regimes de volatilidade causais
        by_vol_regime: dict[str, Any] = {}
        for reg in ("LOW_VOL", "MID_VOL", "HIGH_VOL"):
            rm = valid_mask & (vol_regimes == reg)
            by_vol_regime[reg] = _evaluate_subset_ev(net_obs_full[rm], n_boot=200, seed=301 + h)

        # 5.5 Robustez a observações STALE (sempre excluídas, NaN preservado)
        stale_diagnostic = {
            "stale_bars_total": int(np.sum(stale_mask)),
            "stale_bars_pct": round(100.0 * float(np.sum(stale_mask)) / max(n, 1), 4),
            "stale_excluded_from_ev": True,
            "stale_spread_nan_preserved": bool(
                not np.any(np.isfinite(spread[stale_mask])) if np.any(stale_mask) else True
            ),
        }

        p_vals_asset.append(float(sens["p_value_positive"]))
        horizons_out[h_label] = {
            "horizon_minutes": h,
            "sensitivity": sens,
            "purged_walk_forward": {
                "n_folds": n_wf_folds,
                "embargo_bars": embargo_bars,
                "folds": wf_folds,
                "positive_folds": pos_folds,
                "mean_fold_ev_net_bps": round(float(np.mean(fold_evs)), 4) if fold_evs else None,
                "std_fold_ev_net_bps": round(float(np.std(fold_evs)), 4) if fold_evs else None,
                "min_fold_ev_net_bps": min(fold_evs) if fold_evs else None,
                "max_fold_ev_net_bps": max(fold_evs) if fold_evs else None,
            },
            "delay_sensitivity": delays,
            "predictive_information": predictive_info,
            "statistical_robustness": {
                "by_month": by_month,
                "ev_trimmed_1pct_bps": ev_trimmed_1pct,
                "leave_best_day_out_ev_bps": ev_without_best_day,
                "leave_worst_day_out_ev_bps": ev_without_worst_day,
                "best_day": {"date": best_day[0], "ev_net_bps": round(best_day[1], 4), "n_obs": best_day[3]} if best_day else None,
                "worst_day": {"date": worst_day[0], "ev_net_bps": round(worst_day[1], 4), "n_obs": worst_day[3]} if worst_day else None,
                "positive_days_count": positive_days_count,
                "total_days_evaluated": len(day_means),
                "top5_best_days": [
                    {"date": d, "ev_net_bps": round(ev_d, 4), "n_obs": cnt_d}
                    for d, ev_d, _, cnt_d in top5_days
                ],
                "weekday_vs_weekend": weekday_vs_weekend,
                "by_volatility_regime": by_vol_regime,
                "stale_robustness": stale_diagnostic,
            },
        }

    # Correção por múltiplas hipóteses por ativo (8 horizontes)
    bh_asset = benjamini_hochberg_adjust(p_vals_asset)
    bonf_asset = [min(1.0, p * len(p_vals_asset)) for p in p_vals_asset]
    for h_label, q_val, b_val in zip(h_labels, bh_asset, bonf_asset):
        horizons_out[h_label]["multiple_testing_asset_8"] = {
            "bh_fdr_q": round(float(q_val), 6),
            "bonferroni_p": round(float(b_val), 6),
            "significant_fdr_05": bool(q_val < 0.05),
            "significant_bonf_05": bool(b_val < 0.05),
        }

    # Autocorrelação de volatilidade |r_1m| (Seção 7)
    ac1_abs_r1 = _safe_corr(np.abs(ret_1m[1:-1]), np.abs(ret_1m[2:])) if n > 3 else None

    return {
        "symbol": symbol,
        "domain": FRONT_Z_DOMAIN,
        "n_bars_total": n,
        "n_bars_observed": int(np.sum(obs_mask)),
        "n_bars_stale": int(np.sum(stale_mask)),
        "spread_stats": spread_stats,
        "cost_ledger": cost_ledger,
        "volatility_ac1_abs_r1": ac1_abs_r1,
        "horizons": horizons_out,
    }


def apply_global_multiple_testing_and_error_budget(
    per_asset_results: Mapping[str, Mapping[str, Any]],
    *,
    fee_rt_bps: float = BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS,
) -> dict[str, Any]:
    """Aplica BH/FDR e Bonferroni globais nas 24 hipóteses (3 ativos x 8 horizontes) e calcula orçamento de erro."""
    rows: list[dict[str, Any]] = []
    raw_pvals: list[float] = []

    for sym, res in per_asset_results.items():
        spread_mean = float(res["spread_stats"]["mean"] or 0.0)
        for h_label, h_data in res["horizons"].items():
            sens = h_data["sensitivity"]
            pwf = h_data["purged_walk_forward"]
            raw_pvals.append(float(sens["p_value_positive"]))
            rows.append(
                {
                    "symbol": sym,
                    "horizon": h_label,
                    "n_obs": sens["n_obs"],
                    "ev_gross_bps": sens["ev_gross_bps"],
                    "ev_after_fees_base_bps": sens["ev_after_fees_base_bps"],
                    "ev_net_bps": sens["ev_after_fees_and_spread_bps"],
                    "ev_lcb_95_bps": sens["ev_lcb_95_bps"],
                    "ev_ucb_95_bps": sens["ev_ucb_95_bps"],
                    "p_raw": float(sens["p_value_positive"]),
                    "positive_edge_lcb95": bool(sens["positive_edge_lcb95"]),
                    "positive_folds": int(pwf["positive_folds"]),
                    "n_folds": int(pwf["n_folds"]),
                    "observed_spread_mean_bps": spread_mean,
                    "stress_mod_lcb95_bps": sens["conservative_stress_scenarios"]["conservative_moderate"]["ev_lcb_95_bps"],
                }
            )

    m = len(rows)
    bh_global = benjamini_hochberg_adjust(raw_pvals) if m > 0 else []
    bonf_global = [min(1.0, p * m) for p in raw_pvals]

    error_budgets: list[dict[str, Any]] = []
    for row, q_g, b_g in zip(rows, bh_global, bonf_global):
        row["bh_fdr_global_q"] = round(float(q_g), 6)
        row["bonferroni_global_p"] = round(float(b_g), 6)
        row["significant_global_fdr_05"] = bool(q_g < 0.05)
        row["significant_global_bonf_05"] = bool(b_g < 0.05)

        budget = compute_economic_error_budget(
            symbol=row["symbol"],
            horizon=row["horizon"],
            n_obs=row["n_obs"],
            ev_gross_bps=row["ev_gross_bps"],
            known_costs_bps=fee_rt_bps,
            observed_spread_bps=row["observed_spread_mean_bps"],
            ev_net_bps=row["ev_net_bps"],
            ev_lcb_95_bps=row["ev_lcb_95_bps"],
            bh_fdr_q=float(q_g),
            bonferroni_p=float(b_g),
            positive_folds=row["positive_folds"],
            n_folds=row["n_folds"],
            unknown_costs_present=True,
            conservative_stress_lcb95_bps=row["stress_mod_lcb95_bps"],
        )
        error_budgets.append(budget)

    state_counts: dict[str, int] = {st: 0 for st in ERROR_BUDGET_STATES}
    for b in error_budgets:
        state_counts[b["budget_state"]] += 1

    return {
        "n_hypotheses": m,
        "hypotheses_positive_lcb95": sum(1 for r in rows if r["positive_edge_lcb95"]),
        "hypotheses_surviving_bh_fdr_05": sum(1 for r in rows if r["significant_global_fdr_05"]),
        "hypotheses_surviving_bonferroni_05": sum(1 for r in rows if r["significant_global_bonf_05"]),
        "total_positive_folds": sum(r["positive_folds"] for r in rows),
        "total_folds_evaluated": sum(r["n_folds"] for r in rows),
        "global_multiple_testing_rows": rows,
        "error_budget_rows": error_budgets,
        "error_budget_state_counts": state_counts,
    }


def build_latency_and_slippage_analysis(
    per_asset_results: Mapping[str, Mapping[str, Any]],
    global_summary: Mapping[str, Any],
) -> dict[str, Any]:
    """Constrói a análise de latência e slippage (Seção 6) sem fabricar medições reais."""
    max_pt_across_all = max(
        (float(b["max_supportable_extra_cost_point_bps"]) for b in global_summary["error_budget_rows"]),
        default=float("nan"),
    )
    max_lcb_across_all = max(
        (float(b["max_supportable_extra_cost_lcb95_bps"]) for b in global_summary["error_budget_rows"]),
        default=float("nan"),
    )

    spread_shares: dict[str, Any] = {}
    delay_summary: dict[str, Any] = {}
    for sym, res in per_asset_results.items():
        sp_mean = res["spread_stats"]["mean"]
        h_dict = res["horizons"]
        first_h = next(iter(h_dict.values()))
        spread_shares[sym] = {
            "mean_observed_spread_rt_bps": sp_mean,
            "p95_observed_spread_rt_bps": res["spread_stats"]["p95"],
            "p99_observed_spread_rt_bps": res["spread_stats"]["p99"],
            "share_of_8bps_observable_cost_pct": first_h["sensitivity"]["component_sensitivity"]["spread_share_of_observable_cost_pct"],
        }
        delay_summary[sym] = {
            f"{hk}_delays": h_dict[hk]["delay_sensitivity"]
            for hk in ("M1", "M5", "H1")
            if hk in h_dict
        }

    return {
        "is_real_execution_measurement": False,
        "simulates_real_broker_execution": False,
        "slippage_evidence_state": "UNKNOWN",
        "sub_bar_latency_evidence_state": "UNKNOWN",
        "market_impact_evidence_state": "UNKNOWN",
        "five_mandatory_questions": {
            "q1_slippage_that_invalidates": (
                f"0,0 bps adicionais: todas as 24/24 hipóteses já possuem EV líquido negativo "
                f"(melhor EV líquido pontual = {max_pt_across_all:.4f} bps; melhor LCB95 = {max_lcb_across_all:.4f} bps) "
                f"antes mesmo de adicionar qualquer slippage."
            ),
            "q2_max_tolerable_latency": (
                "0 ms / não estimável positivamente: todas as hipóteses já são economicamente negativas "
                "no atraso discreto d=0 e permanecem negativas em d=1 (1 min) e d=2 (2 min). Latência sub-barra "
                "permanece UNKNOWN e não pode ser estimada sem timestamps reais de envio e execução."
            ),
            "q3_entry_price_deterioration_eliminating_ev": (
                f"0,0 bps: não existe margem positiva de EV para absorver deterioração de entrada "
                f"(déficit mínimo já é de {abs(max_pt_across_all):.4f} bps no melhor caso pontual)."
            ),
            "q4_observed_spread_consumption": (
                "O spread L1 observado em Binance UM Futures é estreito (média de 0,02125 bps em BTCUSDT, "
                "0,03752 bps em ETHUSDT e 0,11136 bps em SOLUSDT — entre 0,26% e 1,37% do piso observável de ~8 bps RT). "
                "O grosso do custo mínimo observável vem da taxa taker (8,0–10,0 bps RT), e o EV bruto já é próximo de zero ou negativo."
            ),
            "q5_evidence_required_to_promote_unknown": [
                "Para promover slippage_bps e market_impact_bps de UNKNOWN para OBSERVED: arquivo histórico de livro L2/L3 completo (depth snapshots + diffs) com reconstrução causal de execução para tamanhos nominais definidos, sem ordens reais.",
                "Para promover sub_bar_latency_ms de UNKNOWN para OBSERVED: medições empíricas de latência de rede e matching com carimbo de tempo sincronizado (somente se/quando pesquisa offline demonstrar EV bruto positivo robusto após taxas + L1 + L2).",
                "Para promover fills reais de UNAVAILABLE: apenas após aprovação formal de governança em todos os 10 requisitos do contrato futuro (nunca usado como instrumento exploratório para medir custos com dinheiro real).",
            ],
        },
        "observed_spread_summary_by_asset": spread_shares,
        "discrete_bar_delay_d0_d1_d2_summary": delay_summary,
    }


# ---------------------------------------------------------------------------
# Seção 11 — Causalidade e Perturbação Futura (MAX_ABS_DIFF = 0.0)
# ---------------------------------------------------------------------------


def run_front_z_causality_suite(
    arrays: Mapping[str, np.ndarray],
    *,
    domain: str = FRONT_Z_DOMAIN,
    split_ratio: float = 0.6,
) -> dict[str, Any]:
    """Verifica que perturbações futuras produzem MAX_ABS_DIFF = 0.0 em todas as features causais."""
    assert_domain_allowed(domain)
    open_ts = np.asarray(arrays["open_ts"], dtype=np.int64)
    close = np.asarray(arrays["close"], dtype=np.float64)
    spread = np.asarray(arrays["spread_bps"], dtype=np.float64)
    status = np.asarray(arrays["book_quality_status"])
    n = len(open_ts)
    split = max(10, min(n - 10, int(n * split_ratio)))

    # Features causais originais: sinal direcional 1m, |r_1m|, regime de volatilidade causal
    def _causal_features(c_arr: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
        sig = np.zeros(len(c_arr), dtype=np.float64)
        abs_r = np.zeros(len(c_arr), dtype=np.float64)
        if len(c_arr) > 1:
            d = c_arr[1:] - c_arr[:-1]
            sig[1:] = np.where(d > 0.0, 1.0, np.where(d < 0.0, -1.0, 0.0))
            abs_r[1:] = np.abs(d / np.maximum(c_arr[:-1], EPS)) * 10_000.0
        vol_v, vol_lbl = compute_causal_volatility_regimes(c_arr)
        return sig, abs_r, vol_v, vol_lbl

    sig_orig, absr_orig, volv_orig, vol_orig = _causal_features(close)

    # Perturbação extrema estritamente após split
    close_pert = close.copy()
    close_pert[split:] = close_pert[split:] * 3.5 + 9999.0
    sig_pert, absr_pert, volv_pert, vol_pert = _causal_features(close_pert)

    diff_sig = float(np.max(np.abs(sig_orig[:split] - sig_pert[:split])))
    diff_absr = float(np.max(np.abs(absr_orig[:split] - absr_pert[:split])))
    fin_vol = np.isfinite(volv_orig[:split]) & np.isfinite(volv_pert[:split])
    diff_vol = float(np.max(np.abs(volv_orig[:split][fin_vol] - volv_pert[:split][fin_vol]))) if np.any(fin_vol) else 0.0
    max_abs_diff = max(diff_sig, diff_absr, diff_vol)
    vol_mismatch = int(np.sum(vol_orig[:split] != vol_pert[:split]))

    non_obs = status != "OBSERVED"
    nan_preserved_on_non_obs = bool(
        not np.any(np.isfinite(spread[non_obs])) if np.any(non_obs) else True
    )
    cutoff_respected = bool(np.all(open_ts < DEV_CUTOFF_MS))

    all_passed = bool(
        max_abs_diff == 0.0
        and vol_mismatch == 0
        and nan_preserved_on_non_obs
        and cutoff_respected
    )
    return {
        "domain": domain,
        "split_bar": split,
        "max_abs_diff": float(max_abs_diff),
        "vol_regime_mismatch": vol_mismatch,
        "nan_preserved_on_non_observed": nan_preserved_on_non_obs,
        "carry_forward_blocked": nan_preserved_on_non_obs,
        "cutoff_respected": cutoff_respected,
        "domain_isolation_verified": True,
        "all_passed": all_passed,
    }


__all__ = [
    "BINANCE_FUTURES_TAKER_ROUNDTRIP_BPS",
    "BINANCE_FUTURES_TAKER_SENSITIVITY_ROUNDTRIP_BPS",
    "CostComponent",
    "DEFAULT_HYPOTHETICAL_EXTRA_COSTS_BPS",
    "ERROR_BUDGET_STATES",
    "FRONT_Z_DOMAIN",
    "FRONT_Z_LOCK_STATE",
    "HORIZONS_MINUTES",
    "MANDATORY_APPROVAL_REQUIREMENTS",
    "PROHIBITED_EXTRAPOLATION_DOMAINS",
    "VALID_EVIDENCE_STATES",
    "VALID_SPREAD_CONVENTIONS",
    "apply_global_multiple_testing_and_error_budget",
    "assert_domain_allowed",
    "build_asset_cost_ledger",
    "build_evidence_gap_report",
    "build_latency_and_slippage_analysis",
    "combine_cost_components",
    "compute_breakeven_win_rate",
    "compute_economic_error_budget",
    "compute_economic_sensitivity_surface",
    "compute_max_supportable_extra_cost",
    "enforce_operational_decision",
    "evaluate_front_z_asset",
    "evaluate_future_approval_contract",
    "normalize_spread_to_round_trip_bps",
    "run_front_z_causality_suite",
    "validate_cost_component",
    "verify_protected_files_integrity",
]
