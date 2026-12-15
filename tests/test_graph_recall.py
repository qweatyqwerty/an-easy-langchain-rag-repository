from unittest import TestCase

from relaydesk.graph_recall import GraphRecall
from relaydesk.knowledge import entity_id
from relaydesk.models import Gateway
from relaydesk.retrieval import Index
from relaydesk.wiki_model import Topic, WikiSnapshot
from relaydesk.workflow import answer


class GraphRecallTests(TestCase):
    def test_cross_document_wiki_bridge(self):
        def chunk(key, text):
            return dict(id=key, document_id=key, name=key, location="正文", text=text, embedding=None)

        first = chunk("A", "星河耳机配对依赖蓝牙连接。")
        second = chunk("B", "蓝牙连接需要长按圆形按钮五秒。")
        topic = Topic("蓝牙连接", {"ref": dict(second, quote=second["text"])})
        wiki = WikiSnapshot({entity_id(topic.title): topic}, {}, [], [
            dict(head="星河耳机", relation="依赖", tail=topic.title, source=dict(first, quote=first["text"]))])
        idx = Index([first, second], Gateway())
        question = "星河耳机怎么配对？"
        recall = GraphRecall(idx, wiki)
        base = answer(idx, Gateway(), question)
        result = answer(idx, Gateway(), question, wiki_search=recall)
        self.assertNotIn("五秒", str(base["claims"]))
        self.assertIn("五秒", str(result["claims"]))
        self.assertEqual(result["trace"][1]["retrieval"][0]["wiki"], 1)
        self.assertEqual([r["id"] for r in GraphRecall(Index([first], Gateway()), wiki)(question)], ["A"])
        self.assertFalse(GraphRecall(Index([second], Gateway()), wiki)(question))
        self.assertFalse(recall("星河耳机异常 ERR-456"))
        wiki.relations.clear()
        self.assertNotEqual(recall.version, GraphRecall(idx, wiki).version)
