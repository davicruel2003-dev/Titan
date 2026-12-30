"""Ponte privada e SOMENTE LEITURA para o script Tampermonkey do TITAN VISION AI.

Todas as rotas /api/bridge/* ficam atras do PasswordGate global (HTTP Basic) ja
instalado em app.main; nenhuma rota e publica e nenhum CORS curinga e adicionado.

- Perfis: apenas JSON declarativo de seletores (schema titan.selector_profile.v1),
  validado por allowlist estrita; codigo, handlers, live_execution, real_orders,
  auto_click ou martingale > 1.0 sao rejeitados.
- Comandos: somente AGUARDAR, SIGNAL_PAPER_ONLY ou DESLIGAR.
- Estado em memoria (o plano gratis do Render reinicia; ao acordar volta ao
  perfil padrao v1 e ao comando AGUARDAR, sempre seguro).

REAL_ORDERS=0 | LIVE_EXECUTION=DISABLED | MARTINGALE=1.0x_HARD_BLOCKED
"""

from __future__ import annotations

import copy
import hashlib
import json
import logging
import math
import re
import threading
import time
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

REAL_ORDERS = 0
LIVE_EXECUTION = False
MARTINGALE_CAP = 1.0
MODE = "READ_ONLY"

SCHEMA = "titan.selector_profile.v1"
ALLOWED_COMMANDS = ("AGUARDAR", "SIGNAL_PAPER_ONLY", "DESLIGAR")
MAX_BODY_BYTES = 65536

SAFETY = {
    "mode": MODE,
    "read_only": True,
    "real_orders": REAL_ORDERS,
    "live_execution": LIVE_EXECUTION,
    "martingale_cap": MARTINGALE_CAP,
}

DEFAULT_PROFILE: dict[str, Any] = {
    "schema": SCHEMA,
    "version": 1,
    "targets": {
        "balance": {
            "selectors": ["[data-testid='balance']", "[data-testid='account-balance']"],
            "semantic_selectors": [
                "[data-testid*='balance' i]", "[aria-label*='balance' i]", "[aria-label*='saldo' i]",
                "[class*='balance' i]", "[id*='balance' i]", "[class*='saldo' i]", "[id*='saldo' i]",
            ],
            "text_patterns": [r"(?:R\$|US\$|\$)\s*-?\d[\d.,]*", r"-?\d[\d.,]*\s*(?:USD|BRL)"],
        },
        "payout": {
            "selectors": ["[data-testid='payout']"],
            "semantic_selectors": [
                "[data-testid*='payout' i]", "[aria-label*='payout' i]", "[class*='payout' i]",
                "[id*='payout' i]", "[class*='profit' i]", "[class*='lucro' i]",
            ],
            "text_patterns": [r"\+?\s*\d{1,3}(?:[.,]\d+)?\s*%"],
        },
        "symbol": {
            "selectors": ["[data-testid='symbol']", "[data-testid='asset-name']"],
            "semantic_selectors": [
                "[data-testid*='symbol' i]", "[data-testid*='asset' i]", "[aria-label*='asset' i]",
                "[aria-label*='ativo' i]", "[class*='symbol' i]", "[class*='asset-name' i]", "[class*='ativo' i]",
            ],
            "text_patterns": [],
        },
        "buy_button": {
            "selectors": ["[data-testid='buy-button']", "button[data-direction='buy']"],
            "semantic_selectors": [
                "[data-testid*='buy' i]", "[data-testid*='call' i]", "[aria-label*='buy' i]",
                "[aria-label*='compra' i]", "[aria-label*='acima' i]", "[class*='buy' i]",
                "[class*='call' i]", "[class*='acima' i]", "[class*='compra' i]",
            ],
            "label_patterns": [r"\b(buy|call|acima|compra|comprar|higher)\b"],
        },
        "sell_button": {
            "selectors": ["[data-testid='sell-button']", "button[data-direction='sell']"],
            "semantic_selectors": [
                "[data-testid*='sell' i]", "[data-testid*='put' i]", "[aria-label*='sell' i]",
                "[aria-label*='venda' i]", "[aria-label*='abaixo' i]", "[class*='sell' i]",
                "[class*='put' i]", "[class*='abaixo' i]", "[class*='venda' i]",
            ],
            "label_patterns": [r"\b(sell|put|abaixo|venda|vender|lower)\b"],
        },
    },
    "bounds": {
        "balance_min": 0,
        "balance_max": 100000000,
        "payout_min": 10,
        "payout_max": 100,
        "symbol_max_len": 32,
    },
}

