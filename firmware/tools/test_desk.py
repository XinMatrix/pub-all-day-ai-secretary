"""Offline tests. No USB, microphone, radio, or external server."""
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import backup
import bench
import install


def frames(phase="level", peak=321, overflow=0):
    lines = [f"METER {phase} frames={i} peak={peak} mean_square=3 clip=0"
             for i in range(25, 151, 25)]
    lines.append(f"CLOCK {phase} samples=48000 elapsed_us=2999981 rx_overflow={overflow}")
    return lines


class Port:
    def __init__(self, replies):
        self.replies = iter(replies)
        self.sent = []

    def write(self, msg):
        self.sent.append(msg)

    def readline(self):
        return next(self.replies).encode() + b"\n"


class Desk(unittest.TestCase):
    def test_factory_flags(self):
        good = "Secure Boot: Disabled\nFlash Encryption: Disabled"
        backup.inspect_security(good)
        for s in ("", good.replace("Disabled", "Enabled"), good + "\nSecure Boot: Enabled"):
            with self.assertRaises(RuntimeError):
                backup.inspect_security(s)

    def test_size(self):
        backup.inspect_size("Detected flash size: 16MB\n")
        for s in ["16MB", "Detected flash size: 8MB", "Detected flash size: Unknown"]:
            with self.assertRaises(RuntimeError):
                backup.inspect_size(s)

    def test_two_read_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp)/"a", Path(tmp)/"b"
            a.write_bytes(b"\xe9XYZ")
            for s in (b"\xe9XY", b"\xe9ABC", b"\xffXYZ"):
                b.write_bytes(s)
                with self.assertRaises(RuntimeError):
                    backup.compare(a, b, 4)
            b.write_bytes(a.read_bytes())
            self.assertEqual(len(backup.compare(a, b, 4)), 64)

    def test_no_backups_in_git(self):
        with self.assertRaises(RuntimeError):
            backup.backup("NONE", Path(__file__).parent)

    def test_commands_read_only(self):
        with patch("backup.verify_port"), patch("backup.subprocess.run") as run:
            with self.assertRaises(ValueError):
                backup.invoke("NONE", "write_flash")
            run.assert_not_called()

    def test_network_scope(self):
        for addr in ["127.0.0.1", "example.org", "172.32.0.10", "0.0.0.0", "192.0.2.20"]:
            with self.assertRaises(ValueError):
                bench.local_ip(addr)
        self.assertEqual(bench.local_ip("172.16.1.5"), "172.16.1.5")

    def test_serial_encoding(self):
        line = bench.join_command("测试 ssid", "x" * 63)
        self.assertLess(len(line), 224)
        self.assertEqual(bytes.fromhex(line.split()[1]).decode(), "测试 ssid")
        for ssid, key in [("a", "short"), ("a"*33, "x"*8), ("a\0", "x"*8), ("a","x"*64)]:
            with self.assertRaises(ValueError):
                bench.join_command(ssid, key)

    def test_phase_check(self):
        bench.validate_audio(frames() + frames("duplex"), True)
        for lines in (frames(peak=0), frames(overflow=1), frames()[1:],
                      frames()[:-1]+["CLOCK level samples=48000 elapsed_us=5000000 rx_overflow=0"]):
            with self.assertRaises(RuntimeError):
                bench.validate_audio(lines, False)

    def test_replay_requires_duplex(self):
        with self.assertRaises(RuntimeError):
            bench.validate_audio(frames(), True)

    def test_unknown_firmware_denied(self):
        dev = Port(["RESULT ESP_OK"])
        with self.assertRaises(RuntimeError):
            bench.run(dev, "level")
        self.assertEqual(dev.sent, [b"ping\n"])

    def test_missing_codec(self):
        dev = Port(["PONG XM80", "RESULT ESP_OK", "RESULT ESP_ERR_NOT_FOUND"])
        with self.assertRaises(RuntimeError):
            bench.run(dev, "replay")
        self.assertEqual(dev.sent, [b"ping\n", b"probe\n"])

    def test_teardown_on_failure(self):
        dev = Port(["PONG XM80","RESULT ESP_OK","RESULT ESP_OK","RESULT ESP_OK",
                    "END audio ESP_ERR_TIMEOUT shutdown=ESP_OK"])
        with self.assertRaises(RuntimeError):
            bench.run(dev, "level")
        self.assertEqual(dev.sent[-1], b"stop\n")

    def test_hardware_identification(self):
        dev = Port(["PONG XM80","RESULT ESP_OK","XM80 fw=0.1.0 chip=other","RESULT ESP_OK"])
        with self.assertRaises(RuntimeError):
            bench.run(dev, "selftest")
        self.assertNotIn(b"scan\n", dev.sent)

    def test_unverified_factory(self):
        with tempfile.TemporaryDirectory() as tmp, patch("install.backup.compare", return_value="a"*64):
            dest=Path(tmp)
            (dest/"SHA256SUMS").write_text("changed", encoding="ascii")
            with self.assertRaises(RuntimeError):
                install.validate_reads(dest)

    def test_wrong_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest=Path(tmp)
            (dest/"flasher_args.json").write_text("{}", encoding="ascii")
            with self.assertRaises(RuntimeError):
                install.validate_build(dest)

    def test_preflight_blocks_write(self):
        with patch("install.validate_build"), patch("install.validate_reads"), \
                patch("backup.invoke", return_value="unknown"), patch("install.subprocess.run") as run:
            with self.assertRaises(RuntimeError):
                install.install("NONE", Path("."), Path("."))
            run.assert_not_called()

    def test_clock_plan(self):
        text = (Path(__file__).resolve().parents[1]/"main"/"codec.c").read_text(encoding="utf-8")
        regs = {int(k): int(v,0) for k,v in re.findall(r"TRY\(wr\((\d+), (0x[0-9a-f]+|\d+)\)\)", text)}
        k = (regs[53]<<16) + (regs[54]<<8) + regs[55]
        self.assertEqual(regs[52] & 0x30, 0x30)
        sysclk = 24000000/2 * ((regs[52]&15)+k/2**24)/4/2
        self.assertEqual((regs[4] & 7, (regs[4]>>3)&7, regs[4]>>6), (5,3,3))
        self.assertEqual((regs[8]&15, regs[9]&64, regs[7]), (12,64,66))
        self.assertAlmostEqual(sysclk/3/256, 16000, delta=0.01)
        self.assertAlmostEqual(sysclk/24, 512000, delta=0.1)


if __name__ == "__main__":
    unittest.main()
