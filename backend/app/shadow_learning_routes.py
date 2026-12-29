"""Rotas autenticadas (PasswordGate) da sombra 24/7, do auto-otimizador e do modo Operar ON/OFF."""

from __future__ import annotations

import asyncio
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from .shadow_optimizer import DEFAULT_MAX_CANDIDATES
from .sniper_risk_routes import build_sniper_risk_router
from .operation_autopsy import build_operation_autopsy


class OperarBody(BaseModel):
    enabled: bool


class ShadowOptimizeBody(BaseModel):
    domain: str | None = None
    max_candidates: int = Field(default=DEFAULT_MAX_CANDIDATES, ge=1, le=60)
    force: bool = True


def build_shadow_learning_router() -> APIRouter:
    router = APIRouter(tags=["shadow-learning"])

    def _engine(request: Request):
        engine = getattr(request.app.state, "shadow_learning", None)
        if engine is None:
            raise HTTPException(status_code=503, detail="SHADOW_LEARNING_UNAVAILABLE")
        return engine

    @router.get("/api/shadow-learning/status")
    async def shadow_learning_status(request: Request) -> dict[str, Any]:
        return await asyncio.to_thread(_engine(request).status)

    @router.post("/api/shadow-learning/operar")
    async def shadow_learning_operar(request: Request, body: OperarBody) -> dict[str, Any]:
        """Liga/desliga SOMENTE o ciclo operacional separado; a sombra 24/7 continua sempre."""
        return await asyncio.to_thread(_engine(request).set_operar, bool(body.enabled))

    @router.post("/api/shadow-learning/optimize")
    async def shadow_learning_optimize(
        request: Request, body: ShadowOptimizeBody | None = None
    ) -> dict[str, Any]:
        payload = body or ShadowOptimizeBody()
        return await asyncio.to_thread(
            _engine(request).run_optimizer_cycle,
            domain=payload.domain,
            max_candidates=payload.max_candidates,
            force=payload.force,
        )


    @router.get("/api/shadow/validation")
    async def shadow_validation(request: Request) -> dict[str, Any]:
        """Relatorio somente leitura da validacao prospectiva do modelo combinado congelado."""
        discovery = getattr(_engine(request), "method_discovery", None)
        if discovery is None:
            raise HTTPException(status_code=503, detail="METHOD_DISCOVERY_UNAVAILABLE")
        from .combined_validation import report
        return await asyncio.to_thread(report, discovery)

    @router.get("/api/shadow/validation/records")
    async def shadow_validation_records(
        request: Request,
        evaluation: str = Query(default="v2"),
        limit: int = Query(default=100, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
    ) -> dict[str, Any]:
        """Exportacao paginada e autenticada dos registros individuais da validacao."""
        discovery = getattr(_engine(request), "method_discovery", None)
        if discovery is None:
            raise HTTPException(status_code=503, detail="METHOD_DISCOVERY_UNAVAILABLE")
        from .combined_validation_v2 import export_records
        return await asyncio.to_thread(export_records, discovery, evaluation, limit, offset)

    @router.get("/api/shadow/method-discovery")
    async def shadow_method_discovery(request: Request) -> dict[str, Any]:
        """Status somente leitura da descoberta prospectiva de métodos em sombra."""
        discovery = getattr(_engine(request), "method_discovery", None)
        if discovery is None:
            raise HTTPException(status_code=503, detail="METHOD_DISCOVERY_UNAVAILABLE")
        return await asyncio.to_thread(discovery.status)

    @router.get("/api/shadow/status")
    async def shadow_status(request: Request) -> dict[str, Any]:
        """Status somente leitura da sombra 24/7, padrões anti-perda repetida e auto-otimizador."""
        return await asyncio.to_thread(_engine(request).status)

    @router.get("/api/shadow/loss-learner/status")
    async def shadow_loss_learner_status(
        request: Request,
        limit_recent: int = Query(default=20, ge=1, le=100),
    ) -> dict[str, Any]:
        """Status autenticado e somente leitura do motor 24/7 de aprendizado automático de loss."""
        return await asyncio.to_thread(
            _engine(request).online_loss_learner_status,
            limit_recent=limit_recent,
        )

    @router.get("/api/shadow/chart-exhaustion/status")
    async def shadow_chart_exhaustion_status(
        request: Request,
        limit_recent: int = Query(default=25, ge=1, le=200),
    ) -> dict[str, Any]:
        """Status autenticado e somente leitura do modelo sombra causal de exaustão gráfica (1m e 15m)."""
        return await asyncio.to_thread(
            _engine(request).chart_exhaustion_status,
            limit_recent=limit_recent,
        )


    @router.get("/api/shadow/operation-autopsy")
    async def shadow_operation_autopsy(
        request: Request,
        timeframe: str | None = Query(default=None),
        symbol: str | None = Query(default=None),
        limit: int = Query(default=300, ge=1, le=2000),
    ) -> dict[str, Any]:
        """Autópsia somente leitura, operação a operação, das simulações 5m/15m/30m."""
        engine = _engine(request)
        return await asyncio.to_thread(
            build_operation_autopsy,
            getattr(engine, "path", None),
            timeframe=timeframe,
            symbol=symbol,
            limit=limit,
        )

    @router.get("/api/shadow/predictions")
    async def shadow_predictions(
        request: Request,
        limit: int = Query(default=100, ge=1, le=500),
        symbol: str | None = Query(default=None),
        interval: str | None = Query(default=None),
        direction: str | None = Query(default=None),
    ) -> dict[str, Any]:
        """Histórico autenticado e somente leitura das previsões sombra candle a candle."""
        return await asyncio.to_thread(
            _engine(request).recent_predictions,
            limit=limit,
            symbol=symbol,
            interval=interval,
            direction=direction,
        )

    @router.post("/api/shadow/optimize")
    async def shadow_optimize(
        request: Request, body: ShadowOptimizeBody | None = None
    ) -> dict[str, Any]:
        """Dispara imediatamente um ciclo limitado do otimizador em sombra (off event loop)."""
        payload = body or ShadowOptimizeBody()
        return await asyncio.to_thread(
            _engine(request).run_optimizer_cycle,
            domain=payload.domain,
            max_candidates=payload.max_candidates,
            force=payload.force,
        )

    router.include_router(build_sniper_risk_router())

    return router
