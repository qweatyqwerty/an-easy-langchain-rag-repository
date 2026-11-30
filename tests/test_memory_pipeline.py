import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic, sleep

from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.memory import draft, model_proposal
from relaydesk.models import Gateway
from relaydesk.runtime import Runtime

QUESTION = "北湾的深夜告警以后由赵麦负责。"


class MemoryPipelineTests(unittest.TestCase):
    def test_proposed_fact_uses_original_quote_if_the_model_invents_details(self):
        class Model(Gateway):
            def chat(self, instruction, payload):
                return {"kind": "fact", "title": "深夜告警负责人", "content": "赵麦只在周二值班",
                        "quote": "北湾的深夜告警以后由赵麦负责"}

        proposal = model_proposal(Model(chat_model="fixture"), QUESTION)
        self.assertEqual(proposal.content, "北湾的深夜告警以后由赵麦负责")

    def test_answer_commits_before_memory_provider_finishes_and_reconciles_a_pending_update(self):
        entered, release = Event(), Event()
        processed = []

        class Model(Gateway):
            def chat(self, instruction, payload):
                if "user_message" not in payload:
                    return {}
                processed.append(payload)
                entered.set()
                if not release.wait(8):
                    raise RuntimeError("Test did not release memory processing.")
                return {"kind": "fact", "title": "深夜告警", "content": "赵麦",
                        "quote": "深夜告警以后由赵麦负责", "replace_id": payload["related"][0]["id"]}

        with TemporaryDirectory() as root, TestClient(create_app(Path(root) / "memory.sqlite3",
                                                                 Model(chat_model="fixture"))) as client:
            self.addCleanup(release.set)
            runtime = client.app.state.runtime
            memories = runtime.assistant.memories
            existing = memories.create("personal", draft("fact", "深夜告警负责人", "刘木"))
            memories.create("demo", draft("fact", "深夜告警负责人", "外部工作区"))
            memories.update_settings("personal", True, True)
            base = "/api/workspaces/personal"
            scope = f'{base}/threads/{client.post(base + "/threads").json()["id"]}'
            try:
                run = client.post(f"{scope}/runs", json={"question": QUESTION, "revision": 0})
                self.assertEqual(run.status_code, 202, run.text)
                self.assertTrue(entered.wait(6))
                answer = client.get(f'{base}/jobs/{run.json()["id"]}').json()
                self.assertEqual(answer["status"], "succeeded")
                current = client.get(scope).json()["turns"][0]["result"]
                self.assertEqual(current["memory_processing"], "running")
                self.assertEqual(memories.list("personal", "pending"), [])
                self.assertEqual([item["id"] for item in processed[0]["related"]], [existing["id"]])
            finally:
                release.set()
            deadline = monotonic() + 5
            while monotonic() < deadline:
                memory_job = client.get(f'{base}/jobs/{current["memory_job"]}').json()
                if memory_job["status"] not in ("queued", "running"):
                    break
                sleep(0.05)
            self.assertEqual(memory_job["status"], "succeeded", memory_job)
            proposal = memories.list("personal", "pending")[0]
            self.assertEqual((proposal["title"], proposal["content"]), (existing["title"], "赵麦"))
            self.assertEqual(memories.list("personal", "active")[0]["content"], "刘木")
            fresh = client.get(scope).json()["turns"][0]["result"]
            self.assertEqual(fresh["memory_proposal"]["id"], proposal["id"])
            self.assertEqual(fresh["memory_proposal"]["current_status"], "pending")
            memories.revise("personal", proposal["id"], proposal["revision"], None, "approve", existing["id"])
            self.assertEqual(memories.list("personal", "active")[0]["content"], "赵麦")

    def test_semantic_recall_is_workspace_scoped_and_rebuilds_after_edit(self):
        calls = []

        class Embed(Gateway):
            def embed(self, texts):
                calls.append(texts)
                return [[0.0, 1.0] if "已改地域" in text else [1.0, 0.0] for text in texts]

        with TemporaryDirectory() as root:
            gateway = Embed(embedding_model="fixture")
            runtime = Runtime(Path(root) / "semantic.sqlite3", gateway)
            memories = runtime.assistant.memories
            own = memories.create("personal", draft("fact", "数据驻留", "新加坡"))
            memories.create("demo", draft("fact", "海外集群", "其他知识库独占值"))
            recall = "从记忆查找：跨境存储机房"
            thread = runtime.store.create_thread("personal")
            turn = runtime.assistant.prepare("personal", thread["id"], {"question": recall, "revision": 0})
            self.assertEqual([note["id"] for note in turn.result["memory_notes"]], [own["id"]])
            self.assertEqual(turn.result["trace"][0]["semantic"], 1)
            self.assertEqual(len(calls[-1]), 2)
            self.assertNotIn("其他知识库独占值", repr(calls))
            self.assertEqual(memories.context("personal", recall, gateway).semantic, (own["id"],))
            self.assertEqual(len(calls[-1]), 1)
            memories.revise("personal", own["id"], own["revision"], draft("fact", own["title"], "已改地域"), None)
            result = memories.context("personal", recall, gateway)
            self.assertFalse(result.records)
            self.assertEqual(len(calls[-1]), 2)
