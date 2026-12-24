"""Volatile per-authorization reassembly. No transcript, file or network access."""
import struct
from voice_test import UP

MAX_FRAMES = 15000
WINDOW = 32
ACK = 9
END = 8


class Receiver:
    def __init__(self, channel):
        self.channel = channel
        self.base = 0
        self.pending = {}
        self.audio = bytearray()
        self.duplicates = 0
        self.complete = False

    def accept(self, packet):
        if len(packet) != 84:
            raise ValueError("Invalid encrypted frame size")
        ver, kind, seq, _ = struct.unpack("<BBHI", packet[:8])
        if ver != 3 or kind not in (UP, END):
            raise ValueError("Unexpected note packet")
        payload = self.channel.box.decrypt(self.channel.nonce + packet[:4], packet[8:], packet[:8])
        if kind == END:
            if not seq or seq != self.base or self.pending or payload != bytes(60):
                raise ValueError("Incomplete or inconsistent note")
            if self.complete:
                self.duplicates += 1
                return False
            self.complete = True
            return True
        if seq >= min(MAX_FRAMES, self.base + WINDOW):
            raise ValueError("Frame exceeds receive window")
        if seq < self.base or seq in self.pending:
            self.duplicates += 1
            return False
        if self.complete:
            raise ValueError("Data after final marker")
        self.pending[seq] = bytearray(payload)
        while self.base in self.pending:
            block = self.pending.pop(self.base)
            self.audio.extend(block)
            block[:] = bytes(len(block))
            self.base += 1
        return False

    def ack(self):
        mask = sum(1 << (i-self.base) for i in self.pending)
        return struct.pack("<HI54x", self.base, mask)

    def wipe(self):
        for part in self.pending.values():
            part[:] = bytes(len(part))
        self.pending.clear()
        self.audio[:] = bytes(len(self.audio))
        self.audio.clear()
