from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from contextlib import nullcontext
from dataclasses import dataclass
from datetime import datetime
from statistics import median, quantiles
from threading import Event, Thread
from uuid import uuid4

from .incidents import IncidentConflict
from .store import NOW, StaleThread, Store, encode

LOG = logging.getLogger(__name__)
TERMINAL = {"succeeded", "failed", "canceled"}
COLUMNS = "id, workspace, kind, title, subject, status, result, error, attempt, max_attempts, created_at, updated_at"
LEASE_SECONDS = 30


class QueueConflict(Exception):
    pass


class LeaseExpired(Exception):
    pass


class RetryableJob(Exception):
    pass


@dataclass(frozen=True)
class Lease:
    id: str
    workspace: str
    kind: str
    subject: str | None
    token: str
    attempt: int
    max_attempts: int
    payload: dict
    attachment: bytes | None


class Queue:
    def __init__(self, store: Store):
        self.store = store

    @staticmethod
    def _job(row: sqlite3.Row) -> dict:
        item = dict(row)
        item["result"] = json.loads(item["result"]) if item["result"] else None
        return item

    @staticmethod
    def emit(conn: sqlite3.Connection, job_id: str, stage: str, details: dict | None = None) -> None:
        conn.execute("INSERT INTO job_events(job_id, stage, details) VALUES (?, ?, ?)",
                     (job_id, stage, encode(details or {})))

    def enqueue(self, workspace: str, kind: str, title: str, payload: dict, *,
                subject: str | None = None, request_key: str | None = None,
                attachment: bytes | None = None, connection: sqlite3.Connection | None = None) -> dict:
        body = encode(payload)
        digest = hashlib.sha256(attachment).hexdigest() if attachment is not None else ""
        fingerprint = hashlib.sha256(encode([kind, subject, body, digest]).encode()).hexdigest()
        job_id = uuid4().hex
        transaction = self.store.connect(write=True) if connection is None else nullcontext(connection)
        with transaction as conn:
            existing = conn.execute(f"""
                SELECT {COLUMNS}, fingerprint FROM jobs WHERE workspace = ? AND request_key = ?
            """, (workspace, request_key)).fetchone() if request_key else None
            if existing:
                if existing["fingerprint"] != fingerprint:
                    raise QueueConflict("该请求编号已用于其他任务。")
                item = self._job(existing)
                del item["fingerprint"]
                return item
            if kind == "turn":
                self._valid_thread(conn, workspace, subject, payload["revision"])
            if subject is not None:
                running = conn.execute(f"""
                    SELECT {COLUMNS}, fingerprint FROM jobs WHERE workspace = ? AND kind = ? AND subject = ?
                    AND status IN ('queued', 'running')
                """, (workspace, kind, subject)).fetchone()
                if running:
                    if running["fingerprint"] != fingerprint:
                        raise QueueConflict("此对象已有进行中的任务。")
                    item = self._job(running)
                    del item["fingerprint"]
                    return item
            count, storage = conn.execute("""
                SELECT coalesce(sum(status IN ('queued', 'running')), 0), coalesce(sum(length(attachment)), 0)
                FROM jobs WHERE workspace = ?
            """, (workspace,)).fetchone()
            if count >= 24 or (attachment and storage + len(attachment) > 64 * 1024**2):
                raise QueueConflict("等待队列或附件暂存区已满，请处理旧任务后重试。")
            conn.execute("""
                INSERT INTO jobs(id, workspace, kind, title, subject, request_key, fingerprint, payload,
                                 attachment, status) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued')
            """, (job_id, workspace, kind, title, subject, request_key, fingerprint, body, attachment))
            self.emit(conn, job_id, "queued")
            return self._job(conn.execute(f"SELECT {COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone())

    @staticmethod
    def _valid_thread(conn: sqlite3.Connection, workspace: str, thread_id: str, revision: int) -> None:
        row = conn.execute("""
            SELECT revision, archived FROM threads WHERE id = ? AND workspace = ?
        """, (thread_id, workspace)).fetchone()
        if not row:
            raise LookupError("找不到此会话。")
        if row["archived"]:
            raise StaleThread("请先恢复已归档的会话。")
        if row["revision"] != revision:
            raise StaleThread("会话已变化，请刷新后发送。")
        if revision >= 60:
            raise StaleThread("会话已达到 60 轮，请开始新会话。")

    def get(self, workspace: str, job_id: str) -> dict | None:
        with self.store.connect() as conn:
            row = conn.execute(f"SELECT {COLUMNS}, payload FROM jobs WHERE workspace = ? AND id = ?",
                               (workspace, job_id)).fetchone()
        if not row:
            return None
        item = self._job(row)
        payload = item.pop("payload")
        if item["kind"] == "turn":
            item["question"] = json.loads(payload).get("question")
        return item

    def list(self, workspace: str, status: str | None, limit: int, offset: int) -> dict:
        with self.store.connect() as conn:
            rows = conn.execute(f"""
                SELECT {COLUMNS} FROM jobs WHERE workspace = ? AND (? IS NULL OR status = ?)
                ORDER BY updated_at DESC, id LIMIT ? OFFSET ?
            """, (workspace, status, status, limit + 1, offset)).fetchall()
        return {"items": [self._job(row) for row in rows[:limit]], "more": len(rows) > limit}

    def events(self, workspace: str, job_id: str, after: int) -> tuple[dict | None, list[dict]]:
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            job = conn.execute(f"SELECT {COLUMNS} FROM jobs WHERE id = ? AND workspace = ?",
                               (job_id, workspace)).fetchone()
            if not job:
                return None, []
            rows = conn.execute("""
                SELECT seq, stage, details, timestamp FROM job_events
                WHERE job_id = ? AND seq > ? ORDER BY seq LIMIT 100
            """, (job_id, after)).fetchall()
        return self._job(job), [{**dict(row), "details": json.loads(row["details"])} for row in rows]

    def metrics(self, workspace: str) -> dict:
        with self.store.connect() as conn:
            rows = conn.execute("""
                SELECT j.kind, j.status, j.created_at, j.updated_at,
                    (SELECT min(timestamp) FROM job_events WHERE job_id = j.id AND stage = 'running') AS first_start,
                    (SELECT max(timestamp) FROM job_events WHERE job_id = j.id AND stage = 'running') AS latest_start
                FROM jobs j
                WHERE j.workspace = ? AND j.status IN ('succeeded', 'failed')
                ORDER BY j.updated_at DESC, j.id LIMIT 100
            """, (workspace,)).fetchall()
        groups = []
        for kind in ("turn", "upload", "vectors", "report", "memory", "wiki"):
            subset = [row for row in rows if row["kind"] == kind]
            if not subset:
                continue
            queue_times = [elapsed_ms(row["created_at"], row["first_start"]) for row in subset if row["first_start"]]
            run_times = [elapsed_ms(row["latest_start"], row["updated_at"]) for row in subset if row["latest_start"]]
            p95 = quantiles(run_times, n=20, method="inclusive")[-1] if len(run_times) > 1 else (run_times or [None])[0]
            groups.append({"kind": kind, "count": len(subset), "failed": sum(row["status"] == "failed" for row in subset),
                           "queue_median_ms": round(median(queue_times)) if queue_times else None,
                           "run_p95_ms": round(p95) if p95 is not None else None})
        return {"samples": len(rows), "groups": groups}

    def claim(self) -> Lease | None:
        eligible = """
            (status = 'queued' AND available_at <= unixepoch())
            OR (status = 'running' AND lease_until <= unixepoch())
        """
        with self.store.connect() as conn:
            if not conn.execute(f"SELECT 1 FROM jobs WHERE {eligible} LIMIT 1").fetchone():
                return None
        with self.store.connect(write=True) as conn:
            expired = conn.execute("""
                SELECT id FROM jobs WHERE status = 'running' AND lease_until <= unixepoch() AND attempt >= max_attempts
            """).fetchall()
            for job in expired:
                conn.execute(f"""
                    UPDATE jobs SET status = 'failed', error = '任务中断且已用尽尝试次数。',
                        lease_token = NULL, lease_until = NULL, updated_at = {NOW} WHERE id = ?
                """, (job["id"],))
                self.emit(conn, job["id"], "failed", {"reason": "lease_expired"})
            row = conn.execute(f"""
                SELECT id, workspace, kind, subject, payload, attachment, status, attempt, max_attempts
                FROM jobs WHERE ({eligible}) AND attempt < max_attempts
                ORDER BY available_at, created_at, id LIMIT 1
            """).fetchone()
            if not row:
                return None
            token = uuid4().hex
            attempt = row["attempt"] + 1
            conn.execute(f"""
                UPDATE jobs SET status = 'running', attempt = ?, lease_token = ?, lease_until = unixepoch() + ?,
                    error = NULL, updated_at = {NOW} WHERE id = ?
            """, (attempt, token, LEASE_SECONDS, row["id"]))
            self.emit(conn, row["id"], "running", {"attempt": attempt, "recovered": row["status"] == "running"})
            return Lease(row["id"], row["workspace"], row["kind"], row["subject"], token, attempt,
                         row["max_attempts"], json.loads(row["payload"]), row["attachment"])

    def renew(self, lease: Lease) -> bool:
        with self.store.connect() as conn:
            return bool(conn.execute("""
                UPDATE jobs SET lease_until = unixepoch() + ? WHERE id = ? AND status = 'running'
                AND lease_token = ? AND lease_until > unixepoch()
            """, (LEASE_SECONDS, lease.id, lease.token)).rowcount)

    @staticmethod
    def assert_owned(conn: sqlite3.Connection, lease: Lease) -> None:
        row = conn.execute("""
            SELECT id FROM jobs WHERE id = ? AND status = 'running' AND lease_token = ? AND lease_until > unixepoch()
        """, (lease.id, lease.token)).fetchone()
        if not row:
            raise LeaseExpired

    def progress(self, lease: Lease, stage: str, details: dict) -> None:
        with self.store.connect(write=True) as conn:
            self.assert_owned(conn, lease)
            self.emit(conn, lease.id, stage, details)

    def complete(self, conn: sqlite3.Connection, lease: Lease, result: dict) -> None:
        self.assert_owned(conn, lease)
        conn.execute(f"""
            UPDATE jobs SET status = 'succeeded', result = ?, attachment = NULL, lease_token = NULL,
            lease_until = NULL, updated_at = {NOW} WHERE id = ?
        """, (encode(result), lease.id))
        self.emit(conn, lease.id, "succeeded")

    def finish(self, lease: Lease, result: dict) -> None:
        with self.store.connect(write=True) as conn:
            self.complete(conn, lease, result)

    def fail(self, lease: Lease, error: str, retryable: bool) -> None:
        retry = retryable and lease.attempt < lease.max_attempts
        status = "queued" if retry else "failed"
        delay = 2 ** lease.attempt if retry else 0
        with self.store.connect(write=True) as conn:
            self.assert_owned(conn, lease)
            conn.execute(f"""
                UPDATE jobs SET status = ?, error = ?, lease_token = NULL, lease_until = NULL,
                available_at = unixepoch() + ?, updated_at = {NOW} WHERE id = ?
            """, (status, error, delay, lease.id))
            self.emit(conn, lease.id, "retrying" if retry else "failed", {"message": error, "delay": delay})

    def change(self, workspace: str, job_id: str, action: str) -> dict | None:
        with self.store.connect(write=True) as conn:
            job = conn.execute("SELECT * FROM jobs WHERE id = ? AND workspace = ?", (job_id, workspace)).fetchone()
            if not job:
                return None
            if action == "retry":
                if job["status"] != "failed":
                    raise QueueConflict("只有失败的任务可以重试。")
                if job["kind"] == "turn":
                    self._valid_thread(conn, workspace, job["subject"], json.loads(job["payload"])["revision"])
                try:
                    conn.execute(f"""
                        UPDATE jobs SET status = 'queued', attempt = 0, error = NULL, available_at = unixepoch(),
                            updated_at = {NOW} WHERE id = ?
                    """, (job_id,))
                except sqlite3.IntegrityError as exc:
                    raise QueueConflict("此对象已有进行中的任务。") from exc
                self.emit(conn, job_id, "queued", {"manual": True})
            elif job["status"] in ("queued", "failed") or (job["status"] == "running" and
                                                          job["kind"] in ("turn", "report", "memory", "wiki")):
                conn.execute(f"""
                    UPDATE jobs SET status = 'canceled', attachment = NULL, error = NULL, lease_token = NULL,
                        lease_until = NULL, updated_at = {NOW} WHERE id = ?
                """, (job_id,))
                self.emit(conn, job_id, "canceled")
            else:
                raise QueueConflict("此任务当前无法取消。")
            return self._job(conn.execute(f"SELECT {COLUMNS} FROM jobs WHERE id = ?", (job_id,)).fetchone())


class Worker:
    def __init__(self, queue: Queue, run, concurrency: int = 2):
        self.queue = queue
        self.run_job = run
        self.stop_signal = Event()
        self.threads = [Thread(target=self.work, name=f"relaydesk-worker-{i + 1}", daemon=True)
                        for i in range(concurrency)]

    def start(self):
        for thread in self.threads:
            thread.start()

    def stop(self):
        self.stop_signal.set()
        for thread in self.threads:
            thread.join(timeout=2)

    def work(self):
        while not self.stop_signal.is_set():
            try:
                lease = self.queue.claim()
                if lease:
                    self.execute(lease)
                    continue
            except Exception:
                LOG.exception("Could not claim or finalize a job")
            self.stop_signal.wait(0.3)

    def execute(self, lease: Lease) -> None:
        completed = Event()

        def heartbeat():
            while not completed.wait(LEASE_SECONDS / 3):
                try:
                    if not self.queue.renew(lease):
                        return
                except sqlite3.Error:
                    LOG.exception("Could not renew job lease")

        thread = Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            try:
                self.run_job(lease)
            except (ValueError, StaleThread, IncidentConflict, LookupError) as exc:
                self.queue.fail(lease, str(exc), retryable=False)
            except RetryableJob as exc:
                self.queue.fail(lease, str(exc), retryable=True)
            except LeaseExpired:
                raise
            except Exception:
                LOG.exception("Job %s failed", lease.id)
                self.queue.fail(lease, "任务执行失败，请重试。", retryable=True)
        except LeaseExpired:
            LOG.info("Job %s was reassigned", lease.id)
        finally:
            completed.set()
            thread.join()


def elapsed_ms(start: str, end: str) -> float:
    return max(0, (datetime.fromisoformat(end) - datetime.fromisoformat(start)).total_seconds() * 1000)
