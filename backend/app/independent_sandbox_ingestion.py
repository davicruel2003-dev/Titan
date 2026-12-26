"""Ciclos 127-128: Contrato de ingestao do sandbox independente de dados externos.

Sandbox completamente separado do baseline OTC congelado do TITAN:
- Rejeita leitura/escrita de holdout (2026-12-19-holdout-freeze.json),
  union_obs.json e diretorios do baseline congelado
  (HOLDOUT_ISOLATION_VIOLATION / FROZEN_BASELINE_ISOLATION_VIOLATION).
- Exige SandboxAuthorization explicita (fonte documentada, SHA-256 de proveniencia
  verificado contra o conteudo, authorized=True, synthetic_data=False,
  live_collection_enabled=False, financial_execution_connected=False).
- Bloqueia conexao com execucao financeira e dados sinteticos como evidencia.
- Seis verificacoes de integridade: duplicidade, sequencia temporal, latencia,
  gaps, integridade (NaN/Inf, preco <= 0, livro cruzado bid >= ask, SHA-256) e
  consistencia bid/ask x ticks (tick fora de [bid - tol, ask + tol] na cotacao
  causal correspondente).

Os registros de teste usados pela suite sao fixtures de contrato: servem apenas
para exercitar as verificacoes e nunca sao promovidos a evidencia experimental.
Modulo offline: sem rede, sem coleta ao vivo, sem execucao.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

from .market_source_qualification import (
    FROZEN_BASELINE_DIRS,
    HOLDOUT_PATHS,
    guardrails_snapshot,
    is_valid_sha256,
    is_verifiable_reference,
)

REAL_ORDERS: int = 0
LIVE_EXECUTION: str = "DISABLED"
LIVE_COLLECTION_ENABLED: bool = False
SYNTHETIC_DATA: str = "PROHIBITED"

STATUS_ACCEPTED = "SANDBOX_INGESTION_ACCEPTED_OFFLINE_ONLY"
STATUS_REJECTED = "SANDBOX_INGESTION_REJECTED"
STATUS_INTEGRITY_FAILED = "SANDBOX_INGESTION_INTEGRITY_FAILED"

REASON_AUTH_MISSING = "SANDBOX_AUTHORIZATION_MISSING"
REASON_NOT_AUTHORIZED = "SANDBOX_COLLECTION_NOT_AUTHORIZED"
REASON_UNDOCUMENTED = "SANDBOX_SOURCE_UNDOCUMENTED"
REASON_PROVENANCE = "SANDBOX_PROVENANCE_SHA256_MISSING_OR_MISMATCH"
REASON_SYNTHETIC = "SYNTHETIC_DATA_PROHIBITED"
REASON_LIVE = "LIVE_COLLECTION_DISABLED"
REASON_EXECUTION = "FINANCIAL_EXECUTION_CONNECTION_FORBIDDEN"
REASON_HOLDOUT = "HOLDOUT_ISOLATION_VIOLATION"
REASON_FROZEN = "FROZEN_BASELINE_ISOLATION_VIOLATION"
REASON_SANDBOX_ROOT = "PATH_OUTSIDE_SANDBOX_ROOT"

DEFAULT_SANDBOX_ROOT = "/workspace/gb94-cycles121-130/sandbox"


def _resolve(path: str | Path) -> str:
    return str(Path(path).expanduser().resolve())


def sandbox_path_violation(path: str | Path, sandbox_root: str | Path | None = None) -> str | None:
    """Classifica violacao de isolamento para um caminho (leitura ou escrita)."""
    try:
        resolved = _resolve(path)
    except (OSError, RuntimeError, ValueError):
        return REASON_FROZEN
    for p in HOLDOUT_PATHS:
        if resolved == _resolve(p):
            return REASON_HOLDOUT
    if Path(resolved).name == "union_obs.json" or Path(resolved).name == "2026-12-19-holdout-freeze.json":
        return REASON_HOLDOUT if "holdout" in Path(resolved).name else REASON_FROZEN
    for d in FROZEN_BASELINE_DIRS:
        base = _resolve(d)
        if resolved == base or resolved.startswith(base.rstrip("/") + "/"):
            return REASON_FROZEN
    if sandbox_root is not None:
        root = _resolve(sandbox_root)
        for d in FROZEN_BASELINE_DIRS:
            base = _resolve(d)
            if root == base or root.startswith(base.rstrip("/") + "/"):
                return REASON_FROZEN
        if not (resolved == root or resolved.startswith(root.rstrip("/") + "/")):
            return REASON_SANDBOX_ROOT
    return None


@dataclass(frozen=True)
class SandboxAuthorization:
    source_id: str
    documented_source: bool = False
    documentation_reference: str | None = None
    provenance_sha256: str | None = None
    authorized: bool = False
    synthetic_data: bool = False
    live_collection_enabled: bool = False
    financial_execution_connected: bool = False
    authorization_note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SandboxQuoteRecord:
    symbol: str
    timestamp_ms: int
    bid: float
    ask: float
    sequence_id: int | None = None
    received_at_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SandboxTickRecord:
    symbol: str
    timestamp_ms: int
    price: float
    size: float | None = None
    sequence_id: int | None = None
    received_at_ms: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class SandboxIngestionReport:
    status: str
    accepted: bool
    source_id: str | None
    rejection_reasons: tuple[str, ...]
    n_quotes: int
    n_ticks: int
    duplicate_count: int
    out_of_order_count: int
    max_latency_ms: int | None
    p95_latency_ms: float | None
    latency_violation_count: int
    gap_count: int
    max_gap_ms: int | None
    integrity_failures: tuple[dict[str, Any], ...]
    quote_tick_inconsistency_count: int
    content_sha256: str | None
    provenance_sha256_verified: bool
    experimental_evidence_eligible: bool
    checks: Mapping[str, Any] = field(default_factory=dict)
    decision: str = "AGUARDAR"
    real_orders: int = REAL_ORDERS
    live_execution: str = LIVE_EXECUTION
    financial_execution_connected: bool = False
    isolated_from_frozen_baseline: bool = True

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["rejection_reasons"] = list(self.rejection_reasons)
        d["integrity_failures"] = [dict(x) for x in self.integrity_failures]
        d["checks"] = dict(self.checks)
        d["guardrails"] = guardrails_snapshot()
        return d


def _finite(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v))


def _strict_int(v: Any) -> bool:
    return isinstance(v, int) and not isinstance(v, bool)


def content_sha256(quotes: Sequence[Mapping[str, Any]], ticks: Sequence[Mapping[str, Any]]) -> str:
    raw = json.dumps({"quotes": list(quotes), "ticks": list(ticks)}, sort_keys=True, separators=(",", ":"), default=str).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    s = sorted(values)
    if len(s) == 1:
        return float(s[0])
    pos = (len(s) - 1) * q
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return float(s[lo])
    return float(s[lo] + (s[hi] - s[lo]) * (pos - lo))


class IndependentSandboxIngestor:
    """Ingestor offline do sandbox independente."""

    def __init__(
        self,
        *,
        sandbox_root: str | Path = DEFAULT_SANDBOX_ROOT,
        max_latency_ms: int = 2_000,
        max_gap_ms: int = 60_000,
        price_tolerance: float = 0.0,
        max_quote_age_ms: int = 60_000,
    ) -> None:
        self.sandbox_root = str(sandbox_root)
        self.max_latency_ms = int(max_latency_ms)
        self.max_gap_ms = int(max_gap_ms)
        self.price_tolerance = float(price_tolerance)
        self.max_quote_age_ms = int(max_quote_age_ms)

    # ---------------------------------------------------------- isolamento
    def check_path(self, path: str | Path, *, within_root: bool = False) -> str | None:
        return sandbox_path_violation(path, self.sandbox_root if within_root else None)

    def read_sandbox_file(self, path: str | Path) -> bytes:
        v = self.check_path(path, within_root=True)
        if v:
            raise PermissionError(v)
        return Path(path).read_bytes()

    def write_sandbox_file(self, path: str | Path, data: bytes) -> str:
        v = self.check_path(path, within_root=True)
        if v:
            raise PermissionError(v)
        p = Path(path)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)
        return hashlib.sha256(data).hexdigest()

    def connect_financial_execution(self, *args: Any, **kwargs: Any) -> None:
        raise PermissionError(REASON_EXECUTION)

    # ---------------------------------------------------------- autorizacao
    @staticmethod
    def _authorization_reasons(auth: Any, actual_sha: str | None) -> list[str]:
        reasons: list[str] = []
        if auth is None:
            return [REASON_AUTH_MISSING]
        if isinstance(auth, Mapping):
            try:
                auth = SandboxAuthorization(**{k: v for k, v in auth.items() if k in SandboxAuthorization.__dataclass_fields__})
            except TypeError:
                return [REASON_AUTH_MISSING]
        if not isinstance(auth, SandboxAuthorization):
            return [REASON_AUTH_MISSING]
        if auth.authorized is not True:
            reasons.append(REASON_NOT_AUTHORIZED)
        if auth.documented_source is not True or not (
            is_verifiable_reference(auth.documentation_reference) or is_valid_sha256(auth.provenance_sha256)
        ):
            reasons.append(REASON_UNDOCUMENTED)
        if not is_valid_sha256(auth.provenance_sha256) or (
            actual_sha is not None and str(auth.provenance_sha256).strip().lower() != actual_sha
        ):
            reasons.append(REASON_PROVENANCE)
        if auth.synthetic_data is not False:
            reasons.append(REASON_SYNTHETIC)
        if auth.live_collection_enabled is not False:
            reasons.append(REASON_LIVE)
        if auth.financial_execution_connected is not False:
            reasons.append(REASON_EXECUTION)
        return reasons

    # ---------------------------------------------------------- ingestao
    def ingest(
        self,
        authorization: SandboxAuthorization | Mapping[str, Any] | None,
        *,
        quotes: Sequence[Mapping[str, Any]] = (),
        ticks: Sequence[Mapping[str, Any]] = (),
        source_paths: Sequence[str | Path] = (),
        declared_content_sha256: str | None = None,
    ) -> SandboxIngestionReport:
        quotes = [dict(q) if isinstance(q, Mapping) else q for q in quotes]
        ticks = [dict(t) if isinstance(t, Mapping) else t for t in ticks]
        actual_sha = content_sha256([q for q in quotes if isinstance(q, dict)], [t for t in ticks if isinstance(t, dict)])

        reasons = self._authorization_reasons(authorization, actual_sha)
        for p in source_paths:
            v = self.check_path(p)
            if v:
                reasons.append(v)
        root_v = self.check_path(self.sandbox_root)
        if root_v in (REASON_HOLDOUT, REASON_FROZEN):
            reasons.append(root_v)
        reasons = list(dict.fromkeys(reasons))

        src_id = None
        if isinstance(authorization, SandboxAuthorization):
            src_id = authorization.source_id
        elif isinstance(authorization, Mapping):
            src_id = authorization.get("source_id")

        if reasons:
            return SandboxIngestionReport(
                status=STATUS_REJECTED,
                accepted=False,
                source_id=src_id,
                rejection_reasons=tuple(reasons),
                n_quotes=len(quotes),
                n_ticks=len(ticks),
                duplicate_count=0,
                out_of_order_count=0,
                max_latency_ms=None,
                p95_latency_ms=None,
                latency_violation_count=0,
                gap_count=0,
                max_gap_ms=None,
                integrity_failures=(),
                quote_tick_inconsistency_count=0,
                content_sha256=actual_sha,
                provenance_sha256_verified=False,
                experimental_evidence_eligible=False,
                checks={"authorization_passed": False},
            )

        integrity: list[dict[str, Any]] = []
        if declared_content_sha256 is not None and (
            not is_valid_sha256(declared_content_sha256) or declared_content_sha256.strip().lower() != actual_sha
        ):
            integrity.append({"kind": "quotes+ticks", "index": None, "reason": "INVALID_OR_MISMATCHED_CONTENT_SHA256"})

        dup = 0
        ooo = 0
        gaps = 0
        max_gap: int | None = None
        latencies: list[int] = []
        lat_viol = 0

        def scan(records: Sequence[Any], kind: str) -> None:
            nonlocal dup, ooo, gaps, max_gap, lat_viol
            seen_keys: set[tuple[Any, ...]] = set()
            seen_full: set[str] = set()
            prev_ts: dict[str, int] = {}
            for i, r in enumerate(records):
                if not isinstance(r, Mapping):
                    integrity.append({"kind": kind, "index": i, "reason": "INVALID_RECORD"})
                    continue
                sym = r.get("symbol")
                ts = r.get("timestamp_ms")
                seq = r.get("sequence_id")
                if not isinstance(sym, str) or not sym.strip():
                    integrity.append({"kind": kind, "index": i, "reason": "INVALID_SYMBOL"})
                if not _strict_int(ts) or ts < 0:
                    integrity.append({"kind": kind, "index": i, "reason": "INVALID_TIMESTAMP"})
                    ts = None
                if kind == "quote":
                    bid, ask = r.get("bid"), r.get("ask")
                    for name, v in (("bid", bid), ("ask", ask)):
                        if not _finite(v):
                            integrity.append({"kind": kind, "index": i, "reason": "NON_FINITE_" + name.upper()})
                        elif float(v) <= 0:
                            integrity.append({"kind": kind, "index": i, "reason": "NON_POSITIVE_" + name.upper()})
                    if _finite(bid) and _finite(ask) and float(bid) >= float(ask):
                        integrity.append({"kind": kind, "index": i, "reason": "CROSSED_OR_LOCKED_BOOK"})
                else:
                    price = r.get("price")
                    if not _finite(price):
                        integrity.append({"kind": kind, "index": i, "reason": "NON_FINITE_PRICE"})
                    elif float(price) <= 0:
                        integrity.append({"kind": kind, "index": i, "reason": "NON_POSITIVE_PRICE"})
                full = json.dumps(dict(r), sort_keys=True, default=str)
                key = (ts, seq, sym)
                if full in seen_full or (seq is not None and key in seen_keys):
                    dup += 1
                seen_full.add(full)
                seen_keys.add(key)
                if ts is not None and isinstance(sym, str):
                    k = kind + "|" + sym
                    if k in prev_ts:
                        if ts < prev_ts[k]:
                            ooo += 1
                        else:
                            g = ts - prev_ts[k]
                            if g > self.max_gap_ms:
                                gaps += 1
                            max_gap = g if max_gap is None else max(max_gap, g)
                    prev_ts[k] = max(ts, prev_ts.get(k, ts))
                rcv = r.get("received_at_ms")
                if rcv is not None:
                    if not _strict_int(rcv) or ts is None:
                        integrity.append({"kind": kind, "index": i, "reason": "INVALID_RECEIVED_AT"})
                    else:
                        lat = rcv - ts
                        latencies.append(lat)
                        if lat > self.max_latency_ms or lat < 0:
                            lat_viol += 1

        scan(quotes, "quote")
        scan(ticks, "tick")

        # Consistencia bid/ask x ticks: cotacao causal (ultima cotacao com ts <= ts do tick).
        inconsistent = 0
        by_sym: dict[str, list[tuple[int, float, float]]] = {}
        for q in quotes:
            if isinstance(q, Mapping) and _strict_int(q.get("timestamp_ms")) and _finite(q.get("bid")) and _finite(q.get("ask")):
                by_sym.setdefault(str(q.get("symbol")), []).append((int(q["timestamp_ms"]), float(q["bid"]), float(q["ask"])))
        for s in by_sym:
            by_sym[s].sort(key=lambda x: x[0])
        for t in ticks:
            if not isinstance(t, Mapping) or not _strict_int(t.get("timestamp_ms")) or not _finite(t.get("price")):
                continue
            qs = by_sym.get(str(t.get("symbol")), [])
            tts = int(t["timestamp_ms"])
            causal = None
            for q in qs:
                if q[0] <= tts:
                    causal = q
                else:
                    break
            if causal is None or tts - causal[0] > self.max_quote_age_ms:
                inconsistent += 1
                continue
            price = float(t["price"])
            if price < causal[1] - self.price_tolerance or price > causal[2] + self.price_tolerance:
                inconsistent += 1

        failed = bool(integrity) or dup > 0 or ooo > 0 or gaps > 0 or lat_viol > 0 or inconsistent > 0
        checks = {
            "authorization_passed": True,
            "duplicates_ok": dup == 0,
            "temporal_sequence_ok": ooo == 0,
            "latency_ok": lat_viol == 0,
            "gaps_ok": gaps == 0,
            "integrity_ok": not integrity,
            "quote_tick_consistency_ok": inconsistent == 0,
        }
        return SandboxIngestionReport(
            status=STATUS_INTEGRITY_FAILED if failed else STATUS_ACCEPTED,
            accepted=not failed,
            source_id=src_id,
            rejection_reasons=tuple(
                name
                for ok, name in (
                    (dup == 0, "DUPLICATES_DETECTED"),
                    (ooo == 0, "OUT_OF_ORDER_TIMESTAMPS"),
                    (lat_viol == 0, "LATENCY_THRESHOLD_VIOLATION"),
                    (gaps == 0, "GAPS_DETECTED"),
                    (not integrity, "INTEGRITY_FAILURE"),
                    (inconsistent == 0, "QUOTE_TICK_INCONSISTENCY"),
                )
                if not ok
            ),
            n_quotes=len(quotes),
            n_ticks=len(ticks),
            duplicate_count=dup,
            out_of_order_count=ooo,
            max_latency_ms=max(latencies) if latencies else None,
            p95_latency_ms=_percentile([float(x) for x in latencies], 0.95),
            latency_violation_count=lat_viol,
            gap_count=gaps,
            max_gap_ms=max_gap,
            integrity_failures=tuple(integrity),
            quote_tick_inconsistency_count=inconsistent,
            content_sha256=actual_sha,
            provenance_sha256_verified=True,
            experimental_evidence_eligible=False,
            checks=checks,
        )
