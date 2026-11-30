import json
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.jobs import LeaseExpired, Queue, QueueConflict
from relaydesk.memory import Memories, MemoryConflict, draft, model_proposal
from relaydesk.models import Gateway
from relaydesk.retrieval import IndexCache
from relaydesk.runtime import Runtime
from relaydesk.schema import MIGRATIONS
from relaydesk.store import StaleThread, Store


class ExamplesGateway(Gateway):
    def chat(self, instruction, payload):
        return {"kind": "fact", "title": "连接器名称", "content": "原文中的描述",
                "quote": "这段引用并没有出现在用户问题里面"}


class SummaryGateway(Gateway):
    def chat(self, instruction, payload):
        if "evidence" not in payload:
            return {"query": "SYNC-429 怎么处理"}
        return {"claims": [{"text": "投递失败后会自动重试。",
                            "sources": [{"id": payload["evidence"][0]["id"],
                                         "quote": "三次重试用尽后，投递记录进入「已耗尽」状态。"}]}],
                "gaps": []}


class WorkspaceFeatures(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "workspace.sqlite3"

    def runtime(self):
        return Runtime(self.db, Gateway())

    def test_existing_legacy_database_migrates_without_rewriting_turns(self):
        with closing(sqlite3.connect(self.db)) as conn:
            with conn:
                conn.executescript(MIGRATIONS[0])
                conn.execute("INSERT INTO threads VALUES ('old', 'personal', '旧会话', 1)")
                conn.execute("INSERT INTO turns VALUES (?, ?, ?, ?)", ("old", 1, "旧问题", json.dumps({"claims": []})))
        first = Store(self.db)
        self.assertEqual(first.thread("personal", "old")["turns"][0]["question"], "旧问题")
        self.assertEqual(first.threads("personal", False, "旧", 10, 0)["items"][0]["title"], "旧会话")
        second = Store(self.db)
        with second.connect() as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], len(MIGRATIONS))

    def test_job_claim_and_expired_lease_fencing(self):
        store = Store(self.db)
        queue = Queue(store)
        queued = queue.enqueue("personal", "vectors", "索引", {}, subject="workspace-index")
        with ThreadPoolExecutor(max_workers=2) as pool:
            leases = list(pool.map(lambda _: Queue(store).claim(), range(2)))
        first = next(lease for lease in leases if lease)
        self.assertEqual(sum(lease is not None for lease in leases), 1)
        with store.connect() as conn:
            conn.execute("UPDATE jobs SET lease_until = unixepoch() - 1 WHERE id = ?", (first.id,))
        second = queue.claim()
        self.assertEqual(second.id, first.id)
        self.assertEqual(second.attempt, 2)
        self.assertNotEqual(second.token, first.token)
        with self.assertRaises(LeaseExpired):
            queue.finish(first, {"former": True})
        queue.finish(second, {"current": True})
        record, events = queue.events("personal", queued["id"], 0)
        self.assertEqual(record["result"], {"current": True})
        self.assertEqual([event["stage"] for event in events], ["queued", "running", "running", "succeeded"])
        self.assertTrue(events[2]["details"]["recovered"])
        self.assertEqual(queue.events("demo", queued["id"], 0), (None, []))

    def test_queue_resubmits_same_request_and_rejects_stale_payload(self):
        runtime = self.runtime()
        thread = runtime.store.create_thread("demo")
        payload = {"question": "SYNC-429 怎么处理？", "revision": 0, "mode": "lookup"}
        job = runtime.queue.enqueue("demo", "turn", "排查", payload, subject=thread["id"], request_key="retry-key")
        self.assertEqual(runtime.queue.enqueue("demo", "turn", "排查", payload, subject=thread["id"],
                                               request_key="retry-key")["id"], job["id"])
        with self.assertRaises(QueueConflict):
            runtime.queue.enqueue("demo", "turn", "排查", {**payload, "question": "another"}, subject=thread["id"],
                                  request_key="retry-key")
        with self.assertRaises(StaleThread):
            runtime.store.update_thread("demo", thread["id"], None, True)
        lease = runtime.queue.claim()
        runtime.run(lease)
        self.assertEqual(runtime.store.thread("demo", thread["id"])["revision"], 1)
        self.assertEqual(runtime.queue.get("demo", job["id"])["status"], "succeeded")
        self.assertEqual(runtime.queue.enqueue("demo", "turn", "排查", payload, subject=thread["id"],
                                               request_key="retry-key")["id"], job["id"])
        with self.assertRaises(StaleThread):
            runtime.queue.enqueue("demo", "turn", "排查", payload, subject=thread["id"], request_key="another-key")

    def test_durable_upload_and_failed_attachment_cleanup(self):
        first = self.runtime()
        files = [("guide.md", b"# Checklist\nUseful original material."), ("bad.txt", b"\xff")]
        pending = [first.queue.enqueue("personal", "upload", title, {"name": title}, attachment=data)
                   for title, data in files]
        second = self.runtime()
        for _ in pending:
            second.worker.execute(second.queue.claim())
        self.assertEqual(len(second.store.documents("personal")), 1)
        statuses = {second.queue.get("personal", item["id"])["title"]:
                    second.queue.get("personal", item["id"])["status"] for item in pending}
        self.assertEqual(statuses, {"guide.md": "succeeded", "bad.txt": "failed"})
        failed = pending[1]["id"]
        second.queue.change("personal", failed, "cancel")
        with second.store.connect() as conn:
            self.assertIsNone(conn.execute("SELECT attachment FROM jobs WHERE id = ?", (failed,)).fetchone()[0])

    def test_retry_backoff_does_not_block_other_jobs(self):
        runtime = self.runtime()
        retry = runtime.queue.enqueue("demo", "vectors", "第一次", {})
        lease = runtime.queue.claim()
        runtime.queue.fail(lease, "临时模型故障", retryable=True)
        other = runtime.queue.enqueue("personal", "vectors", "另一任务", {})
        self.assertEqual(runtime.queue.claim().id, other["id"])
        self.assertEqual(runtime.queue.get("demo", retry["id"])["status"], "queued")

    def test_running_turn_cancellation_revokes_the_write_lease(self):
        runtime = self.runtime()
        thread = runtime.store.create_thread("demo")
        payload = {"question": "记住：巡检环境 = CANARY-207", "revision": 0}
        job = runtime.queue.enqueue("demo", "turn", "取消探针", payload, subject=thread["id"])
        lease = runtime.queue.claim()
        prepared = runtime.assistant.prepare("demo", thread["id"], payload)
        self.assertEqual(runtime.queue.change("demo", job["id"], "cancel")["status"], "canceled")
        with self.assertRaises(LeaseExpired):
            runtime.assistant.commit("demo", prepared, runtime.queue, lease)
        self.assertEqual(runtime.store.thread("demo", thread["id"])["revision"], 0)
        self.assertEqual(runtime.assistant.memories.list("demo"), [])
        again = runtime.queue.enqueue("demo", "turn", "重新执行", payload, subject=thread["id"])
        self.assertNotEqual(again["id"], job["id"])

    def test_pending_memory_explicit_recall_approval_replacement_and_delete(self):
        runtime = self.runtime()
        assistant = runtime.assistant
        memories = assistant.memories
        t1 = runtime.store.create_thread("personal")
        t2 = runtime.store.create_thread("personal")
        payload = {"question": "记住：工作区连接器 = ATLAS-17", "revision": 0, "mode": "lookup"}
        proposed = assistant.commit("personal", assistant.prepare("personal", t1["id"], payload))
        memory_id = proposed["result"]["memory_proposal"]["id"]
        self.assertFalse(memories.context("personal", "从记忆查找：工作区连接器").records)
        activated = memories.revise("personal", memory_id, 1, None, "approve")
        self.assertEqual(activated["source_thread"], t1["id"])
        recalled = assistant.prepare("personal", t2["id"], {"question": "从记忆查找：工作区连接器", "revision": 0})
        self.assertEqual(recalled.result["memory_notes"][0]["content"], "ATLAS-17")
        self.assertEqual(recalled.result["claims"], [])
        self.assertEqual(memories.context("demo", "从记忆查找：工作区连接器").records, [])
        update = assistant.commit("personal", assistant.prepare("personal", t1["id"],
                                    {**payload, "question": "记住：工作区连接器 = ATLAS-18", "revision": 1}))
        proposed_id = update["result"]["memory_proposal"]["id"]
        with self.assertRaises(MemoryConflict):
            memories.revise("personal", proposed_id, 1, None, "approve")
        newest = memories.revise("personal", proposed_id, 1, None, "approve", memory_id)
        self.assertEqual(memories.list("personal", "replaced")[0]["content"], "ATLAS-17")
        self.assertTrue(memories.delete("personal", newest["id"], newest["revision"]))
        self.assertEqual(memories.context("personal", "从记忆查找：工作区连接器").records, [])

    def test_preference_and_alias_survive_new_session_and_are_audited(self):
        runtime = self.runtime()
        pref = runtime.assistant.memories.create("demo", draft("preference", "答复格式", "分点列清单"))
        alias = runtime.assistant.memories.create("demo", draft("alias", "蓝海限速", "SYNC-429"))
        thread = runtime.store.create_thread("demo")
        answer = runtime.assistant.prepare("demo", thread["id"], {"question": "蓝海限速怎么处理？", "revision": 0})
        self.assertEqual(answer.result["status"], "answered")
        self.assertEqual(answer.result["answer_style"], "checklist")
        self.assertEqual({item["id"] for item in answer.result["memory_context"]}, {pref["id"], alias["id"]})
        self.assertIn("SYNC-429", answer.result["claims"][0]["text"])
        self.assertEqual(answer.result["claims"][0]["sources"][0]["name"], "02-sync.md")

    def test_offline_context_shows_matched_fact_and_fences_an_outdated_answer(self):
        runtime = self.runtime()
        mem = runtime.assistant.memories.create("personal", draft("fact", "工作区连接器", "ATLAS-17"))
        thread = runtime.store.create_thread("personal")
        payload = {"question": "工作区连接器编号是多少？", "revision": 0}
        prepared = runtime.assistant.prepare("personal", thread["id"], payload)
        self.assertEqual(prepared.result["status"], "insufficient")
        self.assertEqual(prepared.result["claims"], [])
        self.assertEqual(prepared.result["memory_background"][0]["content"], "ATLAS-17")
        runtime.assistant.memories.delete("personal", mem["id"], mem["revision"])
        with self.assertRaises(StaleThread):
            runtime.assistant.commit("personal", prepared)
        fresh = runtime.assistant.prepare("personal", thread["id"], payload)
        self.assertEqual(fresh.result["memory_background"], [])

    def test_model_suggestion_rejects_citation_that_user_did_not_supply(self):
        self.assertIsNone(model_proposal(ExamplesGateway(chat_model="fixture"), "用户确认了这是一条值得记住的测试消息"))

    def test_scoped_documents_and_custom_workspaces(self):
        runtime = self.runtime()
        custom = runtime.store.create_workspace("客户成功团队")
        thread = runtime.store.create_thread(custom["id"])
        first = runtime.store.ingest(custom["id"], "a.txt", "CLOUD-123 对应逐项排查。".encode())
        runtime.store.ingest(custom["id"], "b.txt", "CLOUD-123 对应临时升级。".encode())
        prepared = runtime.assistant.prepare(custom["id"], thread["id"], {
            "question": "CLOUD-123", "revision": 0, "document_ids": [first["id"]]})
        self.assertEqual(prepared.result["claims"][0]["sources"][0]["name"], "a.txt")
        other = runtime.store.create_thread("demo")
        with self.assertRaises(ValueError):
            runtime.assistant.prepare("demo", other["id"], {
                "question": "CLOUD-123", "revision": 0, "document_ids": [first["id"]]})

    def test_corpus_cache_refreshes_after_other_process_updates(self):
        store = Store(self.db)
        other = Store(self.db)
        cache = IndexCache(store, Gateway())
        before = cache.get("personal")
        self.assertIs(before, cache.get("personal"))
        doc = other.ingest("personal", "runbook.txt", b"STOCK-123 uses its own diagnostics.")
        active = cache.get("personal")
        self.assertTrue(active.search("STOCK-123").hits)
        self.assertIsNot(active, before)
        other.update_document("personal", doc["id"], label="Service tracking", tags=["rare-term"])
        tagged = cache.get("personal")
        self.assertTrue(tagged.search("rare-term").hits)
        other.update_document("personal", doc["id"], retired=True)
        self.assertEqual(cache.get("personal").search("STOCK-123").hits, [])
        self.assertEqual(len(store.chunks("personal", document_id=doc["id"], include_retired=True)), 1)
        other.update_document("personal", doc["id"], retired=False)
        self.assertTrue(cache.get("personal").search("STOCK-123").hits)

    def test_loopback_model_bypasses_ambient_proxy(self):
        gateway = Gateway(base="http://127.0.0.1:11434/v1", chat_model="fixture", json_mode=True)
        response = httpx.Response(200, json={"choices": [{"message": {"content": '{"claims":[]}'}}]},
                                  request=httpx.Request("POST", gateway.base))
        with patch("relaydesk.models.httpx.post", return_value=response) as post:
            self.assertEqual(gateway.chat("fixture", {}), {"claims": []})
            self.assertFalse(post.call_args.kwargs["trust_env"])
            self.assertEqual(post.call_args.kwargs["json"]["response_format"], {"type": "json_object"})

    def test_retry_answer_preserves_timing_and_rejects_a_nearby_error_code(self):
        runtime = self.runtime()
        thread = runtime.store.create_thread("demo")
        known = runtime.assistant.prepare("demo", thread["id"], {
            "question": "Webhook 投递超时后会如何重试？", "revision": 0})
        self.assertIn("1 分钟、5 分钟、30 分钟", known.result["claims"][0]["text"])
        unknown = runtime.assistant.prepare("demo", thread["id"], {
            "question": "同步任务收到 SYNC-413 时怎么处理？", "revision": 0})
        self.assertEqual(unknown.result["status"], "insufficient")

    def test_generated_summary_supplements_original_conditions(self):
        runtime = Runtime(self.db, SummaryGateway(chat_model="fixture"))
        thread = runtime.store.create_thread("demo")
        turn = runtime.assistant.prepare("demo", thread["id"], {
            "question": "Webhook 投递超时后会如何重试？", "revision": 0}).result
        self.assertEqual(turn["status"], "answered")
        self.assertEqual(turn["claims"][0]["text"], "投递失败后会自动重试。")
        supplement = next(claim for claim in turn["claims"] if claim.get("kind") == "source_condition")
        self.assertIn("超过 5 秒", supplement["text"])
        self.assertIn("1 分钟、5 分钟、30 分钟", supplement["text"])
        absent = runtime.assistant.prepare("demo", thread["id"], {
            "question": "同步数据时 SYNC-413 怎么处理？", "revision": 0}).result
        self.assertEqual(absent["status"], "insufficient")

    def test_escalation_follow_up_retains_module_without_overconstraining_code(self):
        runtime = self.runtime()
        thread = runtime.store.create_thread("demo")
        assistant = runtime.assistant
        first = assistant.prepare("demo", thread["id"], {"question": "SYNC-429 怎么处理？", "revision": 0})
        assistant.commit("demo", first)
        follow = assistant.prepare("demo", thread["id"], {
            "question": "那如果持续失败，什么时候升级？", "revision": 1})
        self.assertIn("同步任务", follow.result["trace"][0]["queries"][0])
        self.assertIn("升级条件", follow.result["claims"][0]["sources"][0]["location"])

    def test_http_stream_replay_and_scope(self):
        app = create_app(self.db, Gateway(), embedded_worker=False)
        with TestClient(app) as client:
            base = "/api/workspaces/demo"
            thread = client.post(f"{base}/threads").json()
            job = client.post(f"{base}/threads/{thread['id']}/runs",
                              json={"question": "SYNC-429", "revision": 0},
                              headers={"Idempotency-Key": "stream-replay-123"}).json()
            runtime = app.state.runtime
            first = runtime.queue.events("demo", job["id"], 0)[1][0]["seq"]
            runtime.run(runtime.queue.claim())
            stream = client.get(f"{base}/jobs/{job['id']}/events", headers={"Last-Event-ID": str(first)})
            self.assertIn("text/event-stream", stream.headers["content-type"])
            self.assertIn("event: done", stream.text)
            self.assertNotIn(f"id: {first}\n", stream.text)
            self.assertIn('"stage":"verify"', stream.text)
            stats = client.get(f"{base}/jobs/metrics").json()
            self.assertEqual(stats["samples"], 1)
            self.assertEqual(stats["groups"][0]["kind"], "turn")
            self.assertGreaterEqual(stats["groups"][0]["run_p95_ms"], 0)
            self.assertEqual(client.get(f"/api/workspaces/personal/jobs/{job['id']}/events").status_code, 404)
            self.assertEqual(client.post(f"{base}/threads", headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
            export = client.get(f"{base}/threads/{thread['id']}/notes/1")
            self.assertIn("02-sync.md", export.text)
            self.assertEqual(client.patch(f"{base}/threads/{thread['id']}", json={"archived": True}).status_code, 200)
            self.assertEqual(len(client.get(f"{base}/threads?archived=true").json()["items"]), 1)


if __name__ == "__main__":
    unittest.main()