TOP_KEYS = {"schema", "version", "targets", "bounds"}
TARGETS = ("balance", "payout", "symbol", "buy_button", "sell_button")
BUTTON_KEYS = {"selectors", "semantic_selectors", "label_patterns"}
VALUE_KEYS = {"selectors", "semantic_selectors", "text_patterns"}
BOUNDS_KEYS = {"balance_min", "balance_max", "payout_min", "payout_max", "symbol_max_len"}
SELECTOR_RE = re.compile(r"""^[A-Za-z0-9_\-\s\.\#\[\]="'*:()^$~|,>+/]+$""")

# Mesmas regras do verificador do script Tampermonkey (GB-51), para que um perfil
# aceito aqui nunca seja rejeitado la (e vice-versa).
FORBIDDEN_KEY_RE = re.compile(
    r"(^|_)(live|real_?orders?|auto_?click|auto_?trade|click|clicks|execute|execution|martingale|gale|js|javascript|code|script|eval|handler|callback|onclick|onload|onerror|function)(_|$)|^(on[a-z]+)$",
    re.IGNORECASE,
)
FORBIDDEN_TEXT = (
    "eval", "function", "<script", "javascript:", "onclick", "onerror", "onload",
    "addeventlistener", "=>", "document.", "window.", "fetch(", "import(", "constructor",
    ".click", "new function",
)
LIVE_KEY_RE = re.compile(r"live|real_?order|auto_?click|auto_?trade|martingale|gale", re.IGNORECASE)


