"""Rotas autenticadas (PasswordGate) e somente leitura do coletor sombra de microestrutura."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request


def build_microstructure_shadow_router() -> APIRouter:
    router = APIRouter(tags=["microstructure-shadow"])

    def _collector(request: Request):
        collector = getattr(request.app.state, "microstructure_shadow", None)
        if collector is None:
            raise HTTPException(status_code=503, detail="MICROSTRUCTURE_SHADOW_UNAVAILABLE")
        return collector

    @router.get("/api/shadow/microstructure/status")
    async def microstructure_status(
        request: Request,
        max_active_assets: int | None = Query(default=None, ge=1, le=20),
    ) -> dict[str, Any]:
        return await asyncio.to_thread(_collector(request).status, max_active_assets=max_active_assets)

    @router.get("/api/shadow/microstructure/snapshots")
    async def microstructure_snapshots(
        request: Request,
        limit: int = Query(default=50, ge=1, le=500),
        symbol: str | None = Query(default=None),
    ) -> dict[str, Any]:
        return await asyncio.to_thread(_collector(request).snapshots, limit, symbol)

    @router.get("/api/shadow/microstructure/asymmetric-payoff")
    async def microstructure_asymmetric_payoff(request: Request) -> dict[str, Any]:
        return await asyncio.to_thread(_collector(request).asymmetric_payoff_evaluation)

    return router
