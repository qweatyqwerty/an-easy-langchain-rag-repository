from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints

from .exports import plain_markdown
from .memory import Kind, draft
from .runtime import Scope
from .store import StaleThread

router = APIRouter(tags=["助手与记忆"])
ShortName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=70)]
Customer = Annotated[str, Query(max_length=40, pattern=r"^[a-zA-Z0-9_-]*$")]
PageSize = Annotated[int, Query(ge=1, le=100)]
Offset = Annotated[int, Query(ge=0, le=5000)]
RequestKey = Annotated[str | None, Header(alias="Idempotency-Key", min_length=8, max_length=100)]


class Ask(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=900)]
    revision: Annotated[int, Field(ge=0)]
    quick: bool = False
    mode: Literal["lookup", "triage", "graph", "wiki"] = "lookup"
    document_ids: Annotated[list[Annotated[str, StringConstraints(min_length=32, max_length=32)]],
                            Field(max_length=20)] = []


class ThreadUpdate(BaseModel):
    title: ShortName | None = None
    archived: bool | None = None


class MemoryBody(BaseModel):
    kind: Kind
    title: ShortName
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=600)]


class MemoryEdit(BaseModel):
    revision: Annotated[int, Field(ge=1)]
    entry: MemoryBody | None = None
    action: Literal["approve", "dismiss"] | None = None
    replace_id: str | None = None


class MemorySettings(BaseModel):
    remember_explicit: bool
    suggest_with_model: bool


def get_thread(scope: Scope, thread_id: str, customer: str) -> dict:
    thread = scope.store.thread(scope.id, thread_id)
    if thread is None or thread["customer"] != customer:
        raise HTTPException(404, "找不到此会话。")
    return thread


@router.get("/api/workspaces/{workspace}/customers")
def customers(scope: Scope):
    with scope.store.connect() as conn:
        rows = conn.execute("""
            SELECT customer FROM threads WHERE workspace = ? AND customer != ''
            UNION SELECT customer FROM memories WHERE workspace = ? AND customer != ''
            ORDER BY customer
        """, (scope.id, scope.id))
        return [row[0] for row in rows]


@router.post("/api/workspaces/{workspace}/threads", status_code=201)
def new_thread(scope: Scope, customer: Customer = ""):
    return scope.store.create_thread(scope.id, customer)


@router.get("/api/workspaces/{workspace}/threads")
def threads(scope: Scope, archived: bool = False, q: Annotated[str, Query(max_length=70)] = "",
            limit: PageSize = 30, offset: Offset = 0, customer: Customer = ""):
    return scope.store.threads(scope.id, archived, q, limit, offset, customer)


@router.get("/api/workspaces/{workspace}/threads/{thread_id}")
def read_thread(scope: Scope, thread_id: str, customer: Customer = ""):
    return get_thread(scope, thread_id, customer)


@router.patch("/api/workspaces/{workspace}/threads/{thread_id}")
def patch_thread(scope: Scope, thread_id: str, request: ThreadUpdate, customer: Customer = ""):
    get_thread(scope, thread_id, customer)
    if request.title is None and request.archived is None:
        raise ValueError("请提供要更改的会话字段。")
    if not scope.store.update_thread(scope.id, thread_id, request.title, request.archived):
        raise HTTPException(404, "找不到此会话。")
    return get_thread(scope, thread_id, customer)


@router.post("/api/workspaces/{workspace}/threads/{thread_id}/turns")
def ask(scope: Scope, thread_id: str, request: Ask, customer: Customer = ""):
    thread = get_thread(scope, thread_id, customer)
    if thread["active_job"]:
        raise StaleThread("会话已有进行中的任务。")
    assistant = scope.runtime.assistant
    prepared = assistant.prepare(scope.id, thread_id, request.model_dump())
    return assistant.commit(scope.id, prepared)


