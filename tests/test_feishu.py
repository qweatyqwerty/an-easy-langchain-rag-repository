import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace as Obj
from unittest import TestCase

from relaydesk.feishu_bridge import Bridge
from relaydesk.models import Gateway
from relaydesk.runtime import Runtime


def event(mid, user="alice", chat="private", mention=None):
    sender = Obj(sender_type="user", sender_id=Obj(open_id=user), tenant_key="tenant")
    msg = Obj(message_type="text", chat_type="p2p" if chat=="private" else "group",
              message_id=mid, chat_id=chat, mentions=[],
              content=json.dumps({"text": "蓝牙耳机如何连接？"}))
    if mention:
        msg.mentions = [Obj(key="@_user_1", id=Obj(open_id=mention))]
        msg.content = json.dumps({"text": "@_user_1 蓝牙耳机如何连接？"})
    return Obj(event=Obj(sender=sender, message=msg))


class FeishuTest(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Runtime(Path(tmp.name)/"test.sqlite3", Gateway())
        self.addCleanup(self.r.close)
        self.r.ingest("personal", "manual.txt", "蓝牙耳机连接需要先打开手机蓝牙。".encode())
        self.out = []
        self.bridge = Bridge(self.r, "personal", "fixture", lambda *args: self.out.append(args), "bot")

    def process(self):
        self.bridge.tick()
        while job := self.r.queue.claim():
            self.r.worker.execute(job)
        self.bridge.tick()

    def test_order_dedup_and_recovery(self):
        for mid in ("m1","m1","m2"):
            self.bridge.receive(event(mid))
        self.bridge.tick()
        self.bridge = Bridge(self.r, "personal", "fixture", lambda *args: self.out.append(args))
        self.process()
        self.process()
        self.bridge.receive(event("m1"))
        self.bridge.tick()
        self.assertEqual([row[0] for row in self.out], ["m1","m2"])
        self.assertIn("manual.txt",self.out[0][1])
        with self.r.store.connect() as db:
            rows = db.execute("SELECT revision FROM threads WHERE customer LIKE 'fs-%'").fetchall()
            self.assertEqual([row[0] for row in rows],[2])

    def test_user_and_group_boundaries(self):
        robot = event("robot")
        robot.event.sender.sender_type = "app"
        for data in (robot,event("m1"),event("m2","bob"),event("m3",chat="group"),
                     event("m4",chat="group",mention="other"),event("m5",chat="group",mention="bot")):
            self.bridge.receive(data)
        self.process()
        self.assertEqual({row[0] for row in self.out},{"m1","m2","m5"})
        with self.r.store.connect() as db:
            self.assertEqual(db.execute("SELECT count(DISTINCT customer) FROM feishu_inbox").fetchone()[0],3)
            self.assertFalse(db.execute("SELECT 1 FROM turns WHERE question LIKE '@%'").fetchone())

    def test_official_sdk_event(self):
        try:
            import lark_oapi as lark
        except ImportError:
            self.skipTest("optional Feishu SDK not installed")
        handler = lark.EventDispatcherHandler.builder("", "").register_p2_im_message_receive_v1(
            self.bridge.receive).build()
        payload = {"schema":"2.0", "header":{"event_type":"im.message.receive_v1","event_id":"test"},
                   "event":{"sender":{"sender_id":{"open_id":"test"},"sender_type":"user","tenant_key":"fixture"},
                            "message":{"message_id":"sdk-1","chat_id":"private","chat_type":"p2p",
                                       "message_type":"text","content":json.dumps({"text":"蓝牙耳机如何连接？"})}}}
        handler._do_without_validation(json.dumps(payload).encode())
        self.process()
        self.assertEqual(self.out[0][0], "sdk-1")
        self.assertIn("manual.txt", self.out[0][1])

    def test_retry_uses_same_uuid(self):
        def fail(*args):
            self.out.append(args)
            raise TimeoutError()
        self.bridge.reply = fail
        self.bridge.receive(event("m1"))
        self.process()
        with self.r.store.connect(write=True) as db:
            db.execute("UPDATE feishu_inbox SET due=0")
        self.bridge.reply = lambda *args: self.out.append(args)
        self.bridge.tick()
        self.assertEqual(len(self.out),2)
        self.assertEqual(self.out[0],self.out[1])
