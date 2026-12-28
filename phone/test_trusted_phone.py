"""Generated identities and an isolated local TLS server. No external network or user data."""
import asyncio
import base64
import hashlib
from unittest.mock import patch

import app_update
import ipaddress
import json
import ssl
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

from bridge import Lab
from identity import init
from trusted_phone import TrustedPhone


class AutoConnect(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        init(self.root, "192.168.10.20")
        self.lab = Lab(self.root, personal=True)
        self.lab.network = ipaddress.ip_network("127.0.0.0/8")
        self.server = await asyncio.start_server(self.lab.accept, "127.0.0.1", 0, ssl=self.lab.context())
        self.context = ssl.create_default_context(cafile=str(self.root / "server.pem"))
        self.first = ec.generate_private_key(ec.SECP256R1())
        self.other = ec.generate_private_key(ec.SECP256R1())

    async def asyncTearDown(self):
        self.server.close()
        await self.server.wait_closed()

    async def request(self, key, mode=b"check/1", malformed=False, payload=None):
        r, w = await asyncio.open_connection("127.0.0.1", self.server.sockets[0].getsockname()[1],
                                             ssl=self.context, server_hostname=self.lab.host)
        try:
            if not key:
                w.write(self.lab.pin.encode() + b" " + mode + b"\n")
                return await r.readline()
            w.write(b"device/1 " + mode + b"\n")
            challenge = (await r.readline()).rstrip()
            if challenge == b"FAIL":
                return b"FAIL\n"
            self.assertTrue(challenge.startswith(b"secretary-device-v1 " + mode + b" "))
            pub = key.public_key().public_bytes(serialization.Encoding.DER,
                                                serialization.PublicFormat.SubjectPublicKeyInfo)
            sig = key.sign(challenge, ec.ECDSA(hashes.SHA256()))
            proof = base64.b64encode(pub) + b" " + base64.b64encode(sig)
            w.write((b"invalid" if malformed else proof) + b"\n")
            if mode == b"assist/2" and payload is not None:
                import struct
                from bridge import FRAME
                self.assertEqual(await r.readline(), b"OK cloud\n")
                for seq in range(1,11):
                    data = struct.pack("<h", 4500)*1600 if seq<3 else bytes(FRAME)
                    w.write(struct.pack(">I",seq)+data)
                events = []
                while True:
                    event = json.loads(await asyncio.wait_for(r.readline(), 6))
                    events.append(event)
                    if payload in event:
                        return events
            if mode == b"update/1" and payload is not None:
                ack = await r.readline()
                if ack != b"READY update/1\n":
                    return ack
                w.write(payload.encode() + b"\n")
                return await asyncio.wait_for(r.read(), 5)
            if mode == b"alarm-ack/1" and payload is not None:
                ack = await r.readline()
                if ack != b"READY alarm-ack/1\n":
                    return ack
                w.write(payload)
                await w.drain()
                return await asyncio.wait_for(r.readline(), 4)
            if payload is not None:
                self.assertEqual(await r.readline(), b"READY agent/1\n")
                w.write(json.dumps(payload).encode() + b"\n")
            return await asyncio.wait_for(r.readline(), 4)
        finally:
            w.close()
            await w.wait_closed()

    async def test_alarm_ack_retry_after_lost_response_and_restart(self):
        from research import owner_id
        from reminder_receipts import Receipts
        from action_audit import AuditLog
        self.lab.desk.audit=AuditLog(self.root/"audit.jsonl")
        await self.request(self.first)
        owner=owner_id(self.lab.phone)
        task=await self.lab.run_task(dict(action="remind",text="模拟提醒标题",at=2000000000000))
        token=task["delivery"].encode()
        ack=token+b" scheduled\n"
        self.assertEqual(self.lab.alarm_receipts.counts(owner)["pending"],1)
        self.assertEqual(await self.request(self.other,b"alarm-ack/1",payload=ack),b"FAIL\n")
        self.assertEqual(await self.request(self.first,b"alarm-ack/1",payload=ack),b"OK\n")
        self.lab.alarm_receipts=Receipts(self.root)
        self.assertEqual(await self.request(self.first,b"alarm-ack/1",payload=ack),b"OK\n")
        self.assertEqual(await self.request(self.first,b"alarm-ack/1",payload=token+b" failed\n"),b"CONFLICT\n")
        self.assertEqual(await self.request(self.first,b"alarm-ack/1",payload=token+b" fake\n"),b"INVALID\n")
        self.assertEqual(self.lab.alarm_receipts.counts(owner)["scheduled"],1)
        self.assertEqual(self.lab.alarm_receipts.counts("other")["scheduled"],0)
        audit=(self.root/"audit.jsonl").read_text(encoding="utf8")
        self.assertEqual(audit.count("phone_scheduled"),1)
        self.assertNotIn(task["text"],audit)
        self.assertNotIn(token.decode(),audit)

    async def test_alarm_receipt_expiry_and_failure_are_not_success(self):
        from reminder_receipts import Receipts
        clock = [2000000000]
        ledger = Receipts(self.root, lambda: clock[0])
        for state in ("unknown", "failed", "existing"):
            token = ledger.issue("device")
            packet = (token+" "+state+"\n").encode()
            self.assertEqual(ledger.accept("device",packet),b"OK\n")
            self.assertEqual(ledger.counts("device")[state],1)
        self.assertEqual(ledger.counts("device")["scheduled"],0)
        clock[0] += 7*86400
        self.assertEqual(ledger.accept("device",packet),b"EXPIRED\n")

    async def test_headset_needs_existing_binding_and_opt_in(self):
        with patch.dict("os.environ", XM80_PORT=""):
            self.assertEqual(await self.request(self.first, b"headset/1"), b"FAIL\n")
            self.assertFalse(self.lab.phone.file.exists())
            await self.request(self.first)
            for mode in (b"headset/1", b"headset-check/1", b"headset-link/1"):
                self.assertEqual(await self.request(self.other, mode), b"FAIL\n")
                self.assertEqual(await self.request(self.first, mode), b"OFF\n")

    async def test_daily_transcript_without_action(self):
        from test_skills80 import Response
        self.lab.key = "fixture"
        await self.request(self.first)
        with patch("aiohttp.ClientSession.post", return_value=Response({"text":"一次合成背景谈话"})) as post:
            events = await self.request(self.first, b"assist/2", payload="spoken")
            self.assertEqual(events[-1]["spoken"], "一次合成背景谈话")
            self.assertNotIn("一次合成背景谈话", (self.root/"events.log").read_text(encoding="utf8"))
            self.assertFalse(any("wake_id" in e or "assistant" in e or "answer" in e for e in events))
            self.assertEqual(post.call_count, 1)

    async def test_bad_json_recovers_conversation_but_not_tools(self):
        from test_skills80 import Response, choice
        self.lab.key = "fixture"
        await self.request(self.first)
        responses = [Response({"text":"马斯克，请介绍一座城市"}),
                     Response({"choices":[choice(dict(kind="request", say=""))]}),
                     Response({"choices":[{"finish_reason":"stop","message":{"content":"{"}}]}),
                     Response({"choices":[choice(dict(action="reply", reply="合成答复"))]})]
        with patch("aiohttp.ClientSession.post", side_effect=responses) as post:
            events = await self.request(self.first, b"assist/2", payload="answer")
            self.assertEqual([e["spoken"] for e in events if "spoken" in e], ["马斯克，请介绍一座城市"])
            self.assertEqual(events[-1]["answer"], "合成答复")
            self.assertFalse(any(e.get("voice_stage") or "assistant" in e for e in events))
            self.assertEqual(post.call_count, 4)
            self.assertEqual(self.lab.totals["requests"], 3)

    async def test_updates_require_enrolled_signer_and_exact_digest(self):
        apk = b"sample" * 40000
        entry = dict(package="test.app", name="1.5", code=5, size=len(apk),
                     sha256=hashlib.sha256(apk).hexdigest())
        (self.root / "Secretary.apk").write_bytes(apk)
        (self.root / "Secretary.update.json").write_text(json.dumps(entry))
        self.lab.release = app_update.release(self.root)
        self.assertEqual(self.lab.release, entry)
        self.assertEqual(await self.request(self.first, b"update/1"), b"FAIL\n")
        info = json.loads(await self.request(self.first))
        self.assertEqual(info["update"], entry)
        self.assertEqual(json.loads(await self.request(self.first, b"status/1"))["update"], entry)
        self.assertEqual(await self.request(self.other, b"update/1"), b"FAIL\n")
        self.assertEqual(await self.request(self.first, b"update/1", payload="0"*64), b"")
        self.assertEqual(await self.request(self.first, b"update/1", payload=entry["sha256"]), apk)
        self.assertFalse(self.lab.updating)
        (self.root / "Secretary.apk").write_bytes(b"X" + apk[1:])
        self.assertIsNone(app_update.release(self.root))

    async def test_relay_serves_updates_to_existing_phone_after_lan_closes(self):
        await self.request(self.first)
        self.server.close()
        await self.server.wait_closed()
        self.lab.relay_address = "relay.invalid:45000"
        self.server = await asyncio.start_server(self.lab.accept_relay, "127.0.0.1", 0, ssl=self.lab.context())
        apk = b"relay update" * 12000
        entry = dict(package="test.app", name="2.0", code=7, size=len(apk),
                     sha256=hashlib.sha256(apk).hexdigest())
        (self.root / "Secretary.apk").write_bytes(apk)
        (self.root / "Secretary.update.json").write_text(json.dumps(entry))
        self.lab.release = app_update.release(self.root)
        self.assertEqual(json.loads(await self.request(self.first, b"status/1"))["update"], entry)
        self.assertEqual(await self.request(self.other, b"update/1"), b"FAIL\n")
        self.assertEqual(await self.request(self.first, b"update/1", payload=entry["sha256"]), apk)
        self.assertFalse(self.lab.updating)

    async def test_combined_code_has_no_secret_in_http_target(self):
        from urllib.parse import urlsplit
        import segno
        from aiohttp import web
        req = SimpleNamespace(path="/link-phone", method="POST", headers={"X-Invite": "combined"},
                              host="127.0.0.1:18445")
        with patch("segno.make_qr", wraps=segno.make_qr) as qr:
            reply = await self.lab.monitor(req)
            self.assertEqual(reply.content_type, "image/png")
            value = urlsplit(qr.call_args.args[0])
        self.assertEqual(value._replace(fragment="").geturl(), self.lab.url)
        token = self.lab.phone.invite[0]
        self.assertEqual(value.fragment, "s80/home/" + token.decode().split("/")[-1])
        self.assertEqual(await self.request(self.first, token), b"LINKED\n")
        self.assertEqual(await self.request(self.first, token), b"FAIL\n")
        self.assertEqual(await self.request(self.other), b"FAIL\n")
        req.host = "invalid"
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(req)

    async def test_invalid_manifest_disables_updates(self):
        path = self.root / "Secretary.update.json"
        for raw in (b"{}", b"null", b"[]", b"not json", b"0"*2049):
            path.write_bytes(raw)
            self.assertIsNone(app_update.release(self.root))

    async def test_agent_only_for_known_phone(self):
        from agent import Agent
        from personal import Library
        from knowledge import Knowledge
        self.lab.agent = Agent(Knowledge(Library(self.root / "profile")))
        self.assertEqual(await self.request(self.first, b"agent/1"), b"FAIL\n")
        await self.request(self.first)
        self.assertEqual(await self.request(self.other, b"agent/1"), b"FAIL\n")
        info = json.loads(await self.request(self.first, b"agent/1", payload=dict(op="poll")))
        self.assertNotIn("items", info)
        result = json.loads(await self.request(self.first, b"agent/1", payload=dict(op="today")))
        self.assertEqual(result["items"], [])
        bad = await self.request(self.first, b"agent/1", payload=dict(op="receive", password="short"))
        self.assertEqual(json.loads(bad), {"error": True})

    async def test_compression_requires_explicit_support(self):
        self.assertEqual(await self.request(self.first, b"opus1/local"), b"FAIL\n")
        self.assertFalse(self.lab.phone.file.exists())
        self.assertFalse(json.loads(await self.request(self.first))["opus"])
        self.assertEqual(await self.request(self.first, b"opus1/local"), b"NO_CODEC\n")
        self.assertFalse(self.lab.busy)

    async def test_first_phone_persists(self):
        self.assertTrue(json.loads(await self.request(self.first))["assistant"])
        self.lab.phone = TrustedPhone(self.root)
        self.assertEqual(set(json.loads(await self.request(self.first, b"status/1"))), {"wake"})
        self.assertEqual(await self.request(self.other), b"FAIL\n")
        self.assertEqual(await self.request(None), b"FAIL\n")
        self.assertEqual(await self.request(self.first, b"text/1"), b"NO_KEY\n")
        self.assertTrue(json.loads(await self.request(self.first))["dialogue"])

    async def test_only_completed_startup_can_bind(self):
        self.assertEqual(await self.request(self.first, b"local"), b"FAIL\n")
        self.assertEqual(await self.request(self.first, malformed=True), b"FAIL\n")
        self.assertFalse(self.lab.phone.file.exists())

    async def test_one_phone_wins(self):
        answers = await asyncio.gather(self.request(self.first), self.request(self.other))
        self.assertEqual(answers.count(b"FAIL\n"), 1)
        self.assertEqual(sum(a.startswith(b"{") for a in answers), 1)

    async def test_relay_never_auto_claims_and_invite_is_single_use(self):
        self.lab.relay_address = "test.invalid:45000"
        self.assertEqual(await self.request(self.first), b"FAIL\n")
        self.assertFalse(self.lab.phone.file.exists())
        self.server.close()
        await self.server.wait_closed()
        self.server = await asyncio.start_server(self.lab.accept_relay, "127.0.0.1", 0, ssl=self.lab.context())
        self.assertEqual(await self.request(self.first), b"FAIL\n")
        self.assertFalse(self.lab.phone.file.exists())
        invitation = self.lab.phone.issue().encode()
        self.assertEqual(await self.request(self.first, invitation), b"LINKED\n")
        self.assertEqual(await self.request(self.first, invitation), b"FAIL\n")
        self.assertEqual(await self.request(self.other), b"FAIL\n")
        self.assertTrue(json.loads(await self.request(self.first))["assistant"])

    async def test_invite_qr_is_local_ephemeral_and_not_in_state(self):
        from aiohttp import web
        self.lab.relay_address = "test.invalid:45000"
        req = SimpleNamespace(remote="127.0.0.1", path="/link-phone", method="POST",
                              headers={"X-Invite":"yes"}, host="not-loopback.invalid")
        with self.assertRaises(web.HTTPForbidden):
            await self.lab.monitor(req)
        req.host="127.0.0.1:18445"
        reply = await self.lab.monitor(req)
        self.assertTrue(reply.body.startswith(b"\x89PNG"))
        self.assertEqual(reply.headers["Cache-Control"], "no-store")
        req.path="/state"
        self.assertNotIn(self.lab.phone.invite[0], (await self.lab.monitor(req)).body)

    async def test_expired_invitation(self):
        self.lab.relay_address = "test.invalid:45000"
        self.server.close()
        await self.server.wait_closed()
        self.server = await asyncio.start_server(self.lab.accept_relay, "127.0.0.1", 0, ssl=self.lab.context())
        invitation = self.lab.phone.issue().encode()
        self.lab.phone.invite = (invitation, 0)
        self.assertEqual(await self.request(self.first, invitation), b"FAIL\n")
        self.assertFalse(self.lab.phone.file.exists())

    async def test_local_switch(self):
        await self.request(self.first)
        self.lab.desk.pending["example"] = (0, "demo")
        req = SimpleNamespace(remote="127.0.0.1", path="/forget-phone", method="POST",
                              headers={"X-Forget": "yes"}, host="127.0.0.1:18445")
        reply = await self.lab.monitor(req)
        self.assertEqual(reply.status, 200)
        self.assertFalse(self.lab.desk.pending)
        self.assertTrue(json.loads(await self.request(self.other))["assistant"])
        self.assertEqual(await self.request(self.first), b"FAIL\n")
