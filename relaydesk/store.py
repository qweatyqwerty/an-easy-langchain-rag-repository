import hashlib
import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from .documents import Section, filename_only, parse_document
from .knowledge import COMPILER_VERSION, compile_facts
from .schema import migrate

WORKSPACES = {"demo": "演示知识库", "personal": "我的知识库"}
NOW = "strftime('%Y-%m-%dT%H:%M:%fZ', 'now')"


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def escaped_like(value: str) -> str:
    return "%" + value.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"


def document_identity(workspace: str, data: bytes) -> tuple[str, str]:
    digest = hashlib.sha256(data).hexdigest()
    return hashlib.sha256(f"{workspace}:{digest}".encode()).hexdigest()[:32], digest


class StaleThread(Exception):
    """A response was generated from a conversation that has since changed."""


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as conn:
            conn.execute("PRAGMA journal_mode = WAL")
            migrate(conn)
            self.vector_identity = conn.execute("SELECT id FROM vector_store_identity").fetchone()[0]
            old_chunks = conn.execute("""
                SELECT c.id, c.text FROM chunks c LEFT JOIN wiki_compilations w ON w.chunk_id = c.id
                WHERE w.compiler_version IS NULL OR w.compiler_version != ?
            """, (COMPILER_VERSION,)).fetchall()
            self.compile_wiki(conn, ((row["id"], row["text"]) for row in old_chunks))

    @staticmethod
    def compile_wiki(conn: sqlite3.Connection, chunks) -> None:
        conn.executemany("""
            INSERT INTO wiki_compilations(chunk_id, compiler_version, facts) VALUES (?, ?, ?)
            ON CONFLICT(chunk_id) DO UPDATE SET compiler_version = excluded.compiler_version, facts = excluded.facts
        """, ((key, COMPILER_VERSION, compile_facts(text)) for key, text in chunks))

    @contextmanager
    def connect(self, *, write: bool = False, timeout: float = 10):
        conn = sqlite3.connect(self.path, timeout=timeout)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        try:
            with conn:
                if write:
                    conn.execute("BEGIN IMMEDIATE")
                yield conn
        finally:
            conn.close()

    def workspaces(self) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("""
                SELECT id, name, read_only, created_at FROM workspaces ORDER BY read_only DESC, created_at, id
            """).fetchall()
        return [{**dict(row), "read_only": bool(row["read_only"])} for row in rows]

    def workspace(self, workspace: str) -> dict | None:
        with self.connect() as conn:
            row = conn.execute("SELECT id, name, read_only, created_at FROM workspaces WHERE id = ?", (workspace,)).fetchone()
        return {**dict(row), "read_only": bool(row["read_only"])} if row else None

    def create_workspace(self, name: str) -> dict:
        workspace = uuid4().hex[:16]
        with self.connect() as conn:
            try:
                conn.execute("INSERT INTO workspaces(id, name) VALUES (?, ?)", (workspace, name))
            except sqlite3.IntegrityError as exc:
                raise ValueError("同名知识库已存在。") from exc
        return self.workspace(workspace)

    def ingest(self, workspace: str, name: str, data: bytes) -> dict:
        name = filename_only(name)
        document_id, digest = document_identity(workspace, data)
        with self.connect() as conn:
            if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone():
                return {"id": document_id, "duplicate": True}
        chunks = parse_document(name, data)
        with self.connect(write=True) as conn:
            return self.insert_document(conn, workspace, name, document_id, digest, chunks)

    @staticmethod
    def insert_document(conn: sqlite3.Connection, workspace: str, name: str, document_id: str, digest: str,
                        chunks: list[Section], *, label: str = "", category: str = "reference",
                        tags: tuple[str, ...] = ()) -> dict:
        if conn.execute("SELECT 1 FROM documents WHERE id = ?", (document_id,)).fetchone():
            return {"id": document_id, "duplicate": True}
        count = conn.execute("""
            SELECT count(*) FROM chunks JOIN documents ON documents.id = chunks.document_id WHERE workspace = ?
        """, (workspace,)).fetchone()[0]
        if count + len(chunks) > 2500:
            raise ValueError("当前知识库超过 2500 个片段，请先整理文档。")
        conn.execute("""
            INSERT INTO documents(id, workspace, name, digest, label, category, tags) VALUES (?, ?, ?, ?, ?, ?, ?)
        """, (document_id, workspace, name, digest, label, category, encode(tags)))
        conn.executemany("""
            INSERT INTO chunks(id, document_id, ordinal, location, text) VALUES (?, ?, ?, ?, ?)
        """, [(f"{document_id}-{i}", document_id, i, item.location, item.text)
               for i, item in enumerate(chunks, 1)])
        Store.compile_wiki(conn, ((f"{document_id}-{i}", item.text) for i, item in enumerate(chunks, 1)))
        return {"id": document_id, "duplicate": False}

    def documents(self, workspace: str, model: str = "") -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute("""
                SELECT d.id, d.name, d.created_at, d.label, d.category, d.tags, d.retired, count(c.id) AS chunks,
                       count(v.chunk_id) AS vectorized
                FROM documents d JOIN chunks c ON c.document_id = d.id
                LEFT JOIN vectors v ON v.chunk_id = c.id AND v.model = ?
                WHERE d.workspace = ? GROUP BY d.id ORDER BY d.created_at DESC, d.name
            """, (model, workspace)).fetchall()
        return [{**dict(row), "tags": json.loads(row["tags"]), "retired": bool(row["retired"])} for row in rows]

    def update_document(self, workspace: str, document_id: str, label: str | None = None,
                        category: str | None = None, tags: list[str] | None = None,
                        retired: bool | None = None) -> bool:
        with self.connect() as conn:
            changed = conn.execute("""
                UPDATE documents SET label = coalesce(?, label), category = coalesce(?, category),
                    tags = coalesce(?, tags), retired = coalesce(?, retired) WHERE id = ? AND workspace = ?
            """, (label, category, encode(tags) if tags is not None else None, retired,
                  document_id, workspace)).rowcount
        return bool(changed)

    def chunks(self, workspace: str, model: str = "", document_id: str | None = None, *,
               include_retired: bool = False) -> list[dict]:
        with self.connect() as conn:
            return self._chunks(conn, workspace, model, document_id, include_retired)

    @staticmethod
    def _chunks(conn: sqlite3.Connection, workspace: str, model: str, document_id: str | None = None,
                include_retired: bool = False) -> list[dict]:
        rows = conn.execute("""
            SELECT c.id, c.document_id, d.name, d.label, d.category, d.tags, d.retired,
                   c.location, c.text, v.embedding, k.facts AS knowledge
            FROM chunks c JOIN documents d ON d.id = c.document_id
            LEFT JOIN vectors v ON v.chunk_id = c.id AND v.model = ?
            LEFT JOIN wiki_compilations k ON k.chunk_id = c.id
            WHERE d.workspace = ? AND (? IS NULL OR d.id = ?) AND (d.retired = 0 OR ?)
            ORDER BY d.name, d.id, c.ordinal
        """, (model, workspace, document_id, document_id, include_retired)).fetchall()
        return [dict(row) for row in rows]

    def corpus(self, workspace: str, model: str, existing_version: int | None) -> tuple[int, list[dict] | None]:
        with self.connect() as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT corpus_version FROM workspaces WHERE id = ?", (workspace,)).fetchone()
            if not row:
                raise LookupError("找不到此知识库。")
            version = row["corpus_version"]
            return version, None if version == existing_version else self._chunks(conn, workspace, model)

    def save_vectors(self, model: str, pairs: list[tuple[str, list[float]]]) -> None:
        with self.connect() as conn:
            conn.executemany("""
                INSERT OR REPLACE INTO vectors(chunk_id, model, embedding)
                SELECT id, ?, ? FROM chunks WHERE id = ?
            """, [(model, json.dumps(vector), chunk_id) for chunk_id, vector in pairs])

    def delete_document(self, workspace: str, document_id: str) -> bool:
        with self.connect(write=True) as conn:
            if conn.execute("""
                SELECT 1 FROM jobs WHERE workspace = ? AND kind = 'upload' AND subject = ?
                AND status IN ('queued', 'running')
            """, (workspace, document_id)).fetchone():
                raise StaleThread("资料仍在处理，请等待入库任务完成。")
            return conn.execute("DELETE FROM documents WHERE workspace = ? AND id = ?",
                                (workspace, document_id)).rowcount > 0

    def create_thread(self, workspace: str, customer: str = "") -> dict:
        thread_id = str(uuid4())
        with self.connect() as conn:
            conn.execute(f"INSERT INTO threads(id, workspace, customer, updated_at) VALUES (?, ?, ?, {NOW})",
                         (thread_id, workspace, customer))
        return self.thread(workspace, thread_id)

    def threads(self, workspace: str, archived: bool, search: str, limit: int, offset: int, customer: str = "") -> dict:
        pattern = escaped_like(search)
        with self.connect() as conn:
            rows = conn.execute("""
                SELECT id, title, revision, archived, updated_at, customer FROM threads
                WHERE workspace = ? AND customer = ? AND archived = ? AND title LIKE ? ESCAPE '!'
                ORDER BY updated_at DESC, id LIMIT ? OFFSET ?
            """, (workspace, customer, int(archived), pattern, limit + 1, offset)).fetchall()
        return {"items": [dict(row) for row in rows[:limit]], "more": len(rows) > limit}

    def update_thread(self, workspace: str, thread_id: str, title: str | None, archived: bool | None) -> bool:
        with self.connect(write=True) as conn:
            if archived and self.active_turn(conn, workspace, thread_id):
                raise StaleThread("会话仍在处理，请等待任务完成。")
            changed = conn.execute(f"""
                UPDATE threads SET title = coalesce(?, title), archived = coalesce(?, archived), updated_at = {NOW}
                WHERE workspace = ? AND id = ?
            """, (title, archived, workspace, thread_id)).rowcount
        return bool(changed)

    @staticmethod
    def active_turn(conn: sqlite3.Connection, workspace: str, thread_id: str) -> str | None:
        job = conn.execute("""
            SELECT id FROM jobs WHERE workspace = ? AND kind = 'turn' AND subject = ?
            AND status IN ('queued', 'running')
        """, (workspace, thread_id)).fetchone()
        return job["id"] if job else None

    def thread(self, workspace: str, thread_id: str) -> dict | None:
        with self.connect() as conn:
            conn.execute("BEGIN")
            row = conn.execute("SELECT id, title, revision, archived, updated_at, customer FROM threads WHERE workspace = ? AND id = ?",
                               (workspace, thread_id)).fetchone()
            if row is None:
                return None
            turns = conn.execute("""
                SELECT question, result, revision FROM turns WHERE thread_id = ? ORDER BY revision
            """, (thread_id,)).fetchall()
            active_job = self.active_turn(conn, workspace, thread_id)
            entries = [{**dict(turn), "result": json.loads(turn["result"])} for turn in turns]
            jobs = [entry["result"] for entry in entries if entry["result"].get("memory_job")]
            if jobs:
                placeholders = ", ".join("?" for _ in jobs)
                related = {job["id"]: job for job in conn.execute(
                    f"SELECT id, status, result FROM jobs WHERE workspace = ? AND kind = 'memory' AND id IN ({placeholders})",
                    (workspace, *(result["memory_job"] for result in jobs)),
                )}
                for result in jobs:
                    job = related.get(result["memory_job"])
                    if job:
                        result["memory_processing"] = job["status"]
                        if job["result"]:
                            proposal = json.loads(job["result"]).get("proposal")
                            if proposal:
                                result["memory_proposal"] = proposal
            proposals = [turn["result"]["memory_proposal"] for turn in entries if turn["result"].get("memory_proposal")]
            if proposals:
                placeholders = ", ".join("?" for _ in proposals)
                statuses = {record["id"]: record["status"] for record in conn.execute(
                    f"SELECT id, status FROM memories WHERE workspace = ? AND id IN ({placeholders})",
                    (workspace, *(proposal["id"] for proposal in proposals)),
                )}
                for proposal in proposals:
                    proposal["current_status"] = statuses.get(proposal["id"], "removed")
        return {**dict(row), "active_job": active_job, "turns": entries}

    def save_turn(self, workspace: str, thread: dict, question: str, result: dict) -> int:
        with self.connect(write=True) as conn:
            return self.insert_turn(conn, workspace, thread, question, result)

    @staticmethod
    def insert_turn(conn: sqlite3.Connection, workspace: str, thread: dict, question: str, result: dict) -> int:
        revision = thread["revision"] + 1
        updated = conn.execute(f"""
            UPDATE threads SET revision = ?, updated_at = {NOW},
            title = CASE WHEN revision = 0 AND title = '新会话' THEN ? ELSE title END
            WHERE id = ? AND workspace = ? AND revision = ? AND archived = 0
        """, (revision, question[:38], thread["id"], workspace, thread["revision"])).rowcount
        if not updated:
            raise StaleThread("会话已变化，请刷新后重试。")
        conn.execute("INSERT INTO turns(thread_id, revision, question, result) VALUES (?, ?, ?, ?)",
                     (thread["id"], revision, question, encode(result)))
        return revision
