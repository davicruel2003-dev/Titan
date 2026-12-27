"""Ciclos 134-136: Matriz objetiva de qualificacao de provedores externos de dados.

Avalia 9 dimensoes por provedor:
  1. tick_history          4. order_book           7. licensing
  2. bid_ask               5. timestamps           8. integrity
  3. spread                6. historical_coverage  9. acquisition_cost

Separa estritamente as classes SPOT, FX e FUTURES (e XGLOBAL_OTC como referencia
nao qualificada). A liquidacao de spot/FX/futuros NUNCA e tratada como equivalente
a liquidacao binaria OTC: settlement_equivalent_to_otc_binary e sempre False para
mercados nao-OTC, e qualquer spec que declare o contrario e rejeitado com
INVALID_SETTLEMENT_EQUIVALENCE_CLAIM.

Nenhum provedor e aprovado sem documentacao verificavel (documentation_verified=True,
SHA-256 valido, licenciamento e custo documentados e verificados). O custo de
aquisicao e tipado como UNVERIFIED_REQUIRES_OFFICIAL_QUOTE quando nao existe cotacao
ou documento oficial verificado; nenhum preco ou condicao comercial e inventado.

Integra com market_source_qualification.py (Ciclos 121-123) reaproveitando a
qualificacao estrutural de 7 requisitos.

Modulo estritamente offline: sem rede, sem coleta ao vivo, sem execucao.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any, Iterable, Mapping

from .market_source_qualification import (
    DEPTH_L1,
    DEPTH_L2,
    DEPTH_NONE,
    STATUS_PENDING as SRC_PENDING,
    STATUS_QUALIFIED as SRC_QUALIFIED,
    STATUS_UNQUALIFIED as SRC_UNQUALIFIED,
    MarketDataSourceSpec,
    canonical_sha256,
    guardrails_snapshot,
    is_valid_sha256,
    is_verifiable_reference,
    qualify_market_data_source,
)


class MarketClass(str, Enum):
    SPOT = "SPOT"
    FX = "FX"
    FUTURES = "FUTURES"
    XGLOBAL_OTC = "XGLOBAL_OTC"


NON_OTC_MARKET_CLASSES: tuple[MarketClass, ...] = (MarketClass.SPOT, MarketClass.FX, MarketClass.FUTURES)

PROVIDER_DIMENSIONS: tuple[str, ...] = (
    "tick_history",
    "bid_ask",
    "spread",
    "order_book",
    "timestamps",
    "historical_coverage",
    "licensing",
    "integrity",
    "acquisition_cost",
)

STATUS_QUALIFIED = "QUALIFIED_FOR_OFFLINE_RESEARCH"
STATUS_PENDING = "PENDING_VERIFICATION"
STATUS_UNQUALIFIED = "UNQUALIFIED"
STATUS_REJECTED = "REJECTED"

COST_UNVERIFIED = "UNVERIFIED_REQUIRES_OFFICIAL_QUOTE"
COST_VERIFIED = "VERIFIED_FROM_OFFICIAL_QUOTE_OR_DOCUMENT"

DIM_PRESENT_VERIFIED = "PRESENT_VERIFIED"
DIM_DECLARED_UNVERIFIED = "DECLARED_UNVERIFIED"
DIM_ABSENT = "ABSENT"
DIM_UNVERIFIED = "UNVERIFIED"

REASON_TICKS = "TICK_HISTORY_MISSING"
REASON_BID_ASK = "BID_ASK_MISSING"
REASON_SPREAD = "SPREAD_MISSING"
REASON_ORDER_BOOK = "ORDER_BOOK_NOT_AVAILABLE"
REASON_TIMESTAMPS = "VERIFIABLE_TIMESTAMPS_MISSING"
REASON_COVERAGE = "HISTORICAL_COVERAGE_NOT_DOCUMENTED"
REASON_LICENSE = "LICENSING_NOT_VERIFIED"
REASON_INTEGRITY = "INTEGRITY_PROVENANCE_NOT_VERIFIED"
REASON_COST = "ACQUISITION_COST_UNVERIFIED_REQUIRES_OFFICIAL_QUOTE"
REASON_COST_WITHOUT_DOC = "ACQUISITION_COST_DECLARED_WITHOUT_VERIFIED_DOCUMENT"
REASON_DOC_NOT_VERIFIED = "DOCUMENTATION_NOT_VERIFIED"
REASON_DOC_SHA = "DOCUMENTATION_SHA256_MISSING_OR_INVALID"
REASON_SETTLEMENT_EQUIV = "INVALID_SETTLEMENT_EQUIVALENCE_CLAIM"
REASON_MARKET_CLASS = "MARKET_CLASS_INVALID"
REASON_ORIGIN = "PROVIDER_IDENTIFICATION_INCOMPLETE"
REASON_SYNTHETIC = "SYNTHETIC_DATA_PROHIBITED"


def _market_class(value: Any) -> MarketClass | None:
    if isinstance(value, MarketClass):
        return value
    if isinstance(value, str):
        try:
            return MarketClass(value.strip().upper())
        except ValueError:
            return None
    return None


@dataclass(frozen=True)
class ExternalProviderSpec:
    """Descricao declarativa de um provedor candidato. Campos comerciais so valem se documentados."""

    provider_id: str
    market_class: str
    provider_name: str | None = None
    origin_id: str | None = None
    has_tick_history: bool = False
    has_bid_ask: bool = False
    has_spread: bool = False
    has_order_book: bool = False
    order_book_depth_level: str | None = None  # L2 | L1 | NONE
    has_verifiable_timestamps: bool = False
    historical_coverage_documented: bool = False
    historical_coverage_description: str | None = None
    licensing_documented: bool = False
    licensing_verified: bool = False
    licensing_terms_reference: str | None = None
    integrity_provenance_documented: bool = False
    acquisition_cost_amount: float | None = None
    acquisition_cost_currency: str | None = None
    acquisition_cost_documented: bool = False
    acquisition_cost_verified: bool = False
    documentation_verified: bool = False
    documentation_sha256: str | None = None
    documentation_reference: str | None = None
    claims_settlement_equivalent_to_otc_binary: bool = False
    synthetic_data: bool = False
    declared_category_profile: bool = False
    limitations: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["market_class"] = self.market_class.value if isinstance(self.market_class, MarketClass) else self.market_class
        return d

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "ExternalProviderSpec":
        kwargs = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        if isinstance(kwargs.get("limitations"), list):
            kwargs["limitations"] = tuple(kwargs["limitations"])
        return cls(**kwargs)


@dataclass(frozen=True)
class ProviderQualificationResult:
    provider_id: str
    market_class: str | None
    status: str
    qualified: bool
    dimensions: dict[str, dict[str, Any]]
    acquisition_cost_status: str
    acquisition_cost_amount: float | None
    acquisition_cost_currency: str | None
    settlement_equivalent_to_otc_binary: bool
    settlement_scope: str
    documentation_verifiable: bool
    source_qualification_status: str
    reasons: tuple[str, ...]
    limitations: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["reasons"] = list(self.reasons)
        d["limitations"] = list(self.limitations)
        return d


def _to_source_spec(spec: ExternalProviderSpec, mc: MarketClass | None) -> MarketDataSourceSpec:
    depth = spec.order_book_depth_level
    if depth not in (DEPTH_L1, DEPTH_L2, DEPTH_NONE):
        depth = DEPTH_L2 if spec.has_order_book else DEPTH_L1 if spec.has_bid_ask else DEPTH_NONE
    venue = {
        MarketClass.SPOT: "EXCHANGE_SPOT",
        MarketClass.FX: "FX_ECN_OTC_INTERBANK",
        MarketClass.FUTURES: "EXCHANGE_FUTURES",
        MarketClass.XGLOBAL_OTC: "BROKER_OTC_PROPRIETARY",
    }.get(mc, "UNKNOWN")
    return MarketDataSourceSpec(
        source_id=spec.provider_id,
        category=f"PROVIDER_{(mc.value if mc else 'UNKNOWN')}",
        origin_id=spec.origin_id,
        venue_type=venue,
        provider_name=spec.provider_name,
        has_real_bid_ask=bool(spec.has_bid_ask),
        has_observable_spread=bool(spec.has_spread),
        has_verifiable_timestamps=bool(spec.has_verifiable_timestamps),
        has_tick_history=bool(spec.has_tick_history),
        has_market_depth=bool(spec.has_order_book),
        depth_level=depth,
        # Regras de liquidacao do provedor externo descrevem o mercado dele, nao a
        # liquidacao binaria OTC; aqui apenas registramos se estao documentadas.
        has_documented_settlement_rules=bool(spec.documentation_verified),
        documentation_verified=bool(spec.documentation_verified),
        documentation_sha256=spec.documentation_sha256,
        documentation_reference=spec.documentation_reference,
        synthetic_data=bool(spec.synthetic_data),
        authorized=bool(spec.licensing_verified),
        declared_capability_profile=bool(spec.declared_category_profile),
    )


def evaluate_external_provider(spec: ExternalProviderSpec | Mapping[str, Any]) -> ProviderQualificationResult:
    if isinstance(spec, Mapping):
        spec = ExternalProviderSpec.from_mapping(spec)
    if not isinstance(spec, ExternalProviderSpec):
        raise TypeError("spec must be ExternalProviderSpec or mapping")

    mc = _market_class(spec.market_class)
    reasons: list[str] = []
    rejected = False

    if mc is None:
        reasons.append(REASON_MARKET_CLASS)
        rejected = True

    # Equivalencia de liquidacao: nunca verdadeira fora do proprio OTC binario.
    if mc == MarketClass.XGLOBAL_OTC:
        settlement_equiv = False  # a propria XGlobal nao tem regras oficiais verificadas
        settlement_scope = "BROKER_OTC_BINARY_RULES_NOT_DOCUMENTED"
    else:
        settlement_equiv = False
        settlement_scope = f"{mc.value if mc else 'UNKNOWN'}_SETTLEMENT_NOT_EQUIVALENT_TO_OTC_BINARY"
    if spec.claims_settlement_equivalent_to_otc_binary and mc != MarketClass.XGLOBAL_OTC:
        reasons.append(REASON_SETTLEMENT_EQUIV)
        rejected = True

    if spec.synthetic_data:
        reasons.append(REASON_SYNTHETIC)
        rejected = True

    if not (spec.provider_name and str(spec.provider_name).strip() and spec.origin_id and str(spec.origin_id).strip()):
        reasons.append(REASON_ORIGIN)

    doc_sha_ok = is_valid_sha256(spec.documentation_sha256)
    doc_ref_ok = is_verifiable_reference(spec.documentation_reference)
    doc_verifiable = spec.documentation_verified is True and (doc_sha_ok or doc_ref_ok)
    if spec.documentation_verified is not True:
        reasons.append(REASON_DOC_NOT_VERIFIED)
    if not (doc_sha_ok or doc_ref_ok):
        reasons.append(REASON_DOC_SHA)

    def dim(present: bool, label_absent: str) -> dict[str, Any]:
        if not present:
            return {"available": False, "state": DIM_ABSENT}
        return {"available": True, "state": DIM_PRESENT_VERIFIED if doc_verifiable else DIM_DECLARED_UNVERIFIED}

    dims: dict[str, dict[str, Any]] = {
        "tick_history": dim(spec.has_tick_history, REASON_TICKS),
        "bid_ask": dim(spec.has_bid_ask, REASON_BID_ASK),
        "spread": dim(spec.has_spread, REASON_SPREAD),
        "order_book": {**dim(spec.has_order_book, REASON_ORDER_BOOK), "depth_level": spec.order_book_depth_level or (DEPTH_NONE if not spec.has_order_book else None)},
        "timestamps": dim(spec.has_verifiable_timestamps, REASON_TIMESTAMPS),
        "historical_coverage": {
            **dim(spec.historical_coverage_documented, REASON_COVERAGE),
            "description": spec.historical_coverage_description if spec.historical_coverage_documented else None,
        },
    }
    lic_ok = spec.licensing_documented is True and spec.licensing_verified is True
    dims["licensing"] = {
        "available": bool(spec.licensing_documented),
        "state": DIM_PRESENT_VERIFIED if lic_ok else (DIM_DECLARED_UNVERIFIED if spec.licensing_documented else DIM_UNVERIFIED),
        "terms_reference": spec.licensing_terms_reference if lic_ok else None,
    }
    integ_ok = spec.integrity_provenance_documented is True and doc_verifiable
    dims["integrity"] = {
        "available": bool(spec.integrity_provenance_documented),
        "state": DIM_PRESENT_VERIFIED if integ_ok else DIM_UNVERIFIED,
    }

    cost_verified = (
        spec.acquisition_cost_documented is True
        and spec.acquisition_cost_verified is True
        and doc_verifiable
    )
    cost_amount = spec.acquisition_cost_amount if cost_verified else None
    cost_currency = spec.acquisition_cost_currency if cost_verified else None
    cost_status = COST_VERIFIED if cost_verified else COST_UNVERIFIED
    dims["acquisition_cost"] = {
        "available": cost_verified,
        "state": COST_VERIFIED if cost_verified else COST_UNVERIFIED,
        "amount": cost_amount,
        "currency": cost_currency,
    }
    if not cost_verified and spec.acquisition_cost_amount is not None:
        reasons.append(REASON_COST_WITHOUT_DOC)

    structural_missing = []
    for present, reason in (
        (spec.has_tick_history, REASON_TICKS),
        (spec.has_bid_ask, REASON_BID_ASK),
        (spec.has_spread, REASON_SPREAD),
        (spec.has_verifiable_timestamps, REASON_TIMESTAMPS),
    ):
        if not present:
            structural_missing.append(reason)
    if not spec.has_order_book:
        structural_missing.append(REASON_ORDER_BOOK)
    reasons.extend(structural_missing)
    if not lic_ok:
        reasons.append(REASON_LICENSE)
    if not integ_ok:
        reasons.append(REASON_INTEGRITY)
    if not cost_verified:
        reasons.append(REASON_COST)

    src = qualify_market_data_source(_to_source_spec(spec, mc))

    # order_book ausente nao e, por si, impeditivo se a fonte for L1 com bid/ask;
    # mas fica registrado. Requisitos minimos: ticks, bid/ask, spread, timestamps.
    hard_structural = [r for r in structural_missing if r != REASON_ORDER_BOOK]

    if rejected:
        status = STATUS_REJECTED
    elif mc == MarketClass.XGLOBAL_OTC or hard_structural or REASON_ORIGIN in reasons:
        status = STATUS_UNQUALIFIED
    elif (
        doc_verifiable
        and lic_ok
        and integ_ok
        and cost_verified
        and spec.historical_coverage_documented
        and src.status == SRC_QUALIFIED
        and REASON_ORIGIN not in reasons
    ):
        status = STATUS_QUALIFIED
    else:
        status = STATUS_PENDING

    qualified = status == STATUS_QUALIFIED
    seen: set[str] = set()
    ordered = tuple(r for r in reasons if not (r in seen or seen.add(r)))
    return ProviderQualificationResult(
        provider_id=str(spec.provider_id),
        market_class=mc.value if mc else None,
        status=status,
        qualified=qualified,
        dimensions=dims,
        acquisition_cost_status=cost_status,
        acquisition_cost_amount=cost_amount,
        acquisition_cost_currency=cost_currency,
        settlement_equivalent_to_otc_binary=settlement_equiv,
        settlement_scope=settlement_scope,
        documentation_verifiable=doc_verifiable,
        source_qualification_status=src.status,
        reasons=() if qualified else ordered,
        limitations=tuple(spec.limitations),
    )


class ProviderQualificationMatrix:
    def __init__(self, specs: Iterable[ExternalProviderSpec | Mapping[str, Any]] = ()) -> None:
        self._specs: list[ExternalProviderSpec] = []
        for s in specs:
            self.add(s)

    def add(self, spec: ExternalProviderSpec | Mapping[str, Any]) -> None:
        if isinstance(spec, Mapping):
            spec = ExternalProviderSpec.from_mapping(spec)
        if not isinstance(spec, ExternalProviderSpec):
            raise TypeError("spec must be ExternalProviderSpec or mapping")
        self._specs.append(spec)

    def evaluate(self) -> dict[str, Any]:
        rows = [evaluate_external_provider(s).to_dict() for s in self._specs]
        by_class: dict[str, list[dict[str, Any]]] = {m.value: [] for m in MarketClass}
        for r in rows:
            by_class.setdefault(r["market_class"] or "INVALID", []).append(r)
        counts = {s: sum(1 for r in rows if r["status"] == s) for s in (STATUS_QUALIFIED, STATUS_PENDING, STATUS_UNQUALIFIED, STATUS_REJECTED)}
        core = {
            "mode": "OFFLINE_DIAGNOSTIC_ONLY",
            "dimensions": list(PROVIDER_DIMENSIONS),
            "market_classes": [m.value for m in MarketClass],
            "n_providers": len(rows),
            "status_counts": counts,
            "qualified_providers": [r["provider_id"] for r in rows if r["qualified"]],
            "by_market_class": {
                k: {
                    "n": len(v),
                    "providers": [x["provider_id"] for x in v],
                    "statuses": {x["provider_id"]: x["status"] for x in v},
                }
                for k, v in by_class.items()
            },
            "any_non_otc_settlement_treated_as_otc_binary": any(
                r["settlement_equivalent_to_otc_binary"] for r in rows if r["market_class"] != MarketClass.XGLOBAL_OTC.value
            ),
            "any_unverified_cost_reported": any(
                r["acquisition_cost_amount"] is not None and r["acquisition_cost_status"] != COST_VERIFIED for r in rows
            ),
            "rows": rows,
            "decision": "AGUARDAR",
            "guardrails": guardrails_snapshot(),
        }
        return {**core, "matrix_sha256": canonical_sha256(core)}


def default_provider_candidates() -> list[ExternalProviderSpec]:
    """Perfis de CATEGORIA declarada (provedor nao selecionado). Sem precos/condicoes comerciais."""
    common_limits = ("Capacidade declarada da categoria; nenhum provedor especifico selecionado, licenciado ou verificado.",)
    return [
        ExternalProviderSpec(
            provider_id="XGLOBAL_OTC_PUBLIC_OHLCV",
            market_class=MarketClass.XGLOBAL_OTC.value,
            provider_name="XGlobal",
            origin_id="xglobal_public_feed_/candles",
            has_verifiable_timestamps=True,
            declared_category_profile=False,
            limitations=(
                "Somente OHLCV agregado; sem bid/ask, spread, ticks ou livro.",
                "Sem documentacao oficial verificada de liquidacao, payout ou custos.",
            ),
        ),
        ExternalProviderSpec(
            provider_id="CATEGORY_SPOT_EXCHANGE_PROVIDER",
            market_class=MarketClass.SPOT.value,
            provider_name="UNSELECTED_PROVIDER",
            origin_id="DECLARED_CATEGORY_PROFILE",
            has_tick_history=True,
            has_bid_ask=True,
            has_spread=True,
            has_order_book=True,
            order_book_depth_level=DEPTH_L2,
            has_verifiable_timestamps=True,
            declared_category_profile=True,
            limitations=common_limits + (
                "Liquidacao spot da exchange nao equivale a liquidacao binaria OTC.",
                "Historico tick/L2 pode exigir licenca; custo nao cotado oficialmente.",
            ),
        ),
        ExternalProviderSpec(
            provider_id="CATEGORY_FX_ECN_PROVIDER",
            market_class=MarketClass.FX.value,
            provider_name="UNSELECTED_PROVIDER",
            origin_id="DECLARED_CATEGORY_PROFILE",
            has_tick_history=True,
            has_bid_ask=True,
            has_spread=True,
            has_order_book=False,
            order_book_depth_level=DEPTH_L1,
            has_verifiable_timestamps=True,
            declared_category_profile=True,
            limitations=common_limits + (
                "FX de balcao: liquidez fragmentada; profundidade frequentemente L1.",
                "Liquidacao FX nao equivale a liquidacao binaria OTC.",
            ),
        ),
        ExternalProviderSpec(
            provider_id="CATEGORY_FUTURES_EXCHANGE_PROVIDER",
            market_class=MarketClass.FUTURES.value,
            provider_name="UNSELECTED_PROVIDER",
            origin_id="DECLARED_CATEGORY_PROFILE",
            has_tick_history=True,
            has_bid_ask=True,
            has_spread=True,
            has_order_book=True,
            order_book_depth_level=DEPTH_L2,
            has_verifiable_timestamps=True,
            declared_category_profile=True,
            limitations=common_limits + (
                "Rollover/ajuste de series de contratos com vencimento.",
                "Liquidacao de futuros (clearing) nao equivale a liquidacao binaria OTC.",
            ),
        ),
    ]


def build_default_provider_matrix(
    extra_specs: Iterable[ExternalProviderSpec | Mapping[str, Any]] = (),
) -> ProviderQualificationMatrix:
    m = ProviderQualificationMatrix(default_provider_candidates())
    for s in extra_specs:
        m.add(s)
    return m
