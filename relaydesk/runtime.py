import json
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated

from fastapi import Depends, HTTPException, Request

from .assistant import Assistant
from .documents import filename_only
from .jobs import Lease, Queue, RetryableJob, Worker
from .memory import model_proposal
from .models import Gateway, ModelError
from .reports import Reports
from .retrieval import IndexCache, index_vectors
from .store import Store
from .wiki_model import ModelWiki

PACKAGE = Path(__file__).resolve().parent
DEMO = PACKAGE / "demo"
GRAPH_DEMO = PACKAGE / "graph_demo"
UI = PACKAGE / "web"


def load_demo(store: Store) -> None:
    unlabelled = {item["id"] for item in store.documents("demo") if not item["label"]}
    for path in sorted(DEMO.glob("*.md")):
        contents = path.read_bytes()
        record = store.ingest("demo", path.name, contents)
        if not record["duplicate"] or record["id"] in unlabelled:
            title = contents.splitlines()[0].decode("utf-8").removeprefix("# ")
            store.update_document("demo", record["id"], title,
                                  "release" if path.name.endswith("release.md") else "runbook")


def load_graph_demo(store: Store) -> None:
    if store.workspace("graph-demo"):
        for path in sorted(GRAPH_DEMO.glob("*.md")):
            store.ingest("graph-demo", path.name, path.read_bytes())


class Runtime:
    def __init__(self, path: Path, gateway: Gateway, pgvector_dsn: str = ""):
        self.store = Store(path)
        self.gateway = gateway
        load_demo(self.store)
        load_graph_demo(self.store)
        self.pgvector = None
        if pgvector_dsn:
            try:
                from .pgvectors import PgVector
            except ImportError as exc:
                raise RuntimeError("请先安装 requirements-relaydesk-pgvector.txt。") from exc
            self.pgvector = PgVector(pgvector_dsn)
        self.queue = Queue(self.store)
        self.wiki = ModelWiki(self.store, gateway, self.queue)
        self.assistant = Assistant(self.store, gateway, IndexCache(self.store, gateway, self.pgvector), self.wiki)
        self.reports = Reports(self.store)
        self.worker = Worker(self.queue, self.run)

    def close(self) -> None:
        if self.pgvector is not None:
            self.pgvector.close()

    def ingest(self, workspace: str, name: str, data: bytes) -> dict:
        result = self.store.ingest(workspace, filename_only(name), data)
        if not result["duplicate"]:
            self.wiki.schedule(workspace)
        if self.gateway.embedding_model:
            try:
                result["vectors"] = index_vectors(self.store, workspace, self.gateway, result["id"])
            except ModelError:
                result["notice"] = "文档已入库，向量生成未完成。可重试向量索引。"
        return result

    def run(self, lease: Lease) -> None:
        if lease.kind == "turn":
            self._turn(lease)
            return
        if lease.kind == "report":
            self.reports.generate(self.queue, lease)
            return
        if lease.kind == "memory":
            self._extract_memory(lease)
            return
        if lease.kind == "wiki":
            self.wiki.run(lease)
            return
        if lease.kind == "upload":
            self.queue.progress(lease, "extract", {"name": lease.payload["name"]})
            result = self.ingest(lease.workspace, lease.payload["name"], lease.attachment or b"")
            self.queue.progress(lease, "indexed", {"document_id": result["id"], "duplicate": result["duplicate"]})
        else:
            result = self._vectors(lease)
        self.queue.finish(lease, result)

    def _turn(self, lease: Lease) -> None:
        def report(event: dict):
            self.queue.progress(lease, event["step"], {k: v for k, v in event.items() if k != "step"})

        prepared = self.assistant.prepare(lease.workspace, lease.subject, lease.payload, report)
        self.assistant.commit(lease.workspace, prepared, self.queue, lease)

    def _extract_memory(self, lease: Lease) -> None:
        memories = self.assistant.memories
        thread_id, revision = lease.payload["thread_id"], lease.payload["revision"]
        with self.store.connect() as conn:
            turn = conn.execute("""
                SELECT t.question, t.result, h.customer FROM turns t JOIN threads h ON h.id = t.thread_id
                WHERE h.workspace = ? AND t.thread_id = ? AND t.revision = ?
            """, (lease.workspace, thread_id, revision)).fetchone()
        if not turn or json.loads(turn["result"]).get("memory_job") != lease.id:
            raise LookupError("找不到关联的会话消息。")
        if not memories.settings(lease.workspace)["suggest_with_model"]:
            self.queue.finish(lease, {"notice": "工作区已关闭自动提炼。"})
            return
        if not self.gateway.chat_model:
            raise ValueError("请配置聊天模型后重试记忆提炼。")
        candidates = memories.context(lease.workspace, turn["question"], self.gateway, turn["customer"])
        self.queue.progress(lease, "memory_suggestion", {"matched": len(candidates.records), "semantic": len(candidates.semantic)})
        try:
            entry = model_proposal(self.gateway, turn["question"], candidates.records, retry_on_error=True)
        except ModelError as exc:
            raise RetryableJob(str(exc)) from exc
        with self.store.connect(write=True) as conn:
            self.queue.assert_owned(conn, lease)
            enabled = conn.execute("SELECT suggest_with_model FROM memory_settings WHERE workspace = ?",
                                   (lease.workspace,)).fetchone()
            result = {"notice": "没有需要审核的新记忆。"}
            if not enabled or not enabled[0]:
                result["notice"] = "工作区已关闭自动提炼。"
            elif entry:
                if not memories.still_current(conn, lease.workspace, candidates.reference_ids()):
                    raise RetryableJob("相关记忆在提炼期间发生变化，等待重新核对。")
                proposal = memories.propose(conn, lease.workspace, entry, thread_id, revision)
                if proposal and proposal["status"] == "pending":
                    result = {"proposal": {key: proposal[key] for key in ("id", "title", "status")},
                              "notice": f'「{proposal["title"]}」已列入待确认。'}
                elif proposal is None:
                    result["notice"] = "工作区记忆条数已达上限。"
            self.queue.complete(conn, lease, result)

    def _vectors(self, lease: Lease) -> dict:
        if not self.gateway.embedding_model:
            raise ValueError("服务尚未配置向量模型。")
        indexed = 0
        for _ in range(24):
            try:
                batch = index_vectors(self.store, lease.workspace, self.gateway)
            except ModelError as exc:
                raise RetryableJob(str(exc)) from exc
            indexed += batch["indexed"]
            self.queue.progress(lease, "embedding", {"indexed": indexed, "remaining": batch["remaining"]})
            if batch["remaining"] == 0:
                return {"indexed": indexed, "remaining": 0}
        return {"indexed": indexed, "remaining": batch["remaining"]}


@dataclass(frozen=True)
class Workspace:
    id: str
    read_only: bool
    runtime: Runtime

    @property
    def store(self) -> Store:
        return self.runtime.store

    def writable(self) -> None:
        if self.read_only:
            raise HTTPException(403, "演示资料只读，可在其他知识库管理自己的资料。")


def get_runtime(request: Request) -> Runtime:
    return request.app.state.runtime


def get_workspace(workspace: str, request: Request) -> Workspace:
    runtime = get_runtime(request)
    record = runtime.store.workspace(workspace)
    if record is None:
        raise HTTPException(404, "找不到此知识库。")
    return Workspace(workspace, record["read_only"], runtime)


Scope = Annotated[Workspace, Depends(get_workspace)]
AppRuntime = Annotated[Runtime, Depends(get_runtime)]
