"""One local phone. First use is only appropriate on an isolated, trusted LAN."""
import asyncio
import base64
import os
import secrets
import time
import hmac

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

DAY_MODES = frozenset((b"assist/3", b"assist-ai/3", b"assist-auto/3", b"assist-both/3", b"assist-full/3"))
RESEARCH_MODES = frozenset(m[:-1]+b'4' for m in DAY_MODES)
DAY_MODES = DAY_MODES | RESEARCH_MODES
VOICE_MODES = DAY_MODES | frozenset((b"assist/2", b"assist-auto/2", b"talk/2", b"assist/1", b"assist-auto/1", b"cloud-barge-chat", b"record", b"local"))
MODES = (VOICE_MODES | {prefix + name for name in VOICE_MODES for prefix in (b"opus1/", b"quiet1/")} |
         {b"headset-link/1", b"headset/1", b"headset-check/1", b"update/1", b"agent/1", b"offline/1", b"check/1", b"status/1", b"memory/1", b"text/1", b"confirm/1", b"ask/1",
          b"memory-list/1", b"memory-correct/1", b"memory-forget/1", b"document-list/1", b"alarm-ack/1", b"alarm-revisions/1", b"wechat/1",
          b"speaker-edit/1", b"speaker-status/1", b"speaker-enroll/1", b"speaker-forget/1"})


class TrustedPhone:
    def __init__(self, root):
        self.file = root / "phone.pub"
        self.generation = 0
        self.invite = None

    def issue(self):
        self.generation += 1
        self.invite = (b"join/1/" + secrets.token_hex(24).encode(), time.monotonic()+120)
        return self.invite[0].decode()

    def forget(self):
        self.invite = None
        self.generation += 1
        if self.file.exists():
            self.file.unlink()

    async def verify(self, mode, reader, writer, allow_first=True, relay=False):
        invite = self.invite
        joining = bool((relay or allow_first) and invite and hmac.compare_digest(mode, invite[0]) and time.monotonic()<invite[1])
        if not joining and mode not in MODES:
            return False
        epoch = self.generation
        challenge = b"secretary-device-v1 " + mode + b" " + secrets.token_hex(32).encode()
        writer.write(challenge + b"\n")
        await writer.drain()
        proof = await asyncio.wait_for(reader.readline(), 8)
        if len(proof) > 256 or not proof.endswith(b"\n"):
            return False
        try:
            pub, sig = (base64.b64decode(x, validate=True) for x in proof.strip().split(b" "))
            key = serialization.load_der_public_key(pub)
            if not isinstance(key, ec.EllipticCurvePublicKey) or not isinstance(key.curve, ec.SECP256R1):
                return False
            key.verify(sig, challenge, ec.ECDSA(hashes.SHA256()))
        except (ValueError, InvalidSignature, UnsupportedAlgorithm, TypeError):
            return False
        if epoch != self.generation or (joining and (self.invite is not invite or time.monotonic()>=invite[1])):
            return False
        # No await between exclusive creation and readback. Never replace an existing binding.
        if not self.file.exists():
            if not joining and (not allow_first or relay or mode != b"check/1"):
                return False
            try:
                with self.file.open("xb") as stream:
                    stream.write(pub)
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                pass
        matched = self.file.read_bytes() == pub
        if matched and joining:
            self.invite = None
        return matched
