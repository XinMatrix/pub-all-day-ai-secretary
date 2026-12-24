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
