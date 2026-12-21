"""HTTP Basic gate. The password lives only in APP_PASSWORD and is never logged."""

from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import threading
import time

REALM = 'Basic realm="TITAN"'
LOCK_AFTER = 10
LOCK_SECONDS = 15 * 60
LOCK_DETAIL = "Muitas tentativas erradas. Aguarde 15 minutos."

_lock = threading.Lock()
_attempts: dict[str, dict[str, float | int]] = {}


def reset_lockouts() -> None:
    with _lock:
        _attempts.clear()


def _client_ip(scope) -> str:
    forwarded = _header(scope, b"x-forwarded-for")
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    client = scope.get("client")
    if isinstance(client, (list, tuple)) and client and client[0]:
        return str(client[0])
    return "unknown"


def _header(scope, name: bytes) -> str:
    for key, value in scope.get("headers") or ():
        if key.lower() == name:
            return value.decode("latin-1")
    return ""


def _basic_password(scope) -> str | None:
    raw = _header(scope, b"authorization")
    if not raw:
        return None
    scheme, _, param = raw.partition(" ")
    if scheme.lower() != "basic" or not param.strip():
        return None
    try:
        decoded = base64.b64decode(param.strip().encode("ascii"), validate=True)
        text = decoded.decode("utf-8")
    except (ValueError, UnicodeError):
        return None
    _username, sep, password = text.partition(":")
    if not sep:
        return None
    return password


def _passwords_match(provided: str, expected: str) -> bool:
    try:
        return secrets.compare_digest(provided.encode("utf-8"), expected.encode("utf-8"))
    except Exception:
        return False


def _blocked_for(ip: str, now: float) -> float | None:
    with _lock:
        row = _attempts.get(ip)
        if not row:
            return None
        until = float(row["until"])
        if until and now < until:
            return max(1.0, until - now)
        if until and now >= until:
            _attempts.pop(ip, None)
        return None


def _record_failure(ip: str, now: float) -> float | None:
    with _lock:
        row = _attempts.get(ip)
        if row and float(row["until"]) and now >= float(row["until"]):
            row = None
        if row is None:
            row = {"count": 0, "until": 0.0}
        row["count"] = int(row["count"]) + 1
        if int(row["count"]) >= LOCK_AFTER:
            row["until"] = now + LOCK_SECONDS
            _attempts[ip] = row
            return float(LOCK_SECONDS)
        row["until"] = 0.0
        _attempts[ip] = row
        return None


def _record_success(ip: str) -> None:
    with _lock:
        _attempts.pop(ip, None)


def _unauthorized() -> tuple[int, bytes, list[tuple[bytes, bytes]]]:
    body = b'{"detail":"authentication required"}'
    headers = [
        (b"content-type", b"application/json"),
        (b"www-authenticate", REALM.encode("ascii")),
    ]
    return 401, body, headers


def _locked(retry_after: float) -> tuple[int, bytes, list[tuple[bytes, bytes]]]:
    body = ('{"detail":"%s"}' % LOCK_DETAIL).encode("utf-8")
    headers = [
        (b"content-type", b"application/json"),
        (b"retry-after", str(int(retry_after)).encode("ascii")),
    ]
    return 429, body, headers


SESSION_COOKIE = "titan_session"
SESSION_TTL_SECONDS = 8 * 60 * 60


def _session_token(password: str, expires_at: int) -> str:
    message = str(expires_at).encode("ascii")
    signature = hmac.new(password.encode("utf-8"), message, hashlib.sha256).hexdigest()
    return f"{expires_at}.{signature}"


def _session_valid(scope, expected: str) -> bool:
    raw_cookie = _header(scope, b"cookie")
    token = ""
    for part in raw_cookie.split(";"):
        name, separator, value = part.strip().partition("=")
        if separator and name == SESSION_COOKIE:
            token = value
            break
    expires_text, separator, signature = token.partition(".")
    if not separator or not expires_text.isdigit() or not signature:
        return False
    expires_at = int(expires_text)
    if expires_at <= int(time.time()) or expires_at > int(time.time()) + SESSION_TTL_SECONDS + 60:
        return False
    expected_signature = _session_token(expected, expires_at).partition(".")[2]
    return secrets.compare_digest(signature, expected_signature)


def _session_cookie(scope, password: str) -> bytes:
    expires_at = int(time.time()) + SESSION_TTL_SECONDS
    token = _session_token(password, expires_at)
    parts = [
        f"{SESSION_COOKIE}={token}",
        "Path=/",
        f"Max-Age={SESSION_TTL_SECONDS}",
        "HttpOnly",
        "SameSite=Strict",
    ]
    forwarded_proto = _header(scope, b"x-forwarded-proto").split(",", 1)[0].strip().lower()
    if scope.get("scheme") == "https" or forwarded_proto == "https":
        parts.append("Secure")
    return "; ".join(parts).encode("latin-1")


def _decision(scope, allow_session: bool = False) -> tuple[int, bytes, list[tuple[bytes, bytes]]] | None:
    password = os.environ.get("APP_PASSWORD")
    if password is None or password == "":
        body = b'{"detail":"authentication unavailable"}'
        return 503, body, [(b"content-type", b"application/json")]

    ip = _client_ip(scope)
    now = time.monotonic()
    retry = _blocked_for(ip, now)
    if retry is not None:
        return _locked(retry)

    if allow_session and _session_valid(scope, password):
        _record_success(ip)
        return None

    provided = _basic_password(scope)
    # No password was supplied (missing header, or a header that is not
    # Basic with a user:password pair). Challenge only — do not lock the IP.
    if provided is None:
        return _unauthorized()
    if _passwords_match(provided, password):
        _record_success(ip)
        return None

    locked = _record_failure(ip, now)
    if locked is not None:
        return _locked(locked)
    return _unauthorized()


async def _reject(send, scope_type: str, status: int, body: bytes, headers: list[tuple[bytes, bytes]]) -> None:
    listed = list(headers)
    if not any(key.lower() == b"content-length" for key, _value in listed):
        listed.append((b"content-length", str(len(body)).encode("ascii")))
    if scope_type == "websocket":
        await send({"type": "websocket.http.response.start", "status": status, "headers": listed})
        await send({"type": "websocket.http.response.body", "body": body})
        return
    await send({"type": "http.response.start", "status": status, "headers": listed})
    await send({"type": "http.response.body", "body": body})


class PasswordGate:
    """Require HTTP Basic auth on every HTTP and WebSocket route except GET /healthz and GET /api/version."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope.get("method") == "GET" and scope.get("path") in ("/healthz", "/api/version"):
            await self.app(scope, receive, send)
            return
        decision = _decision(scope, allow_session=scope["type"] == "websocket")
        if decision is None:
            basic = _basic_password(scope)
            expected = os.environ.get("APP_PASSWORD")
            issue_cookie = (
                scope["type"] == "http"
                and basic is not None
                and expected not in (None, "")
                and _passwords_match(basic, expected)
            )
            if issue_cookie:
                cookie = _session_cookie(scope, expected)

                async def send_with_session(message):
                    if message["type"] == "http.response.start":
                        headers = list(message.get("headers") or [])
                        headers.append((b"set-cookie", cookie))
                        message = {**message, "headers": headers}
                    await send(message)

                await self.app(scope, receive, send_with_session)
            else:
                await self.app(scope, receive, send)
            return
        status, body, headers = decision
        await _reject(send, scope["type"], status, body, headers)
