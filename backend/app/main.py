"""API e interface do TITAN VISION AI."""

from __future__ import annotations

import asyncio
import zlib
import os
import tempfile
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from starlette.background import BackgroundTask
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from .candles import session_day
from .filter_monitor import build_filter_monitor_report
from .bridge_routes import build_router as build_bridge_router
from .http_auth import PasswordGate
from .probability import monte_carlo
from .analysis import build_analysis
from .safety import ASSETS, UNKNOWN_ASSET_MESSAGE, safety_snapshot
from .front_n_operational_domain_contract import (
    CONTRACT_VERSION,
    build_runtime_decision_contract,
    evaluate_execution_attempt,
    get_decision_trace,
    get_domain_authorization_matrix,
    get_front_n_guardrails,
    get_trace_registry_metadata,
    is_valid_trace_id,
    list_recent_traces,
    validate_and_finalize_decision_payload,
)
from .front_r_visual_predictive_layer import (
    build_visual_predictive_layer,
    normalize_timeframe,
)
from .front_aa_evidence_governance import build_evidence_center_payload
from .service import Hub
from .goal import build_goal
from .simulation import build_simulation
from .neon_persistence_guard import NeonPersistenceConfig, NeonPersistenceLifecycle
from .store import Store
from .ops_diagnostics import OpsDiagnosticsTracker, SECURITY_HEADERS, resolve_app_commit
from .ultron_ai import UltronOrchestrator
from .ultron_routes import build_ultron_router
from .companion_bridge import CompanionBridge
from .companion_routes import build_companion_router
from .method_discovery import MethodDiscovery, resolve_discovery_db_path
from .shadow_learning import ShadowLearningEngine, resolve_shadow_db_path
from .shadow_learning_routes import build_shadow_learning_router
from .microstructure_shadow import MicrostructureShadowCollector, resolve_microstructure_db_path
from .microstructure_shadow_routes import build_microstructure_shadow_router

ROOT = Path(__file__).resolve().parents[2]
FRONTEND = ROOT / "frontend"
DATA = Path(os.environ.get("TITAN_DATA_DIR", ROOT / "backend" / "data")) / "titan.db"
SHELL_PATHS = {"/", "/sw.js", "/manifest.webmanifest", "/static/app.js", "/static/app.css", "/static/ultron.js", "/static/ultron.css", "/static/lightweight-charts.js"}


def app_commit() -> str:
    return resolve_app_commit()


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
    enabled: bool | None = None
    portfolio_mode: str | None = None


