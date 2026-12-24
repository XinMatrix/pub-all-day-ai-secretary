import os
import queue
import secrets
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from cryptography.exceptions import InvalidTag
from obs_drop import Batch, CloudError, Huawei, PART
from obs_panel import receive
from obs_credentials import read_pair


class FakeCloud:
    def __init__(self):
        self.objects = {}
        self.requests = self.written = self.read = 0

    def sign(self, method, name):
        return "https://test.obs.cn-north-4.myhuaweicloud.com/secretary80/v1/" + name + "?fixture"

    def put(self, name, data):
        self.objects[name] = data

    def get(self, name, limit):
        if len(self.objects[name]) > limit:
            raise ValueError("Too long")
        return self.objects[name]

    def close(self):
        pass


class CredentialTest(unittest.TestCase):
    def test_local_csv(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "key.csv"
            ak, sk = secrets.token_hex(10), secrets.token_urlsafe(30)
            path.write_text(f'Secret Access Key,User Name,Access Key Id\n{sk},"test, user",{ak}\n',
                            encoding="utf-8-sig")
            self.assertEqual(read_pair(path), (ak, sk))

    def test_invalid_csv(self):
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "key.csv"
            dummy = secrets.token_hex(24)
            for text in ("", f"AK,SK\n{dummy},", f"AK,SK\n{dummy},{dummy}\na,b",
                         f"AK,AK,SK\n{dummy},{dummy},{dummy}", f'AK,SK\n"{dummy},{dummy}',
                         f"AK,SK\n{dummy},{dummy}\x01", dummy*400):
                path.write_text(text, encoding="utf8")
                with self.assertRaises(ValueError) as error:
                    read_pair(path)
                self.assertNotIn(dummy, str(error.exception))


class TransferTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name)
        self.password = secrets.token_hex(16)
        self.store = FakeCloud()
        self.batch = Batch(self.store)
        self.code = self.batch.create(self.password)

    def test_wrong_password_and_incomplete_commit(self):
        receiver = Batch(self.store, self.batch.number)
        with self.assertRaises(InvalidTag):
            receiver.unlock(secrets.token_hex(20))
        receiver.unlock(self.password)
        self.assertIsNone(receiver.ready())
        self.batch.put("ready", self.batch.encrypted("ready", b"jpg 12 " + b"a"*64))
        with self.assertRaises(ValueError):
            receiver.ready()

    def test_substitution_and_size(self):
        fake = b"jpg 3 " + b"a"*64 + b"\nmp4 4 " + b"b"*64
        self.batch.put("ready", self.batch.encrypted("ready", fake))
        self.batch.put("0-0", self.batch.encrypted("1-0", b"abc"))
        with self.assertRaises(InvalidTag):
            self.batch.fetch(self.batch.ready(), lambda _: None)
        self.batch.put("0-0", self.batch.encrypted("0-0", b"abcd"))
        with self.assertRaises(ValueError):
            self.batch.fetch(self.batch.ready(), lambda _: None)

    def test_redirect_and_ledger(self):
        cloud = Huawei.__new__(Huawei)
        cloud.http = Mock()
        cloud.ledger = self.path / "usage"
        cloud.requests = cloud.written = cloud.read = 0
        cloud.sign = lambda *_: "https://example.invalid/?private"
        response = Mock(status_code=307)
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        cloud.http.request.return_value = response
        with self.assertRaises(CloudError):
            cloud.put("dummy", b"secret")
        self.assertFalse(cloud.http.request.call_args.kwargs["allow_redirects"])
        self.assertNotIn("private", cloud.ledger.read_text())
        self.assertNotIn("secret", cloud.ledger.read_text())

    def test_cancel_waiting(self):
        stop = threading.Event()
        stop.set()
        events = queue.Queue()
        with patch("obs_panel.Huawei", return_value=self.store):
            receive(self.path, ["", "", "", "", self.password, "", self.batch.number], events, stop)
        self.assertEqual(events.get_nowait()[0], "error")

    @unittest.skipUnless(shutil.which("java") and shutil.which("javac"), "JDK required")
    def test_android_cipher_and_resume(self):
        source = Path(__file__).parent
        p = self.path
        photo = b"\x89PNG\r\n\x1a\n" + os.urandom(PART)
        video = b"\0\0\0\x18ftyp" + os.urandom(500)
        (p / "photo").write_bytes(photo)
        (p / "video").write_bytes(video)
        (p / "grant").write_bytes(self.batch.get("grant", 65536))
        (p / "ticket").write_text(self.code)
        subprocess.run(["javac", "-encoding", "UTF-8", "-d", str(p), str(source / "ObsTransfer.java"),
                        str(source / "ObsTransferTest.java")], check=True, timeout=60)
        subprocess.run(["java", "-cp", str(p), "top.xinmatrix.secretarylab.ObsTransferTest", str(p)],
                       check=True, timeout=60)
        self.assertFalse(list(p.glob("*.part")))
        for name in ("0-0", "0-1", "1-0", "ready"):
            self.batch.put(name, (p / name).read_bytes())
        receiver = Batch(self.store, self.batch.number)
        receiver.unlock(self.password)
        files = receiver.fetch(receiver.ready(), lambda _: None)
        self.assertEqual([data for _, data in files], [photo, video])


if __name__ == "__main__":
    unittest.main()
