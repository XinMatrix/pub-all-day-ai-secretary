"""One encrypted two-file transfer. Only the Windows process receives IAM secrets."""
import base64
import hashlib
import io
import json
import os
import re
import secrets
import time

from desktop_media import recognize
from desktop_vault import (LIMIT, LocalBucket, backup, encode, open_sealed,
                           restore, seal, wrapping_key)

PART = 2 * 1024**2
COUNT = LIMIT // PART
TTL = 3600
MIME = "application/octet-stream"
PREFIX = "secretary80/v1/"


class CloudError(Exception):
    pass


class Huawei:
    def __init__(self, root, bucket, endpoint, ak, sk):
        import requests
        from obs import ObsClient
        endpoint = endpoint.removeprefix("https://").rstrip("/")
        if (not re.fullmatch(r"obs\.[a-z0-9-]+\.myhuaweicloud\.com", endpoint)
                or not re.fullmatch("[a-z0-9][a-z0-9-]{1,61}[a-z0-9]", bucket)
                or not ak or not sk):
            raise CloudError("请核对桶名、区域终端节点和访问密钥。")
        self.bucket = bucket
        self.host = f"{bucket}.{endpoint}"
        self.ledger = root / "obs-usage.jsonl"
        self.client = ObsClient(access_key_id=ak, secret_access_key=sk,
                                server="https://" + endpoint, is_signature_negotiation=False,
                                signature="obs")
        self.http = requests.Session()
        self.http.trust_env = False
        self.read = self.written = self.requests = 0

    def close(self):
        self.http.close()
        self.client.close()

    def sign(self, method, name):
        headers = {"Content-Type": MIME} if method == "PUT" else {}
        url = self.client.createSignedUrl(method=method, bucketName=self.bucket,
                                          objectKey=PREFIX + name, headers=headers,
                                          expires=TTL).signedUrl
        if not url.startswith("https://" + self.host + "/" + PREFIX + name + "?"):
            raise CloudError("授权地址与桶不匹配。")
        return url

    def send(self, method, name, data=None, maximum=0):
        url = self.sign(method, name)
        status = 0
        received = sent = 0
        self.requests += 1
        try:
            with self.http.request(method, url, data=data, stream=True, allow_redirects=False,
                                   headers={"Content-Type": MIME} if data is not None else {},
                                   timeout=(8, 30)) as response:
                status = response.status_code
                if status not in (200, 201, 204):
                    raise CloudError(f"OBS 返回 {status}，请核对区域、权限和电脑时间。")
                if data is not None:
                    sent = len(data)
                    return
                body = response.raw.read(maximum + 1)
                received = len(body)
                if received > maximum:
                    raise CloudError("对象大小超出本批次范围。")
                return body
        finally:
            self.read += received
            self.written += sent
            with self.ledger.open("a", encoding="utf8") as log:
                log.write(json.dumps(dict(at=int(time.time()), method=method, status=status,
                                          received=received, sent=sent)) + "\n")

    def put(self, name, data):
        self.send("PUT", name, data=data)

    def get(self, name, maximum):
        return self.send("GET", name, maximum=maximum)


