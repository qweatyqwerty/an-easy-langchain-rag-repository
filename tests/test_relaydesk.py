import io
import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from fastapi.testclient import TestClient
from pypdf import PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject

from relaydesk.api import create_app, load_demo
from relaydesk.documents import parse_document
from relaydesk.models import Gateway, ModelError
from relaydesk.retrieval import Index, index_vectors
from relaydesk.store import StaleThread, Store
from relaydesk.workflow import answer


class FixtureGateway(Gateway):
    """Run the configured provider paths against deterministic models."""

    def chat(self, instruction, payload):
        if "evidence" not in payload:
            return {"query": "同步任务 SYNC-429"}
        return {
            "claims": [
                {"text": "无效片段", "sources": [{"id": "invented", "quote": "never present"}]},
                {"text": "错误摘录", "sources": [{"id": payload["evidence"][0]["id"], "quote": "这是伪造的摘录内容"}]},
            ],
            "gaps": [],
        }

    def embed(self, texts):
        return [[1.0, 0.0] if "SYNC-429" in text or "速率节流" in text else [0.0, 1.0]
                for text in texts]


class UnavailableGateway(FixtureGateway):
    def embed(self, texts):
        raise ModelError("Embedding unavailable")


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "relaydesk.sqlite3"
        self.store = Store(self.db)
        load_demo(self.store)

    def ask(self, question, mode="lookup", previous="", gateway=None):
        gateway = gateway or Gateway()
        index = Index(self.store.chunks("demo", gateway.vector_namespace), gateway)
        return answer(index, gateway, question, mode, previous)

    def test_upload_deduplicates_per_workspace_and_can_be_removed(self):
        data = b"# Title\n## Security review\nDocument content for a fictional product."
        first = self.store.ingest("personal", "Guide.md", data)
        duplicate = self.store.ingest("personal", "Renamed.md", data)
        self.assertEqual(duplicate, {"id": first["id"], "duplicate": True})
        self.assertEqual(self.store.chunks("demo", document_id=first["id"]), [])
        self.assertIn("Security review", self.store.chunks("personal")[0]["location"])
        self.assertTrue(self.store.delete_document("personal", first["id"]))
        self.assertEqual(self.store.documents("personal"), [])

    def test_word_location_and_markdown_code_fence(self):
        source = io.BytesIO()
        with ZipFile(source, "w") as stream:
            stream.writestr("word/document.xml",
                            '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
                            '<w:body><w:p><w:r><w:t>Sample paragraph.</w:t></w:r></w:p></w:body></w:document>')
        word = parse_document("sample.docx", source.getvalue())
        self.assertEqual((word[0].location, word[0].text), ("段落 1", "Sample paragraph."))
        markdown = parse_document("sample.md", b"## Script\n```sh\n# comment\n```\n")
        self.assertEqual(len(markdown), 1)
        self.assertIn("# comment", markdown[0].text)

    def test_pdf_keeps_physical_page_number(self):
        writer = PdfWriter()
        writer.add_blank_page(width=300, height=300)
        page = writer.add_blank_page(width=300, height=300)
        content = DecodedStreamObject()
        content.set_data(b"BT 10 10 Td (Second page evidence.) Tj ET")
        page[NameObject("/Contents")] = content
        buffer = io.BytesIO()
        writer.write(buffer)
        chunks = parse_document("sample.pdf", buffer.getvalue())
        self.assertEqual((chunks[0].location, chunks[0].text), ("第 2 页", "Second page evidence."))

    def test_multistep_with_quotes_and_selective_abstention(self):
        result = self.ask("遇到 SYNC-429 怎么处理？同步持续失败时怎么升级？", "triage")
        self.assertEqual(result["status"], "answered")
        self.assertEqual(len(result["claims"]), 2)
        for claim in result["claims"]:
            citation = claim["sources"][0]
            self.assertIn(citation["quote"], citation["text"])
            self.assertEqual(citation["name"], "02-sync.md")
        partial = self.ask("报表导出的下载链接有效期是多久？今年黑五折扣多少？", "triage")
        self.assertEqual(partial["status"], "partial")
        self.assertEqual(len(partial["claims"]), 1)
        self.assertIn("子问题 2", partial["gaps"][0])

    def test_out_of_scope_uses_one_refinement_and_abstains(self):
        result = self.ask("平台的 iOS 客户端最低兼容哪个系统版本？")
        self.assertEqual(result["status"], "insufficient")
        self.assertEqual([step["step"] for step in result["trace"]],
                         ["plan", "retrieve", "refine", "retrieve", "abstain"])

    def test_follow_up_context_and_atomic_revision(self):
        result = self.ask("那有效期是多久？", previous="报表导出链接")
        self.assertIn("报表导出链接", result["trace"][0]["queries"][0])
        self.assertIn("24 小时", result["claims"][0]["text"])
        thread = self.store.create_thread("demo")
        revision = self.store.save_turn("demo", thread, "测试问题", result)
        self.assertEqual(revision, 1)
        with self.assertRaises(StaleThread):
            self.store.save_turn("demo", thread, "较晚完成的并发请求", result)
        self.assertIsNone(self.store.thread("personal", thread["id"]))
        self.assertEqual(len(self.store.thread("demo", thread["id"])["turns"]), 1)

    def test_model_refinement_and_invalid_citations(self):
        gateway = FixtureGateway(chat_model="fixture")
        result = self.ask("配额瓶颈堵住了怎么办？", gateway=gateway)
        self.assertEqual(result["status"], "partial")
        self.assertEqual(result["trace"][2]["method"], "model")
        self.assertEqual(result["trace"][-1]["dropped"], 2)
        self.assertIn("SYNC-429", result["claims"][0]["text"])

    def test_hybrid_fusion_and_model_outage_fallback(self):
        gateway = FixtureGateway(embedding_model="fixture")
        stats = index_vectors(self.store, "demo", gateway)
        self.assertEqual(stats, {"indexed": 19, "remaining": 0})
        self.assertEqual(index_vectors(self.store, "demo", gateway)["indexed"], 0)
        chunks = self.store.chunks("demo", gateway.vector_namespace)
        self.assertTrue(all(json.loads(chunk["embedding"]) for chunk in chunks))
        index = Index(chunks, gateway)
        self.assertEqual(set(index.search("SYNC-429").hits[0].channels), {"bm25", "vector"})
        self.assertEqual(index.search("速率节流").hits[0].channels, ("vector",))
        result = Index(chunks, UnavailableGateway(embedding_model="fixture")).search("SYNC-429")
        self.assertTrue(result.degraded)
        self.assertEqual(result.hits[0].channels, ("bm25",))

    def test_http_upload_ask_snapshot_and_workspace_scope(self):
        with TestClient(create_app(self.db, Gateway())) as client:
            self.assertEqual(client.get("/").status_code, 200)
            self.assertEqual(client.get("/assets/app.js").status_code, 200)
            self.assertEqual(client.get("/api/workspaces/foreign/documents").status_code, 404)
            endpoint = "/api/workspaces/personal"
            files = {"file": ("local.txt", "KENO-731 的处理步骤是联系排班负责人。".encode(), "text/plain")}
            self.assertEqual(client.post("/api/workspaces/demo/documents", files=files).status_code, 403)
            uploaded = client.post(f"{endpoint}/documents", files=files)
            self.assertEqual(uploaded.status_code, 200)
            doc = uploaded.json()["id"]
            self.assertEqual(client.get(f"/api/workspaces/demo/documents/{doc}").status_code, 404)
            self.assertEqual(client.get(f"{endpoint}/documents/{doc}").json()["name"], "local.txt")
            thread_id = client.post(f"{endpoint}/threads").json()["id"]
            query_url = f"{endpoint}/threads/{thread_id}/turns"
            asked = client.post(query_url, json={"question": "KENO-731", "revision": 0})
            self.assertEqual(asked.status_code, 200)
            self.assertEqual(asked.json()["result"]["status"], "answered")
            self.assertEqual(client.post(query_url, json={"question": "KENO-731", "revision": 0}).status_code, 409)
            self.assertEqual(client.delete(f"{endpoint}/documents/{doc}").status_code, 204)
            self.assertEqual(client.get(f"{endpoint}/documents").json(), [])
            history = client.get(f"{endpoint}/threads/{thread_id}").json()
            self.assertIn("排班负责人", history["turns"][0]["result"]["claims"][0]["sources"][0]["quote"])


if __name__ == "__main__":
    unittest.main()
