"""Unpack a verified upstream libopus archive outside the repository."""
import argparse
import hashlib
from pathlib import Path
import tarfile
import urllib.request

URL = "https://downloads.xiph.org/releases/opus/opus-1.6.1.tar.gz"
SHA256 = "6ffcb593207be92584df15b32466ed64bbec99109f007c82205f0194572411a1"


def prepare(cache, tools):
    for dest in (cache, tools):
        if dest.is_relative_to(Path(__file__).resolve().parents[2]):
            raise ValueError("Keep dependencies outside this repository")
        dest.mkdir(parents=True, exist_ok=True)
    archive = cache / URL.split("/")[-1]
    if not archive.exists():
        with urllib.request.urlopen(URL, timeout=90) as reader:
            data = reader.read(32*1024*1024)
        if hashlib.sha256(data).hexdigest() != SHA256:
            raise ValueError("Download verification failed")
        with archive.open("xb") as out:
            out.write(data)
    with archive.open("rb") as source:
        if hashlib.file_digest(source, "sha256").hexdigest() != SHA256:
            raise ValueError("Archive verification failed")
        source.seek(0)
        if (tools / "opus-1.6.1").exists():
            raise FileExistsError("Choose a fresh tools directory")
        with tarfile.open(fileobj=source, mode="r:gz") as package:
            package.extractall(tools, filter="data")
    print("Set XM80_OPUS_DIR to", tools / "opus-1.6.1")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cache", required=True, type=Path)
    parser.add_argument("--tools", required=True, type=Path)
    opts = parser.parse_args()
    prepare(opts.cache.resolve(), opts.tools.resolve())