@router.post("/api/workspaces/{workspace}/threads/{thread_id}/runs", status_code=202)
def enqueue_turn(scope: Scope, thread_id: str, request: Ask, key: RequestKey = None, customer: Customer = ""):
    get_thread(scope, thread_id, customer)
    return scope.runtime.queue.enqueue(scope.id, "turn", request.question[:72], request.model_dump(),
                                       subject=thread_id, request_key=key)


@router.get("/api/workspaces/{workspace}/threads/{thread_id}/notes/{revision}")
def export_notes(scope: Scope, thread_id: str, revision: int, customer: Customer = ""):
    thread = get_thread(scope, thread_id, customer)
    turn = next((entry for entry in thread["turns"] if entry["revision"] == revision), None)
    if not turn:
        raise HTTPException(404, "找不到此轮会话。")
    result = turn["result"]
    lines = ["# 轻答 排查笔记", "", "## 问题", "", plain_markdown(turn["question"]), "", "## 资料结论", ""]
    for claim in result["claims"]:
        lines.append(f"- {plain_markdown(claim['text'])}")
        for source in claim["sources"]:
            lines.append(f"  - {plain_markdown(source['name'])} / {plain_markdown(source['location'])}")
    if result.get("memory_notes"):
        lines += ["", "## 工作区记忆", ""]
        lines.extend(f"- {plain_markdown(note['title'])}：{plain_markdown(note['content'])}"
                     for note in result["memory_notes"])
    if result["gaps"]:
        lines += ["", "## 待核对", ""]
        lines.extend(f"- {plain_markdown(gap)}" for gap in result["gaps"])
    return Response("\n".join(lines) + "\n", media_type="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="qingda-turn-{revision}.md"'})


@router.get("/api/workspaces/{workspace}/memory-settings")
def memory_settings(scope: Scope):
    return scope.runtime.assistant.memories.settings(scope.id)


@router.put("/api/workspaces/{workspace}/memory-settings")
def save_memory_settings(scope: Scope, request: MemorySettings):
    if request.suggest_with_model and not scope.runtime.gateway.chat_model:
        raise ValueError("配置聊天模型后可以开启模型建议。")
    return scope.runtime.assistant.memories.update_settings(scope.id, request.remember_explicit,
                                                           request.suggest_with_model)


@router.get("/api/workspaces/{workspace}/memories")
def memories(scope: Scope, status: Literal["pending", "active", "dismissed", "replaced"] | None = None,
             q: Annotated[str, Query(max_length=70)] = "", limit: PageSize = 40, offset: Offset = 0, customer: Customer = ""):
    records = scope.runtime.assistant.memories.list(scope.id, status, q, limit + 1, offset, customer)
    return {"items": records[:limit], "more": len(records) > limit}


@router.post("/api/workspaces/{workspace}/memories", status_code=201)
def create_memory(scope: Scope, request: MemoryBody, customer: Customer = ""):
    return scope.runtime.assistant.memories.create(scope.id, draft(**request.model_dump()), customer)


@router.patch("/api/workspaces/{workspace}/memories/{memory_id}")
def revise_memory(scope: Scope, memory_id: str, request: MemoryEdit, customer: Customer = ""):
    if not (request.entry or request.action):
        raise ValueError("请提供记忆内容或审核操作。")
    entry = draft(**request.entry.model_dump()) if request.entry else None
    updated = scope.runtime.assistant.memories.revise(scope.id, memory_id, request.revision,
                                                     entry, request.action, request.replace_id, customer)
    if updated is None:
        raise HTTPException(404, "找不到此记忆。")
    return updated


@router.delete("/api/workspaces/{workspace}/memories/{memory_id}", status_code=204)
def remove_memory(scope: Scope, memory_id: str, revision: Annotated[int, Query(ge=1)], customer: Customer = ""):
    if not scope.runtime.assistant.memories.delete(scope.id, memory_id, revision, customer):
        raise HTTPException(404, "找不到此记忆。")
