import asyncio
import unittest
from unittest.mock import Mock, patch

import aiohttp

import bridge
import cloud_link
from test_skills80 import Response


class Connections(unittest.IsolatedAsyncioTestCase):
    async def test_asr_proxy_connect_budget(self):
        client = Mock(timeout=aiohttp.ClientTimeout(total=20, connect=5))
        client.post.side_effect = [aiohttp.ConnectionTimeoutError(), Response({})]
        with patch("cloud_link.local_proxy", return_value="http://127.0.0.1:1234"):
            async with cloud_link.post(client, bridge.ASR, {}, dict):
                pass
        first, second = client.post.call_args_list
        self.assertEqual(first.kwargs["timeout"].connect, 2.5)
        self.assertEqual(second.kwargs["timeout"].connect, 8)
        self.assertNotIn("proxy", second.kwargs)

    def test_local_proxy_only(self):
        for address in ["http://proxy.invalid:8080", "https://localhost:1234", "http://a:b@127.0.0.1:8080"]:
            with patch("urllib.request.getproxies", return_value={"https": address}):
                self.assertIsNone(cloud_link.local_proxy())
        with patch("urllib.request.getproxies", return_value={"https": "http://127.0.0.1:8701"}):
            with patch("cloud_link.bypass", return_value=False):
                self.assertTrue(cloud_link.local_proxy())
            with patch("cloud_link.bypass", return_value=True):
                self.assertIsNone(cloud_link.local_proxy())

    def test_provider_proxy_selection_does_not_require_dns(self):
        with patch("socket.getaddrinfo", side_effect=AssertionError()), \
                patch("socket.gethostbyname", side_effect=AssertionError()), \
                patch("socket.getfqdn", side_effect=AssertionError()):
            cloud_link.bypass("api.deepseek.com")

    async def test_asr_retry_before_send_only(self):
        err = aiohttp.ClientConnectorError(None, OSError(10061, "test"))
        client = Mock()
        client.post.side_effect = [err, Response(dict(text="", duration_ms=1000))]
        meter = Mock()
        events = []

        async def emit(text):
            events.append(text)

        with patch("cloud_link.local_proxy", return_value="http://127.0.0.1:1234"):
            await bridge.deepseek(client, "fixture", bytes(32000), emit, usage=meter)
        first, second = client.post.call_args_list
        self.assertIn("proxy", first.kwargs)
        self.assertNotIn("proxy", second.kwargs)
        self.assertIsNot(first.kwargs["data"], second.kwargs["data"])
        meter.assert_called_once_with("asr", 1000)
        self.assertEqual(events, ["没有识别出文字"])

    async def test_no_replay_on_read_timeout_certificate_or_http_failure(self):
        for error in (asyncio.TimeoutError(), aiohttp.ClientSSLError(None, OSError()),
                      aiohttp.ClientResponseError(None, (), status=429)):
            client = Mock()
            client.post.side_effect = error
            with self.assertRaises(type(error)):
                async with cloud_link.post(client, bridge.ASR, {}, dict):
                    self.fail()
            client.post.assert_called_once()
