from __future__ import annotations

import hashlib
import json
import sqlite3
from uuid import uuid4

from .documents import parse_document
from .exports import plain_markdown
from .store import NOW, Store, document_identity, encode, escaped_like

BRANCHES = {
    "open": {"investigating"},
    "investigating": {"monitoring", "resolved"},
    "monitoring": {"investigating", "resolved"},
    "resolved": {"investigating"},
}
STATES = {"open": "待分诊", "investigating": "排查中", "monitoring": "观察中", "resolved": "已解决"}
FIELDS = ("title", "severity", "owner", "impact", "next_update", "resolution", "status")


class IncidentConflict(Exception):
    pass


def incident_record(row: sqlite3.Row) -> dict:
    record = {key: row[key] for key in row.keys() if key not in {"workspace", "request_key", "fingerprint"}}
    record["code"] = f"RD-{record['number']:04d}"
    return record


class Incidents:
    def __init__(self, store: Store):
        self.store = store

    def list(self, workspace: str, status: str | None, search: str, limit: int, offset: int) -> dict:
        pattern = escaped_like(search)
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            counts = conn.execute("""
                SELECT status, count(*) AS count, sum(status != 'resolved' AND next_update IS NOT NULL
                    AND next_update < strftime('%Y-%m-%dT%H:%M:%fZ','now')) AS overdue
                FROM incidents WHERE workspace = ? GROUP BY status
            """, (workspace,)).fetchall()
            rows = conn.execute("""
                SELECT i.id, i.number, i.title, i.severity, i.status, i.owner, i.next_update, i.revision,
                    i.created_at, i.updated_at,
                    (SELECT count(*) FROM incident_checks c WHERE c.incident_id = i.id AND c.done = 0) AS pending
                FROM incidents i WHERE workspace = ? AND (? IS NULL OR status = ?)
                AND (title LIKE ? ESCAPE '!' OR owner LIKE ? ESCAPE '!' OR printf('RD-%04d',number) LIKE ? ESCAPE '!')
                ORDER BY updated_at DESC, number DESC LIMIT ? OFFSET ?
            """, (workspace, status, status, pattern, pattern, pattern, limit + 1, offset)).fetchall()
        return {"items": [incident_record(row) for row in rows[:limit]], "more": len(rows) > limit,
                "counts": {row["status"]: row["count"] for row in counts},
                "overdue": sum(row["overdue"] for row in counts)}

    @staticmethod
    def _row(conn: sqlite3.Connection, workspace: str, incident_id: str) -> sqlite3.Row:
        row = conn.execute("SELECT * FROM incidents WHERE workspace = ? AND id = ?",
                           (workspace, incident_id)).fetchone()
        if not row:
            raise LookupError("找不到此工单。")
        return row

    @staticmethod
    def _revision(row: sqlite3.Row, revision: int) -> None:
        if row["revision"] != revision:
            raise IncidentConflict("工单有新版本，请刷新后重试。")

    @staticmethod
    def _event(conn: sqlite3.Connection, incident_id: str, kind: str, details: dict) -> None:
        conn.execute("INSERT INTO incident_events(incident_id, kind, details) VALUES (?, ?, ?)",
                     (incident_id, kind, encode(details)))

    @staticmethod
    def _advance(conn: sqlite3.Connection, incident_id: str) -> None:
        conn.execute(f"UPDATE incidents SET revision = revision + 1, updated_at = {NOW} WHERE id = ?",
                     (incident_id,))

    @staticmethod
    def _timeline(conn: sqlite3.Connection, incident_id: str, before: int | None = None) -> dict:
        rows = conn.execute("""
            SELECT id, kind, details, created_at FROM incident_events
            WHERE incident_id = ? AND (? IS NULL OR id < ?) ORDER BY id DESC LIMIT 51
        """, (incident_id, before, before)).fetchall()
        items = [{**dict(row), "details": json.loads(row["details"])} for row in rows[:50]]
        return {"items": items, "before": items[-1]["id"] if len(rows) > 50 else None}

    def _detail(self, conn: sqlite3.Connection, workspace: str, incident_id: str) -> dict:
        record = incident_record(self._row(conn, workspace, incident_id))
        record["checks"] = [{**dict(row), "done": bool(row["done"]),
                             "source": json.loads(row["source"]) if row["source"] else None}
                            for row in conn.execute("""
                                SELECT id, title, done, source FROM incident_checks WHERE incident_id = ? ORDER BY rowid
                            """, (incident_id,))]
        record["evidence"] = [json.loads(row["snapshot"]) for row in conn.execute("""
            SELECT snapshot FROM incident_evidence WHERE incident_id = ? ORDER BY rowid DESC
        """, (incident_id,))]
        record["publications"] = [dict(row) for row in conn.execute("""
            SELECT p.case_revision, p.title, p.document_id, p.created_at, d.retired
            FROM incident_publications p LEFT JOIN documents d ON d.id = p.document_id
            WHERE p.incident_id = ? ORDER BY p.case_revision DESC
        """, (incident_id,))]
        record["timeline"] = self._timeline(conn, incident_id)
        return record

    def get(self, workspace: str, incident_id: str) -> dict:
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            return self._detail(conn, workspace, incident_id)

    def timeline(self, workspace: str, incident_id: str, before: int) -> dict:
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            self._row(conn, workspace, incident_id)
            return self._timeline(conn, incident_id, before)

    def create(self, workspace: str, fields: dict, source: dict | None, key: str | None) -> dict:
        fingerprint = hashlib.sha256(encode([fields, source]).encode()).hexdigest()
        with self.store.connect(write=True) as conn:
            if key:
                existing = conn.execute("""
                    SELECT id, fingerprint FROM incidents WHERE workspace = ? AND request_key = ?
                """, (workspace, key)).fetchone()
                if existing:
                    if existing["fingerprint"] != fingerprint:
                        raise IncidentConflict("该请求编号已用于不同的工单内容。")
                    return self._detail(conn, workspace, existing["id"])
            incident_id = uuid4().hex
            conn.execute("""
                INSERT INTO incidents(id, workspace, title, severity, owner, impact, next_update, request_key, fingerprint)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (incident_id, workspace, fields["title"], fields["severity"], fields["owner"], fields["impact"],
                  fields["next_update"], key, fingerprint if key else None))
            self._event(conn, incident_id, "created", {})
            if source:
                self._attach(conn, workspace, incident_id, source, seed_checks=True)
            return self._detail(conn, workspace, incident_id)

    def update(self, workspace: str, incident_id: str, revision: int, changes: dict) -> dict:
        with self.store.connect(write=True) as conn:
            row = self._row(conn, workspace, incident_id)
            self._revision(row, revision)
            fields = {key: changes.get(key, row[key]) for key in FIELDS}
            changed = [key for key, value in fields.items() if value != row[key]]
            if not changed:
                return self._detail(conn, workspace, incident_id)
            if "status" in changed and fields["status"] not in BRANCHES[row["status"]]:
                raise IncidentConflict("此工单不能直接进入该状态。")
            if fields["status"] == "resolved" and not fields["resolution"]:
                raise ValueError("解决工单时请填写处理结果。")
            conn.execute(f"""
                UPDATE incidents SET title = ?, severity = ?, owner = ?, impact = ?, next_update = ?,
                    resolution = ?, status = ?, revision = revision + 1, updated_at = {NOW} WHERE id = ?
            """, (*fields.values(), incident_id))
            if "status" in changed:
                self._event(conn, incident_id, "transition", {"from": row["status"], "to": fields["status"]})
            if set(changed) - {"status"}:
                self._event(conn, incident_id, "updated", {"fields": [key for key in changed if key != "status"]})
            return self._detail(conn, workspace, incident_id)

    def _attach(self, conn: sqlite3.Connection, workspace: str, incident_id: str, source: dict, *,
                seed_checks: bool = False) -> None:
        thread, turn = source["thread_id"], source["revision"]
        row = conn.execute("""
            SELECT t.question, t.result FROM turns t JOIN threads h ON h.id = t.thread_id
            WHERE h.workspace = ? AND h.id = ? AND t.revision = ?
        """, (workspace, thread, turn)).fetchone()
        if not row:
            raise LookupError("找不到当前知识库中的答复。")
        result = json.loads(row["result"])
        claims = [claim for claim in result.get("claims", []) if claim.get("sources")]
        if not claims:
            raise ValueError("只有带产品资料引用的答复可以关联到工单。")
        if conn.execute("SELECT count(*) FROM incident_evidence WHERE incident_id = ?", (incident_id,)).fetchone()[0] >= 30:
            raise ValueError("每个工单最多关联 30 轮答复。")
        snapshot = {"thread_id": thread, "revision": turn, "question": row["question"],
                    "claims": claims, "gaps": result.get("gaps", [])}
        conn.execute("INSERT INTO incident_evidence VALUES (?, ?, ?, ?)", (incident_id, thread, turn, encode(snapshot)))
        self._event(conn, incident_id, "evidence", {"thread_id": thread, "revision": turn})
        if seed_checks:
            for claim in (item for item in claims[:8] if item.get("kind") != "source_condition"):
                provenance = {"thread_id": thread, "revision": turn, **claim["sources"][0]}
                conn.execute("INSERT INTO incident_checks(id, incident_id, title, source) VALUES (?, ?, ?, ?)",
                             (uuid4().hex, incident_id, claim["text"][:900], encode(provenance)))

    def attach(self, workspace: str, incident_id: str, revision: int, source: dict) -> dict:
        with self.store.connect(write=True) as conn:
            row = self._row(conn, workspace, incident_id)
            existing = conn.execute("""
                SELECT 1 FROM incident_evidence WHERE incident_id = ? AND thread_id = ? AND turn_revision = ?
            """, (incident_id, source["thread_id"], source["revision"])).fetchone()
            if not existing:
                self._revision(row, revision)
                self._attach(conn, workspace, incident_id, source)
                self._advance(conn, incident_id)
            return self._detail(conn, workspace, incident_id)

    def add_note(self, workspace: str, incident_id: str, revision: int, note: str) -> dict:
        with self.store.connect(write=True) as conn:
            self._revision(self._row(conn, workspace, incident_id), revision)
            self._event(conn, incident_id, "note", {"text": note})
            self._advance(conn, incident_id)
            return self._detail(conn, workspace, incident_id)

    def change_check(self, workspace: str, incident_id: str, revision: int, *,
                     check_id: str | None = None, title: str | None = None, done: bool | None = None) -> dict:
        with self.store.connect(write=True) as conn:
            self._revision(self._row(conn, workspace, incident_id), revision)
            if check_id is None:
                if conn.execute("SELECT count(*) FROM incident_checks WHERE incident_id = ?", (incident_id,)).fetchone()[0] >= 100:
                    raise ValueError("每个工单最多维护 100 项检查。")
                conn.execute("INSERT INTO incident_checks(id, incident_id, title) VALUES (?, ?, ?)",
                             (uuid4().hex, incident_id, title))
                self._event(conn, incident_id, "check_added", {"title": title})
            else:
                check = conn.execute("SELECT title, done FROM incident_checks WHERE id = ? AND incident_id = ?",
                                     (check_id, incident_id)).fetchone()
                if not check:
                    raise LookupError("找不到此检查项。")
                if bool(check["done"]) == done:
                    return self._detail(conn, workspace, incident_id)
                conn.execute("UPDATE incident_checks SET done = ? WHERE id = ?", (done, check_id))
                self._event(conn, incident_id, "check_changed", {"title": check["title"], "done": done})
            self._advance(conn, incident_id)
            return self._detail(conn, workspace, incident_id)

    def publish(self, workspace: str, incident_id: str, revision: int, title: str, content: str) -> dict:
        with self.store.connect(write=True) as conn:
            row = self._row(conn, workspace, incident_id)
            code = f"RD-{row['number']:04d}"
            data = f"# {plain_markdown(title)}\n\n关联工单 {code}\n\n{content}\n".encode()
            document_id, digest = document_identity(workspace, data)
            replay = conn.execute("""
                SELECT digest FROM incident_publications WHERE incident_id = ? AND case_revision = ?
            """, (incident_id, revision)).fetchone()
            if replay and replay["digest"] == digest:
                return self._detail(conn, workspace, incident_id)
            self._revision(row, revision)
            if row["status"] != "resolved":
                raise IncidentConflict("请先解决工单，再发布复盘。")
            last = conn.execute("""
                SELECT * FROM incident_publications WHERE incident_id = ? ORDER BY case_revision DESC LIMIT 1
            """, (incident_id,)).fetchone()
            existing = conn.execute("SELECT retired FROM documents WHERE id = ?", (document_id,)).fetchone()
            if existing and existing["retired"]:
                raise IncidentConflict("相同内容的资料已停用，请恢复检索或修改复盘。")
            if last and last["document_id"] == document_id and existing:
                return self._detail(conn, workspace, incident_id)
            name = f"postmortem-{code.lower()}-v{revision}.md"
            doc = self.store.insert_document(conn, workspace, name, document_id, digest, parse_document(name, data),
                                             label=title, category="incident", tags=(code, "工单复盘"))
            if last and last["owned"] and last["document_id"] and last["document_id"] != document_id:
                conn.execute("UPDATE documents SET retired = 1 WHERE id = ? AND workspace = ?",
                             (last["document_id"], workspace))
            conn.execute("""
                INSERT INTO incident_publications(incident_id, case_revision, title, digest, document_id, owned)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (incident_id, revision, title, digest, document_id, not doc["duplicate"]))
            self._event(conn, incident_id, "published", {"title": title, "document_id": document_id})
            self._advance(conn, incident_id)
            return self._detail(conn, workspace, incident_id)


