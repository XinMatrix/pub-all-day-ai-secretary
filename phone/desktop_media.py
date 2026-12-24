"""Small, offline media workflow for the Windows desktop demo."""
import base64
import io
import json
import secrets
import subprocess
import time
from pathlib import Path
from urllib.parse import urlencode

from desktop_vault import LIMIT, LocalBucket, backup, restore
from memory_store import validate


def run(args, data=b""):
    return subprocess.run(args, input=data, capture_output=True, check=True, timeout=35,
                          creationflags=subprocess.CREATE_NO_WINDOW).stdout


def recognize(data):
    from PIL import Image, ImageOps
    with Image.open(io.BytesIO(data), formats=["PNG", "JPEG"]) as image:
        if image.width * image.height > 24000000:
            raise ValueError("Image too large")
        image.thumbnail((2400, 2400))
        output = io.BytesIO()
        ImageOps.exif_transpose(image).convert("RGB").save(output, "PNG")
    script = Path(__file__).with_name("desktop_ocr.ps1")
    return run(["powershell.exe", "-NoProfile", "-NonInteractive", "-File", str(script)],
               base64.b64encode(output.getvalue())).decode("utf-8").strip()


def analyze(name, data):
    ext = Path(name).suffix.lower()
    if ext in (".png", ".jpg", ".jpeg"):
        return "图片文字 · " + (recognize(data) or "未识别出文字")
    if ext == ".txt":
        return "文档 · " + data.decode("utf-8-sig").strip()[:2000]
    if ext != ".mp4":
        raise ValueError("Unsupported media")
    # Local MP4 only. A seekable memory-backed stream is not available to FFmpeg
    # on Windows, so the demo accepts MP4 with a leading index or fragmented MP4.
    source = ["-v", "error", "-protocol_whitelist", "pipe", "-f", "mov", "-i", "pipe:0"]
    meta = json.loads(run(["ffprobe", *source, "-select_streams", "v:0", "-show_entries",
                           "stream=width,height,codec_name", "-of", "json"], data))["streams"][0]
    frame = run(["ffmpeg", *source, "-map", "0:v:0", "-frames:v", "1", "-vf",
                 "scale=960:-2", "-f", "image2pipe", "-c:v", "png", "pipe:1"], data)
    text = recognize(frame) or "未识别出文字"
    return f"视频 · {meta['codec_name']} · {meta['width']} × {meta['height']} · 首帧文字 {text}"


def example_files():
    from PIL import Image, ImageDraw, ImageFont
    # Use fresh labels to test actual recognition, not canned responses.
    ticket = secrets.randbelow(9000) + 1000
    image = Image.new("RGB", (960, 400), "white")
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype("arial.ttf", 72)
    draw.text((55, 65), f"Studio {ticket}", font=font, fill="#173352")
    draw.text((55, 185), "Open day  14:30", font=font, fill="#173352")
    png = io.BytesIO()
    image.save(png, "PNG")
    frames = []
    for i in range(20):
        frame = image.copy()
        ImageDraw.Draw(frame).rectangle((55, 320, 65 + i * 44, 344), fill="#176753")
        frames.append(frame.tobytes())
    mp4 = run(["ffmpeg", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
               "960x400", "-r", "10", "-i", "pipe:0", "-an", "-c:v", "mpeg4",
               "-movflags", "frag_keyframe+empty_moov", "-f", "mp4", "pipe:1"], b"".join(frames))
    return [("poster.png", png.getvalue()), ("preview.mp4", mp4)]


def examples():
    stamp = int(time.time() * 1000)
    position = dict(latitude=39.9042, longitude=116.4074, accuracyMeters=20,
                    time=stamp, source="gps", coordinateSystem="android",
                    precisePermission=True, mock=True)
    return [dict(id=secrets.token_hex(16), revision=1, confirmed=stamp, source="phone",
                 text="模拟位置 · 活动会场", snapshot=dict(v=1, measured=stamp,
                                                       kind="location", data=position)),
            dict(id=secrets.token_hex(16), revision=1, confirmed=stamp, source="manual",
                 text="活动清单 · 海报和预告片归入同一场开放日，记得携带胸牌。")]


def map_link(item):
    snap = validate(item)["snapshot"]
    pos = snap["data"]
    if snap["kind"] != "location" or pos["source"] != "gps":
        raise ValueError("Requires GPS")
    return "https://uri.amap.com/marker?" + urlencode({
        "position": f"{pos['longitude']},{pos['latitude']}", "name": "位置",
        "coordinate": "wgs84", "src": "Secretary80", "callnative": 0}, safe=",")


def selected_files(paths):
    extensions = [{".png", ".jpg", ".jpeg"}, {".mp4"}, {".txt"}]
    result = []
    for path in map(Path, paths):
        match = next((group for group in extensions if path.suffix.lower() in group), None)
        if match is None or not path.is_file() or path.stat().st_size > LIMIT:
            raise ValueError("Choose at most one file per type")
        extensions.remove(match)
        with path.open("rb") as stream:
            result.append((path.name, stream.read(LIMIT + 1)))
    return result


def exercise(root, password, paths=None, records=(), progress=lambda message: None):
    stamp = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
    bucket = LocalBucket(root / "objects" / stamp)
    progress("准备样本" if paths is None else "读取所选文件")
    files = example_files() if paths is None else selected_files(paths)
    progress("加密保存，回读校验并识别文字")
    backup(bucket, password, files, examples() if paths is None else records, analyze)
    progress("在空白目录恢复，核对原件和记忆")
    target = root / "profiles" / stamp
    index = restore(bucket, password, target)
    return target, index, bucket
