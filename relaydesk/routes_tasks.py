import asyncio
from time import monotonic
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from .jobs import TERMINAL
from .routes_assistant import Offset, PageSize, RequestKey
from .routes_workspace import attachment
from .runtime import Scope
from .store import document_identity, encode

router = APIRouter(tags=["任务队列"])
JobStatus = Literal["queued", "running", "succeeded", "failed", "canceled"]


class JobChange(BaseModel):
    action: Literal["retry", "cancel"]


@router.post("/api/workspaces/{workspace}/jobs/uploads", status_code=202)
def enqueue_upload(scope: Scope, file: UploadFile, key: RequestKey = None):
    scope.writable()
    name, data = attachment(file)
    subject, _ = document_identity(scope.id, data)
    return scope.runtime.queue.enqueue(scope.id, "upload", name, {"name": name},
                                       subject=subject, attachment=data, request_key=key)


@router.post("/api/workspaces/{workspace}/jobs/vectors", status_code=202)
def enqueue_vectors(scope: Scope, key: RequestKey = None):
    if not scope.runtime.gateway.embedding_model:
        raise HTTPException(409, "请先配置向量模型。")
    return scope.runtime.queue.enqueue(scope.id, "vectors", "补建向量索引", {},
                                       subject="workspace-index", request_key=key)


@router.get("/api/workspaces/{workspace}/jobs")
def jobs(scope: Scope, status: JobStatus | None = None, limit: PageSize = 30, offset: Offset = 0):
    return scope.runtime.queue.list(scope.id, status, limit, offset)


@router.post("/api/workspaces/{workspace}/jobs/wiki", status_code=202)
def enqueue_wiki(scope: Scope, key: RequestKey = None):
    return scope.runtime.wiki.enqueue(scope.id, key=key)


@router.get("/api/workspaces/{workspace}/jobs/metrics")
def metrics(scope: Scope):
    return scope.runtime.queue.metrics(scope.id)


@router.get("/api/workspaces/{workspace}/jobs/{job_id}")
def job(scope: Scope, job_id: str):
    item = scope.runtime.queue.get(scope.id, job_id)
    if item is None:
        raise HTTPException(404, "找不到此任务。")
    return item


@router.patch("/api/workspaces/{workspace}/jobs/{job_id}")
def update_job(scope: Scope, job_id: str, request: JobChange):
    item = scope.runtime.queue.change(scope.id, job_id, request.action)
    if item is None:
        raise HTTPException(404, "找不到此任务。")
    return item


@router.get("/api/workspaces/{workspace}/jobs/{job_id}/events")
async def events(scope: Scope, job_id: str, request: Request,
                 after: Annotated[int, Query(ge=0, le=9_000_000_000_000_000)] = 0,
                 last_id: Annotated[str | None, Header(alias="Last-Event-ID")] = None):
    queue = scope.runtime.queue
    exists = await run_in_threadpool(queue.get, scope.id, job_id)
    if not exists:
        raise HTTPException(404, "找不到此任务。")
    if last_id and last_id.isdecimal() and len(last_id) <= 16:
        after = max(after, int(last_id))

    async def stream():
        cursor = after
        heartbeat = monotonic()
        deadline = heartbeat + 25
        while monotonic() < deadline and not await request.is_disconnected():
            state, updates = await run_in_threadpool(queue.events, scope.id, job_id, cursor)
            if not state:
                return
            for event in updates:
                cursor = event["seq"]
                yield f"id: {cursor}\nevent: stage\ndata: {encode(event)}\n\n"
            if state["status"] in TERMINAL and len(updates) < 100:
                yield f"event: done\ndata: {encode(state)}\n\n"
                return
            if len(updates) >= 100:
                continue
            if monotonic() - heartbeat >= 9:
                yield ": heartbeat\n\n"
                heartbeat = monotonic()
            await asyncio.sleep(0.25)

    return StreamingResponse(stream(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