class Batch:
    def __init__(self, storage, number=None):
        self.storage = storage
        self.number = number or secrets.token_hex(12)
        if not re.fullmatch("[0-9a-f]{24}", self.number):
            raise CloudError("请填写 24 位批次编号。")
        self.prefix = self.number + "/"

    def put(self, name, data):
        self.storage.put(self.prefix + name, data)

    def get(self, name, limit):
        return self.storage.get(self.prefix + name, limit)

    def encrypted(self, label, data):
        return seal(self.key, self.prefix + label, data)

    def decrypt(self, label, data):
        return open_sealed(self.key, self.prefix + label, data)

    def create(self, password):
        if len(password) < 10:
            raise CloudError("请设置至少 10 位恢复密码。")
        self.key = os.urandom(32)
        salt = os.urandom(16)
        envelope = salt + seal(wrapping_key(password, salt), self.prefix + "key", self.key)
        self.put("key", envelope)
        if self.get("key", 76) != envelope:
            raise CloudError("OBS 密钥封装回读失败。")
        # Create an authenticated pending marker so polling requires no ListBucket permission.
        self.put("ready", self.encrypted("ready", b"pending"))
        self.expires = int(time.time()) + TTL
        names = [f"{slot}-{i}" for slot in range(2) for i in range(COUNT)] + ["ready"]
        urls = [self.storage.sign("PUT", self.prefix + name) for name in names]
        grant = "\n".join([str(self.expires), *urls]).encode()
        self.put("grant", self.encrypted("grant", grant))
        fetch = self.storage.sign("GET", self.prefix + "grant")
        return "obs80 " + self.number + " " + base64.urlsafe_b64encode(self.key).decode() + " " + fetch

    def unlock(self, password):
        envelope = self.get("key", 76)
        self.key = open_sealed(wrapping_key(password, envelope[:16]), self.prefix + "key", envelope[16:])

    def ready(self):
        raw = self.decrypt("ready", self.get("ready", 2048))
        if raw == b"pending":
            return None
        rows = raw.decode("ascii").split("\n")
        if len(rows) != 2:
            raise ValueError("Incomplete commit")
        entries = []
        for row, allowed in zip(rows, [("jpg", "png"), ("mp4",)]):
            ext, size, digest = row.split(" ")
            if ext not in allowed or not 0 < int(size) <= LIMIT or not re.fullmatch("[a-f0-9]{64}", digest):
                raise ValueError("Bad commit")
            entries.append((ext, int(size), digest))
        return entries

    def fetch(self, entries, progress):
        files = []
        for slot, (ext, size, digest) in enumerate(entries):
            data = bytearray()
            for offset in range(0, size, PART):
                label = f"{slot}-{offset // PART}"
                length = min(PART, size - offset)
                progress(f"正在下载第 {slot+1} 个文件  ·  {offset // PART + 1} / {(size+PART-1)//PART}")
                part = self.decrypt(label, self.get(label, length + 28))
                if len(part) != length:
                    raise ValueError("Truncated part")
                data.extend(part)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("File check failed")
            files.append((f"{self.number[:8]}-{slot+1}.{ext}", bytes(data)))
        return files

    def process(self, root, password, entries, progress, analyzer=None):
        files = self.fetch(entries, progress)
        progress("已校验两份原件，正在本机识别图片和视频首帧")
        profile = self.number + "-" + secrets.token_hex(4)
        local = LocalBucket(root / "objects" / profile)
        backup(local, password, files, [], analyzer or media_text)
        target = root / "profiles" / profile
        index = restore(local, password, target)
        summaries = encode([{"sha256": f["sha256"], "summary": f["summary"]} for f in index["files"]])
        self.put("analysis", self.encrypted("analysis", summaries))
        if self.decrypt("analysis", self.get("analysis", 65536)) != summaries:
            raise CloudError("识别结果未通过云端回读。")
        # Include the minimum confirmed handset payload. Retries and billing are provider-side.
        uploaded = sum(n + 28*((n+PART-1)//PART) for _, n, _ in entries)
        uploaded += 28 + len("\n".join(f"{e} {n} {h}" for e, n, h in entries))
        puts = 1 + sum((n+PART-1)//PART for _, n, _ in entries)
        with (root / "obs-usage.jsonl").open("a", encoding="utf8") as log:
            log.write(json.dumps(dict(at=int(time.time()), event="processed",
                                      batch=self.number, phone_bytes=uploaded, minimum_puts=puts)) + "\n")
        return target, index, local


def media_text(name, data):
    if not name.endswith(".mp4"):
        return "图片文字 · " + (recognize(data) or "未识别出文字")
    import av
    # A seekable in-memory source also handles phones which write the MP4 index last.
    with av.open(io.BytesIO(data), format="mov", options={"protocol_whitelist": "none"}) as video:
        stream = video.streams.video[0]
        if not 0 < stream.width * stream.height <= 24000000:
            raise ValueError("Invalid video size")
        frame = next(video.decode(video=0)).to_image()
        frame.thumbnail((1600, 1600))
        buf = io.BytesIO()
        frame.save(buf, "PNG")
        text = recognize(buf.getvalue()) or "未识别出文字"
        return f"视频 · {stream.width} × {stream.height} · 首帧文字 {text}"
