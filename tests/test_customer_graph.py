from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.models import Gateway


class Fake(Gateway):
    def chat(self, instruction, payload):
        if "user_message" in payload:
            assert not payload["related"]
            return {"kind": "fact", "title": "设备型号", "content": "星河耳机",
                    "quote": "我的设备型号一直是星河耳机"}
        if "sources" in payload:
            return {"items": [{"source": "S1", "topic": "星河耳机"}], "relations": [
                {"source": "S1", "head": "星河耳机", "relation": "依赖", "tail": tail}
                for tail in ("蓝牙连接", "虚构功能", "蓝牙连接")]}
        if "evidence" in payload and "topic" in payload:
            return {"points": []}
        raise AssertionError("quick mode should not call chat")


class CustomerGraphTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.c = self.enterContext(TestClient(create_app(Path(tmp.name)/"test.sqlite3",
            Fake(chat_model="fixture"), embedded_worker=False, pgvector_dsn="")))
        self.url = "/api/workspaces/personal"

    def thread(self, customer):
        return self.c.post(self.url+"/threads?customer="+customer).json()["id"]

    def ask(self, customer, question, revision=0):
        path = self.url+"/threads/"+self.thread(customer)+"/turns?customer="+customer
        return self.c.post(path, json={"revision": revision, "question": question, "quick": True}).json()["result"]

    def test_scope(self):
        for who, device in [("A", "蓝色耳机"), ("B", "黑色耳机")]:
            mark = "?customer="+who
            thread = self.thread(who)
            self.assertEqual(self.c.get(self.url+"/threads/"+thread).status_code, 404)
            item = self.ask(who, "记住：设备型号 = "+device)["memory_proposal"]
            path = self.url+"/memories/"+item["id"]
            data = {"revision": 1, "action": "approve"}
            self.assertEqual(self.c.patch(path, json=data).status_code, 404)
            self.assertEqual(self.c.patch(path+mark, json=data).status_code, 200)
            self.assertEqual(self.c.delete(path+"?revision=2").status_code, 404)
        for who, device in [("A", "蓝色耳机"), ("B", "黑色耳机")]:
            notes = self.ask(who, "从记忆查找：设备型号")["memory_notes"]
            self.assertEqual([n["content"] for n in notes], [device])
        self.assertEqual(self.c.get(self.url+"/customers").json(), ["A","B"])
        self.assertEqual(self.c.get(self.url+"/summary").json()["memories"], 0)

    def test_queued_proposal_follows_original_customer(self):
        rt = self.c.app.state.runtime
        rt.assistant.memories.update_settings("personal", True, True)
        self.c.post(self.url+"/memories?customer=B", json={
            "kind": "fact", "title": "设备型号", "content": "银色耳机"}).raise_for_status()
        self.ask("A", "我的设备型号一直是星河耳机。")
        self.thread("B")
        job = rt.queue.claim()
        self.assertEqual(job.kind, "memory")
        rt.worker.execute(job)
        pending = self.url+"/memories?status=pending&customer="
        self.assertEqual(self.c.get(pending+"A").json()["items"][0]["content"], "星河耳机")
        self.assertEqual(self.c.get(pending+"B").json()["items"], [])

    def test_grounding_cache_and_retirement(self):
        doc = self.c.post(self.url+"/documents", files={"file": ("demo.txt",
            "星河耳机配对依赖手机的蓝牙连接。".encode(), "text/plain")}).json()
        q = "星河耳机配对依赖什么？"
        self.assertEqual(self.ask("A", q)["status"], "answered")
        self.assertTrue(self.ask("A", q)["cached"])
        self.assertFalse(self.ask("B", q).get("cached"))
        rt = self.c.app.state.runtime
        rt.wiki.enqueue("personal")
        rt.worker.execute(rt.queue.claim())
        graph = self.url+"/wiki-graph?global_view=true"
        edges = self.c.get(graph).json()["edges"]
        facts = [e for e in edges if e.get("inferred")]
        self.assertEqual(len(facts), 1)
        self.assertIn("蓝牙连接", facts[0]["sources"][0]["quote"])
        self.c.patch(self.url+"/documents/"+doc["id"], json={"retired": True}).raise_for_status()
        self.assertFalse(self.c.get(graph).json()["edges"])
        self.assertEqual(self.ask("A", q)["status"], "insufficient")
