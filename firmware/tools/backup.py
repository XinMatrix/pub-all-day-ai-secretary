"""Read-only USB preflight for the CH340 desk sample. Never flash or erase."""
import argparse
import hashlib
import re
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from serial.tools import list_ports

SIZE = 16 * 1024 * 1024


def verify_port(port):
    boards = [p for p in list_ports.comports()
              if p.device.lower() == port.lower() and (p.vid, p.pid) == (0x1A86, 0x7523)]
    if len(boards) != 1:
        raise RuntimeError("Selected port is not the expected CH340. Recheck the USB cable and port.")


def inspect_security(info):
    lines = {line.strip() for line in info.splitlines()}
    for name in ("Secure Boot", "Flash Encryption"):
        if {line for line in lines if line.startswith(name + ":")} != {name + ": Disabled"}:
            raise RuntimeError("Protected or unknown security state. Stop here.")


def inspect_size(info):
    if not re.search(r"(?im)^Detected flash size:\s*16\s*MB\s*$", info):
        raise RuntimeError("16 MiB not confirmed. Do not flash.")


def invoke(port, action, *args, final=False):
    verify_port(port)
    cmd = [sys.executable, "-m", "esptool", "--chip", "esp32s3", "--port", port,
           "--baud", "460800", "--after", "hard_reset" if final else "no_reset"]
    if action == "get_security_info":
        cmd.append("--no-stub")
    if action not in ("flash_id", "get_security_info", "read_flash"):
        raise ValueError("Read-only operation required")
    r = subprocess.run(cmd + [action, *args], capture_output=True, text=True,
                       errors="replace", timeout=1100)
    if r.returncode:
        raise RuntimeError(f"{action} failed. Stop and check chip, port, power and boot mode.")
    return r.stdout


def compare(a, b, size=SIZE):
    def digest(path):
        if path.stat().st_size != size:
            raise RuntimeError("Incomplete backup")
        with path.open("rb") as f:
            header = f.read(1)
            if header != b"\xe9":
                raise RuntimeError("Unexpected ESP32-S3 boot image header")
            f.seek(0)
            return hashlib.file_digest(f, "sha256").hexdigest()
    first = digest(a)
    if first != digest(b):
        raise RuntimeError("Reads disagree. Both retained. Do not flash.")
    return first


def backup(port, root):
    root = root.expanduser().resolve()
    if root.is_relative_to(Path(__file__).resolve().parents[2]):
        raise RuntimeError("Keep device data outside the repository")
    inspect_security(invoke(port, "get_security_info"))
    inspect_size(invoke(port, "flash_id"))
    dest = root / datetime.now().strftime("xm80-%Y%m%d-%H%M%S")
    dest.mkdir(parents=True, exist_ok=False)
    a, b = dest / "original.bin", dest / "second-read.bin"
    for index, path in enumerate((a, b), 1):
        print(f"ESP32-S3 16 MiB / read {index} of 2", flush=True)
        invoke(port, "read_flash", "0", hex(SIZE), str(path), final=index == 2)
    sha = compare(a, b)
    (dest / "SHA256SUMS").write_text(f"{sha}  original.bin\n{sha}  second-read.bin\n", encoding="ascii")
    print("Two matching reads. No writes. Private backup:", dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    backup(args.port, args.out)
