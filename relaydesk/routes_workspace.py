from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints

from .documents import FILE_BYTES, filename_only
from .exports import plain_markdown
from .models import ModelError
from .retrieval import index_vectors
from .runtime import AppRuntime, Scope

router = APIRouter(tags=["知识库"])


class CreateWorkspace(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=40)]


class DocumentMetadata(BaseModel):
    label: Annotated[str, StringConstraints(strip_whitespace=True, max_length=100)] | None = None
    category: Literal["reference", "runbook", "faq", "incident", "release"] | None = None
    tags: Annotated[list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=24)]],
                    Field(max_length=8)] | None = None
    retired: bool | None = None


def attachment(file: UploadFile) -> tuple[str, bytes]:
    name = filename_only(file.filename or "")
    data = file.file.read(FILE_BYTES + 1)
    if len(data) > FILE_BYTES:
        raise HTTPException(413, "文件大小超过 8 MiB。")
    if not name or not data:
        raise HTTPException(422, "请选择有内容的文件。")
    return name, data


@router.get("/api/workspaces")
def workspaces(runtime: AppRuntime):
    return {"workspaces": runtime.store.workspaces(),
            "chat": bool(runtime.gateway.chat_model), "vectors": bool(runtime.gateway.embedding_model)}


@router.post("/api/workspaces", status_code=201)
def create_workspace(request: CreateWorkspace, runtime: AppRuntime):
    return runtime.store.create_workspace(request.name)


@router.get("/api/workspaces/{workspace}/summary")
def summary(scope: Scope):
    docs = scope.store.documents(scope.id, scope.runtime.gateway.vector_namespace)
    active = [doc for doc in docs if not doc["retired"]]
    with scope.store.connect() as conn:
        counts = conn.execute("""
            SELECT
                (SELECT count(*) FROM threads WHERE workspace = ? AND archived = 0) AS threads,
                (SELECT count(*) FROM memories WHERE workspace = ? AND status = 'active') AS memories,
                (SELECT count(*) FROM memories WHERE workspace = ? AND status = 'pending') AS pending_memories,
                (SELECT count(*) FROM jobs WHERE workspace = ? AND status IN ('queued', 'running')) AS active_jobs,
                (SELECT count(*) FROM jobs WHERE workspace = ? AND status = 'failed') AS failed_jobs,
                (SELECT count(*) FROM jobs WHERE workspace = ? AND status = 'succeeded') AS completed_jobs
        """, (scope.id,) * 6).fetchone()
    return {**dict(counts), "documents": len(active), "retired_documents": len(docs) - len(active),
            "chunks": sum(doc["chunks"] for doc in active), "vectorized": sum(doc["vectorized"] for doc in active)}


@router.get("/api/workspaces/{workspace}/documents")
def documents(scope: Scope):
    return scope.store.documents(scope.id, scope.runtime.gateway.vector_namespace)


@router.post("/api/workspaces/{workspace}/documents")
def upload(scope: Scope, file: UploadFile):
    # Keep the original synchronous API for CLI and integration callers.
    scope.writable()
    name, data = attachment(file)
    return scope.runtime.ingest(scope.id, name, data)


@router.get("/api/workspaces/{workspace}/documents/{document_id}")
def document(scope: Scope, document_id: str):
    chunks = scope.store.chunks(scope.id, document_id=document_id, include_retired=True)
    if not chunks:
        raise HTTPException(404, "找不到此文档。")
    return {"id": document_id, "name": chunks[0]["name"], "label": chunks[0]["label"], "retired": bool(chunks[0]["retired"]),
            "chunks": [{key: chunk[key] for key in ("id", "location", "text")} for chunk in chunks]}


@router.patch("/api/workspaces/{workspace}/documents/{document_id}")
def update_document(scope: Scope, document_id: str, request: DocumentMetadata):
    scope.writable()
    if not request.model_dump(exclude_none=True):
        raise ValueError("请提供要修改的文档属性。")
    tags = list(dict.fromkeys(request.tags)) if request.tags is not None else None
    if not scope.store.update_document(scope.id, document_id, request.label, request.category, tags, request.retired):
        raise HTTPException(404, "找不到此文档。")
    return {"id": document_id, **request.model_dump(exclude_none=True)}


