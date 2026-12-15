"""Durable Feishu inbox. Only the websocket process needs the optional SDK."""
import hashlib
import json
import sqlite3
from uuid import uuid4

from .jobs import QueueConflict
from .store import NOW


def digest(*parts):
    return hashlib.sha256(json.dumps(parts).encode()).hexdigest()[:32]


def render(result):
    if result.get("kind") == "memory_proposal":
        return "已提交记忆建议，等待客服审核。" if result.get("memory_proposal") else "本次未新增记忆。"
    if result.get("kind") == "memory_recall":
        return "请联系人工客服核对客户记录。"
    if result.get("kind") == "official_search":
        return result["claims"][0]["text"] if result["claims"] else result["gaps"][0]
    claims = result.get("claims", [])
    if not claims:
        return "暂时没有找到可靠依据，请补充产品型号和具体现象，或联系人工客服。"
    names = dict.fromkeys(s["name"] for c in claims for s in c["sources"])
    lines = [c["text"] for c in claims]
    if result.get("status") == "partial":
        lines.append("现有资料仅能回答部分问题，请联系人工客服确认。")
    return ("\n".join(lines)[:2300] + "\n\n依据：" + "、".join(names)[:350])


class Bridge:
    def __init__(self, runtime, workspace, app_id, reply, bot_id=""):
        self.runtime, self.workspace = runtime, workspace
        self.app, self.reply, self.bot = app_id, reply, bot_id
        with runtime.store.connect(write=True) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS feishu_inbox(
                    seq INTEGER PRIMARY KEY, app TEXT NOT NULL, workspace TEXT NOT NULL,
                    mid TEXT NOT NULL, customer TEXT NOT NULL, question TEXT NOT NULL,
                    job TEXT, state TEXT DEFAULT 'waiting', attempts INTEGER DEFAULT 0,
                    due INTEGER DEFAULT 0, created INTEGER DEFAULT (unixepoch()),
                    UNIQUE(app,mid))
            """)
            db.execute("CREATE INDEX IF NOT EXISTS feishu_pending ON feishu_inbox(app, workspace, state, customer, seq)")

    def receive(self, data):
        event = data.event
        msg, sender = event.message, event.sender
        if not msg or not sender or sender.sender_type != "user" or msg.message_type != "text":
            return
        who = getattr(sender.sender_id, "open_id", None)
        if not (who and msg.chat_id and msg.message_id) or msg.chat_type not in ("group", "p2p"):
            return
        try:
            body = json.loads(msg.content)
        except (TypeError, ValueError):
            return
        if not isinstance(body, dict) or not isinstance(body.get("text"), str):
            return
        text = body["text"]
        if msg.chat_type == "group":
            keys = [m.key for m in msg.mentions or [] if m.key and self.bot and getattr(m.id, "open_id", None) == self.bot]
            if not keys:
                return
            for key in keys:
                text = text.replace(key, "")
        question = text.strip()
        if not question:
            return
        customer = "fs-" + digest(self.app, sender.tenant_key, msg.chat_id, who)
        with self.runtime.store.connect(write=True, timeout=.8) as db:
            db.execute("""INSERT INTO feishu_inbox(app,workspace,mid,customer,question) VALUES(?,?,?,?,?)
                          ON CONFLICT(app,mid) DO NOTHING""",
                       (self.app, self.workspace, msg.message_id, customer, question[:901]))

    def _schedule(self, db, row):
        user = row["customer"]
        thread = db.execute("""SELECT id, revision FROM threads WHERE workspace=? AND customer=?
                               AND archived=0 AND revision<60 ORDER BY updated_at DESC, rowid DESC LIMIT 1""",
                            (self.workspace, user)).fetchone()
        tid, rev = tuple(thread) if thread else (uuid4().hex, 0)
        if not thread:
            db.execute(f"INSERT INTO threads(id,workspace,customer,updated_at) VALUES(?,?,?,{NOW})",
                       (tid, self.workspace, user))
        job = self.runtime.queue.enqueue(self.workspace, "turn", row["question"][:72],
            {"question": row["question"], "revision": rev, "mode": "lookup"},
            subject=tid, request_key="fs-"+digest(self.app,row["mid"]), connection=db)
        db.execute("UPDATE feishu_inbox SET job=? WHERE seq=?", (job["id"], row["seq"]))

    def tick(self):
        with self.runtime.store.connect() as db:
            ids = db.execute("""
                SELECT seq FROM feishu_inbox f WHERE app=? AND workspace=? AND state='waiting'
                AND due<=unixepoch() AND NOT EXISTS (
                    SELECT 1 FROM feishu_inbox x WHERE x.app=f.app AND x.workspace=f.workspace
                    AND x.customer=f.customer AND x.seq<f.seq AND x.state='waiting')
                ORDER BY seq LIMIT 100""", (self.app,self.workspace)).fetchall()
        for item in ids:
            try:
                self._process(item[0])
            except QueueConflict:
                continue
            except (ValueError, LookupError, TypeError) as exc:
                print("飞书消息状态异常", type(exc).__name__, flush=True)
                with self.runtime.store.connect(write=True) as db:
                    db.execute("UPDATE feishu_inbox SET state='failed', question='' WHERE seq=?", (item[0],))

    def _process(self, seq):
        with self.runtime.store.connect(write=True) as db:
            row = db.execute("""SELECT * FROM feishu_inbox WHERE seq=? AND state='waiting'
                                AND due<=unixepoch()""", (seq,)).fetchone()
            if not row:
                return
            if db.execute("SELECT unixepoch()-?", (row["created"],)).fetchone()[0] > 1800:
                db.execute("UPDATE feishu_inbox SET state='expired',question='' WHERE seq=?", (seq,))
                return
            if not 2 <= len(row["question"]) <= 900:
                text = "请输入 2 至 900 个字符的文字问题。"
            elif not row["job"]:
                return self._schedule(db, row)
            else:
                job = db.execute("SELECT status,result FROM jobs WHERE id=?", (row["job"],)).fetchone()
                if job and job["status"] in ("queued","running"):
                    return
                text = "本次处理未完成，请稍后再试。"
                if job and job["status"] == "succeeded":
                    info = json.loads(job["result"])
                    turn = db.execute("""SELECT t.result FROM turns t JOIN threads h ON h.id=t.thread_id
                        WHERE t.thread_id=? AND t.revision=? AND h.workspace=? AND h.customer=?""",
                        (info["thread_id"], info["revision"], self.workspace, row["customer"])).fetchone()
                    if turn:
                        text = render(json.loads(turn["result"]))
            db.execute("UPDATE feishu_inbox SET due=unixepoch()+120 WHERE seq=?", (seq,))
        try:
            self.reply(row["mid"], text, digest(self.app,row["mid"]))
            state = "sent"
        except Exception as exc:
            state = "failed" if row["attempts"] >= 2 else "waiting"
            print("飞书回复未成功", type(exc).__name__, state, flush=True)
        with self.runtime.store.connect(write=True) as db:
            db.execute("""UPDATE feishu_inbox SET attempts=attempts+1,state=?,due=unixepoch()+?,
                         question=CASE WHEN ?='waiting' THEN question ELSE '' END WHERE seq=?""",
                       (state, 5*(row["attempts"]+1), state, seq))

    def run(self, stop):
        while not stop.wait(.6):
            try:
                self.tick()
            except sqlite3.Error:
                print("飞书收件队列数据库暂时不可用。", flush=True)
