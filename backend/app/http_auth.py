"""HTTP Basic gate. The password lives only in APP_PASSWORD and is never logged."""

from __future__ import annotations

import base64
import os
import secrets
import threading
import time

REALM = 'Basic realm="TITAN"'
LOCK_AFTER = 5
LOCK_SECONDS = 15 * 60

_lock = threading.Lock()
_attempts: dict[str, dict[str, float | int]] = {}


def reset_lockouts() -> None:
    with _lock:
        _attempts.clear()


def _client_ip(scope) -> str:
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


def _decision(scope) -> tuple[int, bytes, list[tuple[bytes, bytes]]] | None:
    password = os.environ.get("APP_PASSWORD")
    if password is None or password == "":
        body = b'{"detail":"authentication unavailable"}'
        return 503, body, [(b"content-type", b"application/json")]

    ip = _client_ip(scope)
    now = time.monotonic()
    retry = _blocked_for(ip, now)
    if retry is not None:
        body = b'{"detail":"too many attempts"}'
        headers = [
            (b"content-type", b"application/json"),
            (b"retry-after", str(int(retry)).encode("ascii")),
        ]
        return 429, body, headers

    provided = _basic_password(scope)
    if provided is not None and _passwords_match(provided, password):
        _record_success(ip)
        return None

    locked = _record_failure(ip, now)
    if locked is not None:
        body = b'{"detail":"too many attempts"}'
        headers = [
            (b"content-type", b"application/json"),
            (b"retry-after", str(int(locked)).encode("ascii")),
        ]
        return 429, body, headers

    body = b'{"detail":"authentication required"}'
    headers = [
        (b"content-type", b"application/json"),
        (b"www-authenticate", REALM.encode("ascii")),
    ]
    return 401, body, headers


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
    """Require HTTP Basic auth on every HTTP and WebSocket route except GET /healthz."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        if scope["type"] == "http" and scope.get("method") == "GET" and scope.get("path") == "/healthz":
            await self.app(scope, receive, send)
            return
        decision = _decision(scope)
        if decision is None:
            await self.app(scope, receive, send)
            return
        status, body, headers = decision
        await _reject(send, scope["type"], status, body, headers)
