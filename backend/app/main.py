"""API e interface do TITAN VISION AI."""

from __future__ import annotations

import asyncio
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .candles import session_day
from .http_auth import PasswordGate
from .probability import monte_carlo
from .safety import ASSETS, UNKNOWN_ASSET_MESSAGE, safety_snapshot
from .service import Hub
from .store import Store

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
DATA = Path(os.environ.get("TITAN_DATA_DIR", ROOT / "backend" / "data")) / "titan.db"


class SelectBody(BaseModel):
    symbol: str


class PayoutBody(BaseModel):
    percent: float | None = None


class ExperimentalOpenBody(BaseModel):
    symbol: str
    direction: str
    manual: bool = False
    horizon: int = 1
    interval: str = "1m"


class RollbackBody(BaseModel):
    version: str


class AutoBody(BaseModel):
    enabled: bool


def build_app(store: Store | None = None) -> FastAPI:
    db = store or Store(DATA)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.hub = Hub(db)
        app.state.symbol = "BTCUSDT.OTC"
        if os.environ.get("TITAN_CONNECT", "1") == "1":
            await app.state.hub.start()
        yield
        await app.state.hub.stop()

    app = FastAPI(title="TITAN VISION AI", lifespan=lifespan)
    app.add_middleware(PasswordGate)
    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/")
    def index():
        return FileResponse(FRONTEND / "index.html")

    @app.get("/sw.js")
    def service_worker():
        return FileResponse(
            FRONTEND / "sw.js",
            media_type="application/javascript",
            headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"},
        )

    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(FRONTEND / "manifest.webmanifest", media_type="application/manifest+json")

    @app.get("/api/safety")
    def safety():
        return safety_snapshot()

    @app.get("/api/state")
    def state():
        payload = app.state.hub.state()
        payload["selected"] = app.state.symbol
        return payload

    @app.get("/api/assets")
    def assets():
        monitor = app.state.hub.monitoring()
        return {"assets": list(ASSETS), "approved": monitor["approved"], "suspended": monitor["suspended"]}

    @app.post("/api/select")
    def select(body: SelectBody):
        if body.symbol not in ASSETS:
            return {"ok": False, "message": UNKNOWN_ASSET_MESSAGE, "selected": app.state.symbol}
        app.state.symbol = body.symbol
        return {"ok": True, "selected": body.symbol}

    @app.get("/api/candles")
    def candles(symbol: str, interval: str = "1m", day: str | None = None):
        if symbol not in ASSETS:
            raise HTTPException(status_code=400, detail=UNKNOWN_ASSET_MESSAGE)
        if interval not in ("1m", "5m", "15m", "30m", "1h"):
            raise HTTPException(status_code=400, detail="intervalo inválido")
        app.state.hub.interval = interval
        frames = app.state.hub._frames(symbol, interval)
        if day:
            frames = [c for c in frames if session_day(c.open_time_ms) == day]
        return {
            "symbol": symbol,
            "interval": interval,
            "source_note": "Candles da XGlobal. Histórico REST não é marcado como ao vivo.",
            "candles": [c.to_dict() for c in frames],
            "forming": app.state.hub.builders[symbol].snapshot_forming() if interval == "1m" else None,
        }

    @app.get("/api/decisions")
    def decisions(limit: int = 40):
        return {"decisions": app.state.hub.store.recent_decisions(limit)}

    @app.get("/api/paper")
    def paper():
        monitor = app.state.hub.monitoring()
        return app.state.hub.paper.state(monitor["approved"], monitor["suspended"], app.state.hub.artifact.get("correlations") or {}, None)

    @app.post("/api/paper/hypothetical-payout")
    def payout(body: PayoutBody):
        try:
            return app.state.hub.paper.set_hypothetical_payout(body.percent)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/certification")
    def certification():
        assets = app.state.hub.artifact.get("assets") or {}
        return {
            "global": "NOT_CERTIFIED — EVIDÊNCIA INSUFICIENTE",
            "payout": "NÃO AUTENTICADO",
            "blocked": "EV E CERTIFICAÇÃO DE LUCRO BLOQUEADOS — PAYOUT NÃO AUTENTICADO",
            "assets": {symbol: row.get("certificate") for symbol, row in assets.items()},
        }

    @app.get("/api/ranking")
    def ranking():
        return {
            "ranking": app.state.hub.artifact.get("ranking") or [],
            "neural_search": app.state.hub.artifact.get("neural_search"),
            "protocol": app.state.hub.artifact.get("protocol_sha256"),
            "notes": app.state.hub.artifact.get("notes") or [],
        }

    @app.get("/api/plan")
    def plan():
        monitor = app.state.hub.monitoring()
        state = app.state.hub.paper.state(monitor["approved"], monitor["suspended"], app.state.hub.artifact.get("correlations") or {}, None)
        return state["plan"]

    @app.post("/api/models/rollback")
    def rollback(body: RollbackBody):
        raise HTTPException(status_code=403, detail="link público: não altera versão nem controles")

    @app.get("/api/probabilities")
    def probabilities(interval: str = "1m"):
        if interval not in ("1m", "5m", "15m", "30m", "1h"):
            raise HTTPException(status_code=400, detail="intervalo inválido")
        app.state.hub.interval = interval
        return app.state.hub.probability_panel(interval)

    @app.get("/api/experimental")
    def experimental():
        return app.state.hub.experimental.state()

    @app.get("/api/auto")
    def auto_state():
        return app.state.hub.auto.state()

    @app.post("/api/auto")
    def auto_set(body: AutoBody):
        return app.state.hub.auto.set_enabled(body.enabled)

    @app.post("/api/paper/reset")
    def reset_paper():
        return app.state.hub.store.reset_simulation()

    @app.post("/api/experimental/open")
    def open_experimental(body: ExperimentalOpenBody):
        if body.symbol not in ASSETS:
            raise HTTPException(status_code=400, detail=UNKNOWN_ASSET_MESSAGE)
        if body.interval not in ("1m", "5m", "15m", "30m", "1h"):
            raise HTTPException(status_code=400, detail="intervalo inválido")
        if body.direction not in ("COMPRA", "VENDA"):
            raise HTTPException(status_code=400, detail="direção inválida")
        if body.horizon not in (1, 2, 3, 4, 5):
            raise HTTPException(status_code=400, detail="horizonte inválido")
        panel = app.state.hub.probability_panel(body.interval)
        row = next((item for item in panel["rows"] if item.get("symbol") == body.symbol), {})
        if not body.manual and row.get("suggestion") != body.direction:
            return {"opened": False, "reason": row.get("reason") or "AGUARDAR"}
        frames = app.state.hub._frames(body.symbol, body.interval)
        if not frames:
            return {"opened": False, "reason": "sem preço real da XGlobal para registrar"}
        payout = app.state.hub.store.account().get("hypothetical_payout")
        return app.state.hub.experimental.try_open(
            symbol=body.symbol,
            direction=body.direction,
            now_ms=int(__import__("time").time() * 1000),
            horizon=body.horizon,
            entry_close=frames[-1].close,
            interval=body.interval,
            payout_profit_fraction=payout,
            manual=body.manual,
        )

    @app.get("/api/montecarlo")
    def simulation(hit_rate: float | None = None, payout: float | None = None, seed: int = 0, symbol: str = "BTCUSDT.OTC", interval: str = "1m"):
        account = app.state.hub.store.account()
        if payout is None:
            payout = account.get("hypothetical_payout")
        if payout is None:
            raise HTTPException(status_code=400, detail="informe o payout hipotético; ele não está autenticado")
        if hit_rate is None:
            row = ((app.state.hub.probabilities.get("assets") or {}).get(symbol) or {}).get(interval) or {}
            hold = row.get("holdout_suggestions") or {}
            hit_rate = hold.get("hit_rate")
        if hit_rate is None:
            raise HTTPException(status_code=400, detail="sem taxa de acerto medida para esta simulação")
        return monte_carlo(float(hit_rate), float(payout), seed=int(seed))

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        try:
            while True:
                await socket.send_json({"selected": app.state.symbol, **app.state.hub.monitoring()})
                await asyncio.sleep(2)
        except WebSocketDisconnect:
            return

    return app


app = build_app()
