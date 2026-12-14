import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.exports import plain_markdown
from relaydesk.knowledge import entity_id
from relaydesk.models import Gateway
from relaydesk.schema import MIGRATIONS


class KnowledgeTests(unittest.TestCase):
    def test_complete_path_uses_active_scoped_sources_and_history_keeps_original_links(self):
        with TemporaryDirectory() as root, TestClient(
            create_app(Path(root) / "wiki.sqlite3", Gateway(), embedded_worker=False)
        ) as client:
            runtime = client.app.state.runtime
            base = "/api/workspaces/personal"
            question = "快递积压告警要通知哪里？"
            source_texts = (
                "支持关系：快递积压告警 | 属于 | 候鸟发送链路。",
                "支持关系：候鸟发送链路 | 升级至 | 投递值班。",
                "支持关系：投递值班 | 联系渠道 | carrier-alerts。",
            )
            ids = []
            for i, text in enumerate(source_texts):
                uploaded = client.post(f"{base}/documents", files={"file": (f"source{i}.txt", text.encode())})
                self.assertEqual(uploaded.status_code, 200, uploaded.text)
                ids.append(uploaded.json()["id"])
            channel = entity_id("carrier-alerts")
            topic_path = f"{base}/wiki/{channel}"
            self.assertEqual(client.get(topic_path).json()["documents"], 1)
            self.assertEqual(client.get(f"/api/workspaces/demo/wiki/{channel}").status_code, 404)
            markdown = client.get(f"{topic_path}/markdown")
            self.assertEqual(markdown.status_code, 200, markdown.text)
            self.assertIn(f"wiki-{entity_id('投递值班')}.md", markdown.text)
            self.assertIn(plain_markdown(source_texts[-1].rstrip("。")), markdown.text)
            graph_path = f"{base}/wiki-graph"
            center = entity_id("快递积压告警")
            local = client.get(graph_path, params={"center": center, "hops": 1}).json()
            self.assertEqual([edge["relation"] for edge in local["edges"]], ["属于"])
            full = client.get(graph_path, params={"center": center, "hops": 3}).json()
            self.assertEqual([edge["relation"] for edge in full["edges"]], ["属于", "升级至", "联系渠道"])
            self.assertEqual([edge["sources"][0]["document_id"] for edge in full["edges"]], ids)
            self.assertEqual(client.get("/api/workspaces/demo/wiki-graph", params={"center": center}).status_code, 404)

            thread = client.post(f"{base}/threads").json()["id"]
            path = f"{base}/threads/{thread}"
            request = {"question": question, "revision": 0, "mode": "graph"}
            job = client.post(f"{path}/runs", json=request)
            self.assertEqual(job.status_code, 202, job.text)
            runtime.worker.execute(runtime.queue.claim())
            events = client.get(f"{base}/jobs/{job.json()['id']}/events")
            self.assertIn('"stage":"graph_search"', events.text)
            first = client.get(path).json()["turns"][0]["result"]
            self.assertEqual(first["status"], "answered")
            self.assertEqual([link["source"]["document_id"] for link in first["graph_paths"][0]], ids)
            self.assertTrue(all(source["quote"] in source["text"] for claim in first["claims"]
                                for source in claim["sources"]))

            scoped = client.post(f"{path}/turns", json={**request, "revision": 1, "document_ids": ids[:2]})
            self.assertEqual(scoped.json()["result"]["status"], "insufficient")
            retired = client.patch(f"{base}/documents/{ids[-1]}", json={"retired": True})
            self.assertEqual(retired.status_code, 200, retired.text)
            self.assertEqual(client.get(topic_path).status_code, 404)
            current = client.get(graph_path, params={"center": center, "hops": 3}).json()
            self.assertNotIn(channel, {node["id"] for node in current["nodes"]})
            probe = client.get(f"{base}/search", params={"strategy": "graph", "q": question}).json()
            self.assertEqual(probe["paths"], [])
            self.assertEqual(client.get(path).json()["turns"][0]["result"], first)
            client.patch(f"{base}/documents/{ids[-1]}", json={"retired": False})
            self.assertEqual(len(client.get(f"{base}/search", params={"strategy": "graph", "q": question}).json()["paths"]), 1)
            self.assertEqual(client.delete(f"{base}/documents/{ids[-1]}").status_code, 204)
            self.assertEqual(client.get(topic_path).status_code, 404)

    def test_existing_chunks_are_backfilled_and_newer_wiki_conflicts_are_visible(self):
        with TemporaryDirectory() as root:
            location = Path(root) / "old.sqlite3"
            with closing(sqlite3.connect(location)) as conn, conn:
                for ddl in MIGRATIONS[:-1]:
                    conn.executescript(ddl)
                conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) - 1}")
                conn.execute("INSERT INTO documents(id,workspace,name,digest) VALUES ('legacy','personal','old.txt','old')")
                conn.execute("INSERT INTO chunks(id,document_id,ordinal,location,text) VALUES (?,?,?,?,?)",
                             ("chunk-old", "legacy", 1, "第 1 行", "QUEUE-703 表示目标通道暂时繁忙。"))
            with TestClient(create_app(location, Gateway(), embedded_worker=False)) as client:
                base = "/api/workspaces/personal"
                topic = f"{base}/wiki/{entity_id('queue-703')}"
                self.assertEqual(client.get(topic).json()["relations"][0]["source"]["id"], "chunk-old")
                uploaded = client.post(f"{base}/documents",
                                       files={"file": ("other.txt", "QUEUE-703 表示下游响应等待超时。".encode())})
                self.assertEqual(uploaded.status_code, 200, uploaded.text)
                self.assertEqual(set(client.get(topic).json()["alternatives"]["表示"]),
                                 {"目标通道暂时繁忙", "下游响应等待超时"})
                thread = client.post(f"{base}/threads").json()["id"]
                result = client.post(f"{base}/threads/{thread}/turns",
                                     json={"question": "QUEUE-703 表示什么？", "mode": "graph", "revision": 0})
                self.assertEqual(result.json()["result"]["status"], "partial")
                self.assertEqual(len(result.json()["result"]["claims"]), 2)
