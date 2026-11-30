import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import unittest

from fastapi.testclient import TestClient

from relaydesk.api import create_app
from relaydesk.models import Gateway
from relaydesk.retrieval import Index


class Embeddings(Gateway):
    def embed(self, texts):
        return [[0.8, 0.6] if text.startswith("secondary.txt") else [1.0, 0.0] for text in texts]


class ExactVectorTests(unittest.TestCase):
    def test_batch_order_threshold_and_dimension_degradation(self):
        calls = []

        class BatchedEmbeddings(Embeddings):
            def embed(self, texts):
                calls.append(texts)
                return [[1.0, 0.0], [0.0, 1.0]]

        rows = {"b": [1, 0], "a": [1, 0], "secondary": [0.6, 0.8], "wrong_size": [1, 0, 0]}
        chunks = [{"id": key, "name": key, "location": "", "text": key, "embedding": json.dumps(vector)}
                  for key, vector in rows.items()]
        index = Index(chunks, BatchedEmbeddings(embedding_model="fixture"))
        results = index.search_many(["one", "two"], limit=2, strategy="vector")
        self.assertEqual(calls, [["one", "two"]])
        self.assertEqual([[hit.chunk["id"] for hit in result.hits] for result in results],
                         [["a", "b"], ["secondary"]])
        self.assertTrue(all(result.vector_backend == "numpy" and result.degraded for result in results))


@unittest.skipUnless(os.getenv("RELAYDESK_TEST_PGVECTOR_DSN"), "requires a dedicated pgvector database")
class PostgresVectorTests(unittest.TestCase):
    def test_search_worker_revision_scope_and_outage(self):
        from psycopg import connect, sql

        dsn = os.environ["RELAYDESK_TEST_PGVECTOR_DSN"]
        projections = set()
        with connect(dsn, autocommit=True) as conn:
            conn.execute("CREATE EXTENSION IF NOT EXISTS vector")

        def cleanup():
            with connect(dsn, autocommit=True) as conn:
                for table in projections:
                    conn.execute(sql.SQL("DROP TABLE IF EXISTS {}").format(sql.Identifier(table)))

        self.addCleanup(cleanup)
        with TemporaryDirectory() as folder, TestClient(
            create_app(Path(folder) / "corpus.sqlite3", Embeddings(embedding_model="fixture"), pgvector_dsn=dsn)
        ) as client:
            personal, demo = "/api/workspaces/personal", "/api/workspaces/demo"
            runtime = client.app.state.runtime

            def upload(name, content):
                response = client.post(personal + "/documents", files={"file": (name, content.encode(), "text/plain")})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()["id"]

            def search(path):
                response = client.get(path + "/search", params={"q": "semantic locator", "strategy": "vector"})
                self.assertEqual(response.status_code, 200, response.text)
                return response.json()

            def ask(document_ids=()):
                thread = client.post(personal + "/threads").json()["id"]
                base = personal + "/threads/" + thread
                job = client.post(base + "/runs", json={"question": "semantic locator", "revision": 0,
                                                       "document_ids": list(document_ids)})
                self.assertEqual(job.status_code, 202, job.text)
                until = monotonic() + 10
                while monotonic() < until:
                    outcome = client.get(personal + "/jobs/" + job.json()["id"]).json()
                    if outcome["status"] == "succeeded":
                        return client.get(base).json()["turns"][0]["result"]
                    self.assertIn(outcome["status"], ("queued", "running"), outcome)
                    sleep(0.05)
                self.fail("Assistant task did not finish.")

            first = upload("main.txt", "Open the blue control panel and check module A.")
            second = upload("secondary.txt", "Open the orange control panel and check module B.")
            self.assertEqual(client.post(demo + "/vectors").status_code, 200)
            before = runtime.assistant.indexes.get("personal")
            for index in (before, runtime.assistant.indexes.get("demo")):
                projections.update(projection.table for projection in index.pg_snapshot.projections.values())
            result = search(personal)
            self.assertEqual(result["vector_backend"], "pgvector", result)
            self.assertFalse(result["degraded"])
            self.assertEqual([hit["document_id"] for hit in result["hits"]], [first, second])
            foreign = search(demo)
            self.assertEqual(foreign["vector_backend"], "pgvector", foreign)
            self.assertTrue(foreign["hits"])
            self.assertTrue({first, second}.isdisjoint(hit["document_id"] for hit in foreign["hits"]))

            normal = ask()
            retrieval = next(step["retrieval"] for step in normal["trace"] if step["step"] == "retrieve")
            self.assertEqual(retrieval[0]["vector_backend"], "pgvector")
            self.assertEqual(normal["claims"][0]["sources"][0]["document_id"], first)
            scoped = ask([second])
            self.assertEqual(scoped["claims"][0]["sources"][0]["document_id"], second)
            self.assertEqual(next(step["retrieval"][0]["vector_backend"] for step in scoped["trace"]
                                  if step["step"] == "retrieve"), "numpy")

            retired = client.patch(personal + "/documents/" + first, json={"retired": True})
            self.assertEqual(retired.status_code, 200, retired.text)
            active = search(personal)
            self.assertEqual(active["vector_backend"], "pgvector", active)
            self.assertEqual([hit["document_id"] for hit in active["hits"]], [second])
            self.assertEqual(before.search("semantic locator").vector_backend, "numpy")
            self.assertEqual(search(personal), active)

            runtime.close()
            with self.assertLogs("relaydesk.pgvectors", level="WARNING") as logs:
                fallback = search(personal)
            self.assertEqual(fallback["vector_backend"], "numpy")
            self.assertTrue(fallback["degraded"])
            self.assertEqual(fallback["hits"], active["hits"])
            self.assertIn("using local exact search", "\n".join(logs.output))
