import re
import os
from . import apple_store
from .graph_recall import GraphRecall
from copy import deepcopy
from time import monotonic
from collections.abc import Callable
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

from .jobs import Lease, Queue, QueueConflict
from .memory import EXPLICIT, RECALL, Draft, Memories, explicit_draft
from .models import Gateway
from .retrieval import Index, IndexCache
from .store import StaleThread, Store
from .workflow import FOLLOW_UP, answer

if TYPE_CHECKING:
    from .wiki_model import ModelWiki

FORMAT_CHECKLIST = re.compile(r"清单|条目|要点|分点|checklist", re.I)


@dataclass
class Prepared:
    thread: dict
    question: str
    result: dict
    proposal: Draft | None = None
    extract_memory: bool = False


class Assistant:
    def __init__(self, store: Store, gateway: Gateway, indexes: IndexCache | None = None,
                 wiki: "ModelWiki | None" = None):
        self.store = store
        self.gateway = gateway
        self.memories = Memories(store)
        self.indexes = indexes if indexes is not None else IndexCache(store, gateway)
        self.wiki = wiki

    def prepare(self, workspace: str, thread_id: str, payload: dict,
                on_step: Callable[[dict], None] | None = None) -> Prepared:
        thread = self.store.thread(workspace, thread_id)
        if not thread:
            raise LookupError("找不到此会话。")
        if thread["revision"] != payload["revision"]:
            raise StaleThread("会话已变化，请刷新后发送。")
        if thread["archived"]:
            raise StaleThread("请先恢复已归档的会话。")
        if thread["revision"] >= 60:
            raise StaleThread("会话已达到 60 轮，请开始新会话。")
        scope = set(payload.get("document_ids") or [])
        question, mode = payload["question"], payload.get("mode", "lookup")
        settings = self.memories.settings(workspace)
        if EXPLICIT.search(question):
            prepared = self._explicit(thread, question, mode, settings["remember_explicit"])
            if on_step:
                on_step(prepared.result["trace"][0])
            return prepared
        context = self.memories.context(workspace, question, self.gateway, thread["customer"])
        if context.recall:
            result = self._recall(context.records, mode)
            if context.semantic:
                result["trace"][0]["semantic"] = len(context.semantic)
            if on_step:
                on_step(result["trace"][0])
            return Prepared(thread, question, result)
        recent = [turn["question"] for turn in reversed(thread["turns"][-4:])
                  if not EXPLICIT.search(turn["question"]) and not RECALL.search(turn["question"])]
        previous = next((item for item in recent if not FOLLOW_UP.search(item)), recent[0] if recent else "")
        if not scope and mode == "lookup" and workspace == os.getenv("APPLE_SUPPORT_WORKSPACE"):
            live = apple_store.lookup(question, previous)
            if live:
                if on_step:
                    on_step(live["trace"][0])
                return Prepared(thread, question, live)
        if scope:
            chunks = self.store.chunks(workspace, self.gateway.vector_namespace)
            chunks = [chunk for chunk in chunks if chunk["document_id"] in scope]
            if scope - {chunk["document_id"] for chunk in chunks}:
                raise ValueError("限定的资料已停用、移除或不属于当前知识库。")
            index = Index(chunks, self.gateway)
        else:
            index = self.indexes.get(workspace)
        wiki_search = self.wiki.snapshot(workspace).search if self.wiki and mode == "wiki" else None
        if mode in ("lookup", "triage"):
            wiki_search = GraphRecall(index, self.wiki.snapshot(workspace) if self.wiki else None)
        # Preserve hybrid retrieval while skipping generative rewriting and drafting.
        gateway = replace(self.gateway, chat_model="") if payload.get("quick") else self.gateway
        result = None
        original_trace = None
        cacheable = not scope and mode == "lookup"
        key = (workspace, thread["customer"], question, previous, gateway.chat_model, getattr(wiki_search, "version", None),
               tuple((m["id"], m["revision"]) for m in context.records))
        if cacheable:
            with index.answer_lock:
                cached = index.answers.get(key)
                if cached and monotonic() - cached[0] < 300:
                    result = deepcopy(cached[1])
                    index.answers.move_to_end(key)
        if result is None:
            result = answer(index, gateway, question, mode, previous, context=context, document_scope=scope,
                            on_step=on_step, wiki_search=wiki_search)
            if cacheable and result["status"] == "answered" and not any(
                step.get("fallback") or step.get("method") == "fallback"
                or any(row.get("degraded") for row in step.get("retrieval", [])) for step in result["trace"]
            ):
                with index.answer_lock:
                    index.answers[key] = (monotonic(), deepcopy(result))
                    if len(index.answers) > 64:
                        index.answers.popitem(last=False)
        else:
            original_trace = result["trace"]
            result["cached"] = True
            result["trace"] = [{"step": "compose", "method": "cache", "ms": 0}]
            if on_step:
                on_step(result["trace"][0])
        result["mode"] = mode
        result["quick"] = bool(payload.get("quick"))
        preference = any(item["kind"] == "preference" and FORMAT_CHECKLIST.search(item["content"])
                         for item in context.records)
        steps = original_trace or result["trace"]
        modeled = any(step.get("method") == "model" for step in steps if step["step"] == "compose")
        aliases = next((step.get("aliases", []) for step in steps if step["step"] == "plan"), [])
        background = self._notes([item for item in context.records if item["kind"] == "fact"][:3])
        background_ids = {item["id"] for item in background}
        result["memory_context"] = [item for item in context.reference_ids()
                                    if (modeled or item["id"] in aliases or
                                        item["id"] in background_ids or
                                        (item["kind"] == "preference" and preference))]
        result["memory_background"] = background
        result["answer_style"] = "checklist" if preference else "standard"
        result["document_ids"] = sorted(scope)
        extract = settings["suggest_with_model"] and bool(self.gateway.chat_model) and len(question) >= 12
        return Prepared(thread, question, result, extract_memory=extract)

    @staticmethod
    def _explicit(thread: dict, question: str, mode: str, enabled: bool) -> Prepared:
        proposal = None
        message = ""
        if enabled:
            try:
                proposal = explicit_draft(question)
            except ValueError as exc:
                message = str(exc)
        else:
            message = "当前知识库关闭了对话中的记忆建议。"
        return Prepared(thread, question, {
            "kind": "memory_proposal", "mode": mode, "status": "answered" if proposal else "insufficient",
            "claims": [], "gaps": [message] if message else [], "trace": [{"step": "memory_suggestion", "ms": 0}],
        }, proposal)

    @staticmethod
    def _notes(records: list[dict]) -> list[dict]:
        return [{key: item[key] for key in ("id", "title", "kind", "content", "revision", "origin")}
                for item in records]

    @classmethod
    def _recall(cls, records: list[dict], mode: str) -> dict:
        notes = cls._notes(records)
        return {"kind": "memory_recall", "mode": mode, "status": "answered" if notes else "insufficient",
                "memory_notes": notes, "claims": [], "gaps": [] if notes else ["没有匹配的已确认工作区记忆。"],
                "trace": [{"step": "memory_recall", "ms": 0, "matched": len(notes)}]}

    def commit(self, workspace: str, prepared: Prepared, queue: Queue | None = None,
               lease: Lease | None = None) -> dict:
        with self.store.connect(write=True) as conn:
            if lease:
                queue.assert_owned(conn, lease)
            elif self.store.active_turn(conn, workspace, prepared.thread["id"]):
                raise StaleThread("会话已有进行中的任务。")
            applied = prepared.result.get("memory_context", []) + prepared.result.get("memory_notes", [])
            if not self.memories.still_current(conn, workspace, applied):
                raise StaleThread("本轮引用的工作区记忆已更新，请重新提问。")
            if prepared.extract_memory:
                thread_id = prepared.thread["id"]
                revision = prepared.thread["revision"] + 1
                try:
                    job = (queue or Queue(self.store)).enqueue(
                        workspace, "memory", "提炼会话记忆", {"thread_id": thread_id, "revision": revision},
                        subject=f"{thread_id}:{revision}", connection=conn)
                    prepared.result["memory_job"] = job["id"]
                except QueueConflict:
                    prepared.result["memory_processing"] = "full"
            if prepared.proposal:
                item = self.memories.propose(conn, workspace, prepared.proposal, prepared.thread["id"],
                                             prepared.thread["revision"] + 1)
                if item:
                    prepared.result["memory_proposal"] = {key: item[key] for key in ("id", "title", "status")}
                else:
                    prepared.result["gaps"].append("记忆条数已达上限。")
                    if prepared.result.get("kind") == "memory_proposal":
                        prepared.result["status"] = "insufficient"
            revision = self.store.insert_turn(conn, workspace, prepared.thread, prepared.question, prepared.result)
            turn = {"revision": revision, "question": prepared.question, "result": prepared.result}
            if lease:
                # Both writes share the same transaction. A replay cannot append a second turn.
                queue.complete(conn, lease, {"thread_id": prepared.thread["id"], "revision": revision})
            return turn
