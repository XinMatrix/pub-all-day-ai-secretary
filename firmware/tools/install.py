"""First install from an ESP-IDF build. Requires two verified, private reads."""
import argparse
import hashlib
import json
import struct
from pathlib import Path
import subprocess
import sys
import tempfile

import backup

EXPECTED = {"0x0": "bootloader/bootloader.bin",
            "0x8000": "partition_table/partition-table.bin",
            "0x10000": "secretary80.bin"}


def validate_build(build, *, incoming=False):
    spec = json.loads((build / "flasher_args.json").read_text(encoding="utf-8"))
    if spec.get("flash_files") != EXPECTED or spec.get("extra_esptool_args", {}).get("chip") != "esp32s3":
        raise RuntimeError("Wrong target or layout")
    if spec["flash_settings"] != {"flash_mode": "dio", "flash_size": "16MB", "flash_freq": "80m"}:
        raise RuntimeError("Unexpected flash profile")
    for name, size in zip(EXPECTED.values(), [0x8000, 0x1000, 1500*1024]):
        if not 0 < (build / name).stat().st_size <= size:
            raise RuntimeError("Image size is not valid for this layout")


    for key in ("0x0", "0x10000"):
        info = subprocess.run([sys.executable, "-m", "esptool", "--chip", "esp32s3",
                               "image_info", "--version", "2", str(build / EXPECTED[key])],
                              check=True, capture_output=True, text=True, errors="replace").stdout
        if "Chip ID: 9 (ESP32-S3)" not in info or info.count("(valid)") < 2:
            raise RuntimeError("Image validation failed")
        if key == "0x10000" and "Project name: secretary80\0" not in info:
            raise RuntimeError("Wrong application")
    if incoming:
        check_release((build / EXPECTED["0x10000"]).read_bytes())
    table = (build / EXPECTED["0x8000"]).read_bytes()
    if table[96:112] != b"\xeb\xeb" + b"\xff"*14 or table[112:128] != hashlib.md5(
            table[:96], usedforsecurity=False).digest():
        raise RuntimeError("Invalid partition checksum")
    parts = [(1, 2, 0x9000, 0x6000), (1, 1, 0xf000, 4096), (0, 0, 0x10000, 1500*1024)]
    for i, part in enumerate(parts):
        if struct.unpack_from("<HBBII", table, i*32) != (0x50aa, *part):
            raise RuntimeError("Unexpected partition")


def validate_reads(factory):
    a, b = factory/"original.bin", factory/"second-read.bin"
    sha = backup.compare(a, b)
    expected = [f"{sha}  {name}" for name in ("original.bin", "second-read.bin")]
    if (factory/"SHA256SUMS").read_text(encoding="ascii").splitlines() != expected:
        raise RuntimeError("Backup manifest mismatch")
    return a


def check_release(image):
    # Check only incoming images. Old deployments must remain readable for recovery.
    # ESP-IDF app descriptor version for the single app profile verified above.
    if image[48:80].split(b"\0", 1)[0] == b"0.5.0":
        for marker in (b"echo check", b"voice demo ", b"voice auto ", b"voice note ",
                       b"level check", b"key down", b"key up", b"HEALTH outcome="):
            if marker not in image:
                raise RuntimeError("Incomplete 0.5.0 image. Rebuild before writing.")
    if image[48:80].split(b"\0", 1)[0] == b"0.4.0":
        for marker in (b"echo check", b"voice demo ", b"voice auto ", b"voice note "):
            if marker not in image:
                raise RuntimeError("Incomplete 0.4.0 image. Rebuild affected objects before writing.")


def install(port, factory, build):
    validate_build(build, incoming=True)
    original = validate_reads(factory)
    backup.inspect_security(backup.invoke(port, "get_security_info"))
    backup.inspect_size(backup.invoke(port, "flash_id"))
    # Check the existing bootloader + partition table before replacing them.
    with tempfile.TemporaryDirectory(dir=factory) as tmp:
        sample = Path(tmp)/"current.bin"
        backup.invoke(port, "read_flash", "0", "0x9000", str(sample))
        with original.open("rb") as old:
            if sample.read_bytes() != old.read(0x9000):
                raise RuntimeError("Boot area differs from selected backup")
    backup.verify_port(port)
    args = [item for pair in EXPECTED.items() for item in pair]
    cmd = [sys.executable, "-m", "esptool", "--chip", "esp32s3", "--port", port,
           "--baud", "460800", "--after", "hard_reset", "write_flash", *args]
    # Do not print the device MAC or keep a raw serial log.
    res = subprocess.run(cmd, cwd=build, capture_output=True, text=True,
                         errors="replace", timeout=360)
    if res.returncode or res.stdout.count("Hash of data verified.") != 3:
        raise RuntimeError("Write or verification incomplete. Inspect board before any retry.")
    print("PASS bootloader, partition table and application verified. No whole-chip erase.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True)
    parser.add_argument("--factory", type=Path, required=True)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--replace-factory", action="store_true", required=True)
    opt = parser.parse_args()
    install(opt.port, opt.factory.resolve(), opt.build.resolve())
