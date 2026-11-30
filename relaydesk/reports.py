from __future__ import annotations

import hashlib
import json
import sqlite3
from difflib import unified_diff
from typing import Literal

from .incidents import STATES, IncidentConflict, Incidents
from .jobs import Lease, Queue
from .store import Store, encode

SectionKey = Literal["overview", "progress", "evidence", "followup"]
TITLES: dict[SectionKey, str] = {
    "overview": "工单概况", "progress": "排查与处理", "evidence": "证据与出处", "followup": "待核查与下一步",
}
TEMPLATE_REVISION = 1


def report_inputs(record: dict) -> dict:
    checks = record["checks"]
    evidence = record["evidence"]
    notes = (event for event in record["timeline"]["items"] if event["kind"] == "note")
    pointers = []
    for linked in evidence[:12]:
        claims = []
        for claim in linked["claims"]:
            sources = [{key: source[key] for key in ("id", "name", "location", "quote")}
                       for source in claim["sources"] if source["quote"] in source["text"]]
            if sources:
                claims.append({"text": claim["text"], "sources": sources})
        pointers.append({"question": linked["question"], "claims": claims})
    return {
        "overview": {key: record[key] for key in ("title", "severity", "impact", "status")},
        "progress": {"checklist": [{"title": item["title"], "done": item["done"]} for item in checks],
                     "resolution": record["resolution"],
                     "notes": [{"at": event["created_at"], "text": event["details"]["text"]} for event in notes]},
        "evidence": {"linked": pointers, "omitted": max(0, len(evidence) - len(pointers))},
        "followup": {"pending": [check["title"] for check in checks if not check["done"]],
                     "gaps": list(dict.fromkeys(gap for item in evidence for gap in item["gaps"])),
                     "owner": record["owner"], "next_update": record["next_update"]},
    }


def basis(key: str, data: dict) -> str:
    return hashlib.sha256(encode([TEMPLATE_REVISION, key, data]).encode()).hexdigest()


def compose(key: SectionKey, data: dict) -> list[str]:
    if key == "overview":
        return [data["title"], f"{STATES[data['status']]} · {data['severity'].upper()}",
                data["impact"] or "影响范围待核对。"]
    if key == "progress":
        lines = [data["resolution"] or "处理结果待记录。"]
        lines.extend(f"{'已完成' if item['done'] else '待核对'} · {item['title']}" for item in data["checklist"])
        lines.extend(f"{item['at']} · {item['text']}" for item in reversed(data["notes"]))
        return lines
    if key == "evidence":
        lines = []
        for link in data["linked"]:
            if link["claims"]:
                lines.append(link["question"])
            for claim in link["claims"]:
                lines.append(claim["text"])
                lines.extend(f"来源 · {s['name']} / {s['location']} ｜「{s['quote']}」" for s in claim["sources"])
        if data["omitted"]:
            lines.append(f"另有 {data['omitted']} 轮较早来源可在工单详情查看。")
        return lines or ["尚未关联带原文引文的助手答复。"]
    return [f"处理人 · {data['owner'] or '待分配'}",
            f"下次更新（UTC） · {data['next_update'] or '待安排'}",
            *(f"待检查 · {item}" for item in data["pending"]),
            *(f"待补证据 · {item}" for item in data["gaps"])]


def section(key: SectionKey, data: dict, body: str | None = None) -> dict:
    # Bound the generated document and leave uncropped source data in the case.
    if body is None:
        lines = compose(key, data)
        selected, remaining = [], 12000
        for line in lines:
            if len(line) + 1 > remaining:
                selected.append("更多内容可在工单详情查看。")
                break
            selected.append(line)
            remaining -= len(line) + 1
        return {"key": key, "title": TITLES[key], "basis": basis(key, data),
                "body": "\n".join(selected), "origin": "generated"}
    return {"key": key, "title": TITLES[key], "basis": basis(key, data), "body": body, "origin": "manual"}


