"""Rotas FastAPI autenticadas do ULTRON AI (protegidas pelo PasswordGate)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field


class UltronChatBody(BaseModel):
    message: str = Field(..., min_length=1, max_length=4000)
    conversation_id: str | None = None
    symbol: str | None = None
    interval: str = "1m"
    voice_origin: bool = False


class UltronConversationCreateBody(BaseModel):
    title: str = "Nova conversa"


class UltronVisionBody(BaseModel):
    image_base64: str = Field(..., min_length=8)
    symbol: str | None = None
    interval: str = "1m"
    live_mode: bool = False
    session_id: str = "default"
    visible_text: str | None = None
    client_metrics: dict[str, Any] | None = None


class UltronMemoryBody(BaseModel):
    value: str = Field(..., min_length=1, max_length=1000)
    category: str = "context"


class UltronFeedbackBody(BaseModel):
    rating: int = Field(..., ge=1, le=5)
    correction: str = ""
    error_type: str = ""
    conversation_id: str | None = None
    message_id: int | None = None


class UltronResearchRunBody(BaseModel):
    symbol: str | None = None
    interval: str = "1m"
    assumed_payout: float | None = None
    max_candidates: int = Field(default=6, ge=1, le=12)


class UltronSignalBody(BaseModel):
    config_id: str = Field(..., min_length=1, max_length=120)
    fingerprint: str = Field(..., min_length=4, max_length=64)
    symbol: str = "BTCUSDT.OTC"
    interval: str = "1m"
    signal: str = "AGUARDAR"
    raw_prob: float = 0.5
    calibrated_prob: float = 0.5
    regime: str = "RANGING"
    abstained: bool = True


class UltronOutcomeBody(BaseModel):
    signal_id: str = Field(..., min_length=4, max_length=120)
    outcome: int = Field(..., ge=0, le=1)
    discard_on_drift: bool = True


def build_ultron_router() -> APIRouter:
    router = APIRouter(prefix="/api/ultron", tags=["ultron"])

    def _svc(request: Request):
        return request.app.state.ultron

    def _hub(request: Request):
        return getattr(request.app.state, "hub", None)

    def _sym(request: Request, explicit: str | None) -> str:
        return explicit or getattr(request.app.state, "symbol", "BTCUSDT.OTC")

    @router.post("/chat")
    def ultron_chat(body: UltronChatBody, request: Request):
        try:
            return _svc(request).chat(
                message=body.message,
                conversation_id=body.conversation_id,
                hub=_hub(request),
                symbol=_sym(request, body.symbol),
                interval=body.interval,
                voice_origin=body.voice_origin,
                shadow_engine=getattr(request.app.state, "shadow_learning", None),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post("/chat/stream")
    def ultron_chat_stream(body: UltronChatBody, request: Request):
        gen = _svc(request).stream_chat(
            message=body.message,
            conversation_id=body.conversation_id,
            hub=_hub(request),
            symbol=_sym(request, body.symbol),
            interval=body.interval,
            voice_origin=body.voice_origin,
            shadow_engine=getattr(request.app.state, "shadow_learning", None),
        )
        return StreamingResponse(
            gen,
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @router.post("/vision/analyze")
    def ultron_vision_analyze(body: UltronVisionBody, request: Request):
        try:
            return _svc(request).vision.analyze_frame(
                image_base64=body.image_base64,
                symbol=_sym(request, body.symbol),
                interval=body.interval,
                live_mode=body.live_mode,
                session_id=body.session_id,
                visible_text=body.visible_text,
                client_metrics=body.client_metrics,
                hub=_hub(request),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.get("/conversations")
    def ultron_list_conversations(request: Request, limit: int = 30):
        return {"ok": True, "conversations": _svc(request).memory.list_conversations(limit=limit)}

    @router.post("/conversations")
    def ultron_create_conversation(body: UltronConversationCreateBody, request: Request):
        return {"ok": True, "conversation": _svc(request).memory.create_conversation(title=body.title)}

    @router.get("/conversations/{conv_id}")
    def ultron_get_conversation(conv_id: str, request: Request):
        conv = _svc(request).memory.get_conversation(conv_id)
        if not conv:
            raise HTTPException(status_code=404, detail="Conversa não encontrada")
        return {"ok": True, "conversation": conv}

    @router.delete("/conversations/{conv_id}")
    def ultron_delete_conversation(conv_id: str, request: Request):
        deleted = _svc(request).memory.delete_conversation(conv_id)
        if not deleted:
            raise HTTPException(status_code=404, detail="Conversa não encontrada")
        return {"ok": True, "deleted": True, "conversation_id": conv_id}

    @router.get("/memory")
    def ultron_list_memory(request: Request):
        return {"ok": True, "items": _svc(request).memory.list_memory_items()}

    @router.put("/memory/{key}")
    def ultron_set_memory(key: str, body: UltronMemoryBody, request: Request):
        try:
            item = _svc(request).memory.set_memory_item(key=key, value=body.value, category=body.category)
            return {"ok": True, "item": item}
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.delete("/memory/{key}")
    def ultron_delete_memory(key: str, request: Request):
        deleted = _svc(request).memory.delete_memory_item(key)
        if not deleted:
            raise HTTPException(status_code=404, detail="Item de memória não encontrado")
        return {"ok": True, "deleted": True, "key": key}

    @router.get("/preferences")
    def ultron_get_preferences(request: Request):
        return {"ok": True, "preferences": _svc(request).memory.get_preferences()}

    @router.put("/preferences")
    def ultron_update_preferences(body: dict[str, Any], request: Request):
        return {"ok": True, "preferences": _svc(request).memory.update_preferences(body)}

    @router.post("/feedback")
    def ultron_feedback(body: UltronFeedbackBody, request: Request):
        return _svc(request).self_improvement.record_feedback(
            rating=body.rating,
            correction=body.correction,
            error_type=body.error_type,
            conversation_id=body.conversation_id,
            message_id=body.message_id,
        )

    @router.get("/model-research")
    def ultron_model_research(request: Request, symbol: str | None = None, interval: str = "1m"):
        from .all_assets_scanner import rank_open_assets

        payload = dict(_svc(request).research.get_overview(
            hub=_hub(request),
            symbol=_sym(request, symbol),
            interval=interval,
        ))
        hub = _hub(request)
        if hub is not None:
            payload["top_ranked"] = rank_open_assets(hub, "all")
        return payload

    @router.post("/model-research/run")
    def ultron_model_research_run(body: UltronResearchRunBody, request: Request):
        return _svc(request).research.run_shortlist_evaluation(
            hub=_hub(request),
            symbol=_sym(request, body.symbol),
            interval=body.interval,
            assumed_payout=body.assumed_payout,
            max_candidates=body.max_candidates,
        )

    @router.post("/feedback-loop/signal")
    def ultron_feedback_loop_signal(body: UltronSignalBody, request: Request):
        return _svc(request).research.feedback_loop.record_signal(
            config_id=body.config_id,
            fingerprint=body.fingerprint,
            symbol=body.symbol,
            interval=body.interval,
            signal=body.signal,
            raw_prob=body.raw_prob,
            calibrated_prob=body.calibrated_prob,
            regime=body.regime,
            abstained=body.abstained,
        )

    @router.post("/feedback-loop/outcome")
    def ultron_feedback_loop_outcome(body: UltronOutcomeBody, request: Request):
        res = _svc(request).research.feedback_loop.record_outcome(
            signal_id=body.signal_id,
            outcome=body.outcome,
            discard_on_drift=body.discard_on_drift,
        )
        if not res.get("ok"):
            raise HTTPException(status_code=404, detail=res.get("error", "signal_id_not_found"))
        return res

    @router.get("/status")
    def ultron_status(request: Request, symbol: str | None = None, interval: str = "1m"):
        return _svc(request).status(
            hub=_hub(request),
            symbol=_sym(request, symbol),
            interval=interval,
        )

    return router
