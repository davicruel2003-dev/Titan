"""Rota autenticada (PasswordGate) e somente leitura do guard anti-perda do SNIPER."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, Request

from .sniper_risk_guard import SniperRiskGuard, get_default_guard


def build_sniper_risk_router() -> APIRouter:
    router = APIRouter(tags=["sniper-risk-guard"])

    def _guard(request: Request) -> SniperRiskGuard:
        guard = getattr(request.app.state, "sniper_risk_guard", None)
        if guard is None:
            guard = get_default_guard()
            request.app.state.sniper_risk_guard = guard
        return guard

    @router.get("/api/shadow/sniper/risk-status")
    async def sniper_risk_status(request: Request) -> dict[str, Any]:
        """Estado somente leitura da camada anti-perda obrigatória do modo SNIPER."""
        return await asyncio.to_thread(_guard(request).status)

    return router
