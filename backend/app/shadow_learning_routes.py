"""Rotas autenticadas (PasswordGate) da sombra 24/7 e do modo Operar ON/OFF."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel


class OperarBody(BaseModel):
    enabled: bool


def build_shadow_learning_router() -> APIRouter:
    router = APIRouter(prefix="/api/shadow-learning", tags=["shadow-learning"])

    def _engine(request: Request):
        engine = getattr(request.app.state, "shadow_learning", None)
        if engine is None:
            raise HTTPException(status_code=503, detail="SHADOW_LEARNING_UNAVAILABLE")
        return engine

    @router.get("/status")
    def shadow_status(request: Request) -> dict[str, Any]:
        return _engine(request).status()

    @router.post("/operar")
    def shadow_operar(request: Request, body: OperarBody) -> dict[str, Any]:
        """Liga/desliga SOMENTE o ciclo operacional separado; a sombra 24/7 continua sempre."""
        return _engine(request).set_operar(bool(body.enabled))

    return router
