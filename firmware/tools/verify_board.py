"""USB readback and board acceptance. No flash writes or audio commands."""
import argparse
from pathlib import Path
import tempfile
import time

import serial

import backup
import bench
import install


def readback(port, build, private):
    if private.is_relative_to(Path(__file__).resolve().parents[2]):
        raise RuntimeError("Use a private temporary directory outside the repository")
    install.validate_build(build)
    images = {int(offset, 16): (build / rel).read_bytes()
              for offset, rel in install.EXPECTED.items()}
    with tempfile.TemporaryDirectory(dir=private) as tmp:
        sample = Path(tmp) / "written.bin"
        size = max(pos + len(buf) for pos, buf in images.items())
        backup.invoke(port, "read_flash", "0", hex(size), str(sample), final=True)
        data = sample.read_bytes()
        for pos, buf in images.items():
            if data[pos:pos + len(buf)] != buf:
                raise RuntimeError("Readback mismatch")
            print("PASS raw readback", hex(pos), len(buf))


def exercise(s):
    bench.command(s, "ping")
    bench.command(s, "status")
    for cmd in ("x" * 260, "test-bad-command"):
        s.write(cmd.encode() + b"\n")
        if s.readline().strip() != b"RESULT ESP_ERR_INVALID_ARG":
            raise RuntimeError("Expected invalid input rejection")
    print("PASS malformed + oversized serial input rejected")
    bench.command(s, "stop")
    for _ in range(60):
        s.write(b"ping\n")
        if s.readline().strip() != b"PONG XM80" or s.readline().strip() != b"RESULT ESP_OK":
            raise RuntimeError("Missing serial response")
        time.sleep(.2)
    print("PASS 60/60 pings")
    bench.command(s, "status")
    s.rts = True
    time.sleep(.12)
    s.rts = False
    end = time.monotonic() + 6
    while time.monotonic() < end:
        if s.readline().startswith(b"READY XM80"):
            print("PASS reset to ready")
            break
    else:
        raise RuntimeError("Not ready after reset")
    bench.run(s, "selftest")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True)
    parser.add_argument("--build", required=True, type=Path)
    parser.add_argument("--private", required=True, type=Path)
    args = parser.parse_args()
    readback(args.port, args.build.resolve(), args.private.resolve())
    backup.verify_port(args.port)
    device = serial.Serial(None, 115200, timeout=.4, write_timeout=1)
    device.dtr = device.rts = False
    device.port = args.port
    with device:
        time.sleep(2.5)
        device.reset_input_buffer()
        exercise(device)
