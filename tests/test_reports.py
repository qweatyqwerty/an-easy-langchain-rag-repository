import sqlite3
import unittest
from io import BytesIO
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from docx import Document
from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.jobs import Queue
from relaydesk.models import Gateway
from relaydesk.schema import MIGRATIONS
from relaydesk.store import Store


class ReportTests(unittest.TestCase):
    def test_versioned_report_updates_only_changed_inputs_and_keeps_original_export(self):
        with TemporaryDirectory() as root, TestClient(
            create_app(Path(root) / "reports.sqlite3", Gateway(), embedded_worker=False)
        ) as client:
            runtime = client.app.state.runtime
            demo = "/api/workspaces/demo"
            thread = client.post(f"{demo}/threads").json()["id"]
            reply = client.post(f"{demo}/threads/{thread}/turns", json={"question": "SYNC-429 怎么处理", "revision": 0})
            self.assertEqual(reply.status_code, 200, reply.text)
            created = client.post(f"{demo}/incidents", json={"title": "SYNC-429 同步异常",
                                  "source": {"thread_id": thread, "revision": 1}})
            self.assertEqual(created.status_code, 201, created.text)
            incident = created.json()
            case = f'{demo}/incidents/{incident["id"]}'
            path = f"{case}/reports"

            def generate(key=None):
                state = client.get(path).json()
                job = client.post(f"{path}/runs", json={"case_revision": state["case_revision"],
                                                       "version": state["latest_version"], "section": key})
                self.assertEqual(job.status_code, 202, job.text)
                runtime.worker.execute(runtime.queue.claim())
                done = client.get(f'{demo}/jobs/{job.json()["id"]}').json()
                self.assertEqual(done["status"], "succeeded", done)
                return done["result"]

            self.assertEqual(generate()["version"], 1)
            first = client.get(path).json()["report"]
            evidence = next(section for section in first["sections"] if section["key"] == "evidence")
            self.assertIn("来源", evidence["body"])
            self.assertIn("SYNC-429", evidence["body"])
            manual = "人工复核 <A> & B\n等待新探针数据。"
            payload = {"case_revision": incident["revision"], "version": 1, "body": manual}
            edited = client.patch(f"{path}/sections/overview", json=payload)
            self.assertEqual(edited.status_code, 200, edited.text)
            self.assertEqual(edited.json()["version"], 2)
            self.assertEqual(client.patch(f"{path}/sections/overview", json=payload).status_code, 409)

            amended = client.patch(case, json={"revision": incident["revision"], "impact": "持续超时", "owner": "值班团队"})
            self.assertEqual(amended.status_code, 200, amended.text)
            self.assertEqual(set(client.get(path).json()["stale"]), {"overview", "followup"})
            self.assertEqual(generate(), {"incident_id": incident["id"], "version": 3, "changed": ["followup"]})
            state = client.get(path).json()
            self.assertEqual(state["stale"], ["overview"])
            sections = {item["key"]: item for item in state["report"]["sections"]}
            self.assertEqual(sections["overview"]["body"], manual)
            self.assertEqual(sections["evidence"], evidence)
            self.assertEqual(generate("overview")["changed"], ["overview"])
            self.assertEqual(generate()["version"], 4)
            changes = client.get(f"{path}/compare", params={"before": 2, "after": 4}).json()["changes"]
            self.assertEqual([change["key"] for change in changes], ["overview", "followup"])
            self.assertIn("+持续超时", changes[0]["diff"])

            docx = client.get(f"{path}/2/word")
            self.assertEqual(docx.status_code, 200, docx.text if docx.status_code != 200 else "")
            document = Document(BytesIO(docx.content))
            body = "\n".join(paragraph.text for paragraph in document.paragraphs)
            self.assertIn(manual, body)
            self.assertIn("证据与出处", body)
            self.assertNotIn("持续超时", body)
            self.assertNotIn("{{", body)
            self.assertIn("V2", document.sections[0].footer.paragraphs[0].text)
            foreign = f'/api/workspaces/personal/incidents/{incident["id"]}/reports'
            self.assertEqual(client.get(f"{foreign}/2/word").status_code, 404)

    def test_queue_migration_preserves_existing_jobs_and_event_cursor(self):
        with TemporaryDirectory() as root:
            path = Path(root) / "previous.sqlite3"
            # Prior release ended after the vector store identity migration.
            previous = next(index for index, ddl in enumerate(MIGRATIONS, 1) if "CREATE TABLE vector_store_identity" in ddl)
            with closing(sqlite3.connect(path)) as connection, connection:
                for ddl in MIGRATIONS[:previous]:
                    connection.executescript(ddl)
                connection.execute(f"PRAGMA user_version = {previous}")
                connection.execute("""
                    INSERT INTO jobs(id,workspace,kind,title,fingerprint,payload,status)
                    VALUES ('legacy','personal','upload','之前的任务','hash','{}','succeeded')
                """)
                connection.execute("INSERT INTO job_events(seq,job_id,stage,details) VALUES (17,'legacy','succeeded','{}')")
                connection.execute("UPDATE sqlite_sequence SET seq = 44 WHERE name = 'job_events'")
            store = Store(path)
            queue = Queue(store)
            job, events = queue.events("personal", "legacy", 16)
            self.assertEqual(job["status"], "succeeded")
            self.assertEqual(events[0]["seq"], 17)
            added = queue.enqueue("personal", "report", "报告", {})
            self.assertEqual(queue.events("personal", added["id"], 44)[1][0]["stage"], "queued")
            with store.connect() as connection:
                self.assertEqual(connection.execute("PRAGMA foreign_key_check").fetchall(), [])
