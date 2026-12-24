"""Windows-only private archive. Nothing here serves files over HTTP."""
import argparse
import datetime
import secrets
import shutil
import zlib
from pathlib import Path


def protect(data):
    import win32crypt
    return win32crypt.CryptProtectData(zlib.compress(data, 1), "Secretary", None, None, None, 1)


def unprotect(blob):
    import win32crypt
    return zlib.decompress(win32crypt.CryptUnprotectData(blob, None, None, None, 1)[1])


class Archive:
    def __init__(self, path):
        self.path = Path(path).resolve()
        if self.path.is_relative_to(Path(__file__).resolve().parents[1]) or any(
                (p / ".git").exists() for p in [self.path, *self.path.parents]):
            raise ValueError("Private archive must be outside all repositories")
        if unprotect(protect(b"local test")) != b"local test":
            raise OSError("Windows account protection unavailable")
        self.path.mkdir(parents=True, exist_ok=True)

    def probe(self):
        import tempfile
        if shutil.disk_usage(self.path).free < 2 * 1024**3:
            return False
        data = secrets.token_bytes(32)
        with tempfile.TemporaryFile(dir=self.path) as stream:
            stream.write(protect(data))
            stream.flush()
            stream.seek(0)
            return unprotect(stream.read()) == data

    def save(self, wav):
        if shutil.disk_usage(self.path).free < 2 * 1024**3:
            raise OSError("Low space")
        now = datetime.datetime.now()
        folder = self.path / now.strftime("%Y-%m-%d") / now.strftime("%H")
        folder.mkdir(parents=True, exist_ok=True)
        target = folder / (now.strftime("%M%S-%f-") + secrets.token_hex(6) + ".s80")
        blob = protect(wav)
        with target.open("xb") as f:
            f.write(blob)
        return target

    def recover(self, clip_id, wav, stamp):
        import os
        import re
        if not re.fullmatch("[a-f0-9]{32}", clip_id) or not self.probe():
            raise OSError("Cannot save recovery")
        folder = self.path / "offline"
        folder.mkdir(exist_ok=True)
        target = folder / (clip_id + ".s80")
        if not target.exists():
            pending = folder / (clip_id + ".part")
            pending.write_bytes(protect(wav))
            os.replace(pending, target)
        if unprotect(target.read_bytes()) != wav:
            raise ValueError("Offline clip conflict")
        if 946684800000 <= stamp <= 4102444800000:
            os.utime(target, (stamp / 1000, stamp / 1000))

    @staticmethod
    def transcript(target, text):
        with target.with_suffix(".t80").open("xb") as f:
            f.write(protect(text.encode("utf-8")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("clip", type=Path)
    parser.add_argument("--play", action="store_true")
    parser.add_argument("--text", action="store_true")
    args = parser.parse_args()
    if args.clip.suffix != ".s80" or not (args.play or args.text):
        parser.error("Choose one .s80 file and --play or --text")
    if args.play:
        import winsound
        winsound.PlaySound(unprotect(args.clip.read_bytes()), winsound.SND_MEMORY)
    if args.text:
        print(unprotect(args.clip.with_suffix(".t80").read_bytes()).decode("utf-8"))
