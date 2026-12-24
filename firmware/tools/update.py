"""App-only update for an already verified XM80. Does not replace boot or NVS."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

import backup
import install
import verify_board


def update(port, factory, current, build, deployed):
    for directory in (current, build):
        install.validate_build(directory)
    table = install.EXPECTED["0x8000"]
    app = install.EXPECTED["0x10000"]
    install.check_release((build / app).read_bytes())
    if (current / table).read_bytes() != (build / table).read_bytes():
        raise RuntimeError("Partition changes require separate review")
    if deployed.is_relative_to(Path(__file__).resolve().parents[2]):
        raise RuntimeError("Keep local deployment images outside the repository")
    install.validate_reads(factory)
    backup.inspect_security(backup.invoke(port, "get_security_info"))
    backup.inspect_size(backup.invoke(port, "flash_id"))
    verify_board.readback(port, current, factory)
    # Preserve an exact local manifest for future verification and updates.
    deployed.mkdir(exist_ok=False)
    for rel in [*install.EXPECTED.values(), "flasher_args.json"]:
        dest = deployed / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile((build if rel == app else current) / rel, dest)
    install.validate_build(deployed)
    backup.verify_port(port)
    cmd = [sys.executable, "-m", "esptool", "--chip", "esp32s3", "--port", port,
           "--baud", "460800", "--after", "hard_reset", "write_flash", "0x10000", app]
    result = subprocess.run(cmd, cwd=deployed, capture_output=True, text=True,
                            errors="replace", timeout=360)
    if result.returncode or result.stdout.count("Hash of data verified.") != 1:
        raise RuntimeError("Update unconfirmed. Inspect board before retrying.")
    print("PASS app-only flash hash")
    verify_board.readback(port, deployed, factory)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", required=True)
    for name in ("factory", "current", "build", "deployed"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--update-app", action="store_true", required=True)
    opts = parser.parse_args()
    update(opts.port, opts.factory.resolve(), opts.current.resolve(),
           opts.build.resolve(), opts.deployed.resolve())