def postmortem(record: dict) -> dict:
    lines = ["## 适用现象", "", plain_markdown(record["impact"] or record["title"]), "",
             "## 处理与恢复", "", plain_markdown(record["resolution"])]
    completed = [check for check in record["checks"] if check["done"]]
    if completed:
        lines += ["", "## 已执行的检查", ""]
        lines.extend(f"- {plain_markdown(check['title'])}" for check in completed)
    return {"title": f"{record['title'][:70]} · 复盘", "content": "\n".join(lines)[:12000],
            "revision": record["revision"]}


def handoff(record: dict) -> str:
    lines = [f"# {record['code']} {plain_markdown(record['title'])}", "",
             f"- 状态：{STATES[record['status']]} · {record['severity'].upper()}",
             f"- 处理人：{plain_markdown(record['owner'] or '待分配')}",
             f"- 下次更新（UTC）：{record['next_update'] or '待安排'}",
             "", "## 影响", "", plain_markdown(record["impact"] or "待核对"),
             "", "## 排查清单", ""]
    lines.extend(f"- [{'x' if check['done'] else ' '}] {plain_markdown(check['title'])}" for check in record["checks"])
    lines += ["", "## 处理结果", "", plain_markdown(record["resolution"] or "待填写"), "", "## 证据与缺口", ""]
    for item in record["evidence"]:
        lines.append(f"- {plain_markdown(item['question'])}")
        for claim in item["claims"]:
            lines.append(f"  - {plain_markdown(claim['text'])}")
            lines.extend(f"    - {plain_markdown(source['name'])} / {plain_markdown(source['location'])}"
                         for source in claim["sources"])
        lines.extend(f"  - 待核对：{plain_markdown(gap)}" for gap in item["gaps"])
    notes = [event for event in record["timeline"]["items"] if event["kind"] == "note"]
    if notes:
        lines += ["", "## 近期排查记录", ""]
        lines.extend(f"- {event['created_at']} · {plain_markdown(event['details']['text'])}" for event in reversed(notes))
    return "\n".join(lines) + "\n"