def canonical_json(value: Any) -> str:
    """JSON canonico identico ao canonicalJSON do script (chaves ordenadas, sem espacos)."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def profile_sha256(profile: Any) -> str:
    return hashlib.sha256(canonical_json(profile).encode("utf-8")).hexdigest()


class Rejected(Exception):
    def __init__(self, status: int, reason: str):
        super().__init__(reason)
        self.status = status
        self.reason = reason


def _scan_forbidden(obj: Any) -> None:
    stack = [obj]
    seen = 0
    while stack:
        seen += 1
        if seen > 5000:
            raise Rejected(400, "PAYLOAD_TOO_COMPLEX")
        node = stack.pop()
        if isinstance(node, dict):
            for key, val in node.items():
                kl = str(key).lower()
                # Declaracoes seguras explicitas sao toleradas; qualquer outro valor e bloqueado.
                if kl == "real_orders" and val == 0 and not isinstance(val, bool):
                    continue
                if kl in ("live_execution", "live") and (val is False or (isinstance(val, str) and val.upper() == "DISABLED")):
                    continue
                if kl == "martingale" and not isinstance(val, bool) and val in (1, 1.0, "1.0x", "1.0x_HARD_BLOCKED"):
                    continue
                if kl == "real_orders_blocked" and val is True:
                    continue
                if kl == "read_only" and val is True:
                    continue
                if FORBIDDEN_KEY_RE.search(kl) or LIVE_KEY_RE.search(kl):
                    raise Rejected(403, "FORBIDDEN_KEY:" + str(key)[:40])
                stack.append(val)
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str):
            low = node.lower()
            for pat in FORBIDDEN_TEXT:
                if pat in low:
                    raise Rejected(403, "CODE_PATTERN_REJECTED")
            if re.search(r"\bon[a-z]+\s*=", low):
                raise Rejected(403, "HANDLER_REJECTED")
            m = re.search(r"martingale\s*[:=]?\s*(\d+(?:\.\d+)?)", low)
            if m and float(m.group(1)) != 1.0:
                raise Rejected(403, "MARTINGALE_REJECTED")
        elif isinstance(node, float) and not math.isfinite(node):
            raise Rejected(400, "NUMBER_INVALID")


def validate_profile(profile: Any) -> None:
    if not isinstance(profile, dict):
        raise Rejected(400, "PROFILE_INVALID")
    _scan_forbidden(profile)
    if set(profile) - TOP_KEYS:
        raise Rejected(400, "EXTRA_TOP_KEY")
    if profile.get("schema") != SCHEMA:
        raise Rejected(400, "SCHEMA_UNKNOWN")
    version = profile.get("version")
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise Rejected(400, "VERSION_INVALID")
    targets = profile.get("targets")
    if not isinstance(targets, dict) or not targets:
        raise Rejected(400, "TARGETS_MISSING")
    for name, cfg in targets.items():
        if name not in TARGETS:
            raise Rejected(400, "UNKNOWN_TARGET")
        if not isinstance(cfg, dict):
            raise Rejected(400, "TARGET_INVALID")
        allowed = BUTTON_KEYS if name in ("buy_button", "sell_button") else VALUE_KEYS
        for key, arr in cfg.items():
            if key not in allowed:
                raise Rejected(400, "EXTRA_TARGET_KEY")
            if not isinstance(arr, list) or len(arr) > 30:
                raise Rejected(400, "LIST_INVALID")
            for item in arr:
                if not isinstance(item, str) or not item or len(item) > 200:
                    raise Rejected(400, "STRING_INVALID")
                if key in ("selectors", "semantic_selectors"):
                    if not SELECTOR_RE.match(item):
                        raise Rejected(400, "SELECTOR_CHARS_REJECTED")
                else:
                    try:
                        re.compile(item, re.IGNORECASE)
                    except re.error:
                        raise Rejected(400, "REGEX_INVALID")
    if "bounds" in profile:
        bounds = profile["bounds"]
        if not isinstance(bounds, dict):
            raise Rejected(400, "BOUNDS_INVALID")
        for key, val in bounds.items():
            if key not in BOUNDS_KEYS:
                raise Rejected(400, "EXTRA_BOUNDS_KEY")
            if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
                raise Rejected(400, "BOUNDS_INVALID")


def _now_ms() -> int:
    return int(time.time() * 1000)


class BridgeState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.reset()

    def reset(self) -> None:
        with getattr(self, "lock", threading.Lock()):
            self.profile = copy.deepcopy(DEFAULT_PROFILE)
            self.sha256 = profile_sha256(self.profile)
            self.previous: dict[str, Any] | None = None
            self.updated_at_ms = _now_ms()
            self.command = "AGUARDAR"
            self.command_message = "padrao seguro"
            self.command_updated_at_ms = _now_ms()
            self.last_heartbeat: dict[str, Any] | None = None
            self.heartbeat_count = 0


STATE = BridgeState()


async def _read_json(request: Request) -> Any:
    raw = await request.body()
    if len(raw) > MAX_BODY_BYTES:
        raise Rejected(400, "BODY_TOO_LARGE")
    if not raw:
        raise Rejected(400, "BODY_EMPTY")
    try:
        return json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        raise Rejected(400, "INVALID_JSON")


def _error(exc: Rejected) -> JSONResponse:
    return JSONResponse(status_code=exc.status, content={"ok": False, "detail": exc.reason, **SAFETY})


def _profile_envelope() -> dict[str, Any]:
    return {
        "profile": copy.deepcopy(STATE.profile),
        "version": STATE.profile["version"],
        "sha256": STATE.sha256,
        "updated_at_ms": STATE.updated_at_ms,
        "previous_version": STATE.previous["version"] if STATE.previous else None,
        # Sem "martingale_cap": o verificador do script rejeita qualquer chave contendo "martingale".
        "mode": MODE,
        "read_only": True,
        "real_orders": REAL_ORDERS,
        "live_execution": LIVE_EXECUTION,
    }


HEARTBEAT_KEYS = {"state", "profile_version", "symbol", "payout", "balance_present", "client_ts_ms"}
HEARTBEAT_STATES = {"DESLIGADO", "AGUARDAR", "SIGNAL_PAPER_ONLY", "MISMATCH_BLOCKED"}
SYMBOL_RE = re.compile(r"^[A-Za-z0-9._/\-]{1,32}$")


def validate_heartbeat(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise Rejected(400, "HEARTBEAT_INVALID")
    _scan_forbidden(body)
    if set(body) - HEARTBEAT_KEYS:
        raise Rejected(400, "HEARTBEAT_EXTRA_KEY")
    out: dict[str, Any] = {}
    state = body.get("state")
    if state is not None:
        if not isinstance(state, str) or state.upper() not in HEARTBEAT_STATES:
            raise Rejected(400, "HEARTBEAT_STATE_INVALID")
        out["state"] = state.upper()
    pv = body.get("profile_version")
    if pv is not None:
        if isinstance(pv, bool) or not isinstance(pv, int) or pv < 0:
            raise Rejected(400, "HEARTBEAT_PROFILE_VERSION_INVALID")
        out["profile_version"] = pv
    sym = body.get("symbol")
    if sym is not None:
        if not isinstance(sym, str) or not SYMBOL_RE.match(sym):
            raise Rejected(400, "HEARTBEAT_SYMBOL_INVALID")
        out["symbol"] = sym
    payout = body.get("payout")
    if payout is not None:
        if isinstance(payout, bool) or not isinstance(payout, (int, float)) or not math.isfinite(payout) or not (0 <= payout <= 100):
            raise Rejected(400, "HEARTBEAT_PAYOUT_INVALID")
        out["payout"] = payout
    bp = body.get("balance_present")
    if bp is not None:
        if not isinstance(bp, bool):
            raise Rejected(400, "HEARTBEAT_BALANCE_PRESENT_INVALID")
        out["balance_present"] = bp
    ts = body.get("client_ts_ms")
    if ts is not None:
        if isinstance(ts, bool) or not isinstance(ts, int) or ts < 0:
            raise Rejected(400, "HEARTBEAT_CLIENT_TS_INVALID")
        out["client_ts_ms"] = ts
    return out


COMMAND_KEYS = {"command", "message"}


def _scan_forbidden_candles(body: Any) -> None:
    """Mesma varredura de chaves/textos proibidos, com teto de nós proporcional ao lote de candles."""
    stack = [body]
    seen = 0
    while stack:
        seen += 1
        if seen > 400_000:
            raise Rejected(400, "PAYLOAD_TOO_COMPLEX")
        node = stack.pop()
        if isinstance(node, dict):
            for key, val in node.items():
                kl = str(key).lower()
                if kl == "real_orders" and val == 0 and not isinstance(val, bool):
                    continue
                if kl in ("live_execution", "live") and (val is False or (isinstance(val, str) and val.upper() == "DISABLED")):
                    continue
                if kl == "read_only" and val is True:
                    continue
                if FORBIDDEN_KEY_RE.search(kl) or LIVE_KEY_RE.search(kl) or "order" in kl or "buy" in kl or "sell" in kl:
                    raise Rejected(403, "FORBIDDEN_KEY:" + str(key)[:40])
                stack.append(val)
        elif isinstance(node, list):
            stack.extend(node)
        elif isinstance(node, str):
            low = node.lower()
            for pat in FORBIDDEN_TEXT:
                if pat in low:
                    raise Rejected(403, "CODE_PATTERN_REJECTED")
            if re.search(r"\bon[a-z]+\s*=", low):
                raise Rejected(403, "HANDLER_REJECTED")
        elif isinstance(node, float) and not math.isfinite(node):
            raise Rejected(400, "NUMBER_INVALID")


def build_router() -> APIRouter:
    router = APIRouter(prefix="/api/bridge", tags=["bridge"])

    @router.get("/status")
    def status() -> dict[str, Any]:
        with STATE.lock:
            hb = copy.deepcopy(STATE.last_heartbeat)
            return {
                "mode": MODE,
                "real_orders": REAL_ORDERS,
                "live_execution": LIVE_EXECUTION,
                "martingale_cap": MARTINGALE_CAP,
                "read_only": True,
                "active_profile_version": STATE.profile["version"],
                "active_profile_sha256": STATE.sha256,
                "previous_profile_version": STATE.previous["version"] if STATE.previous else None,
                "active_command": STATE.command,
                "last_heartbeat": hb,
                "heartbeat_count": STATE.heartbeat_count,
                "server_ms": _now_ms(),
            }

    @router.get("/profile")
    def get_profile() -> dict[str, Any]:
        with STATE.lock:
            return _profile_envelope()

    @router.post("/profile")
    async def post_profile(request: Request):
        try:
            body = await _read_json(request)
            expected_sha = None
            if isinstance(body, dict) and "profile" in body:
                if set(body) - {"profile", "version", "sha256"}:
                    _scan_forbidden(body)
                    raise Rejected(400, "ENVELOPE_EXTRA_KEY")
                profile = body["profile"]
                if "version" in body and (not isinstance(profile, dict) or body["version"] != profile.get("version")):
                    raise Rejected(400, "VERSION_MISMATCH")
                expected_sha = body.get("sha256")
            else:
                profile = body
            validate_profile(profile)
            digest = profile_sha256(profile)
            if expected_sha is not None and expected_sha != digest:
                raise Rejected(400, "HASH_MISMATCH")
        except Rejected as exc:
            return _error(exc)
        with STATE.lock:
            if digest != STATE.sha256:
                STATE.previous = {"profile": copy.deepcopy(STATE.profile), "version": STATE.profile["version"], "sha256": STATE.sha256}
                STATE.profile = copy.deepcopy(profile)
                STATE.sha256 = digest
                STATE.updated_at_ms = _now_ms()
            env = _profile_envelope()
        env["ok"] = True
        return env

    @router.post("/profile/rollback")
    def rollback_profile():
        with STATE.lock:
            if STATE.previous is None:
                return JSONResponse(status_code=409, content={"ok": False, "detail": "NO_PREVIOUS_PROFILE", **SAFETY})
            current = {"profile": copy.deepcopy(STATE.profile), "version": STATE.profile["version"], "sha256": STATE.sha256}
            STATE.profile = copy.deepcopy(STATE.previous["profile"])
            STATE.sha256 = STATE.previous["sha256"]
            STATE.previous = current
            STATE.updated_at_ms = _now_ms()
            env = _profile_envelope()
        env["ok"] = True
        env["rolled_back"] = True
        return env

    def _command_payload() -> dict[str, Any]:
        return {
            "command": STATE.command,
            "message": STATE.command_message,
            "updated_at_ms": STATE.command_updated_at_ms,
            "paper_only": True,
            "real_orders": REAL_ORDERS,
            "live_execution": LIVE_EXECUTION,
            "mode": MODE,
        }

    @router.get("/command")
    def get_command() -> dict[str, Any]:
        with STATE.lock:
            return _command_payload()

    @router.post("/command")
    async def post_command(request: Request):
        try:
            body = await _read_json(request)
            if not isinstance(body, dict):
                raise Rejected(400, "COMMAND_INVALID")
            _scan_forbidden(body)
            if set(body) - COMMAND_KEYS:
                raise Rejected(400, "COMMAND_EXTRA_KEY")
            cmd = body.get("command")
            if not isinstance(cmd, str):
                raise Rejected(400, "COMMAND_INVALID")
            cmd = cmd.strip().upper()
            if cmd not in ALLOWED_COMMANDS:
                raise Rejected(403, "COMMAND_NOT_ALLOWED")
            message = body.get("message", "")
            if not isinstance(message, str) or len(message) > 200:
                raise Rejected(400, "MESSAGE_INVALID")
        except Rejected as exc:
            return _error(exc)
        with STATE.lock:
            STATE.command = cmd
            STATE.command_message = message
            STATE.command_updated_at_ms = _now_ms()
            payload = _command_payload()
        payload["ok"] = True
        return payload

    @router.post("/heartbeat")
    async def post_heartbeat(request: Request):
        try:
            body = await _read_json(request)
            hb = validate_heartbeat(body)
        except Rejected as exc:
            return _error(exc)
        with STATE.lock:
            hb["received_at_ms"] = _now_ms()
            STATE.last_heartbeat = hb
            STATE.heartbeat_count += 1
            return {
                "ok": True,
                "command": STATE.command,
                "active_profile_version": STATE.profile["version"],
                "active_profile_sha256": STATE.sha256,
                "heartbeat_count": STATE.heartbeat_count,
                **SAFETY,
            }

    @router.post("/candles")
    async def post_candles(request: Request):
        """Bridge fechada por padrão enquanto LIVE_COLLECTION_ENABLED=False (sem persistir payload)."""
        from .all_assets_scanner import IngestRejected, ingest_bridge_candles
        from .collection_gate import IngestionType, SourceCategory, get_gate

        raw = await request.body()
        client_ip = request.client.host if request.client else "unknown"
        if len(raw) > 4_000_000:
            return JSONResponse(status_code=413, content={"ok": False, "reason": "BODY_TOO_LARGE", **SAFETY})
        try:
            body = json.loads(raw or b"null")
        except (ValueError, UnicodeDecodeError):
            return JSONResponse(status_code=400, content={"ok": False, "reason": "JSON_INVALID", **SAFETY})
        try:
            _scan_forbidden_candles(body)
        except Rejected as exc:
            return _error(exc)

        declared_candles = None
        if isinstance(body, dict):
            if isinstance(body.get("candles"), list):
                declared_candles = len(body["candles"])
            elif isinstance(body.get("assets"), list):
                declared_candles = sum(
                    len(a.get("candles") or []) for a in body["assets"] if isinstance(a, dict) and isinstance(a.get("candles"), list)
                )

        gate = get_gate()
        decision = gate.authorize(
            SourceCategory.MARKET_DATA,
            "bridge_post_candles",
            "bridge_ingest",
            "bridge_routes.post_candles",
        )
        if not decision.allowed:
            # Falha no registro da tentativa nunca libera a ingestão: a recusa 423 é mantida.
            try:
                gate.record_bridge_attempt(
                    client_ip=client_ip,
                    body_bytes=len(raw),
                    declared_candles=declared_candles,
                    status_code=423,
                    reason=decision.reason,
                    authorization_id=decision.authorization_id,
                )
            except Exception:
                logging.getLogger("titan.bridge").warning("titan_bridge_attempt audit_failed; ingest continua bloqueada")
            return JSONResponse(
                status_code=423,
                content={
                    "ok": False,
                    "reason": "BRIDGE_INGEST_BLOCKED",
                    "authorization_id": decision.authorization_id,
                    **SAFETY,
                },
            )

        hub = getattr(request.app.state, "hub", None)
        if hub is None:
            return JSONResponse(status_code=503, content={"ok": False, "reason": "STORE_UNAVAILABLE", **SAFETY})
        try:
            result = ingest_bridge_candles(
                hub.store,
                body,
                authorization_id=decision.authorization_id,
                ingest_path="bridge_post_candles",
                ingestion_type=IngestionType.EXTERNAL_RECEIPT,
            )
        except IngestRejected as exc:
            return JSONResponse(status_code=400, content={"ok": False, "reason": exc.reason, **SAFETY})
        gate.record_bridge_attempt(
            client_ip=client_ip,
            body_bytes=len(raw),
            declared_candles=declared_candles,
            status_code=200,
            reason="ALLOWED",
            authorization_id=decision.authorization_id,
        )
        result.update(SAFETY)
        return result

    @router.post("/payouts")
    async def post_payouts(request: Request):
        """Ingestão SOMENTE LEITURA de payouts observados ao vivo pela ponte (4 categorias X Global)."""
        from .xglobal_asset_catalog import ingest_bridge_payouts

        try:
            body = await _read_json(request)
            _scan_forbidden_candles(body)
        except Rejected as exc:
            return _error(exc)
        # Recebimento externo de payouts pela ponte também grava bridge_asset_flags:
        # mesma política fail-closed de POST /candles enquanto a coleta estiver bloqueada.
        from .collection_gate import SourceCategory, get_gate

        raw_len = len(await request.body())
        client_ip = request.client.host if request.client else "unknown"
        declared = None
        if isinstance(body, dict):
            for key in ("payouts", "assets"):
                if isinstance(body.get(key), list):
                    declared = len(body[key])
            if declared is None:
                declared = 1
        gate = get_gate()
        decision = gate.authorize(
            SourceCategory.MARKET_DATA,
            "bridge_post_payouts",
            "bridge_ingest",
            "bridge_routes.post_payouts",
        )
        if not decision.allowed:
            try:
                gate.record_bridge_attempt(
                    client_ip=client_ip,
                    body_bytes=raw_len,
                    declared_candles=declared,
                    status_code=423,
                    reason=decision.reason,
                    authorization_id=decision.authorization_id,
                )
            except Exception:
                logging.getLogger("titan.bridge").warning("titan_bridge_attempt audit_failed; ingest de payouts continua bloqueada")
            return JSONResponse(
                status_code=423,
                content={
                    "ok": False,
                    "reason": "BRIDGE_INGEST_BLOCKED",
                    "authorization_id": decision.authorization_id,
                    **SAFETY,
                },
            )
        hub = getattr(request.app.state, "hub", None)
        if hub is None:
            return JSONResponse(status_code=503, content={"ok": False, "reason": "STORE_UNAVAILABLE", **SAFETY})
        try:
            result = ingest_bridge_payouts(hub.store, body)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"ok": False, "detail": str(exc), **SAFETY})
        result.update(SAFETY)
        return result

    @router.get("/catalog")
    def bridge_catalog(request: Request):
        """Catálogo das 4 categorias da X Global com isolamento de domínios e status ponte vs reserva."""
        from .xglobal_asset_catalog import build_bridge_catalog_status

        hub = getattr(request.app.state, "hub", None)
        if hub is None:
            return JSONResponse(status_code=503, content={"ok": False, "reason": "STORE_UNAVAILABLE", **SAFETY})
        shadow_db = getattr(getattr(request.app.state, "shadow_learning", None), "path", None)
        return {"ok": True, **build_bridge_catalog_status(hub, shadow_db_path=shadow_db), **SAFETY}

    @router.get("/assets")
    def bridge_assets(request: Request):
        from .all_assets_scanner import bridge_assets_status

        hub = getattr(request.app.state, "hub", None)
        if hub is None:
            return JSONResponse(status_code=503, content={"ok": False, "reason": "STORE_UNAVAILABLE", **SAFETY})
        return {"ok": True, **bridge_assets_status(hub), **SAFETY}

    return router
