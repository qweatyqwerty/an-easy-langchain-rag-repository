from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.knowledge import entity_id
from relaydesk.models import Gateway
from relaydesk.wiki_model import ModelWiki, Topic


class ModelWikiTests(unittest.TestCase):
    def test_summary_budget_includes_newest_documents(self):
        observed = []

        class Fixture(Gateway):
            def chat(self, instruction, payload):
                observed.extend(item["name"] for item in payload["evidence"])
                return {"points": [{"text": "检查同步任务。", "ids": ["E1"]}]}

        wiki = ModelWiki(None, Fixture(chat_model="fixture"), None)
        topic = Topic("队列巡检", {
            str(i): {"document_id": str(i), "name": f"{i}.txt", "quote": "队列巡检检查同步任务。"}
            for i in range(10)
        })
        summary = wiki._synthesize(topic)
        self.assertEqual(observed, [f"{i}.txt" for i in range(9, 1, -1)])
        self.assertEqual(summary["method"], "model")
        self.assertEqual([item["refs"] for item in summary["items"]], [["9"], ["8"], ["7"], ["6"]])

    def test_incremental_background_compilation_keeps_valid_multi_document_sources(self):
        seen = []

        class Fixture(Gateway):
            def chat(self, instruction, payload):
                if "question" in payload:
                    return {"claims": [], "gaps": []}
                if "sources" in payload:
                    seen.append(("extract", [item["text"] for item in payload["sources"]]))
                    items = [{"source": item["id"], "topic": item["text"].split("通常")[0]} for item in payload["sources"]]
                    return {"items": [*items, {"source": "S1", "topic": "幻觉主题"}]}
                seen.append(("summarize", payload["topic"]))
                ids = [item["id"] for item in payload["evidence"]]
                return {"points": [{"text": "整理：" + " ".join(row["quote"] for row in payload["evidence"]), "ids": ids},
                                   {"text": "等待 999 次", "ids": ids[:1]},
                                   {"text": "错误摘录", "ids": ["wrong"]}]}

        with TemporaryDirectory() as folder, TestClient(create_app(
            Path(folder) / "wiki.sqlite3", Fixture(chat_model="fixture"), embedded_worker=False
        )) as client:
            scope = "/api/workspaces/personal"
            runtime = client.app.state.runtime

            def ingest(name, text):
                response = client.post(scope + "/documents", files={"file": (name, text.encode(), "text/plain")})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()["id"]

            def run_wiki():
                lease = runtime.queue.claim()
                self.assertEqual(lease.kind, "wiki")
                runtime.worker.execute(lease)
                job = client.get(f"{scope}/jobs/{lease.id}").json()
                self.assertEqual(job["status"], "succeeded", job)

            first = ingest("first.txt", "队列巡检通常先检查工作区里最近一次成功的同步任务。")
            ingest("unrelated.txt", "下载窗口通常由工单处理人核对附件可用性后确认。")
            self.assertEqual(client.get(scope + "/wiki").json()["total"], 0)
            self.assertIsNone(runtime.queue.claim())
            settings = client.put(scope + "/wiki/settings", json={"automatic": True})
            self.assertEqual(settings.status_code, 200, settings.text)
            run_wiki()
            queue_topic = scope + "/wiki/" + entity_id("队列巡检")
            unrelated = scope + "/wiki/" + entity_id("下载窗口")
            self.assertEqual(client.get(queue_topic).json()["compiled"]["revision"], 1)
            self.assertEqual(client.get(scope + "/wiki/" + entity_id("幻觉主题")).status_code, 404)
            seen.clear()
            later = "队列巡检通常等待配额冷却后再确认连接器连通性。"
            second = ingest("second.txt", later)
            run_wiki()
            self.assertEqual(seen, [("extract", [later]), ("summarize", "队列巡检")])
            compiled = client.get(queue_topic).json()["compiled"]
            self.assertEqual(compiled["revision"], 2)
            self.assertEqual(compiled["method"], "model")
            self.assertEqual(len(compiled["points"]), 1)
            self.assertEqual({source["document_id"] for source in compiled["points"][0]["sources"]}, {first, second})
            graph_path = scope + "/wiki-graph"
            graph_query = {"center": entity_id("队列巡检"), "kind": "wiki", "hops": 1}
            graph = client.get(graph_path, params=graph_query).json()
            self.assertEqual({node["document_id"] for node in graph["nodes"] if node["kind"] == "document"}, {first, second})
            self.assertEqual({edge["relation"] for edge in graph["edges"]}, {"引用"})
            self.assertEqual(client.get(unrelated).json()["compiled"]["revision"], 1)
            self.assertEqual(client.get(queue_topic.replace("personal", "demo")).status_code, 404)
            self.assertIn("second.txt", client.get(queue_topic + "/markdown").text)
            thread = client.post(scope + "/threads").json()["id"]
            turns = f"{scope}/threads/{thread}/turns"
            answer = client.post(turns, json={"mode": "wiki", "question": "队列巡检有哪些步骤？", "revision": 0})
            self.assertEqual(answer.status_code, 200, answer.text)
            sources = {source["document_id"] for claim in answer.json()["result"]["claims"] for source in claim["sources"]}
            self.assertEqual(sources, {first, second})
            limited = client.post(turns, json={"mode": "wiki", "question": "队列巡检有哪些步骤？", "revision": 1,
                                               "document_ids": [first]}).json()["result"]
            self.assertEqual({source["document_id"] for claim in limited["claims"] for source in claim["sources"]}, {first})

            self.assertEqual(client.patch(scope + "/documents/" + second, json={"retired": True}).status_code, 200)
            stale = client.get(queue_topic).json()["compiled"]
            current = client.get(graph_path, params=graph_query).json()
            self.assertEqual({node["document_id"] for node in current["nodes"] if node["kind"] == "document"}, {first})
            self.assertEqual(stale["method"], "pending")
            self.assertNotIn(later, str(stale))
            run_wiki()
            rebuilt = client.get(queue_topic).json()["compiled"]
            self.assertEqual(rebuilt["revision"], 3)
            self.assertEqual(rebuilt["source_count"], 1)
            self.assertNotIn("second.txt", client.get(queue_topic + "/markdown").text)
