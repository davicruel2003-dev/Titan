"""Ciclos 121-123: Qualificacao de fontes reais de dados de mercado.

Matriz comparativa de qualificacao de fontes, independente da XGlobal, com os 7
requisitos obrigatorios:

  1. Bid e ask reais                         (has_real_bid_ask)
  2. Spread observavel                       (has_observable_spread)
  3. Timestamps verificaveis                 (has_verifiable_timestamps)
  4. Historico de ticks                      (has_tick_history)
  5. Profundidade de mercado, quando houver  (has_market_depth / depth_level L2|L1|NONE)
  6. Identificacao explicita da origem       (origin_id, venue_type, provider_name)
  7. Regras de liquidacao documentadas       (has_documented_settlement_rules,
                                              documentation_verified,
                                              documentation_sha256 / referencia verificavel)

Uma fonte so recebe QUALIFIED_FOR_OFFLINE_RESEARCH quando TODOS os requisitos
estruturais obrigatorios estao presentes E a documentacao e verificavel
(documentation_verified=True + SHA-256 valido ou referencia oficial verificavel).
Caso contrario o status e UNQUALIFIED (falta requisito estrutural) ou
PENDING_VERIFICATION (estrutura declarada, mas documentacao nao verificada),
sempre com a lista exata de motivos.

Os perfis de categorias externas definidos aqui sao DESCRITORES DE CAPACIDADE
DECLARADA (o que a categoria tipicamente oferece), nao fontes verificadas: sem
documentacao verificavel anexada eles permanecem PENDING_VERIFICATION.
Nenhuma URL, documento ou SHA-256 e inventado por este modulo.

Travas: REAL_ORDERS=0, LIVE_EXECUTION=DISABLED, LIVE_COLLECTION_ENABLED=False,
LIVE_BROKER_CONNECTION_ENABLED=False, SYNTHETIC_DATA=PROHIBITED,
MARTINGALE=1.0x_HARD_BLOCKED, HOLDOUT=FROZEN_AND_UNTOUCHED.
Modulo estritamente offline: nao faz rede, nao coleta ao vivo, nao executa ordens.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field, replace
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence
from urllib.parse import urlparse

REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
LIVE_BROKER_CONNECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"
MARTINGALE: str = "1.0x_HARD_BLOCKED"
HOLDOUT_STATUS: str = "FROZEN_AND_UNTOUCHED"
QUALIFICATION_MODE: str = "OFFLINE_DIAGNOSTIC_ONLY"

STATUS_QUALIFIED = "QUALIFIED_FOR_OFFLINE_RESEARCH"
STATUS_PENDING = "PENDING_VERIFICATION"
STATUS_UNQUALIFIED = "UNQUALIFIED"

DEPTH_L2 = "L2"
DEPTH_L1 = "L1"
DEPTH_NONE = "NONE"
DEPTH_LEVELS = (DEPTH_L2, DEPTH_L1, DEPTH_NONE)

REASON_BID_ASK = "REAL_BID_ASK_MISSING"
REASON_SPREAD = "OBSERVABLE_SPREAD_MISSING"
REASON_TIMESTAMPS = "VERIFIABLE_TIMESTAMPS_MISSING"
REASON_TICKS = "TICK_HISTORY_MISSING"
REASON_DEPTH_UNDECLARED = "MARKET_DEPTH_LEVEL_NOT_DECLARED"
REASON_ORIGIN = "DATA_ORIGIN_IDENTIFICATION_INCOMPLETE"
REASON_SETTLEMENT_RULES = "DOCUMENTED_SETTLEMENT_RULES_MISSING"
REASON_DOC_NOT_VERIFIED = "DOCUMENTATION_NOT_VERIFIED"
REASON_DOC_INTEGRITY = "DOCUMENTATION_SHA256_OR_VERIFIABLE_REFERENCE_MISSING"
REASON_DOC_PLACEHOLDER = "DOCUMENTATION_REFERENCE_PLACEHOLDER_OR_UNVERIFIABLE"
REASON_SYNTHETIC = "SYNTHETIC_DATA_PROHIBITED"
REASON_UNAUTHORIZED = "SOURCE_NOT_AUTHORIZED_OR_UNDOCUMENTED"
REASON_LIVE_COLLECTION = "LIVE_COLLECTION_DISABLED_OFFLINE_FILES_ONLY"
REASON_EXECUTION = "FINANCIAL_EXECUTION_CONNECTION_FORBIDDEN"

REQUIREMENT_IDS: tuple[str, ...] = (
    "R1_REAL_BID_ASK",
    "R2_OBSERVABLE_SPREAD",
    "R3_VERIFIABLE_TIMESTAMPS",
    "R4_TICK_HISTORY",
    "R5_MARKET_DEPTH_TRACKED",
    "R6_DATA_ORIGIN_IDENTIFIED",
    "R7_DOCUMENTED_VERIFIABLE_SETTLEMENT_RULES",
)

_SHA256_HEX = set("0123456789abcdef")
_PLACEHOLDER_HOSTS = frozenset({"localhost", "example.com", "example.org", "example.net", "127.0.0.1", "0.0.0.0"})
_PLACEHOLDER_TLDS = (".invalid", ".test", ".example", ".localhost", ".local")
_PLACEHOLDER_TOKENS = ("placeholder", "todo", "tbd", "changeme", "your-", "<", ">", "xxx", "lorem", "dummy", "mock", "fake", "synthetic")

HOLDOUT_PATHS: tuple[str, ...] = ("/workspace/titan-archive/studies/2026-12-19-holdout-freeze.json",)
FROZEN_BASELINE_DIRS: tuple[str, ...] = ("/workspace/titan-archive", "/workspace/gb70-audit")


def guardrails_snapshot() -> dict[str, Any]:
    return {
        "REAL_ORDERS": REAL_ORDERS,
        "LIVE_EXECUTION": LIVE_EXECUTION,
        "HOLDOUT": HOLDOUT_STATUS,
        "LIVE_COLLECTION_ENABLED": LIVE_COLLECTION_ENABLED,
        "LIVE_BROKER_CONNECTION_ENABLED": LIVE_BROKER_CONNECTION_ENABLED,
        "SYNTHETIC_DATA": SYNTHETIC_DATA,
        "MARTINGALE": MARTINGALE,
    }


def canonical_sha256(payload: Any) -> str:
    raw = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def is_valid_sha256(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    v = value.strip().lower()
    return len(v) == 64 and all(c in _SHA256_HEX for c in v)


def is_verifiable_reference(reference: Any) -> bool:
    """Referencia oficial verificavel = URL HTTPS com host real e sem tokens placeholder."""
    if not isinstance(reference, str) or not reference.strip():
        return False
    ref = reference.strip()
    lowered = ref.lower()
    try:
        parsed = urlparse(ref)
    except ValueError:
        return False
    host = (parsed.hostname or "").lower()
    if parsed.scheme.lower() != "https" or not host or "." not in host:
        return False
    if host in _PLACEHOLDER_HOSTS or any(host.endswith(t) for t in _PLACEHOLDER_TLDS):
        return False
    if any(tok in lowered for tok in _PLACEHOLDER_TOKENS):
        return False
    return True


def _resolve(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


def protected_path_violation(path: str | Path) -> str | None:
    """Retorna o motivo se o caminho aponta para holdout/baseline congelado."""
    try:
        resolved = _resolve(path)
    except (OSError, RuntimeError, ValueError):
        return "FROZEN_BASELINE_ISOLATION_VIOLATION"
    for p in HOLDOUT_PATHS:
        if resolved == _resolve(p):
            return "HOLDOUT_ISOLATION_VIOLATION"
    for d in FROZEN_BASELINE_DIRS:
        base = _resolve(d)
        if resolved == base or resolved.startswith(base.rstrip("/") + "/"):
            return "FROZEN_BASELINE_ISOLATION_VIOLATION"
    return None


# =====================================================================
# SCHEMA
# =====================================================================


@dataclass(frozen=True)
class MarketDataSourceSpec:
    """Descricao declarativa de uma fonte candidata (capacidades + documentacao)."""

    source_id: str
    category: str
    origin_id: str | None = None
    venue_type: str | None = None
    provider_name: str | None = None
    has_real_bid_ask: bool = False
    has_observable_spread: bool = False
    has_verifiable_timestamps: bool = False
    has_tick_history: bool = False
    has_market_depth: bool = False
    depth_level: str | None = None  # "L2" | "L1" | "NONE"
    has_documented_settlement_rules: bool = False
    documentation_verified: bool = False
    documentation_sha256: str | None = None
    documentation_reference: str | None = None
    synthetic_data: bool = False
    authorized: bool = False
    declared_capability_profile: bool = False
    limitations: tuple[str, ...] = field(default_factory=tuple)
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "MarketDataSourceSpec":
        kwargs = {k: v for k, v in data.items() if k in cls.__dataclass_fields__}
        for key in ("limitations", "notes"):
            if key in kwargs and kwargs[key] is not None:
                kwargs[key] = tuple(kwargs[key])
        return cls(**kwargs)


@dataclass(frozen=True)
class SourceQualificationResult:
    source_id: str
    category: str
    status: str
    qualified: bool
    requirements: Mapping[str, bool]
    missing_reasons: tuple[str, ...]
    depth_level: str
    depth_note: str
    documentation_verifiable: bool
    declared_capability_profile: bool
    limitations: tuple[str, ...]
    decision: str = "AGUARDAR"
    offline_research_only: bool = True
    live_execution_authorized: bool = False
    real_orders: int = REAL_ORDERS

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["missing_reasons"] = list(self.missing_reasons)
        d["limitations"] = list(self.limitations)
        d["requirements"] = dict(self.requirements)
        return d


def _nonempty(v: Any) -> bool:
    return isinstance(v, str) and bool(v.strip())


def qualify_market_data_source(spec: MarketDataSourceSpec | Mapping[str, Any]) -> SourceQualificationResult:
    """Qualifica uma fonte de forma deterministica e fail-closed."""
    if isinstance(spec, Mapping):
        spec = MarketDataSourceSpec.from_mapping(spec)
    if not isinstance(spec, MarketDataSourceSpec):
        raise TypeError("spec must be MarketDataSourceSpec or mapping")

    reasons: list[str] = []
    r1 = spec.has_real_bid_ask is True
    r2 = spec.has_observable_spread is True and r1
    r3 = spec.has_verifiable_timestamps is True
    r4 = spec.has_tick_history is True
    depth_level = spec.depth_level if spec.depth_level in DEPTH_LEVELS else "UNDECLARED"
    r5 = depth_level in DEPTH_LEVELS
    r6 = _nonempty(spec.origin_id) and _nonempty(spec.venue_type) and _nonempty(spec.provider_name)
    settlement_declared = spec.has_documented_settlement_rules is True

    sha_ok = is_valid_sha256(spec.documentation_sha256)
    ref_present = _nonempty(spec.documentation_reference)
    ref_ok = is_verifiable_reference(spec.documentation_reference)
    integrity_ok = sha_ok or ref_ok
    doc_verifiable = spec.documentation_verified is True and integrity_ok
    r7 = settlement_declared and doc_verifiable

    if not r1:
        reasons.append(REASON_BID_ASK)
    if not r2:
        reasons.append(REASON_SPREAD)
    if not r3:
        reasons.append(REASON_TIMESTAMPS)
    if not r4:
        reasons.append(REASON_TICKS)
    if not r5:
        reasons.append(REASON_DEPTH_UNDECLARED)
    if not r6:
        reasons.append(REASON_ORIGIN)
    if not settlement_declared:
        reasons.append(REASON_SETTLEMENT_RULES)
    if spec.documentation_verified is not True:
        reasons.append(REASON_DOC_NOT_VERIFIED)
    if not integrity_ok:
        reasons.append(REASON_DOC_INTEGRITY)
    if ref_present and not ref_ok and not sha_ok:
        reasons.append(REASON_DOC_PLACEHOLDER)
    synthetic = spec.synthetic_data is not False
    if synthetic:
        reasons.append(REASON_SYNTHETIC)

    structural_ok = r1 and r2 and r3 and r4 and r5 and r6 and settlement_declared
    if structural_ok and doc_verifiable and not synthetic:
        status = STATUS_QUALIFIED
    elif structural_ok and not synthetic:
        status = STATUS_PENDING
    else:
        status = STATUS_UNQUALIFIED

    depth_note = {
        DEPTH_L2: "L2_DEPTH_DECLARED_AVAILABLE",
        DEPTH_L1: "LIMITED_TO_L1_TOP_OF_BOOK",
        DEPTH_NONE: "NO_MARKET_DEPTH_DECLARED_NONE",
    }.get(depth_level, "DEPTH_LEVEL_UNDECLARED")

    return SourceQualificationResult(
        source_id=str(spec.source_id),
        category=str(spec.category),
        status=status,
        qualified=status == STATUS_QUALIFIED,
        requirements={
            "R1_REAL_BID_ASK": r1,
            "R2_OBSERVABLE_SPREAD": r2,
            "R3_VERIFIABLE_TIMESTAMPS": r3,
            "R4_TICK_HISTORY": r4,
            "R5_MARKET_DEPTH_TRACKED": r5,
            "R6_DATA_ORIGIN_IDENTIFIED": r6,
            "R7_DOCUMENTED_VERIFIABLE_SETTLEMENT_RULES": r7,
        },
        missing_reasons=tuple(dict.fromkeys(reasons)),
        depth_level=depth_level,
        depth_note=depth_note,
        documentation_verifiable=doc_verifiable,
        declared_capability_profile=bool(spec.declared_capability_profile),
        limitations=tuple(spec.limitations),
    )


class MarketSourceQualificationMatrix:
    """Matriz comparativa de fontes candidatas."""

    def __init__(self, specs: Iterable[MarketDataSourceSpec | Mapping[str, Any]] = ()) -> None:
        self._specs: list[MarketDataSourceSpec] = []
        for s in specs:
            self.add(s)

    def add(self, spec: MarketDataSourceSpec | Mapping[str, Any]) -> None:
        if isinstance(spec, Mapping):
            spec = MarketDataSourceSpec.from_mapping(spec)
        if not isinstance(spec, MarketDataSourceSpec):
            raise TypeError("spec must be MarketDataSourceSpec or mapping")
        self._specs.append(spec)

    @property
    def specs(self) -> tuple[MarketDataSourceSpec, ...]:
        return tuple(self._specs)

    def evaluate(self) -> dict[str, Any]:
        rows = [qualify_market_data_source(s).to_dict() for s in self._specs]
        counts = {STATUS_QUALIFIED: 0, STATUS_PENDING: 0, STATUS_UNQUALIFIED: 0}
        for r in rows:
            counts[r["status"]] = counts.get(r["status"], 0) + 1
        core = {
            "mode": QUALIFICATION_MODE,
            "requirements": list(REQUIREMENT_IDS),
            "n_sources": len(rows),
            "status_counts": counts,
            "qualified_sources": [r["source_id"] for r in rows if r["qualified"]],
            "any_unverified_source_approved": any(r["qualified"] and not r["documentation_verifiable"] for r in rows),
            "rows": rows,
            "decision": "AGUARDAR",
            "guardrails": guardrails_snapshot(),
        }
        return {**core, "matrix_sha256": canonical_sha256(core)}


# =====================================================================
# ADAPTADORES INDEPENDENTES DA XGLOBAL
# =====================================================================


class SourceAccessRejected(RuntimeError):
    """Acesso rejeitado (fonte nao autorizada/nao documentada, coleta ao vivo ou caminho protegido)."""


class IndependentMarketSourceAdapter(ABC):
    """Interface de adaptador de fonte de mercado independente da XGlobal.

    Contrato:
    - Somente leitura OFFLINE de arquivos locais exportados/autorizados.
    - LIVE_COLLECTION_ENABLED=False, REAL_ORDERS=0, LIVE_EXECUTION=DISABLED.
    - Rejeita fontes nao autorizadas ou sem documentacao.
    - Nunca le holdout/baseline congelado.
    """

    live_collection_enabled: bool = False
    live_broker_connection_enabled: bool = False
    real_orders: int = 0
    live_execution: str = "DISABLED"

    def __init__(self, spec: MarketDataSourceSpec) -> None:
        self.spec = spec

    @property
    @abstractmethod
    def adapter_id(self) -> str: ...

    @property
    @abstractmethod
    def record_kind(self) -> str: ...

    @abstractmethod
    def normalize_record(self, raw: Mapping[str, Any]) -> dict[str, Any]: ...

    def describe(self) -> dict[str, Any]:
        q = qualify_market_data_source(self.spec).to_dict()
        return {
            "adapter_id": self.adapter_id,
            "record_kind": self.record_kind,
            "source": self.spec.to_dict(),
            "qualification": q,
            "offline_file_only": True,
            "live_collection_enabled": LIVE_COLLECTION_ENABLED,
            "real_orders": REAL_ORDERS,
            "live_execution": LIVE_EXECUTION,
            "limitations": list(self.spec.limitations),
        }

    def connect_live(self, *args: Any, **kwargs: Any) -> None:
        raise SourceAccessRejected(REASON_LIVE_COLLECTION)

    def connect_execution(self, *args: Any, **kwargs: Any) -> None:
        raise SourceAccessRejected(REASON_EXECUTION)

    def _authorize_read(self, path: str | Path) -> None:
        violation = protected_path_violation(path)
        if violation:
            raise SourceAccessRejected(violation)
        if self.spec.synthetic_data is not False:
            raise SourceAccessRejected(REASON_SYNTHETIC)
        documented = _nonempty(self.spec.documentation_reference) or is_valid_sha256(self.spec.documentation_sha256)
        if self.spec.authorized is not True or not documented:
            raise SourceAccessRejected(REASON_UNAUTHORIZED)

    def load_offline_file(self, path: str | Path) -> dict[str, Any]:
        """Le um arquivo JSON local (lista de registros) e normaliza; nunca acessa rede."""
        self._authorize_read(path)
        p = Path(path)
        raw_bytes = p.read_bytes()
        payload = json.loads(raw_bytes.decode("utf-8"))
        if isinstance(payload, Mapping):
            payload = payload.get("records", [])
        if not isinstance(payload, list):
            raise ValueError("INVALID_FILE_FORMAT_EXPECTED_LIST")
        records: list[dict[str, Any]] = []
        rejected: list[dict[str, Any]] = []
        for i, raw in enumerate(payload):
            try:
                if not isinstance(raw, Mapping):
                    raise ValueError("INVALID_RECORD")
                records.append(self.normalize_record(raw))
            except (ValueError, TypeError, KeyError, IndexError) as exc:
                rejected.append({"index": i, "reason": str(exc)})
        return {
            "adapter_id": self.adapter_id,
            "path": str(p),
            "file_sha256": hashlib.sha256(raw_bytes).hexdigest(),
            "submitted": len(payload),
            "accepted": len(records),
            "rejected": rejected,
            "records": records,
            "qualification": qualify_market_data_source(self.spec).to_dict(),
            "experimental_evidence": False,
            "note": "Leitura offline; elegibilidade como evidencia depende de qualificacao e proveniencia verificadas.",
        }


def _num(v: Any, name: str) -> float:
    if isinstance(v, bool) or v is None:
        raise ValueError("INVALID_" + name.upper())
    try:
        f = float(v)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("INVALID_" + name.upper()) from None
    if not math.isfinite(f):
        raise ValueError("NON_FINITE_" + name.upper())
    return f


def _int(v: Any, name: str) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or v < 0:
        raise ValueError("INVALID_" + name.upper())
    return v


def _sym(raw: Mapping[str, Any]) -> str:
    s = raw.get("symbol")
    if not isinstance(s, str) or not s.strip():
        raise ValueError("INVALID_SYMBOL")
    return s.strip()


def _quote_core(raw: Mapping[str, Any]) -> dict[str, Any]:
    bid = _num(raw.get("bid"), "bid")
    ask = _num(raw.get("ask"), "ask")
    if bid <= 0 or ask <= 0:
        raise ValueError("NON_POSITIVE_PRICE")
    if bid >= ask:
        raise ValueError("CROSSED_OR_LOCKED_BOOK")
    ts = _int(raw.get("timestamp_ms", raw.get("event_time_ms")), "timestamp_ms")
    out: dict[str, Any] = {
        "symbol": _sym(raw),
        "timestamp_ms": ts,
        "bid": bid,
        "ask": ask,
        "spread": ask - bid,
        "sequence_id": raw.get("sequence_id", raw.get("sequence")),
    }
    if raw.get("received_at_ms") is not None:
        out["received_at_ms"] = _int(raw.get("received_at_ms"), "received_at_ms")
    return out


class GenericL1L2QuoteFeedAdapter(IndependentMarketSourceAdapter):
    """Feed generico de cotacoes L1 (topo) com L2 opcional, lido de arquivo offline."""

    @property
    def adapter_id(self) -> str:
        return "GENERIC_L1_L2_QUOTE_FEED_FILE_ADAPTER"

    @property
    def record_kind(self) -> str:
        return "QUOTE_L1_OPTIONAL_L2"

    def normalize_record(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        out = _quote_core(raw)
        bids = raw.get("bids")
        asks = raw.get("asks")
        if bids is not None or asks is not None:
            if not isinstance(bids, Sequence) or not isinstance(asks, Sequence) or isinstance(bids, (str, bytes)):
                raise ValueError("INVALID_DEPTH_LEVELS")
            out["bids"] = [[_num(l[0], "bid_level_price"), _num(l[1], "bid_level_size")] for l in bids]
            out["asks"] = [[_num(l[0], "ask_level_price"), _num(l[1], "ask_level_size")] for l in asks]
            out["depth_level"] = DEPTH_L2
        else:
            out["depth_level"] = DEPTH_L1
        return out


class ExchangeSpotOrderBookFileAdapter(IndependentMarketSourceAdapter):
    """Snapshots/deltas de livro L2 de exchange spot, lidos de arquivo offline."""

    @property
    def adapter_id(self) -> str:
        return "EXCHANGE_SPOT_ORDER_BOOK_FILE_ADAPTER"

    @property
    def record_kind(self) -> str:
        return "ORDER_BOOK_L2"

    def normalize_record(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        bids = raw.get("bids")
        asks = raw.get("asks")
        if (
            not isinstance(bids, Sequence)
            or not isinstance(asks, Sequence)
            or isinstance(bids, (str, bytes))
            or isinstance(asks, (str, bytes))
            or not bids
            or not asks
        ):
            raise ValueError("MISSING_L2_LEVELS")
        b = sorted(([_num(l[0], "bid_price"), _num(l[1], "bid_size")] for l in bids), key=lambda x: -x[0])
        a = sorted(([_num(l[0], "ask_price"), _num(l[1], "ask_size")] for l in asks), key=lambda x: x[0])
        if any(p <= 0 or s < 0 for p, s in b + a):
            raise ValueError("NON_POSITIVE_PRICE_OR_NEGATIVE_SIZE")
        merged = dict(raw)
        merged["bid"] = b[0][0]
        merged["ask"] = a[0][0]
        out = _quote_core(merged)
        out["bids"] = b
        out["asks"] = a
        out["depth_level"] = DEPTH_L2
        out["bid_depth_size"] = sum(s for _, s in b)
        out["ask_depth_size"] = sum(s for _, s in a)
        return out


class ForexEcnTickFileAdapter(IndependentMarketSourceAdapter):
    """Ticks bid/ask de ECN FX (tipicamente L1), lidos de arquivo offline."""

    @property
    def adapter_id(self) -> str:
        return "FOREX_ECN_TICK_FILE_ADAPTER"

    @property
    def record_kind(self) -> str:
        return "FX_BID_ASK_TICK"

    def normalize_record(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        out = _quote_core(raw)
        out["depth_level"] = DEPTH_L2 if raw.get("bids") and raw.get("asks") else DEPTH_L1
        if raw.get("bid_volume") is not None:
            out["bid_volume"] = _num(raw.get("bid_volume"), "bid_volume")
        if raw.get("ask_volume") is not None:
            out["ask_volume"] = _num(raw.get("ask_volume"), "ask_volume")
        return out


class XGlobalOtcPublicOhlcvSource(IndependentMarketSourceAdapter):
    """Descritor diagnostico read-only do OHLCV OTC publico da XGlobal.

    Nao carrega dados: apenas documenta por que a fonte falha na qualificacao
    (sem bid/ask, sem spread, sem historico de ticks, sem profundidade, sem
    documentacao oficial de liquidacao).
    """

    @property
    def adapter_id(self) -> str:
        return "XGLOBAL_OTC_PUBLIC_OHLCV_DIAGNOSTIC_DESCRIPTOR"

    @property
    def record_kind(self) -> str:
        return "OHLCV_CANDLE_NO_MICROSTRUCTURE"

    def normalize_record(self, raw: Mapping[str, Any]) -> dict[str, Any]:
        raise SourceAccessRejected("XGLOBAL_OTC_OHLCV_NOT_A_MICROSTRUCTURE_SOURCE")

    def load_offline_file(self, path: str | Path) -> dict[str, Any]:
        raise SourceAccessRejected("XGLOBAL_OTC_OHLCV_NOT_A_MICROSTRUCTURE_SOURCE")


# =====================================================================
# PERFIS DE CATEGORIAS CANDIDATAS (CAPACIDADE DECLARADA, NAO VERIFICADA)
# =====================================================================


def xglobal_otc_public_ohlcv_spec() -> MarketDataSourceSpec:
    return MarketDataSourceSpec(
        source_id="XGLOBAL_OTC_PUBLIC_OHLCV",
        category="BROKER_OTC_PUBLIC_OHLCV",
        origin_id="xglobal_public_feed_/candles",
        venue_type="BROKER_OTC_PROPRIETARY",
        provider_name="XGlobal",
        has_real_bid_ask=False,
        has_observable_spread=False,
        has_verifiable_timestamps=True,
        has_tick_history=False,
        has_market_depth=False,
        depth_level=DEPTH_NONE,
        has_documented_settlement_rules=False,
        documentation_verified=False,
        documentation_sha256=None,
        documentation_reference=None,
        authorized=False,
        limitations=(
            "Somente candles OHLC(V) agregados; nao ha bid/ask nem spread observavel.",
            "Sem historico de ticks, sem profundidade de mercado.",
            "Sem endpoint oficial documentado de recibos/historico de operacoes nem timestamp oficial de liquidacao.",
            "Precos OTC proprietarios: formacao de preco nao auditavel contra mercado externo.",
            "Payout efetivo e custos nao documentados (80% e hipotese, nao verificacao).",
        ),
    )


def candidate_category_profiles() -> list[MarketDataSourceSpec]:
    """Perfis de capacidade DECLARADA por categoria. Nenhum possui documentacao verificada anexada."""
    return [
        xglobal_otc_public_ohlcv_spec(),
        MarketDataSourceSpec(
            source_id="CATEGORY_REGULATED_EXCHANGE_SPOT_L2",
            category="REGULATED_OR_EXCHANGE_SPOT_L2_FEED",
            origin_id="DECLARED_CATEGORY_PROFILE",
            venue_type="EXCHANGE_SPOT",
            provider_name="UNSELECTED_PROVIDER",
            has_real_bid_ask=True,
            has_observable_spread=True,
            has_verifiable_timestamps=True,
            has_tick_history=True,
            has_market_depth=True,
            depth_level=DEPTH_L2,
            has_documented_settlement_rules=True,
            documentation_verified=False,
            declared_capability_profile=True,
            limitations=(
                "Capacidade declarada da categoria; nenhum provedor especifico foi verificado ou licenciado.",
                "Instrumento spot nao e contrato binario OTC: regras de liquidacao da exchange nao equivalem a liquidacao de opcao binaria da XGlobal.",
                "Historico L2/tick pode exigir licenca paga e armazenamento significativo.",
                "Nao comprova preco de execucao nem payout da corretora OTC.",
            ),
        ),
        MarketDataSourceSpec(
            source_id="CATEGORY_FOREX_ECN_TICK_L1_L2",
            category="FOREX_ECN_L1_L2_TICK_FEED",
            origin_id="DECLARED_CATEGORY_PROFILE",
            venue_type="FX_ECN_OTC_INTERBANK",
            provider_name="UNSELECTED_PROVIDER",
            has_real_bid_ask=True,
            has_observable_spread=True,
            has_verifiable_timestamps=True,
            has_tick_history=True,
            has_market_depth=False,
            depth_level=DEPTH_L1,
            has_documented_settlement_rules=True,
            documentation_verified=False,
            declared_capability_profile=True,
            limitations=(
                "Capacidade declarada da categoria; nenhum provedor especifico foi verificado.",
                "FX de balcao: liquidez fragmentada; profundidade frequentemente limitada a L1 por provedor.",
                "Pares OTC da XGlobal incluem cripto/acoes de corretora sem equivalente FX direto.",
                "Timestamps dependem do relogio do agregador; exige verificacao de latencia e fuso.",
            ),
        ),
        MarketDataSourceSpec(
            source_id="CATEGORY_FUTURES_EXCHANGE_FEED",
            category="FUTURES_EXCHANGE_L2_FEED",
            origin_id="DECLARED_CATEGORY_PROFILE",
            venue_type="EXCHANGE_FUTURES",
            provider_name="UNSELECTED_PROVIDER",
            has_real_bid_ask=True,
            has_observable_spread=True,
            has_verifiable_timestamps=True,
            has_tick_history=True,
            has_market_depth=True,
            depth_level=DEPTH_L2,
            has_documented_settlement_rules=True,
            documentation_verified=False,
            declared_capability_profile=True,
            limitations=(
                "Capacidade declarada da categoria; nenhum provedor especifico foi verificado ou licenciado.",
                "Contratos com vencimento: rollover e ajustes de serie introduzem descontinuidades.",
                "Liquidacao de futuros (clearing) nao equivale a liquidacao de opcao binaria OTC.",
                "Dados historicos tick/L2 geralmente licenciados e pagos.",
            ),
        ),
    ]


def build_default_qualification_matrix(
    extra_specs: Iterable[MarketDataSourceSpec | Mapping[str, Any]] = (),
) -> MarketSourceQualificationMatrix:
    m = MarketSourceQualificationMatrix(candidate_category_profiles())
    for s in extra_specs:
        m.add(s)
    return m


def with_documentation(spec: MarketDataSourceSpec, **changes: Any) -> MarketDataSourceSpec:
    """Copia imutavel de um spec com campos alterados (uso offline)."""
    return replace(spec, **changes)
