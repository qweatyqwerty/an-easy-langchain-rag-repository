import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.models import Gateway


class IncidentTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        client = TestClient(create_app(Path(temp.name) / "tests.sqlite3", Gateway(), embedded_worker=False))
        self.client = client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        self.demo = "/api/workspaces/demo"
        self.personal = "/api/workspaces/personal"

    def request(self, method, path, *, status=200, **kwargs):
        response = self.client.request(method, path, **kwargs)
        self.assertEqual(response.status_code, status, response.text)
        return response

    def answer(self, workspace, question):
        thread = self.request("POST", workspace + "/threads", status=201).json()
        turn = self.request("POST", f"{workspace}/threads/{thread['id']}/turns",
                            json={"revision": 0, "question": question, "mode": "triage"}).json()
        return {"thread_id": thread["id"], "revision": turn["revision"]}

    def new(self, workspace, **fields):
        return self.request("POST", workspace + "/incidents", status=201,
                            json={"title": "连接器运行检查", **fields}).json()

    def patch(self, base, incident, **changes):
        return self.request("PATCH", base, json={"revision": incident["revision"], **changes}).json()

    def test_assistant_evidence_seeds_auditable_checks(self):
        source = self.answer(self.demo, "遇到 SYNC-429 怎么处理？同步持续失败时怎么升级？")
        payload = {"title": "同步限流", "source": source, "severity": "p2",
                   "next_update": "2020-01-01T10:00:00+08:00", "owner": "测试值班员"}
        request_key = {"Idempotency-Key": "stable-incident-123"}
        endpoint = self.demo + "/incidents"
        case = self.request("POST", endpoint, status=201, json=payload, headers=request_key).json()
        retried = self.request("POST", endpoint, status=201, json=payload, headers=request_key).json()
        self.assertEqual(case["id"], retried["id"])
        self.request("POST", endpoint, status=409, json={**payload, "title": "其他情况"}, headers=request_key)
        self.assertEqual(case["next_update"], "2020-01-01T02:00:00.000Z")
        self.assertEqual(len(case["checks"]), 2)
        self.assertTrue(all(not item["done"] for item in case["checks"]))
        self.assertIn("Retry-After", case["checks"][0]["source"]["quote"])
        self.assertNotIn("memory_background", case["evidence"][0])
        found = self.request("GET", endpoint, params={"q": case["code"], "status": "open"}).json()
        self.assertEqual(found["overdue"], 1)
        self.assertEqual([item["id"] for item in found["items"]], [case["id"]])

        foreign = self.personal + "/incidents"
        self.request("GET", f"{foreign}/{case['id']}", status=404)
        self.request("POST", foreign, status=404, json=payload)
        self.assertEqual(self.request("GET", foreign).json()["items"], [])

    def test_transitions_notes_stale_check_and_handoff(self):
        case = self.new(self.demo, impact="合成测试的单连接器")
        endpoint = f"{self.demo}/incidents/{case['id']}"
        self.request("PATCH", endpoint, status=409, json={"revision": 1, "status": "resolved", "resolution": "已恢复"})
        case = self.patch(endpoint, case, status="investigating")
        self.request("PATCH", endpoint, status=422, json={"revision": 2, "status": "resolved"})
        case = self.request("POST", endpoint + "/checks",
                            json={"revision": 2, "title": "核对调度日志"}).json()
        check = case["checks"][0]
        self.request("PATCH", endpoint + "/checks/" + check["id"], status=409,
                     json={"revision": 2, "done": True})
        case = self.request("PATCH", endpoint + "/checks/" + check["id"],
                            json={"revision": case["revision"], "done": True}).json()
        case = self.request("POST", endpoint + "/notes",
                            json={"revision": case["revision"], "text": "调度完成，观察下一次运行。"}).json()
        case = self.patch(endpoint, case, status="monitoring")
        case = self.patch(endpoint, case, status="resolved", resolution="验证下一批水位推进。")
        export = self.request("GET", endpoint + "/handoff")
        self.assertIn("attachment", export.headers["content-disposition"])
        self.assertIn("- [x] 核对调度日志", export.text)
        self.assertIn("调度完成，观察下一次运行。", export.text)
        self.assertIn("验证下一批水位推进。", export.text)
        self.request("POST", endpoint + "/postmortem", status=403,
                     json={"revision": case["revision"], "title": "演示复盘", "content": "用于验证演示知识库的发布限制。"})

    def test_publication_is_reviewed_atomic_and_updates_retrieval(self):
        case = self.new(self.personal, impact="一批合成队列出现延迟。")
        endpoint = f"{self.personal}/incidents/{case['id']}"
        doc_list = self.personal + "/documents"
        payload = {"revision": 1, "title": "队列恢复复盘",
                   "content": "## 恢复步骤\n\n处理 CASE-601 时请运行合成队列检查。"}
        self.request("POST", endpoint + "/postmortem", status=409, json=payload)
        case = self.patch(endpoint, case, status="investigating")
        case = self.patch(endpoint, case, status="resolved", resolution="合成队列状态恢复。")
        draft = self.request("GET", endpoint + "/postmortem").json()
        self.assertIn("合成队列状态恢复", draft["content"])
        self.assertEqual(self.request("GET", doc_list).json(), [])
        self.request("GET", self.personal + "/search", params={"q": "CASE-601"})

        payload["revision"] = case["revision"]
        published = self.request("POST", endpoint + "/postmortem", json=payload).json()
        replay = self.request("POST", endpoint + "/postmortem", json=payload).json()
        self.assertEqual(published["revision"], replay["revision"])
        self.assertEqual(len(replay["publications"]), 1)
        old_document = published["publications"][0]["document_id"]
        self.assertEqual(self.request("GET", doc_list).json()[0]["category"], "incident")
        thread = self.answer(self.personal, "CASE-601")
        published = self.request("POST", endpoint + "/evidence",
                                 json={"revision": published["revision"], "source": thread}).json()
        self.assertEqual(published["evidence"][0]["claims"][0]["sources"][0]["document_id"], old_document)

        new_version = {**payload, "revision": published["revision"], "content": "## 新流程\n\nCASE-602 使用更新后的恢复流程。"}
        updated = self.request("POST", endpoint + "/postmortem", json=new_version).json()
        self.assertEqual(len(updated["publications"]), 2)
        self.assertTrue(updated["publications"][1]["retired"])
        self.assertFalse(updated["publications"][0]["retired"])
        self.assertEqual(self.request("GET", self.personal + "/search", params={"q": "CASE-601"}).json()["hits"], [])
        self.assertIn("CASE-601", updated["evidence"][0]["claims"][0]["sources"][0]["quote"])
        self.assertTrue(self.request("GET", doc_list + "/" + old_document).json()["retired"])
        self.assertTrue(self.request("GET", self.personal + "/search", params={"q": "CASE-602"}).json()["hits"])


if __name__ == "__main__":
    unittest.main()
