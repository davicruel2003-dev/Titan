"""Authenticated REST + WebSocket routes for TITAN Android Companion APK."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from .companion_bridge import CompanionBridge, CompanionSnapshotInput, safety_locks_payload


class ModeBody(BaseModel):
    mode: str = "DEMO"
    confirmed: bool = False
    reason: str = "user_mode_switch"


class ArmBody(BaseModel):
    reset_kill_switch: bool = False
    reason: str = "manual_user_arm"


class DisarmBody(BaseModel):
    reason: str = "manual_user_disarm"


class KillSwitchBody(BaseModel):
    reason: str = "manual_kill_switch"


class VoiceCommandBody(BaseModel):
    text: str
    device_id: str = "android-companion"


class SnapshotBody(BaseModel):
    device_id: str = "android-companion"
    account_mode: str | None = None
    visible_texts: list[str] = Field(default_factory=list)
    active_asset: str | None = None
    balance_text: str | None = None
    detected_buttons: dict[str, dict[str, float]] = Field(default_factory=dict)
    requested_action: str | None = None
    target_asset: str | None = None
    market_closed: bool = False
    countdown_seconds: int | None = None
    visible_errors: list[str] = Field(default_factory=list)
    live_price: float | None = None
    live_price_raw: str | None = None
    live_price_y: float | None = None
    open_assets: list[dict[str, Any]] = Field(default_factory=list)
    client_ts_ms: int | None = None
    package_name: str | None = None
    app_version: str | None = None


class AckBody(BaseModel):
    command_id: str
    device_id: str = "android-companion"
    executed: bool = False
    status: str = "ACKED"
    execution_latency_ms: float | None = None
    account_mode: str | None = None
    post_balance_text: str | None = None
    detail: str = ""


def _bridge(request_or_ws: Request | WebSocket) -> CompanionBridge:
    return request_or_ws.app.state.companion


def _ws_registry(request_or_ws: Request | WebSocket) -> set[WebSocket]:
    sockets = getattr(request_or_ws.app.state, "companion_sockets", None)
    if sockets is None:
        sockets = set()
        request_or_ws.app.state.companion_sockets = sockets
    return sockets


async def _broadcast_ws(sockets: set[WebSocket], payload: dict[str, Any]) -> None:
    stale: list[WebSocket] = []
    for ws in list(sockets):
        try:
            await ws.send_json(payload)
        except Exception:
            stale.append(ws)
    for ws in stale:
        sockets.discard(ws)


def build_companion_router() -> APIRouter:
    router = APIRouter(prefix="/api/companion", tags=["companion"])

    @router.get("/status")
    def companion_status(request: Request, limit: int = 20) -> dict[str, Any]:
        return _bridge(request).status(ledger_limit=limit)

    @router.post("/mode")
    async def companion_mode(request: Request, body: ModeBody) -> dict[str, Any]:
        result = _bridge(request).set_mode(
            body.mode,
            confirmed=body.confirmed,
            reason=body.reason,
        )
        if result.get("ok"):
            await _broadcast_ws(
                _ws_registry(request),
                {"type": "mode_updated", **result},
            )
        return result

    @router.post("/arm")
    def companion_arm(request: Request, body: ArmBody | None = None) -> dict[str, Any]:
        payload = body or ArmBody()
        return _bridge(request).arm(
            reset_kill_switch=payload.reset_kill_switch,
            reason=payload.reason,
        )

    @router.post("/disarm")
    def companion_disarm(request: Request, body: DisarmBody | None = None) -> dict[str, Any]:
        payload = body or DisarmBody()
        return _bridge(request).disarm(reason=payload.reason)

    @router.post("/kill-switch")
    async def companion_kill_switch(
        request: Request,
        body: KillSwitchBody | None = None,
    ) -> dict[str, Any]:
        payload = body or KillSwitchBody()
        result = _bridge(request).trigger_kill_switch(reason=payload.reason)
        await _broadcast_ws(
            _ws_registry(request),
            {"type": "kill_switch", **result},
        )
        return result

    @router.post("/voice")
    async def companion_voice(request: Request, body: VoiceCommandBody) -> dict[str, Any]:
        result = _bridge(request).handle_voice_command(body.text, device_id=body.device_id)
        if result.get("kill_switch"):
            await _broadcast_ws(
                _ws_registry(request),
                {"type": "kill_switch", **result},
            )
        return result

    @router.post("/snapshot")
    def companion_snapshot(request: Request, body: SnapshotBody) -> dict[str, Any]:
        snap = CompanionSnapshotInput(
            device_id=body.device_id,
            account_mode=body.account_mode,
            visible_texts=body.visible_texts,
            active_asset=body.active_asset,
            balance_text=body.balance_text,
            detected_buttons=body.detected_buttons,
            requested_action=body.requested_action,
            target_asset=body.target_asset,
            market_closed=body.market_closed,
            countdown_seconds=body.countdown_seconds,
            visible_errors=body.visible_errors or None,
            live_price=body.live_price,
            live_price_raw=body.live_price_raw,
            live_price_y=body.live_price_y,
            open_assets=body.open_assets or None,
            client_ts_ms=body.client_ts_ms,
            package_name=body.package_name,
            app_version=body.app_version,
        )
        return _bridge(request).ingest_snapshot(snap)

    @router.post("/ack")
    def companion_ack(request: Request, body: AckBody) -> dict[str, Any]:
        return _bridge(request).record_ack(
            command_id=body.command_id,
            device_id=body.device_id,
            executed=body.executed,
            status=body.status,
            execution_latency_ms=body.execution_latency_ms,
            account_mode=body.account_mode,
            post_balance_text=body.post_balance_text,
            detail=body.detail,
        )

    @router.websocket("/ws")
    async def companion_ws(socket: WebSocket) -> None:
        await socket.accept()
        bridge = _bridge(socket)
        sockets = _ws_registry(socket)
        sockets.add(socket)
        device_id = socket.query_params.get("device_id", "android-companion")
        bridge.set_ws_connected(True, device_id=device_id)
        try:
            st = bridge.status(ledger_limit=5)
            await socket.send_json(
                {
                    "type": "hello",
                    "protocol": "titan-companion-v1",
                    "status": st,
                    **safety_locks_payload(st["selected_mode"]),
                }
            )
            while True:
                raw = await socket.receive_json()
                if not isinstance(raw, dict):
                    await socket.send_json({"type": "error", "detail": "invalid_json_object"})
                    continue

                msg_type = str(raw.get("type") or "").strip().lower()
                if msg_type == "ping":
                    pong = bridge.record_heartbeat(
                        client_ts_ms=raw.get("client_ts_ms"),
                        device_id=str(raw.get("device_id") or device_id),
                    )
                    await socket.send_json(pong)
                elif msg_type == "set_mode":
                    res = bridge.set_mode(
                        str(raw.get("mode") or "DEMO"),
                        confirmed=bool(raw.get("confirmed", False)),
                        reason=str(raw.get("reason") or "ws_mode_switch"),
                    )
                    await socket.send_json({"type": "mode_updated", **res})
                elif msg_type == "voice_command":
                    res = bridge.handle_voice_command(
                        str(raw.get("text") or ""),
                        device_id=str(raw.get("device_id") or device_id),
                    )
                    await socket.send_json({"type": "voice_result", **res})
                    if res.get("kill_switch"):
                        await _broadcast_ws(sockets, {"type": "kill_switch", **res})
                elif msg_type == "snapshot":
                    snap = CompanionSnapshotInput(
                        device_id=str(raw.get("device_id") or device_id),
                        account_mode=raw.get("account_mode"),
                        visible_texts=list(raw.get("visible_texts") or []),
                        active_asset=raw.get("active_asset"),
                        balance_text=raw.get("balance_text"),
                        detected_buttons=dict(raw.get("detected_buttons") or {}),
                        requested_action=raw.get("requested_action"),
                        target_asset=raw.get("target_asset"),
                        market_closed=bool(raw.get("market_closed", False)),
                        countdown_seconds=raw.get("countdown_seconds"),
                        visible_errors=list(raw.get("visible_errors") or []) or None,
                        live_price=raw.get("live_price"),
                        live_price_raw=raw.get("live_price_raw"),
                        live_price_y=raw.get("live_price_y"),
                        open_assets=list(raw.get("open_assets") or []) or None,
                        client_ts_ms=raw.get("client_ts_ms"),
                        package_name=raw.get("package_name"),
                        app_version=raw.get("app_version"),
                    )
                    cmd = bridge.ingest_snapshot(snap)
                    await socket.send_json({"type": "command", **cmd})
                elif msg_type == "ack":
                    ack = bridge.record_ack(
                        command_id=str(raw.get("command_id") or ""),
                        device_id=str(raw.get("device_id") or device_id),
                        executed=bool(raw.get("executed", False)),
                        status=str(raw.get("status") or "ACKED"),
                        execution_latency_ms=raw.get("execution_latency_ms"),
                        account_mode=raw.get("account_mode"),
                        post_balance_text=raw.get("post_balance_text"),
                        detail=str(raw.get("detail") or ""),
                    )
                    await socket.send_json({"type": "ack_recorded", **ack})
                elif msg_type == "kill_switch":
                    ks = bridge.trigger_kill_switch(
                        reason=str(raw.get("reason") or "ws_kill_switch"),
                    )
                    await _broadcast_ws(sockets, {"type": "kill_switch", **ks})
                else:
                    await socket.send_json(
                        {
                            "type": "error",
                            "detail": f"unsupported_message_type:{msg_type}",
                            **safety_locks_payload(),
                        }
                    )
        except (WebSocketDisconnect, asyncio.CancelledError, RuntimeError, OSError):
            return
        finally:
            sockets.discard(socket)
            bridge.set_ws_connected(False, device_id=device_id)

    return router