def build_app(
    store: Store | None = None,
    *,
    neon_connector=None,
    neon_config: NeonPersistenceConfig | None = None,
) -> FastAPI:
    owns_store = store is None
    storage_recovery: dict = {"status": "not_owned"}
    if owns_store:
        from .audit_storage import compact_conflict_audit, recover_interrupted

        recover_interrupted(DATA)
    neon_lifecycle = NeonPersistenceLifecycle(config=neon_config, connector=neon_connector)
    if owns_store:
        # Restauração opcional e não-bloqueante antes de abrir o Store local em WAL.
        # Em caso de indisponibilidade do Neon ou DATABASE_URL ausente, o SQLite local
        # continua operando normalmente sem perda ou corrupção de dados.
        neon_lifecycle.bootstrap_restore(DATA)
    else:
        neon_lifecycle.startup_status = "external_store_injected"
    if owns_store:
        from .audit_storage import compact_conflict_audit

        try:
            storage_recovery = compact_conflict_audit(DATA)
        except Exception as exc:
            from .audit_storage import _paths

            # Se uma troca de arquivos ficou incompleta, nao abre um banco parcial.
            if _paths(DATA)["marker"].exists():
                raise
            storage_recovery = {"status": "failed", "error": type(exc).__name__ + ": " + str(exc)[:200]}
        import logging
        logging.getLogger("uvicorn.error").warning("titan storage recovery: %s", storage_recovery)
    db = store or Store(DATA)
    ops_tracker = OpsDiagnosticsTracker(db.path)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.hub = Hub(db)
        app.state.symbol = "BTCUSDT.OTC"
        app.state.neon_persistence = neon_lifecycle
        background = asyncio.create_task(app.state.hub.boot())
        from .collection_gate import SourceCategory, get_gate
        persistence_allowed = get_gate().authorize(
            SourceCategory.PERSISTENCE_EXTERNAL,
            "neon_postgres",
            "snapshot_loop_start",
            "main.lifespan",
        ).allowed
        persistence_task = (
            asyncio.create_task(neon_lifecycle.snapshot_loop(db))
            if (owns_store and persistence_allowed and neon_lifecycle.is_enabled() and neon_lifecycle.config.enable_periodic_loop)
            else None
        )
        app.state.background = background
        app.state.persistence_task = persistence_task
        shadow_task = asyncio.create_task(shadow_engine.loop())
        app.state.shadow_task = shadow_task
        microstructure_task = (
            asyncio.create_task(microstructure_collector.loop()) if microstructure_collector.enabled else None
        )
        app.state.microstructure_task = microstructure_task
        try:
            yield
        finally:
            if microstructure_task is not None:
                microstructure_task.cancel()
                await asyncio.gather(microstructure_task, return_exceptions=True)
            microstructure_collector.close()
            shadow_task.cancel()
            await asyncio.gather(shadow_task, return_exceptions=True)
            shadow_engine.close()
            app.state.hub._stop_scan = True
            background.cancel()
            if persistence_task is not None:
                persistence_task.cancel()
                await asyncio.gather(persistence_task, return_exceptions=True)
            await asyncio.gather(background, return_exceptions=True)
            try:
                await app.state.hub.stop()
                if owns_store and neon_lifecycle.is_enabled():
                    await neon_lifecycle.shutdown_snapshot(db)
            finally:
                if owns_store:
                    db.close()

    app = FastAPI(title="TITAN VISION AI", lifespan=lifespan)
    app.add_middleware(PasswordGate)

    app.state.ops_diagnostics = ops_tracker
    app.state.ultron = UltronOrchestrator(data_dir=db.path.parent, repo_root=ROOT)
    app.state.companion = CompanionBridge(db_path=db.path.parent / "companion_bridge.db")
    shadow_engine = ShadowLearningEngine(resolve_shadow_db_path(db.path.parent), main_store=db)
    shadow_engine.method_discovery = MethodDiscovery(resolve_discovery_db_path(shadow_engine.path))
    app.state.shadow_learning = shadow_engine
    microstructure_collector = MicrostructureShadowCollector(resolve_microstructure_db_path(db.path.parent))
    app.state.microstructure_shadow = microstructure_collector

    @app.middleware("http")
    async def shell_cache(request, call_next):
        try:
            response = await call_next(request)
        except Exception as exc:
            ops_tracker.record_error(request.url.path, type(exc).__name__, str(exc))
            raise
        if request.url.path in SHELL_PATHS:
            response.headers["Cache-Control"] = "no-cache"
        for header_name, header_val in SECURITY_HEADERS.items():
            if header_name == "Content-Security-Policy":
                response.headers[header_name] = header_val
            else:
                response.headers.setdefault(header_name, header_val)
        return response

    app.mount("/static", StaticFiles(directory=FRONTEND), name="static")

    @app.get("/healthz")
    def healthz():
        ops_tracker.record_healthcheck(True)
        return {"ok": True}

    @app.get("/api/ops-diagnostics")
    def ops_diagnostics():
        """Diagnóstico operacional interno, econômico e sob demanda (protegido pelo PasswordGate)."""
        return ops_tracker.snapshot(neon_status=neon_lifecycle.status())

    @app.get("/api/diagnostics/persistence")
    def diagnostics_persistence():
        """Telemetria somente leitura do ciclo de persistência SQLite WAL + guard Neon (sem credenciais)."""
        return neon_lifecycle.status()

    @app.get("/")
    def index():
        version = app_commit()
        html = (FRONTEND / "index.html").read_text(encoding="utf-8")
        html = html.replace('href="/manifest.webmanifest"', f'href="/manifest.webmanifest?v={version}"')
        html = html.replace('href="/static/app.css?v=20261220i"', 'href="/static/app.css"')
        html = html.replace('href="/static/app.css"', f'href="/static/app.css?v={version}&b=20261220i"')
        html = html.replace('src="/static/lightweight-charts.js"', f'src="/static/lightweight-charts.js?v={version}"')
        html = html.replace('src="/static/app.js?v=20261220i"', 'src="/static/app.js"')
        html = html.replace('src="/static/app.js"', f'src="/static/app.js?v={version}&b=20261220i"')
        html = html.replace("<head>", f'<head>\n  <meta name="titan-version" content="{version}" />', 1)
        return HTMLResponse(html, headers={"Cache-Control": "no-cache"})

    @app.get("/api/version")
    def version():
        return {"commit": app_commit()}

    @app.get("/api/diagnostics/storage")
    def diagnostics_storage():
        import shutil

        files = []
        for entry in sorted(db.path.parent.iterdir()):
            if entry.is_file():
                files.append({"name": entry.name, "bytes": entry.stat().st_size})
        usage = shutil.disk_usage(db.path.parent)
        return {
            "recovery": storage_recovery,
            "volume": {"total": usage.total, "used": usage.used, "free": usage.free},
            "files": files,
        }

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
        # Consulta de leitura SOMENTE LOCAL: nunca agenda coleta ou backfill externo.
        frames = app.state.hub._frames(symbol, interval)
        if day:
            frames = [c for c in frames if session_day(c.open_time_ms) == day]
        now_ms = int(time.time() * 1000)
        last_src = str(frames[-1].source) if frames else "XGLOBAL_OBSERVATION"
        candle_dicts = [c.to_dict() for c in frames]
        candle_contract = build_runtime_decision_contract(
            symbol=symbol,
            timeframe=interval,
            horizon=1,
            data_source=last_src,
            source_timestamp=int(frames[-1].open_time_ms) if frames else now_ms,
            available_timestamp=now_ms,
            decision_timestamp=now_ms,
            requested_decision="AGUARDAR",
            now_ms=now_ms,
            candles=candle_dicts,
        )
        return {
            **candle_contract["operational_contract"],
            "symbol": symbol,
            "interval": interval,
            "market_label": candle_contract["market_label"],
            "operational_contract": candle_contract["operational_contract"],
            "contract_version": candle_contract["contract_version"],
            "candle_status": candle_contract["candle_status"],
            "real_orders": 0,
            "live_execution": "DISABLED",
            "source_note": "Candles locais armazenados. Coleta externa bloqueada pelo gate.",
            "offline_mode": True,
            "collection_blocked": True,
            "data_available": bool(frames),
            "last_candle_ms": int(frames[-1].open_time_ms) if frames else None,
            "stale": (not frames) or (now_ms - int(frames[-1].open_time_ms) > 300_000),
            "candles": candle_dicts,
            "forming": app.state.hub.builders[symbol].snapshot_forming() if interval == "1m" else None,
        }

    @app.get("/api/decisions")
    def decisions(limit: int = 40):
        return {"decisions": app.state.hub.live_decisions(limit)}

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
        if body.portfolio_mode is not None:
            try:
                app.state.hub.auto.set_portfolio_mode(body.portfolio_mode)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        if body.enabled is not None:
            app.state.hub.auto.set_enabled(body.enabled)
        return app.state.hub.auto.state()

    @app.post("/api/paper/simulate")
    def simulate_paper():
        return app.state.hub.start_paper_simulation(int(time.time() * 1000))

    @app.post("/api/paper/reset")
    def reset_paper():
        return app.state.hub.start_paper_simulation(int(time.time() * 1000))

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
        now_ms = int(time.time() * 1000)
        attempt = evaluate_execution_attempt(
            {
                "market_domain": row.get("market_domain") or "XGLOBAL_OTC",
                "contract_type": row.get("contract_type") or "OTC_BINARY_OPTION",
                "symbol": body.symbol,
                "timeframe": body.interval,
                "horizon": body.horizon,
                "data_source": row.get("data_source") or "XGLOBAL_OBSERVATION",
                "source_timestamp": row.get("source_timestamp") or now_ms,
                "available_timestamp": row.get("available_timestamp") or now_ms,
                "decision_timestamp": now_ms,
                "cost_status": row.get("cost_status") or "DATA_BLOCKED",
                "decision": body.direction,
                "trace_id": row.get("trace_id") or f"exp-open-{body.symbol}-{now_ms}",
                "execute": True,
            },
            action="EXPERIMENTAL_OPEN",
            now_ms=now_ms,
        )
        return {
            "opened": False,
            "authorized": False,
            "decision": attempt["decision"],
            "reason": attempt["decision_reason"],
            "decision_reason": attempt["decision_reason"],
            "block_reasons": attempt["block_reasons"],
            "market_domain": attempt["market_domain"],
            "contract_type": attempt["contract_type"],
            "cost_status": attempt["cost_status"],
            "market_validation_status": attempt["market_validation_status"],
            "trace_id": attempt["trace_id"],
            "real_orders": attempt["real_orders"],
            "live_execution": attempt["live_execution"],
            "contract": attempt["contract"],
        }

    @app.get("/api/visual-layer")
    def visual_layer(symbol: str = "BTCUSDT.OTC", tf: str = "M1", domain: str | None = None):
        tf_canonical, interval, _ = normalize_timeframe(tf)
        candle_dicts = []
        forming = None
        last_src = None
        hub = getattr(app.state, 'hub', None)
        if hub is not None and symbol in ASSETS:
            frames = hub._frames(symbol, interval)
            candle_dicts = [c.to_dict() for c in frames]
            if frames:
                last_src = str(frames[-1].source)
            if symbol in hub.builders:
                forming = hub.builders[symbol].snapshot_forming()
        return build_visual_predictive_layer(
            symbol=symbol,
            timeframe=tf_canonical,
            candles=candle_dicts,
            forming_candle=forming,
            market_domain=domain,
            data_source=last_src,
        )

    @app.get("/api/evidence-center")
    def evidence_center():
        return build_evidence_center_payload(repo_root=ROOT)

    @app.get("/api/domain-contract")
    def domain_contract():
        return {
            "contract_version": CONTRACT_VERSION,
            "guardrails": get_front_n_guardrails(),
            "domain_authorization_matrix": get_domain_authorization_matrix(),
        }

    @app.get("/api/traces")
    def list_traces(limit: int = 50):
        return {
            "contract_version": CONTRACT_VERSION,
            "registry": get_trace_registry_metadata(),
            "traces": list_recent_traces(limit),
            "real_orders": 0,
            "live_execution": "DISABLED",
        }

    @app.get("/api/traces/{trace_id}")
    def get_trace_by_id(trace_id: str):
        if not is_valid_trace_id(trace_id):
            return JSONResponse(
                status_code=400,
                content={
                    "found": False,
                    "invalid_trace_id": True,
                    "trace_id": trace_id,
                    "storage_mode": "IN_MEMORY_VOLATILE",
                    "persistent": False,
                    "decision": "AGUARDAR",
                    "real_orders": 0,
                    "live_execution": "DISABLED",
                },
            )
        rec = get_decision_trace(trace_id)
        if rec is None:
            return JSONResponse(
                status_code=404,
                content={
                    "found": False,
                    "trace_id": trace_id,
                    "storage_mode": "IN_MEMORY_VOLATILE",
                    "persistent": False,
                    "decision": "AGUARDAR",
                    "real_orders": 0,
                    "live_execution": "DISABLED",
                },
            )
        return {"found": True, **rec}

    @app.post("/api/decisions/validate")
    def validate_decision_endpoint(body: dict):
        return validate_and_finalize_decision_payload(body)

    @app.post("/api/domain-contract/guard")
    def validate_execution_endpoint(body: dict):
        result = evaluate_execution_attempt(body, action=str(body.get("action") or "EXECUTE_ORDER"))
        return JSONResponse(status_code=result["http_status"], content=result)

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

    @app.get("/api/goal")
    def goal(payout_percent: float = 85, fraction_percent: float = 2):
        try:
            return build_goal(app.state.hub.store, payout_percent, fraction_percent)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/api/evolution")
    def evolution_state():
        return app.state.hub.evolution.snapshot()

    @app.get("/api/evolution/export.json")
    def evolution_export():
        evo = app.state.hub.evolution.snapshot()
        evo["decisions"] = app.state.hub.store.auto_decisions()
        return evo

    @app.get("/api/heartbeat")
    def heartbeat():
        view = app.state.hub.scanner.view()
        app.state.hub.note_heartbeat()
        return {"ok": True, "global_state": view.get("global_state"), "cadence_s": 3, "paper_only": True, "real_orders": 0}

    @app.get("/api/scanner")
    def scanner_state():
        from .all_assets_scanner import rank_open_assets

        shadow_db = getattr(getattr(app.state, "shadow_learning", None), "path", None)
        payload = dict(app.state.hub.scanner.view())
        payload["top_ranked"] = rank_open_assets(app.state.hub, "all", shadow_db_path=shadow_db)
        return payload

    @app.get("/api/scanner/top-ranked")
    def scanner_top_ranked(limit: str | None = None, max_active_assets: str | None = None):
        from .all_assets_scanner import rank_open_assets

        shadow_db = getattr(getattr(app.state, "shadow_learning", None), "path", None)
        try:
            return rank_open_assets(
                app.state.hub,
                limit,
                shadow_db_path=shadow_db,
                max_active_assets=max_active_assets,
            )
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail="parâmetro inválido: limit deve ser inteiro >= 0 ou 'all'; max_active_assets deve ser inteiro de 1 a 10",
            )

    @app.get("/api/scanner/top-one")
    def scanner_top_one():
        from .all_assets_scanner import rank_open_assets

        shadow_db = getattr(getattr(app.state, "shadow_learning", None), "path", None)
        return rank_open_assets(app.state.hub, alias_top_one=True, shadow_db_path=shadow_db)

    @app.get("/api/filter-monitor")
    def filter_monitor():
        return build_filter_monitor_report(
            app.state.hub.store,
            certification_status=app.state.hub.auto._latest_cert,
            meta_labeling_snapshot=app.state.hub.auto._latest_meta,
            market_closed_symbols=sorted(getattr(app.state.hub, "market_closed_symbols", None) or set()),
        )

    @app.get("/api/auto/decisions.csv")
    def decisions_csv():
        rows = app.state.hub.store.auto_decisions()
        columns = (
            "decided_at_ms", "symbol", "p_up_1m", "p_up_5m", "p_up_15m", "p_up_30m",
            "chosen_expiry", "action", "direction", "reason", "entry_close", "result", "trade_id",
        )

        def cell(value) -> str:
            text = "" if value is None else str(value)
            if any(mark in text for mark in ",\"\n"):
                return '"' + text.replace('"', '""') + '"'
            return text

        lines = [",".join(columns)]
        for row in rows:
            lines.append(",".join(cell(row.get(column)) for column in columns))
        return Response("\n".join(lines) + "\n", media_type="text/csv")



    @app.get("/api/backup/sqlite")
    def sqlite_backup_download():
        """Baixa snapshot SQLite íntegro; rota protegida pelo PasswordGate."""
        fd, snapshot_path = tempfile.mkstemp(prefix="titan-backup-", suffix=".sqlite3")
        os.close(fd)
        try:
            metadata = db.backup_to(snapshot_path)
            ops_tracker.record_backup(metadata)
        except Exception as exc:
            ops_tracker.record_error("/api/backup/sqlite", type(exc).__name__, str(exc))
            try:
                os.unlink(snapshot_path)
            except FileNotFoundError:
                pass
            raise HTTPException(status_code=500, detail="Não foi possível gerar o backup.") from exc

        return FileResponse(
            snapshot_path,
            media_type="application/vnd.sqlite3",
            filename=f"titan-backup-{int(time.time())}.sqlite3",
            headers={
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
                "X-Titan-Backup-SHA256": metadata["sha256"],
                "X-Titan-Backup-Integrity": metadata["integrity"],
                "X-Titan-Backup-Size": str(metadata["size_bytes"]),
            },
            background=BackgroundTask(os.unlink, snapshot_path),
        )

    @app.get("/api/diagnostics/export")
    def diagnostics_export():
        """Exportação integral, somente leitura e protegida pelo PasswordGate."""
        def compressed_chunks():
            compressor = zlib.compressobj(level=6, wbits=31)
            for chunk in db.iter_diagnostic_export():
                encoded = compressor.compress(chunk.encode("utf-8"))
                if encoded:
                    yield encoded
            tail = compressor.flush()
            if tail:
                yield tail

        return StreamingResponse(
            compressed_chunks(),
            media_type="application/gzip",
            headers={
                "Content-Disposition": 'attachment; filename="titan-diagnostics.json.gz"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.get("/api/analysis")
    def analysis(symbol: str = "BTCUSDT.OTC"):
        if symbol not in ASSETS:
            raise HTTPException(status_code=400, detail=UNKNOWN_ASSET_MESSAGE)
        return build_analysis(app.state.hub, symbol)

    @app.get("/api/simulation")
    def simulation(percent: float = 80):
        if not 0 < percent <= 500:
            raise HTTPException(status_code=400, detail="payout suposto inválido")
        try:
            return build_simulation(app.state.hub.store, percent / 100.0, app.state.hub.probabilities)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.websocket("/ws")
    async def ws(socket: WebSocket):
        await socket.accept()
        ops_tracker.record_ws_connect()
        queue: asyncio.Queue = asyncio.Queue(maxsize=400)
        loop = asyncio.get_running_loop()

        def listener(event: dict) -> None:
            def put() -> None:
                if queue.full():
                    try:
                        queue.get_nowait()
                    except asyncio.QueueEmpty:
                        pass
                try:
                    queue.put_nowait(event)
                except asyncio.QueueFull:
                    return

            try:
                running = asyncio.get_running_loop()
            except RuntimeError:
                running = None
            if running is loop:
                put()
            else:
                loop.call_soon_threadsafe(put)

        hub = app.state.hub
        hub.add_tick_listener(listener)
        try:
            await socket.send_json(
                {
                    "type": "hello",
                    "selected": app.state.symbol,
                    "server_ms": int(time.time() * 1000),
                    **hub.monitoring(),
                }
            )
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=1.0)
                except asyncio.TimeoutError:
                    await socket.send_json(
                        {
                            "type": "heartbeat",
                            "selected": app.state.symbol,
                            "server_ms": int(time.time() * 1000),
                            "connection": hub.status,
                        }
                    )
                    continue
                await socket.send_json(event)
        except (WebSocketDisconnect, RuntimeError, OSError):
            # O cliente pode fechar entre o heartbeat e o envio do próximo tick.
            # Encerra somente esta conexão; a remoção do listener ocorre no finally.
            try:
                await socket.close()
            except Exception:
                pass
            return
        finally:
            ops_tracker.record_ws_disconnect()
            hub.remove_tick_listener(listener)

    @app.get("/api/shadow/modes")
    def shadow_modes_scoreboard():
        """3 modos sombra lado a lado (daily + all_time) com lucro simulado 1.0x. Somente leitura."""
        from .shadow_modes import build_shadow_modes_report
        from .xglobal_asset_catalog import load_bridge_observed_payouts

        shadow_db = getattr(getattr(app.state, "shadow_learning", None), "path", None)
        try:
            payouts = load_bridge_observed_payouts(app.state.hub.store)
        except Exception:
            payouts = {}
        return build_shadow_modes_report(shadow_db, payouts=payouts)

    @app.post("/api/shadow/modes/select")
    def shadow_modes_select(payload: dict | None = None):
        """Seleciona o modo sombra exibido (estritamente sombra; não altera decisão nem envia ordens)."""
        from .shadow_modes import (
            DiscardedShadowMode,
            InvalidShadowMode,
            build_shadow_modes_report,
            set_selected_shadow_mode,
        )
        from .xglobal_asset_catalog import load_bridge_observed_payouts

        shadow_db = getattr(getattr(app.state, "shadow_learning", None), "path", None)
        mode = (payload or {}).get("mode") if isinstance(payload, dict) else None
        try:
            payouts = load_bridge_observed_payouts(app.state.hub.store)
        except Exception:
            payouts = {}
        try:
            set_selected_shadow_mode(shadow_db, mode, payouts=payouts)
        except DiscardedShadowMode as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except InvalidShadowMode as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return build_shadow_modes_report(shadow_db, payouts=payouts)

    @app.post("/api/shadow/modes/reset-epoch")
    def shadow_modes_reset_epoch(payload: dict | None = None):
        """Inicia ciclo limpo do placar sombra a partir de agora (preserva 100% do histórico no banco)."""
        from .shadow_modes import (
            SHADOW_SYSTEM_VERSION,
            build_shadow_modes_report,
            reset_shadow_scoreboard_epoch,
        )
        from .xglobal_asset_catalog import load_bridge_observed_payouts

        shadow_db = getattr(getattr(app.state, "shadow_learning", None), "path", None)
        body = payload if isinstance(payload, dict) else {}
        epoch_ms = body.get("epoch_ms")
        version = body.get("system_version") or SHADOW_SYSTEM_VERSION
        reset_shadow_scoreboard_epoch(
            shadow_db,
            epoch_ms=int(epoch_ms) if epoch_ms is not None else None,
            system_version=str(version),
        )
        try:
            payouts = load_bridge_observed_payouts(app.state.hub.store)
        except Exception:
            payouts = {}
        return build_shadow_modes_report(shadow_db, payouts=payouts)

    # Ponte privada e somente leitura do Tampermonkey (protegida pelo PasswordGate acima).
    app.include_router(build_bridge_router())
    app.include_router(build_ultron_router())
    app.include_router(build_companion_router())
    app.include_router(build_shadow_learning_router())
    app.include_router(build_microstructure_shadow_router())

    return app


app = build_app()
