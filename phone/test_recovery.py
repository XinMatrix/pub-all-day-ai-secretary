import unittest
from unittest.mock import Mock, patch
from test_skills80 import Response, choice
from skills80 import reason
from conversation import Decision


class Recovery(unittest.IsolatedAsyncioTestCase):
    async def test_recovery_cannot_execute(self):
        for raw in ("not-json", "", '{"action":"reply","reply":"a","reply":"b"}', '{"action":"mystery"}'):
            client=Mock()
            client.post.side_effect=[
                Response({"choices":[{"finish_reason":"stop","message":{"content":raw}}]}),
                Response({"choices":[choice(dict(action="storage"))]})]
            with patch("cloud_link.local_proxy", return_value=None):
                result=await reason(client,"fixture",[dict(role="user",content="合成请求")],False,None,None)
            self.assertIsInstance(result,Decision)
            self.assertEqual(result.action,"reply")
            self.assertNotIn("JSON",result.reply)
            self.assertEqual(client.post.call_count,2)

    async def test_background_cannot_retry_or_trigger_action(self):
        client=Mock()
        client.post.return_value=Response({"choices":[choice(dict(action="storage"))]})
        result=await reason(client,"fixture",[dict(role="user",content="日常")],True,None,None)
        self.assertEqual(result.action,"ignore")
        self.assertEqual(client.post.call_count,1)
