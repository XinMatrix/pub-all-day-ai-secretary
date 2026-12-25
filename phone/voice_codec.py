"""Opus transport. Each 100 ms message carries five length-delimited 20 ms packets."""
import ctypes as ct
from pathlib import Path


class Opus:
    def __init__(self, filename):
        self.lib = lib = ct.CDLL(str(Path(filename).resolve(strict=True)))
        lib.opus_decoder_get_size.argtypes = [ct.c_int]
        lib.opus_decoder_get_size.restype = ct.c_int
        lib.opus_decoder_init.argtypes = [ct.c_void_p, ct.c_int, ct.c_int]
        lib.opus_decoder_init.restype = ct.c_int
        lib.opus_decode.argtypes = [ct.c_void_p, ct.c_char_p, ct.c_int, ct.c_void_p, ct.c_int, ct.c_int]
        lib.opus_decode.restype = ct.c_int
        self.decoder()  # Fail at startup if the library cannot create a mono decoder.

    def decoder(self):
        return Decoder(self.lib)


class Decoder:
    def __init__(self, lib):
        self.lib = lib
        # Python owns both allocations. A new connection always starts with empty history.
        self.state = ct.create_string_buffer(lib.opus_decoder_get_size(1))
        self.output = (ct.c_int16 * 1600)()
        if lib.opus_decoder_init(self.state, 16000, 1):
            raise ValueError("Invalid Opus configuration")

    async def read(self, reader):
        header = await reader.readexactly(9)
        lengths = header[4:]
        if 0 in lengths:
            raise ValueError("Missing Opus packet")
        data = await reader.readexactly(sum(lengths))  # at most 5 * 255 bytes
        offset = 0
        for i, size in enumerate(lengths):
            frame = data[offset:offset + size]
            count = self.lib.opus_decode(self.state, frame, size, ct.byref(self.output, i * 640), 320, 0)
            if count != 320:
                raise ValueError("Expected exactly 20 ms of mono Opus")
            offset += size
        return header[:4] + bytes(self.output), len(header) + len(data)


class QuietDecoder:
    """Expand only bounded runs of silence. Network gaps still count as missing frames."""
    def __init__(self, opus):
        self.opus = opus
        self.voice = None
        self.remaining = self.seq = 0
        self.wake = self.silent = False

    async def read(self, reader):
        self.wake = False
        self.wake_source = 0
        size = 0
        if not self.remaining:
            kind = (await reader.readexactly(1))[0]
            if kind == 0:
                self.remaining = (await reader.readexactly(1))[0]
                if not 1 <= self.remaining <= 28:
                    raise ValueError("Invalid quiet duration")
                size = 2
                self.voice = None
            elif kind in (1, 2, 4, 5):
                self.wake = kind != 1
                self.wake_source = kind if self.wake else 0
                self.silent = False
                if self.voice is None:
                    self.voice = self.opus.decoder()
                packet, size = await self.voice.read(reader)
                self.seq = int.from_bytes(packet[:4], "big") & 0xfffff
                return packet, size + 1
            elif kind == 3:
                flags = await reader.readexactly(4)
                self.seq = int.from_bytes(flags, "big") & 0xfffff
                self.voice = None
                self.silent = True
                return flags + bytes(3200), 5
            else:
                raise ValueError("Unknown voice frame")
        self.silent = True
        self.remaining -= 1
        self.seq += 1
        return self.seq.to_bytes(4, "big") + bytes(3200), size
