"""Opt-in XM80 0.5.1 bench transport. Only fixed commands may reach the serial port."""
import os
import re
import secrets
import struct
import time

from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class Channel:
    """The phone forwards opaque frames. No key, nonce prefix or USB command on the wire."""
    def __init__(self, key, nonce):
        self.box = AESGCM(key)
        self.prefix = nonce
        self.last = -1

    def send(self, kind, seq, body=bytes(60)):
        if ((self.last < 0 and (kind, seq) != (4, 0)) or
                (self.last >= 0 and kind not in (2, 6, 7)) or
                not self.last < seq < 60000 or len(body) != 60):
            raise ValueError("invalid downlink")
        self.last = seq
        header = struct.pack("<BBHI", 3, kind, seq, time.monotonic_ns() // 1000000 & 0xffffffff)
        return header + self.box.encrypt(self.prefix + header[:4], body, header)

    def capture(self):
        return self.send(4, 0) + b''.join(self.send(6, i) for i in range(1, 14)) + self.send(7, 14)

    def playback(self, frames):
        if not 1 <= len(frames) <= 302:
            raise ValueError("invalid duration")
        return (self.send(4, 0) + self.send(6, 1) +
                b''.join(self.send(2, i+2, body) for i, body in enumerate(frames)) +
                self.send(7, len(frames)+6))

    def decode(self, data):
        if len(data) != 310 * 84:
            raise ValueError("capture length")
        frames = []
        for seq in range(310):
            p = data[seq*84:(seq+1)*84]
            if p[:4] != struct.pack("<BBH", 3, 1, seq):
                raise ValueError("uplink order")
            frames.append(self.box.decrypt(self.prefix + p[:4], p[8:], p[:8]))
        return frames


class Board:
    def __init__(self, port):
        self.port = port
        self.dev = None
        self.owned = False

    def lines(self, seconds):
        until = time.monotonic() + seconds
        pending = b""
        while time.monotonic() < until:
            pending += self.dev.readline(1025)
            if len(pending) > 1024:
                raise ValueError("serial length")
            if pending.endswith(b'\n'):
                yield pending.decode("ascii", "replace").strip()
                pending = b""
        raise TimeoutError("board timeout")

    def command(self, command, pattern=None):
        self.dev.write(command.encode("ascii") + b"\n")
        found = None
        for line in self.lines(3):
            if pattern and (match := re.fullmatch(pattern, line)):
                found = match
            if line.startswith("RESULT "):
                if line != "RESULT ESP_OK" or (pattern and not found):
                    raise ValueError("board refused")
                return found

    def status(self):
        return self.command("ble status", r"BLE name=(XM80[0-9A-F]{4}) state=([012]) window=([01])").groups()

    def idle(self):
        self.command("status", r"XM80 fw=0\.5\.1 chip=esp32s3 .*flash_read=ESP_OK .*audio=idle wifi=off .*")

    def open(self):
        import serial
        from serial.tools.list_ports import comports
        if (os.name != "nt" or not re.fullmatch(r"COM[1-9]\d{0,2}", self.port) or
                [p.device for p in comports() if (p.vid, p.pid) == (0x1a86, 0x7523)] != [self.port]):
            raise ValueError("USB identity")
        dev = serial.Serial(port=None, baudrate=115200, timeout=.2, write_timeout=1)
        dev.dtr = dev.rts = False
        dev.port = self.port
        dev.open()
        self.dev = dev
        time.sleep(2)
        dev.reset_input_buffer()
        self.command("ping", "PONG XM80")
        self.idle()
        name, state, _ = self.status()
        if state == "2":
            raise ValueError("board busy")
        self.owned = True
        self.command("ble on")
        return name

    def connected(self, name):
        if self.status() != (name, "2", "1"):
            raise ValueError("not connected")

    def authorize(self, name):
        self.connected(name)
        self.idle()
        self.command("probe", r"ACK 0x1a; .*")
        key = secrets.token_bytes(32)
        nonce = self.command("voice live " + key.hex(), r"VOICE nonce=([a-f0-9]{16})")
        return Channel(key, bytes.fromhex(nonce[1]))

    def result(self, count):
        stats = {}
        for line in self.lines(4):
            if line.startswith("VOICE sent="):
                stats = {k: int(v) for k, v in re.findall(r"(\w+)=(\d+)", line)}
            if line.startswith("END voice "):
                if (line != "END voice ESP_OK shutdown=ESP_OK" or stats.get('rx') != count or
                        any(stats.get(k) != 0 for k in 'overflow bad reject gap tx_fail full'.split()) or
                        (not count and stats.get("sent", 0) < 310) or
                        (count and (stats.get("starts") != 1 or stats.get("decoded", 0) < count))):
                    raise ValueError("board counters")
                return stats

    def close(self):
        if self.dev:
            try:
                if self.owned:
                    self.command("stop")
                    for _ in range(15):
                        time.sleep(.1)
                        if self.status()[1:] == ("0", "0"):
                            self.idle()
                            return
                    raise ValueError("board shutdown")
            finally:
                self.dev.close()
