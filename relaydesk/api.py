from contextlib import asynccontextmanager
from os import getenv
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .incidents import IncidentConflict
from .jobs import QueueConflict
from .memory import MemoryConflict
from .models import Gateway, environment
from .routes_assistant import router as assistant_router
from .routes_incidents import router as incidents_router
from .routes_reports import router as reports_router
from .routes_tasks import router as jobs_router
from .routes_workspace import router as workspace_router
from .runtime import DEMO, UI, Runtime, load_demo
from .store import StaleThread


def create_app(db_path: Path | None = None, gateway: Gateway | None = None, *, embedded_worker: bool = True,
               pgvector_dsn: str | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        path, model = (db_path, gateway) if db_path is not None and gateway is not None else environment()
        dsn = pgvector_dsn if pgvector_dsn is not None else getenv("RELAYDESK_PGVECTOR_DSN", "")
        runtime = await run_in_threadpool(Runtime, db_path or path, gateway or model, dsn)
        app.state.runtime = runtime
        if embedded_worker:
            runtime.worker.start()
        try:
            yield
        finally:
            if embedded_worker:
                await run_in_threadpool(runtime.worker.stop)
            await run_in_threadpool(runtime.close)

    app = FastAPI(title="RelayDesk", version="3.0.0", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])

    @app.middleware("http")
    async def local_writes(request: Request, call_next):
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            host = request.headers.get("host")
            if request.headers.get("sec-fetch-site") == "cross-site" or (
                origin and origin not in (f"http://{host}", f"https://{host}")
            ):
                return JSONResponse({"detail": "请从 RelayDesk 本地工作台发起操作。"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api/") and response.media_type != "text/event-stream":
            response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.exception_handler(MemoryConflict)
    async def memory_conflict(_request: Request, exc: MemoryConflict):
        return JSONResponse({"detail": str(exc), "conflicting_id": exc.conflicting_id}, status_code=409)

    @app.exception_handler(QueueConflict)
    @app.exception_handler(IncidentConflict)
    @app.exception_handler(StaleThread)
    async def conflict(_request: Request, exc: Exception):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(LookupError)
    async def missing(_request: Request, exc: LookupError):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(ValueError)
    async def bad_request(_request: Request, exc: ValueError):
        return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.get("/", include_in_schema=False)
    def home():
        return FileResponse(UI / "index.html", headers={"Cache-Control": "no-cache"})

    @app.get("/api/health", tags=["运行"])
    def health(request: Request):
        worker = request.app.state.runtime.worker
        return {"status": "ok", "worker": "embedded" if embedded_worker else "external",
                "worker_threads": sum(thread.is_alive() for thread in worker.threads)}

    app.include_router(workspace_router)
    app.include_router(assistant_router)
    app.include_router(jobs_router)
    app.include_router(incidents_router)
    app.include_router(reports_router)
    app.mount("/assets", StaticFiles(directory=UI), name="assets")
    return app


app = create_app()
