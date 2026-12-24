import unittest
from doctor import diagnosis


class Diagnostics(unittest.TestCase):
    status = dict(fw="0.5.0", chip="esp32s3", flash_read="ESP_OK",
                  flash="16777216", psram="8388608")
    health = dict(psram_max="8257536", outcome="delivered", frames="320", ack="320",
                  tx_fail="0", queue_full="0", busy_ticks="0", code="ESP_OK")

    def messages(self, **changes):
        return "".join(diagnosis(self.status, self.health | changes))

    def test_complete(self):
        self.assertIn("已确认整段", self.messages())
        self.assertNotIn("已确认整段", self.messages(ack="310"))

    def test_cancel(self):
        self.assertIn("已取消", self.messages(outcome="cancelled", ack="0",
                                                  code="ESP_ERR_INVALID_STATE"))

    def test_timeout(self):
        self.assertIn("防止重复", self.messages(outcome="failed", code="ESP_ERR_TIMEOUT"))
        self.assertIn("重新授权", self.messages(outcome="failed", ack="17", code="ESP_ERR_TIMEOUT"))

    def test_insufficient_memory(self):
        self.assertIn("暂停长录音", self.messages(psram_max="1000"))

    def test_wrong_board(self):
        with self.assertRaises(RuntimeError):
            diagnosis(self.status | {"chip": "other"}, self.health)
