import os
import unittest
from unittest.mock import patch

from relaydesk.models import Gateway, ModelError, environment


@patch("relaydesk.models.load_dotenv")
class BigModelTests(unittest.TestCase):
    @patch.dict(os.environ, {"RELAYDESK_PROVIDER": "bigmodel"}, clear=True)
    def test_offline_without_key(self, _):
        _, gateway = environment()
        self.assertFalse(gateway.chat_model or gateway.embedding_model)

    @patch.dict(os.environ, {"RELAYDESK_PROVIDER": "bigmodel", "RELAYDESK_API_KEY": "fixture-only"}, clear=True)
    def test_chat_and_embedding(self, _):
        _, gateway = environment()
        self.assertNotIn("fixture-only", repr(gateway))
        self.assertEqual(gateway.base, "https://open.bigmodel.cn/api/paas/v4")
        with patch.object(Gateway, "request") as request:
            request.return_value = {"choices": [{"message": {"content": '{"ok":true}'}}]}
            self.assertTrue(gateway.chat("JSON", {})["ok"])
            self.assertEqual(request.call_args.args[1]["model"], "glm-5.3-flash")
            request.return_value = {"data": [{"index": 0, "embedding": [1] * 1024}]}
            self.assertEqual(len(gateway.embed(["test"])[0]), 1024)
            self.assertEqual(request.call_args.args[1]["dimensions"], 1024)
            request.return_value = {"data": [{"index": 0, "embedding": [1]}]}
            with self.assertRaises(ModelError):
                gateway.embed(["test"])
