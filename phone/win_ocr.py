"""S10 optional OCR: Windows built-in OCR for scanned PDFs and images.

``win_ocr.ps1`` (same directory) uses the **built-in** Windows.Media.Ocr engine
and Windows.Data.Pdf to render/recognize pages.  Nothing is downloaded or
installed; OCR works only when the corresponding OCR language pack is installed
in Windows (e.g. zh-Hans-CN).  No network, no third-party Python packages.

Public API:
    available() -> bool
    ocr_pdf(pdf_path, work_dir=None, *, language="zh-Hans-CN", width=1600) -> [{"page","text"}]
    ocr_image(image_path, work_dir=None, *, language="zh-Hans-CN") -> [{"page":1,"text"}]

Raises ``OcrUnavailable`` when the helper/language is missing, ``OcrError`` on
failure.  Output text is normalized: CJK inter-character spaces inserted by
Windows OCR are removed; blank lines are dropped.
"""

from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

SCRIPT = Path(__file__).with_name("win_ocr.ps1")
POWERSHELL = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe"
_CJK_SPACE = re.compile(r"(?<=[\u3400-\u9fff])\s+(?=[\u3400-\u9fff])")
_PUNCT_SPACE = re.compile(r"\s+(?=[，。；：！？、）】》])|(?<=[（【《，。；：！？、])\s+")
_MULTI_SPACE = re.compile(r"[ \t]+")


class OcrUnavailable(RuntimeError):
    pass


class OcrError(RuntimeError):
    pass


def available():
    """True when the helper script and Windows PowerShell 5.1 are present."""
    return SCRIPT.is_file() and POWERSHELL.is_file()


def _clean(text):
    out = []
    for line in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = _CJK_SPACE.sub("", line.strip())
        line = _PUNCT_SPACE.sub("", line)
        line = _MULTI_SPACE.sub(" ", line).strip()
        if line:
            out.append(line)
    return "\n".join(out)


def _run(mode, path, work_dir, *, language, width):
    if not available():
        raise OcrUnavailable("Windows OCR helper or PowerShell 5.1 is not available")
    path = Path(path)
    if not path.is_file():
        raise OcrError("File not found")
    own = None
    if work_dir is None:
        own = tempfile.TemporaryDirectory(prefix="secretary-ocr-")
        work = Path(own.name)
    else:
        work = Path(work_dir)
        work.mkdir(parents=True, exist_ok=True)
    try:
        args = [str(POWERSHELL), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                "-File", str(SCRIPT), "-OutDir", str(work), "-Language", language]
        args += ["-PdfPath", str(path), "-Width", str(int(width))] if mode == "pdf" else ["-ImagePath", str(path)]
        try:
            done = subprocess.run(args, capture_output=True, timeout=300, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except subprocess.TimeoutExpired as exc:
            raise OcrError("OCR timed out") from exc
        out = (done.stdout or b"").decode("utf-8", "replace") + (done.stderr or b"").decode("utf-8", "replace")
        pages_file = work / "pages.json"
        if done.returncode != 0 or not pages_file.is_file():
            raise OcrError("OCR failed: " + " ".join(out.split())[-300:])
        try:
            data = json.loads(pages_file.read_text(encoding="utf-8-sig"))
        except ValueError as exc:
            raise OcrError("OCR output unreadable") from exc
        if isinstance(data, dict):
            data = [data]
        if not isinstance(data, list):
            raise OcrError("OCR output invalid")
        pages = []
        for item in data:
            if not isinstance(item, dict):
                continue
            number = item.get("page")
            if type(number) is not int or number < 1:
                continue
            pages.append({"page": number, "text": _clean(item.get("text", ""))})
        pages.sort(key=lambda p: p["page"])
        return pages
    finally:
        if own is not None:
            own.cleanup()


def ocr_pdf(pdf_path, work_dir=None, *, language="zh-Hans-CN", width=1600):
    """OCR every page of a PDF; returns ``[{"page", "text"}]`` (empty pages kept)."""
    return _run("pdf", pdf_path, work_dir, language=language, width=width)


def ocr_image(image_path, work_dir=None, *, language="zh-Hans-CN"):
    """OCR one image file into a single page ``[{"page":1,"text"}]``."""
    return _run("image", image_path, work_dir, language=language, width=0)