@router.delete("/api/workspaces/{workspace}/documents/{document_id}", status_code=204)
def delete(scope: Scope, document_id: str):
    scope.writable()
    if not scope.store.delete_document(scope.id, document_id):
        raise HTTPException(404, "找不到此文档。")


@router.post("/api/workspaces/{workspace}/vectors")
def vectorize(scope: Scope):
    gateway = scope.runtime.gateway
    if not gateway.embedding_model:
        raise HTTPException(409, "请先配置向量模型。")
    try:
        return index_vectors(scope.store, scope.id, gateway)
    except ModelError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/api/workspaces/{workspace}/search")
def search(scope: Scope, q: Annotated[str, Query(min_length=2, max_length=200)],
           limit: Annotated[int, Query(ge=1, le=20)] = 8,
           strategy: Literal["hybrid", "bm25", "vector", "graph"] = "hybrid"):
    index = scope.runtime.assistant.indexes.get(scope.id)
    if strategy == "graph":
        knowledge = index.knowledge
        walk = knowledge.walk(q)
        return {"strategy": strategy, "seeds": [knowledge.names[key] for key in walk.seeds], "intent": walk.intent,
                "paths": [[knowledge.describe(edge) for edge in path] for path in walk.paths[:limit]],
                "truncated": walk.truncated or len(walk.paths) > limit}
    result = index.search(q, limit, strategy)
    return {"strategy": strategy, "lexical": result.lexical, "semantic": result.semantic,
            "degraded": result.degraded, "vector_backend": result.vector_backend,
            "hits": [{key: hit.chunk[key] for key in ("id", "document_id", "name", "label", "location", "text")}
                     | {"channels": hit.channels, "score": round(hit.score, 5)} for hit in result.hits]}


@router.get("/api/workspaces/{workspace}/wiki")
def wiki(scope: Scope, q: Annotated[str, Query(max_length=100)] = "",
        offset: Annotated[int, Query(ge=0)] = 0, limit: Annotated[int, Query(ge=1, le=50)] = 24):
    return scope.runtime.assistant.indexes.get(scope.id).knowledge.pages(q, offset, limit)


@router.get("/api/workspaces/{workspace}/wiki/{topic}")
def wiki_topic(scope: Scope, topic: str, offset: Annotated[int, Query(ge=0)] = 0,
              limit: Annotated[int, Query(ge=1, le=50)] = 24):
    return scope.runtime.assistant.indexes.get(scope.id).knowledge.page(topic, offset=offset, limit=limit)


@router.get("/api/workspaces/{workspace}/wiki/{topic}/markdown")
def wiki_markdown(scope: Scope, topic: str):
    page = scope.runtime.assistant.indexes.get(scope.id).knowledge.page(topic, limit=100)
    lines = [f"# {plain_markdown(page['title'])}", ""]
    for kind, values in page["alternatives"].items():
        lines.append(f"- {plain_markdown(kind)}有不同记录 · {plain_markdown('、'.join(values))}")
    for edge in page["relations"]:
        source = edge["source"]
        source_label = f"[{plain_markdown(edge['from']['title'])}](wiki-{edge['from']['id']}.md)"
        target_label = f"[{plain_markdown(edge['to']['title'])}](wiki-{edge['to']['id']}.md)"
        lines.extend((f"## {source_label} → {edge['relation']} → {target_label}", "",
                      f"- 出处 · {plain_markdown(source['name'])} / {plain_markdown(source['location'])}",
                      f"> {plain_markdown(source['quote'])}", ""))
    if page["total"] > len(page["relations"]):
        lines.append("本页导出前 100 条关系。完整记录可在工作台分页查看。")
    return Response("\n".join(lines) + "\n", media_type="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="wiki-{topic}.md"'})
