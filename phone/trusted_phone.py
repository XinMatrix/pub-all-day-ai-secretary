"""One local phone. First use is only appropriate on an isolated, trusted LAN."""
import asyncio
import base64
import os
import secrets

from cryptography.exceptions import InvalidSignature, UnsupportedAlgorithm
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec

VOICE_MODES = frozenset((b"assist/1", b"assist-auto/1", b"cloud-barge-chat", b"record", b"local"))
MODES = (VOICE_MODES | {b"opus1/" + name for name in VOICE_MODES} |
         {b"check/1", b"status/1", b"memory/1", b"text/1", b"confirm/1"})


class TrustedPhone:
    def __init__(self, root):
        self.file = root / "phone.pub"
        self.generation = 0

    def forget(self):
        self.generation += 1
        if self.file.exists():
            self.file.unlink()

    async def verify(self, mode, reader, writer):
        if mode not in MODES:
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
        if epoch != self.generation:
            return False
        # No await between exclusive creation and readback. Never replace an existing binding.
        if not self.file.exists():
            if mode != b"check/1":
                return False
            try:
                with self.file.open("xb") as stream:
                    stream.write(pub)
                    stream.flush()
                    os.fsync(stream.fileno())
            except FileExistsError:
                pass
        return self.file.read_bytes() == pub