class Reports:
    def __init__(self, store: Store):
        self.store = store
        self.incidents = Incidents(store)

    @staticmethod
    def _version(conn: sqlite3.Connection, incident_id: str, version: int | None = None) -> dict | None:
        row = conn.execute("""
            SELECT version, case_revision, case_title, origin, sections, changed, created_at FROM incident_report_versions
            WHERE incident_id = ? AND (? IS NULL OR version = ?) ORDER BY version DESC LIMIT 1
        """, (incident_id, version, version)).fetchone()
        if row is None:
            return None
        return {**dict(row), "sections": json.loads(row["sections"]), "changed": json.loads(row["changed"])}

    @staticmethod
    def _check(record: dict, current: dict | None, case_revision: int, version: int):
        if record["revision"] != case_revision or (current["version"] if current else 0) != version:
            raise IncidentConflict("工单或报告有新版本，请刷新报告后重试。")

    def _save(self, conn: sqlite3.Connection, record: dict, version: int, origin: str,
              sections: list[dict], changed: list[str]) -> dict:
        conn.execute("""
            INSERT INTO incident_report_versions(incident_id,version,case_revision,case_title,origin,sections,changed)
            VALUES (?,?,?,?,?,?,?)
        """, (record["id"], version, record["revision"], record["title"], origin, encode(sections), encode(changed)))
        return self._version(conn, record["id"], version)

    def view(self, workspace: str, incident_id: str, version: int | None = None,
             before: int | None = None) -> dict:
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            record = self.incidents._detail(conn, workspace, incident_id)
            latest = self._version(conn, incident_id)
            selected = self._version(conn, incident_id, version) if version else latest
            if version and not selected:
                raise LookupError("找不到此报告版本。")
            rows = conn.execute("""
                SELECT version, case_revision, origin, changed, created_at FROM incident_report_versions
                WHERE incident_id = ? AND (? IS NULL OR version < ?) ORDER BY version DESC LIMIT 31
            """, (incident_id, before, before)).fetchall()
            job = conn.execute("""
                SELECT id FROM jobs WHERE workspace = ? AND kind = 'report' AND subject = ?
                AND status IN ('queued','running')
            """, (workspace, incident_id)).fetchone()
        stale = []
        if latest:
            inputs = report_inputs(record)
            stale = [item["key"] for item in latest["sections"] if item["basis"] != basis(item["key"], inputs[item["key"]])]
        return {"incident_code": record["code"], "case_revision": record["revision"], "report": selected,
                "latest_version": latest["version"] if latest else 0, "stale": stale,
                "history": [{**dict(row), "changed": json.loads(row["changed"])} for row in rows[:30]],
                "before": rows[29]["version"] if len(rows) > 30 else None, "active_job": job["id"] if job else None}

    def generate(self, queue: Queue, lease: Lease) -> None:
        requested = lease.payload
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            record = self.incidents._detail(conn, lease.workspace, lease.subject)
            current = self._version(conn, record["id"])
            self._check(record, current, requested["case_revision"], requested["version"])
        inputs = report_inputs(record)
        previous = {item["key"]: item for item in current["sections"]} if current else {}
        target = requested["section"]
        if target and not current:
            raise ValueError("请先生成完整报告。")
        next_sections, changed = [], []
        for key in TITLES:
            prior = previous.get(key)
            stale = prior and prior["basis"] != basis(key, inputs[key])
            regenerate = prior is None or key == target or (not target and stale and prior["origin"] != "manual")
            item = section(key, inputs[key]) if regenerate else prior
            next_sections.append(item)
            if item != prior:
                changed.append(key)
            queue.progress(lease, "report_section", {"section": TITLES[key], "method": "generated" if regenerate else "reused"})
        with self.store.connect(write=True) as conn:
            queue.assert_owned(conn, lease)
            head = self.incidents._row(conn, lease.workspace, record["id"])
            latest = self._version(conn, record["id"])
            self._check(head, latest, requested["case_revision"], requested["version"])
            version = requested["version"]
            if changed:
                version += 1
                self._save(conn, record, version, "generated", next_sections, changed)
            queue.complete(conn, lease, {"incident_id": record["id"], "version": version, "changed": changed})

    def edit(self, workspace: str, incident_id: str, case_revision: int, version: int,
             key: SectionKey, body: str) -> dict:
        with self.store.connect(write=True) as conn:
            record = self.incidents._detail(conn, workspace, incident_id)
            current = self._version(conn, incident_id)
            self._check(record, current, case_revision, version)
            replacement = section(key, report_inputs(record)[key], body)
            if replacement in current["sections"]:
                return current
            sections = [replacement if item["key"] == key else item for item in current["sections"]]
            return self._save(conn, record, version + 1, "manual", sections, [key])

    def compare(self, workspace: str, incident_id: str, before: int, after: int) -> dict:
        with self.store.connect() as conn:
            conn.execute("BEGIN")
            self.incidents._row(conn, workspace, incident_id)
            a, b = self._version(conn, incident_id, before), self._version(conn, incident_id, after)
        if not a or not b:
            raise LookupError("找不到此报告版本。")
        changes = []
        for old, new in zip(a["sections"], b["sections"]):
            if old != new:
                diff = "\n".join(unified_diff(old["body"].splitlines(), new["body"].splitlines(),
                                              fromfile=f"v{before}", tofile=f"v{after}", lineterm=""))
                changes.append({"key": new["key"], "title": new["title"], "diff": diff,
                                "source_changed": old["basis"] != new["basis"],
                                "before_origin": old["origin"], "after_origin": new["origin"]})
        return {"before": before, "after": after, "changes": changes}
