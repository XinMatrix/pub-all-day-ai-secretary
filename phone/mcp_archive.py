#!/usr/bin/env python3
"""只读、离线、虚构档案的 stdio MCP 服务端。

只用标准库与仓库内的 hybrid_memory。stdin 每行一条 JSON-RPC 2.0 请求，
stdout 只写协议消息；诊断信息和启动错误只写 stderr，工具调用审计追加到
--audit 指定的 JSONL 文件。没有文件、命令、网络、写入、发送或删除工具。

正式数据、手机权限、线上库和真实 MCP 宿主均未接入；参见 docs/mcp-archive.md。
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

# 允许从任意工作目录用绝对脚本路径启动，仍能 import 同目录的 hybrid_memory。
_PHONE_DIR = Path(__file__).resolve().parent
if str(_PHONE_DIR) not in sys.path:
    sys.path.insert(0, str(_PHONE_DIR))

from hybrid_memory import (  # noqa: E402  (sys.path 调整之后再导入)
    KINDS,
    STATES,
    Index,
    LocalEncoder,
    Record,
    Scope,
)

SERVER_NAME = "secretary-mcp-archive"
SERVER_VERSION = "0.1.0"
PROTOCOL_VERSION = "2025-06-18"
DATASET_FORMAT = "secretary-mcp-archive/1"

# 所有边界都是硬上限，避免把请求、输出或启动资源放大。
MAX_LINE_BYTES = 65536
MAX_DATASET_BYTES = 4 * 1024 * 1024
MAX_RECORDS = 5000
MAX_SOURCES = 5000
MAX_RECORD_TEXT = 4000
MAX_SOURCE_TEXT = 8000
MAX_SERIES_CHARS = 80
MAX_TAGS_CHARS = 200
MAX_READ_CHARS = 2000
EXCERPT_CHARS = 120
MAX_QUERY_CHARS = 240
MAX_READ_ID_CHARS = 128
MAX_OWNER_CHARS = 80
MAX_REVISION = 2**31 - 1

ID_RE = re.compile(r"[A-Za-z0-9_-]{1,80}\Z")
SHA_RE = re.compile(r"[0-9a-f]{64}\Z")
BOUND_RE = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}"
    r"(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?)?\Z"
)
TOOL_LABEL_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_.-]{0,63}\Z")

NO_SOURCE = "没有可用的来源。"
SNAPSHOT_ERROR = "档案快照当前不可用，未返回结果。"
INTERNAL_ERROR = "工具暂时不可用，未返回结果。"


class CliError(Exception):
    """启动参数或配置错误；只在 stderr 报告并以非零码退出。"""


class DatasetError(ValueError):
    """数据集结构、字段或引用不合约。"""


class SnapshotError(Exception):
    """运行时无法读取或校验收据快照；工具必须失败关闭。"""


class InvalidParams(ValueError):
    """tools/call 参数不符合公开 schema，按 JSON-RPC -32602 处理。"""


# ---------------------------------------------------------------------------
# 时间、哈希与文本上限


def _utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _sha256(text: str) -> str:
    # JSON 字符串可能含孤立代理项；哈希不能因此抛错，也绝不把原文写进审计。
    return hashlib.sha256(text.encode("utf-8", "surrogatepass")).hexdigest()


def _parse_naive_time(value: str) -> dt.datetime:
    """解析无时区的 ISO 日期或日期时间；带 Z/偏移的值一律拒绝。

    hybrid_memory 的索引按 ISO 字符串比较时间，因此只接受同一套本地无时区时间。
    """
    if not isinstance(value, str) or not 1 <= len(value) <= 40 or value != value.strip():
        raise ValueError("not an ISO date or datetime")
    if not BOUND_RE.fullmatch(value):
        raise ValueError("expected YYYY-MM-DD or a local ISO datetime")
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is not None:
        raise ValueError("timezone offsets are not accepted")
    return parsed


def _bounded(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    return text[:limit], True


def _excerpt(text: str) -> tuple[str, bool]:
    collapsed = " ".join(text.split())
    return _bounded(collapsed, EXCERPT_CHARS)[0] + ("…" if len(collapsed) > EXCERPT_CHARS else ""), len(collapsed) > EXCERPT_CHARS


def _valid_owner(value) -> bool:
    return (
        isinstance(value, str)
        and 1 <= len(value) <= MAX_OWNER_CHARS
        and value.strip() == value
        and not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)
    )


# ---------------------------------------------------------------------------
# 数据集合约
#
# 顶层：format、description?、records、sources。
# 记录：id、owner、kind、at、text、state?、revision?、series?、tags?、due?、source。
# 来源：id、owner、kind、at、revision、text、sha256；它是受控的内嵌原文快照，
#       不是路径、网址或文件句柄。sha256 是来源快照的指纹，见 source_digest()。
# 记录必须是其来源快照的逐字条目：owner、kind、at、revision、text 五项一致。


def source_digest(source: dict) -> str:
    """计算受控来源快照的 SHA-256 指纹。

    取 id、owner、kind、归一化后的 at、revision、text 六个字段，按 JSON 键
    排序、紧凑且不转义非 ASCII 字符编码后哈希。来源快照不含路径或网址。
    """
    payload = {
        "id": source["id"],
        "owner": source["owner"],
        "kind": source["kind"],
        "at": _parse_naive_time(source["at"]).isoformat(),
        "revision": source["revision"],
        "text": source["text"],
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _dataset_text(raw: dict, key: str, where: str, limit: int, *, allow_empty: bool = False) -> str:
    value = raw.get(key)
    if not isinstance(value, str):
        raise DatasetError(f"{where}.{key} 必须是字符串")
    if len(value) > limit:
        raise DatasetError(f"{where}.{key} 超过 {limit} 字符上限")
    if not allow_empty and not value.strip():
        raise DatasetError(f"{where}.{key} 不能为空")
    if "\x00" in value:
        raise DatasetError(f"{where}.{key} 不能包含 NUL")
    return value


def _dataset_revision(raw: dict, where: str) -> int:
    value = raw.get("revision", 1)
    if type(value) is not int or not 1 <= value <= MAX_REVISION:
        raise DatasetError(f"{where}.revision 必须是 1 至 {MAX_REVISION} 的整数")
    return value


def _dataset_time(raw: dict, key: str, where: str, *, optional: bool = False) -> dt.datetime | None:
    value = raw.get(key)
    if value is None and optional:
        return None
    if not isinstance(value, str):
        raise DatasetError(f"{where}.{key} 必须是 ISO 日期或日期时间字符串")
    try:
        return _parse_naive_time(value)
    except ValueError as exc:
        raise DatasetError(f"{where}.{key} 不是合法的无时区 ISO 日期/时间") from exc


def _validate_record(raw, where: str) -> dict:
    if not isinstance(raw, dict):
        raise DatasetError(f"{where} 必须是对象")
    allowed = {"id", "owner", "kind", "at", "text", "state", "revision", "series", "tags", "due", "source"}
    unknown = set(raw) - allowed
    if unknown:
        raise DatasetError(f"{where} 有未知字段: {', '.join(sorted(unknown))}")
    for key in ("id", "owner", "kind", "at", "text", "source"):
        if key not in raw:
            raise DatasetError(f"{where} 缺少字段 {key}")
    rid = raw["id"]
    if not isinstance(rid, str) or not ID_RE.fullmatch(rid):
        raise DatasetError(f"{where}.id 必须是 1 至 80 位的字母、数字、下划线或连字符")
    if not _valid_owner(raw["owner"]):
        raise DatasetError(f"{where}.owner 必须是 1 至 {MAX_OWNER_CHARS} 个可打印字符且无首尾空白")
    kind = raw["kind"]
    if kind not in KINDS:
        raise DatasetError(f"{where}.kind 必须是 voice、diary、memory、task 之一")
    at = _dataset_time(raw, "at", where)
    state = raw.get("state", "observed")
    if state not in STATES:
        raise DatasetError(f"{where}.state 必须是 {', '.join(sorted(STATES))} 之一")
    revision = _dataset_revision(raw, where)
    text = _dataset_text(raw, "text", where, MAX_RECORD_TEXT, allow_empty=(state == "deleted"))
    series = raw.get("series", "")
    if not isinstance(series, str) or len(series) > MAX_SERIES_CHARS:
        raise DatasetError(f"{where}.series 必须是不超过 {MAX_SERIES_CHARS} 字符的字符串")
    tags = raw.get("tags", "")
    if not isinstance(tags, str) or len(tags) > MAX_TAGS_CHARS:
        raise DatasetError(f"{where}.tags 必须是不超过 {MAX_TAGS_CHARS} 字符的字符串")
    if "\x00" in series or "\x00" in tags:
        raise DatasetError(f"{where} 的 series/tags 不能包含 NUL")
    due = _dataset_time(raw, "due", where, optional=True)
    ref = raw["source"]
    if not isinstance(ref, str) or not ID_RE.fullmatch(ref):
        raise DatasetError(f"{where}.source 必须是 1 至 80 位的来源引用 ID，不能是路径或网址")
    return {
        "id": rid,
        "owner": raw["owner"],
        "kind": kind,
        "at": at,
        "text": text,
        "state": state,
        "revision": revision,
        "series": series,
        "tags": tags,
        "due": due,
        "source": ref,
    }


def _validate_source(raw, where: str) -> dict:
    if not isinstance(raw, dict):
        raise DatasetError(f"{where} 必须是对象")
    allowed = {"id", "owner", "kind", "at", "revision", "text", "sha256"}
    unknown = set(raw) - allowed
    if unknown:
        raise DatasetError(f"{where} 有未知字段: {', '.join(sorted(unknown))}")
    for key in ("id", "owner", "kind", "at", "revision", "text", "sha256"):
        if key not in raw:
            raise DatasetError(f"{where} 缺少字段 {key}")
    sid = raw["id"]
    if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
        raise DatasetError(f"{where}.id 必须是 1 至 80 位的字母、数字、下划线或连字符")
    if not _valid_owner(raw["owner"]):
        raise DatasetError(f"{where}.owner 必须是 1 至 {MAX_OWNER_CHARS} 个可打印字符且无首尾空白")
    kind = raw["kind"]
    if kind not in KINDS:
        raise DatasetError(f"{where}.kind 必须是 voice、diary、memory、task 之一")
    at = _dataset_time(raw, "at", where)
    revision = _dataset_revision(raw, where)
    text = _dataset_text(raw, "text", where, MAX_SOURCE_TEXT)
    sha = raw.get("sha256")
    if not isinstance(sha, str) or not SHA_RE.fullmatch(sha):
        raise DatasetError(f"{where}.sha256 必须是 64 位小写十六进制 SHA-256")
    return {
        "id": sid,
        "owner": raw["owner"],
        "kind": kind,
        "at": at.isoformat(),
        "revision": revision,
        "text": text,
        "sha256": sha,
    }


def _source_issue(record: Record, source: dict | None, owner: str) -> str:
    """返回空串表示来源可信；否则返回可写入审计的失败原因。"""
    if record.state == "deleted":
        # 墓碑只为撤下内容：不参与检索，回读一律按已删除拒绝，不再信任其来源。
        return ""
    if source is None:
        return "source_missing"
    if (
        source["owner"] != owner
        or source["kind"] != record.kind
        or source["at"] != record.at.isoformat()
        or source["revision"] != record.revision
        or source["text"] != record.text
    ):
        return "source_mismatch"
    try:
        digest = source_digest(source)
    except (KeyError, TypeError, ValueError):
        return "source_mismatch"
    if digest != source["sha256"]:
        return "fingerprint_mismatch"
    return ""


# ---------------------------------------------------------------------------
# 快照与内存索引


@dataclass
class Entry:
    record: Record
    source_ref: str
    source: dict | None
    issue: str  # 空串 = 归属、状态、修订、指纹都通过


@dataclass
class Snapshot:
    raw: bytes
    entries: dict[str, Entry]  # 当前 owner 的全部记录，含已删除/未授权/不可信者，仅供分类与审计
    other_ids: frozenset[str]  # 其他 owner 的 ID，仅用于审计拒绝原因，绝不进入检索或响应
    counts: dict[str, int]
    visible: int
    index: Index


def build_snapshot(raw: bytes, *, owner: str, allowed_kinds: frozenset[str], encoder) -> Snapshot:
    """校验数据集并只为当前 owner 的获准、可信、未删除记录建索引。"""
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise DatasetError("数据集必须是 UTF-8 编码的 JSON") from exc
    try:
        data = json.loads(text)
    except (ValueError, RecursionError) as exc:
        raise DatasetError("数据集不是合法的 JSON") from exc
    if not isinstance(data, dict):
        raise DatasetError("数据集顶层必须是对象")
    unknown = set(data) - {"format", "description", "records", "sources"}
    if unknown:
        raise DatasetError(f"数据集顶层有未知字段: {', '.join(sorted(unknown))}")
    if data.get("format") != DATASET_FORMAT:
        raise DatasetError(f"数据集 format 必须是 {DATASET_FORMAT}")
    if "description" in data and not isinstance(data["description"], str):
        raise DatasetError("数据集 description 必须是字符串")
    records_raw = data.get("records")
    sources_raw = data.get("sources")
    if not isinstance(records_raw, list) or not isinstance(sources_raw, list):
        raise DatasetError("数据集必须包含 records 与 sources 两个数组")
    if len(records_raw) > MAX_RECORDS:
        raise DatasetError(f"records 超过 {MAX_RECORDS} 条上限")
    if len(sources_raw) > MAX_SOURCES:
        raise DatasetError(f"sources 超过 {MAX_SOURCES} 条上限")

    sources: dict[str, dict] = {}
    for i, item in enumerate(sources_raw):
        src = _validate_source(item, f"sources[{i}]")
        if src["id"] in sources:
            raise DatasetError(f"sources[{i}] 的来源 ID 重复: {src['id']}")
        sources[src["id"]] = src

    entries: dict[str, Entry] = {}
    other_ids: set[str] = set()
    seen: set[tuple[str, str]] = set()
    for i, item in enumerate(records_raw):
        where = f"records[{i}]"
        rec = _validate_record(item, where)
        scoped = (rec["owner"], rec["id"])
        if scoped in seen:
            raise DatasetError(f"{where} 在同一 owner 内 ID 重复: {rec['id']}")
        seen.add(scoped)
        # 整个数据集（含其他 owner）都必须引用存在且归属一致的受控来源快照。
        src = sources.get(rec["source"])
        if src is None:
            raise DatasetError(f"{where}.source 引用了不存在的来源: {rec['source']}")
        if src["owner"] != rec["owner"]:
            raise DatasetError(f"{where}.source 的来源不属于同一 owner: {rec['source']}")
        if rec["owner"] != owner:
            # 其他 owner 的记录只做结构校验与审计用 ID 集合；不读取其来源，也不建入索引。
            other_ids.add(rec["id"])
            continue
        record = Record(
            key=rec["id"],
            kind=rec["kind"],
            at=rec["at"],
            text=rec["text"],
            state=rec["state"],
            revision=rec["revision"],
            series=rec["series"],
            tags=rec["tags"],
            due=rec["due"],
        )
        entries[record.key] = Entry(record, rec["source"], src, _source_issue(record, src, owner))

    visible_records = [
        entry.record
        for entry in entries.values()
        if not entry.issue and entry.record.state != "deleted" and entry.record.kind in allowed_kinds
    ]
    counts = {kind: sum(1 for r in visible_records if r.kind == kind) for kind in sorted(allowed_kinds)}

    def reader(scope: Scope, key: str) -> Record | None:
        """hybrid_memory 回读回调：每次取原文前再次核验归属、范围、状态与来源。"""
        if scope.owner != owner:
            return None
        entry = entries.get(key)
        if entry is None or entry.issue or entry.record.state == "deleted":
            return None
        if entry.record.kind not in scope.kinds:
            return None
        if _source_issue(entry.record, entry.source, owner):
            return None
        return entry.record

    index = Index(owner, reader, encoder)
    scope = Scope(owner, allowed_kinds)
    try:
        index.ingest(scope, visible_records)
    except Exception:
        index.close()
        raise
    return Snapshot(
        raw=raw,
        entries=entries,
        other_ids=frozenset(other_ids),
        counts=counts,
        visible=len(visible_records),
        index=index,
    )


class Archive:
    """单 owner 的只读档案。启动时预载；每次工具调用重新读取并比对文件字节。"""

    def __init__(self, dataset: Path, owner: str, allowed_kinds: frozenset[str], encoder=None):
        self.dataset = Path(dataset)
        self.owner = owner
        self.allowed_kinds = allowed_kinds
        self.encoder = encoder
        self._raw: bytes | None = None
        self._state: Snapshot | None = None
        try:
            self.current()
        except SnapshotError:
            self.close()
            raise

    def _read_bytes(self) -> bytes:
        try:
            with open(self.dataset, "rb") as handle:
                raw = handle.read(MAX_DATASET_BYTES + 1)
        except OSError as exc:
            raise SnapshotError(f"无法读取数据集文件: {exc.strerror or type(exc).__name__}") from exc
        if len(raw) > MAX_DATASET_BYTES:
            raise SnapshotError(f"数据集超过 {MAX_DATASET_BYTES} 字节上限")
        return raw

    def current(self) -> Snapshot:
        """返回当前快照；文件字节变了就重新校验并重建索引，失败则整体失败关闭。"""
        raw = self._read_bytes()
        if self._state is not None and raw == self._raw:
            return self._state
        try:
            state = build_snapshot(raw, owner=self.owner, allowed_kinds=self.allowed_kinds, encoder=self.encoder)
        except DatasetError as exc:
            raise SnapshotError(f"数据集校验失败: {exc}") from exc
        old, self._state, self._raw = self._state, state, raw
        if old is not None:
            old.index.close()
        return state

    def close(self) -> None:
        state, self._state = self._state, None
        self._raw = None
        if state is not None:
            state.index.close()


# ---------------------------------------------------------------------------
# MCP 工具定义（只读、严格 schema）


_BOUND_SCHEMA = {
    "type": "string",
    "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2}(?:\.[0-9]{1,6})?)?)?$",
}

TOOL_DEFINITIONS = [
    {
        "name": "search_archive",
        "title": "检索虚构档案",
        "description": "在当前客户端主体的授权范围内只读检索虚构档案，返回带原文摘录、时间、种类和不透明引用 ID 的命中；无命中返回空列表。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_QUERY_CHARS,
                    "description": "检索词，1 至 240 字。",
                },
                "kinds": {
                    "type": "array",
                    "items": {"type": "string", "enum": ["voice", "diary", "memory", "task"]},
                    "minItems": 1,
                    "maxItems": 4,
                    "uniqueItems": True,
                    "description": "可选白名单，取 voice、diary、memory、task 的子集，且不得超出本服务获准范围。",
                },
                "start": {
                    **_BOUND_SCHEMA,
                    "description": "可选起点：ISO 日期或本地无时区日期时间；包含该时刻。",
                },
                "end": {
                    **_BOUND_SCHEMA,
                    "description": "可选终点：与 start 同格式；不包含该时刻（半开区间）。",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": 5,
                    "description": "返回条数上限，1 至 5，默认 3。",
                },
                "mode": {
                    "type": "string",
                    "enum": ["lexical", "hybrid"],
                    "description": "hybrid（默认）：有本地模型时混合词项与向量，无模型时回退词项；lexical：只做词项检索。",
                },
            },
            "required": ["query"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "read_source",
        "title": "按 ID 核对出处",
        "description": "按不透明引用 ID 回读当前主体的受控原文快照，返回原文、时间、来源种类与修订号，并再次核验归属、状态和来源指纹。不可用时统一拒绝，不区分原因。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "minLength": 1,
                    "maxLength": MAX_READ_ID_CHARS,
                    "description": "只读引用 ID，1 至 128 字符，按普通字符串精确匹配；不接受路径或网址参数。",
                }
            },
            "required": ["id"],
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
    {
        "name": "describe_scope",
        "title": "查看当前检索范围",
        "description": "返回当前主体的获准种类范围，以及该范围内可信且未删除的可见记录数；不含其他主体信息。",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
        "annotations": {
            "readOnlyHint": True,
            "destructiveHint": False,
            "idempotentHint": True,
            "openWorldHint": False,
        },
    },
]
TOOL_NAMES = frozenset(tool["name"] for tool in TOOL_DEFINITIONS)


def _invalid(message: str) -> InvalidParams:
    return InvalidParams(message)


def _validate_search_args(args: dict, allowed_kinds: frozenset[str]) -> dict:
    if not isinstance(args, dict):
        raise _invalid("arguments must be an object")
    unknown = set(args) - {"query", "kinds", "start", "end", "limit", "mode"}
    if unknown:
        raise _invalid("unexpected argument(s)")
    if "query" not in args:
        raise _invalid("query is required")
    query = args["query"]
    if not isinstance(query, str):
        raise _invalid("query must be a string")
    if len(query) > MAX_QUERY_CHARS:
        raise _invalid(f"query must be at most {MAX_QUERY_CHARS} characters")
    if not query.strip():
        raise _invalid("query must not be empty")

    kinds = sorted(allowed_kinds)
    if "kinds" in args:
        requested = args["kinds"]
        if not isinstance(requested, list) or not 1 <= len(requested) <= len(KINDS):
            raise _invalid("kinds must be a non-empty list of record kinds")
        if any(not isinstance(kind, str) or kind not in KINDS for kind in requested):
            raise _invalid("kinds contains an unknown kind")
        if len(set(requested)) != len(requested):
            raise _invalid("kinds must not contain duplicates")
        if not set(requested).issubset(allowed_kinds):
            raise _invalid("kinds is outside the permitted scope")
        kinds = sorted(requested)

    limit = args.get("limit", 3)
    if type(limit) is not int or not 1 <= limit <= 5:
        raise _invalid("limit must be an integer from 1 to 5")

    mode = args.get("mode", "hybrid")
    if mode not in ("lexical", "hybrid"):
        raise _invalid("mode must be lexical or hybrid")

    bounds: dict[str, dt.datetime | None] = {"start": None, "end": None}
    for key in ("start", "end"):
        if key in args:
            value = args[key]
            if not isinstance(value, str) or len(value) > 40:
                raise _invalid(f"{key} must be an ISO date or local datetime string")
            try:
                bounds[key] = _parse_naive_time(value)
            except ValueError as exc:
                raise _invalid(f"{key} must be an ISO date or local datetime without timezone") from exc
    if bounds["start"] and bounds["end"] and bounds["start"] >= bounds["end"]:
        raise _invalid("start must be earlier than end")
    return {
        "query": query,
        "kinds": kinds,
        "limit": limit,
        "mode": mode,
        "start": bounds["start"],
        "end": bounds["end"],
    }


def _validate_read_args(args: dict) -> str:
    if not isinstance(args, dict):
        raise _invalid("arguments must be an object")
    if set(args) != {"id"}:
        raise _invalid("read_source accepts exactly one field: id")
    rid = args["id"]
    if not isinstance(rid, str) or not 1 <= len(rid) <= MAX_READ_ID_CHARS:
        raise _invalid(f"id must be a string of 1 to {MAX_READ_ID_CHARS} characters")
    return rid


def _validate_scope_args(args: dict) -> None:
    if not isinstance(args, dict) or args:
        raise _invalid("describe_scope takes no arguments")


# ---------------------------------------------------------------------------
# 审计：只记录参数摘要（长度 + SHA-256）、结果数与拒绝原因，不记录查询原文或正文。


def _audit_arguments(name: str, arguments) -> dict:
    if not isinstance(arguments, dict):
        return {"argumentsType": type(arguments).__name__}
    summary: dict = {"argumentCount": len(arguments)}
    if name == "search_archive":
        query = arguments.get("query")
        if isinstance(query, str):
            summary["queryChars"] = len(query)
            summary["querySha256"] = _sha256(query)
        elif "query" in arguments:
            summary["queryType"] = type(query).__name__
        if "kinds" in arguments:
            requested = arguments["kinds"]
            if (
                isinstance(requested, list)
                and 1 <= len(requested) <= len(KINDS)
                and all(isinstance(kind, str) and kind in KINDS for kind in requested)
            ):
                summary["kindsRequested"] = list(requested)
            else:
                summary["kindsRequested"] = "<invalid>"
        if "limit" in arguments:
            limit = arguments["limit"]
            summary["limit"] = limit if type(limit) is int and 1 <= limit <= 5 else "<invalid>"
        if "mode" in arguments:
            mode = arguments["mode"]
            summary["mode"] = mode if mode in ("lexical", "hybrid") else "<invalid>"
        summary["rangeGiven"] = ("start" in arguments) or ("end" in arguments)
    elif name == "read_source":
        rid = arguments.get("id")
        if isinstance(rid, str):
            summary["idChars"] = len(rid)
            summary["idSha256"] = _sha256(rid)
        elif "id" in arguments:
            summary["idType"] = type(rid).__name__
    return summary


def _safe_tool_label(name) -> str:
    return name if isinstance(name, str) and TOOL_LABEL_RE.fullmatch(name) else "<invalid>"


def _rpc_result(msg_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "result": result}


def _rpc_error(msg_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": msg_id, "error": {"code": code, "message": message}}


def _tool_payload(content: dict, *, is_error: bool) -> dict:
    result = {
        "content": [{"type": "text", "text": json.dumps(content, ensure_ascii=False, separators=(",", ":"))}],
        "isError": is_error,
    }
    if not is_error:
        result["structuredContent"] = content
    return result


def _tool_error(code: str, message: str) -> dict:
    return {"error": code, "message": message}


# ---------------------------------------------------------------------------
# JSON-RPC / MCP 状态机


INITIALIZE_RESULT = {
    "protocolVersion": PROTOCOL_VERSION,
    "capabilities": {"tools": {"listChanged": False}},
    "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
    "instructions": "只读、离线、虚构档案检索。先用 search_archive 检索，再用 read_source 按引用 ID 核对出处；没有写入、发送、删除、文件、命令或网络工具。",
}


class McpServer:
    def __init__(self, archive: Archive, audit_path: str | None = None):
        self.archive = archive
        self.audit_path = audit_path
        self.state = "new"  # new -> starting -> ready

    # -- 审计 --

    def _write_audit(self, tool: str, ok: bool, count: int, reason: str, params: dict) -> None:
        if self.audit_path is None:
            return
        line = json.dumps(
            {
                "ts": _utc_now(),
                "owner": self.archive.owner,
                "tool": tool,
                "ok": bool(ok),
                "resultCount": int(count),
                "reason": reason,
                "params": params,
            },
            ensure_ascii=True,
            separators=(",", ":"),
        )
        with open(self.audit_path, "a", encoding="ascii", newline="\n") as handle:
            handle.write(line + "\n")
            handle.flush()

    def _finish_call(
        self,
        msg_id,
        tool: str,
        ok: bool,
        count: int,
        reason: str,
        summary: dict,
        *,
        result: dict | None = None,
        error: dict | None = None,
    ) -> dict:
        try:
            self._write_audit(tool, ok, count, reason, summary)
        except OSError as exc:
            # 审计写不进去时不返回档案内容。
            print(f"{SERVER_NAME}: audit write failed: {type(exc).__name__}", file=sys.stderr)
            return _rpc_error(msg_id, -32603, "Internal error")
        return error if error is not None else _rpc_result(msg_id, result)

    # -- 请求分发 --

    def handle_raw(self, payload: bytes) -> dict | None:
        try:
            text = payload.decode("utf-8")
        except UnicodeDecodeError:
            return _rpc_error(None, -32700, "Parse error")
        try:
            msg = json.loads(text)
        except (ValueError, RecursionError):
            return _rpc_error(None, -32700, "Parse error")
        return self.handle(msg)

    def handle(self, msg) -> dict | None:
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
            return _rpc_error(None, -32600, "Invalid Request")
        method = msg.get("method")
        if not isinstance(method, str):
            return _rpc_error(None, -32600, "Invalid Request")
        has_id = "id" in msg
        msg_id = msg.get("id")
        if has_id and not (isinstance(msg_id, str) and len(msg_id) <= 128 or type(msg_id) is int):
            return _rpc_error(None, -32600, "Invalid Request")
        params = msg.get("params")

        if method.startswith("notifications/"):
            if has_id:
                return _rpc_error(None, -32600, "Invalid Request")
            if method == "notifications/initialized" and self.state == "starting":
                self.state = "ready"
            # 其他通知（例如 cancelled）没有副作用，安静忽略。
            return None
        if not has_id:
            # 不是已支持的通知就忽略；JSON-RPC 通知不产生响应。
            return None

        if method == "ping":
            # JSON-RPC allows omitted or null params here; anything else is still only a keepalive.
            return _rpc_result(msg_id, {})

        if method == "initialize":
            if self.state != "new":
                return _rpc_error(msg_id, -32600, "Already initialized")
            if not isinstance(params, dict):
                return _rpc_error(msg_id, -32602, "Invalid params")
            version = params.get("protocolVersion")
            if not isinstance(version, str) or not 1 <= len(version) <= 32:
                return _rpc_error(msg_id, -32602, "Invalid params")
            if "capabilities" in params and not isinstance(params["capabilities"], dict):
                return _rpc_error(msg_id, -32602, "Invalid params")
            if "clientInfo" in params and not isinstance(params["clientInfo"], dict):
                return _rpc_error(msg_id, -32602, "Invalid params")
            self.state = "starting"
            return _rpc_result(msg_id, INITIALIZE_RESULT)

        # 在 initialize 被接受、但 initialized 通知尚未到达时，也不暴露工具。
        if self.state != "ready":
            return _rpc_error(msg_id, -32002, "Server not initialized")

        if method == "tools/list":
            if params not in (None, {}):
                return _rpc_error(msg_id, -32602, "Invalid params")
            return _rpc_result(msg_id, {"tools": TOOL_DEFINITIONS})
        if method == "tools/call":
            return self._tools_call(msg_id, params)
        return _rpc_error(msg_id, -32601, "Method not found")

    def _tools_call(self, msg_id, params) -> dict:
        if not isinstance(params, dict) or set(params) - {"name", "arguments", "_meta"}:
            return self._finish_call(msg_id, "<invalid>", False, 0, "invalid_arguments", {"argumentCount": None},
                                     error=_rpc_error(msg_id, -32602, "Invalid params"))
        name = params.get("name")
        arguments = params.get("arguments", {})
        summary = _audit_arguments(name if isinstance(name, str) else "", arguments)
        if not isinstance(name, str) or not isinstance(arguments, dict):
            return self._finish_call(msg_id, _safe_tool_label(name), False, 0, "invalid_arguments", summary,
                                     error=_rpc_error(msg_id, -32602, "Invalid params"))
        label = _safe_tool_label(name)
        if name not in TOOL_NAMES:
            return self._finish_call(msg_id, label, False, 0, "unknown_tool", summary,
                                     error=_rpc_error(msg_id, -32602, "Unknown tool"))

        try:
            payload, count, reason = self._invoke(name, arguments)
        except InvalidParams:
            return self._finish_call(msg_id, label, False, 0, "invalid_arguments", summary,
                                     error=_rpc_error(msg_id, -32602, "Invalid params"))
        except Exception as exc:  # 工具实现内的意外错误：不回显细节，失败关闭。
            print(f"{SERVER_NAME}: tool {label} failed: {type(exc).__name__}", file=sys.stderr)
            payload, count, reason = _tool_error("internal_error", INTERNAL_ERROR), 0, "internal_error"

        ok = reason == "ok"
        return self._finish_call(
            msg_id, label, ok, count, reason, summary,
            result=_tool_payload(payload, is_error=not ok),
        )

    def _invoke(self, name: str, arguments: dict) -> tuple[dict, int, str]:
        if name == "search_archive":
            return self._search(arguments)
        if name == "read_source":
            return self._read(arguments)
        if name == "describe_scope":
            return self._describe(arguments)
        raise InvalidParams("unknown tool")  # 调用方已检查，仅作防御。

    def _search(self, arguments: dict) -> tuple[dict, int, str]:
        opts = _validate_search_args(arguments, self.archive.allowed_kinds)
        try:
            state = self.archive.current()
        except SnapshotError:
            return _tool_error("snapshot_unavailable", SNAPSHOT_ERROR), 0, "snapshot_unavailable"

        scope = Scope(self.archive.owner, frozenset(opts["kinds"]))
        mode = opts["mode"] if self.archive.encoder is not None else "lexical"
        try:
            evidence = state.index.search(
                scope,
                opts["query"],
                mode=mode,
                start=opts["start"],
                end=opts["end"],
                limit=opts["limit"],
            )
        except (ValueError, UnicodeError):
            return _tool_error("search_unavailable", INTERNAL_ERROR), 0, "internal_error"

        hits = []
        for item in evidence:
            record = item.record
            entry = state.entries.get(record.key)
            # 纵深防御：索引只装当前 owner 的记录；命中后再次确认范围、状态与来源可信。
            if entry is None or entry.issue:
                continue
            if (
                not state.index.owner == self.archive.owner
                or entry.record.state == "deleted"
                or entry.record.kind not in scope.kinds
                or _source_issue(entry.record, entry.source, self.archive.owner)
            ):
                continue
            excerpt, truncated = _excerpt(record.text)
            hits.append(
                {
                    "id": record.key,
                    "kind": record.kind,
                    "at": record.at.isoformat(),
                    "state": record.state,
                    "revision": record.revision,
                    "series": record.series,
                    "tags": record.tags,
                    "due": record.due.isoformat() if record.due else None,
                    "excerpt": excerpt,
                    "excerptTruncated": truncated,
                    "channels": list(item.channels),
                    "sourceRef": entry.source_ref,
                }
            )
        payload = {
            "count": len(hits),
            "hits": hits,
            "mode": mode,
            "kinds": sorted(scope.kinds),
            "limit": opts["limit"],
        }
        return payload, len(hits), "ok"

    def _read(self, arguments: dict) -> tuple[dict, int, str]:
        rid = _validate_read_args(arguments)
        error = _tool_error("source_unavailable", NO_SOURCE)
        try:
            state = self.archive.current()
        except SnapshotError:
            return _tool_error("snapshot_unavailable", SNAPSHOT_ERROR), 0, "snapshot_unavailable"

        entry = state.entries.get(rid)
        reason = ""
        if entry is None:
            reason = "outside_scope" if rid in state.other_ids else "not_found"
        elif entry.record.state == "deleted":
            reason = "deleted"
        elif entry.record.kind not in self.archive.allowed_kinds:
            reason = "outside_scope"
        elif entry.issue:
            reason = entry.issue
        if reason:
            return error, 0, reason

        # 每次回读都重新核验当前 owner、种类、时间、修订与来源指纹，不做信任缓存。
        issue = _source_issue(entry.record, entry.source, self.archive.owner)
        if issue:
            return error, 0, issue
        if entry.record.kind not in self.archive.allowed_kinds or entry.record.state == "deleted":
            return error, 0, "outside_scope"
        source = entry.source
        if source is None:  # _source_issue 已确认；这里只是不使用 assert，避免 -O 下改变行为。
            return error, 0, "source_missing"
        record = entry.record
        record_text, record_truncated = _bounded(record.text, MAX_READ_CHARS)
        source_text, source_truncated = _bounded(source["text"], MAX_READ_CHARS)
        payload = {
            "id": record.key,
            "kind": record.kind,
            "at": record.at.isoformat(),
            "state": record.state,
            "revision": record.revision,
            "series": record.series,
            "tags": record.tags,
            "due": record.due.isoformat() if record.due else None,
            "recordText": record_text,
            "recordTextTruncated": record_truncated,
            "source": {
                "ref": entry.source_ref,
                "kind": source["kind"],
                "at": source["at"],
                "revision": source["revision"],
                "fingerprint": source["sha256"],
                "text": source_text,
                "textLength": len(source["text"]),
                "truncated": source_truncated,
            },
        }
        return payload, 1, "ok"

    def _describe(self, arguments: dict) -> tuple[dict, int, str]:
        _validate_scope_args(arguments)
        try:
            state = self.archive.current()
        except SnapshotError:
            return _tool_error("snapshot_unavailable", SNAPSHOT_ERROR), 0, "snapshot_unavailable"
        payload = {
            "owner": self.archive.owner,
            "kinds": sorted(self.archive.allowed_kinds),
            "counts": state.counts,
            "total": state.visible,
        }
        return payload, state.visible, "ok"


# ---------------------------------------------------------------------------
# stdio 循环与启动


def _read_frame(stream, limit: int):
    """读取一条有界行。返回 bytes、None（EOF）或 _TOO_LARGE。"""
    chunk = stream.readline(limit + 2)
    if not chunk:
        return None
    if chunk.endswith(b"\n"):
        payload = chunk[:-1]
        if payload.endswith(b"\r"):
            payload = payload[:-1]
        return _TOO_LARGE if len(payload) > limit else payload
    if len(chunk) > limit:
        # 丢弃同一行剩余字节，让下一条请求仍可处理；不能把残余当新行解析。
        while True:
            more = stream.readline(65536)
            if not more or more.endswith(b"\n"):
                break
        return _TOO_LARGE
    return chunk  # EOF 前没有换行的最后一行


class _TooLarge:
    pass


_TOO_LARGE = _TooLarge()


def serve(server: McpServer) -> int:
    stdin = sys.stdin.buffer
    stdout = sys.stdout.buffer
    while True:
        frame = _read_frame(stdin, MAX_LINE_BYTES)
        if frame is None:
            return 0
        if isinstance(frame, _TooLarge):
            response = _rpc_error(None, -32600, "Invalid Request")
        else:
            response = server.handle_raw(frame)
        if response is None:
            continue
        line = json.dumps(response, ensure_ascii=True, separators=(",", ":"))
        stdout.write(line.encode("ascii") + b"\n")
        stdout.flush()


def _parse_kinds(value: str) -> frozenset[str]:
    if not isinstance(value, str):
        raise CliError("--kinds 必须是逗号分隔的 voice、diary、memory、task")
    parts = [part.strip() for part in value.split(",") if part.strip()]
    if not parts or any(part not in KINDS for part in parts):
        raise CliError("--kinds 必须是 voice、diary、memory、task 的非空子集，逗号分隔")
    return frozenset(parts)


def _check_audit_path(audit: str, dataset: Path) -> None:
    try:
        audit_abs = os.path.normcase(os.path.abspath(audit))
        dataset_abs = os.path.normcase(os.path.abspath(str(dataset)))
    except (OSError, ValueError) as exc:
        raise CliError("--audit 路径无效") from exc
    if audit_abs == dataset_abs:
        raise CliError("--audit 不能与 --dataset 指向同一个文件")
    if os.path.isdir(audit):
        raise CliError("--audit 不能是目录")
    if os.path.exists(audit):
        try:
            if os.path.samefile(audit, str(dataset)):
                raise CliError("--audit 不能与 --dataset 指向同一个文件")
        except OSError:
            pass
    parent = os.path.dirname(audit_abs) or "."
    if not os.path.isdir(parent):
        raise CliError("--audit 所在目录不存在")
    try:
        with open(audit, "a", encoding="ascii", newline="\n"):
            pass
    except OSError as exc:
        raise CliError(f"无法写入 --audit 文件: {exc.strerror or type(exc).__name__}") from exc


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mcp_archive.py",
        description="只读、离线、虚构档案的 stdio MCP 服务端；stdout 只输出协议消息。",
    )
    parser.add_argument("--dataset", required=True, help="唯一的虚构档案 JSON 快照文件")
    parser.add_argument("--owner", required=True, help="当前 MCP 客户端代表的设备/用户归属")
    parser.add_argument("--audit", help="可选：追加写入的 JSONL 审计文件")
    parser.add_argument("--model", help="可选：本地 BGE ONNX 模型目录；未指定时尝试 SECRETARY_HYBRID_TEST_MODEL")
    parser.add_argument(
        "--kinds",
        default=",".join(sorted(KINDS)),
        help="可选：当前主体获准检索的种类，逗号分隔；默认全部四类",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    archive: Archive | None = None
    try:
        owner = args.owner.strip()
        if not _valid_owner(owner):
            raise CliError(f"--owner 必须是 1 至 {MAX_OWNER_CHARS} 个可打印字符且无首尾空白")
        allowed_kinds = _parse_kinds(args.kinds)
        dataset = Path(args.dataset)
        if not dataset.is_file():
            raise CliError(f"--dataset 必须是存在的 JSON 文件: {dataset}")

        encoder = None
        model_dir = args.model if args.model is not None else os.environ.get("SECRETARY_HYBRID_TEST_MODEL") or None
        if model_dir:
            try:
                encoder = LocalEncoder(model_dir)
            except Exception as exc:
                if args.model is not None:
                    raise CliError(f"无法加载 --model 指定的本地模型: {type(exc).__name__}") from exc
                # 环境变量只是实验便利开关；不可用时明确退回词项检索，服务仍可只读运行。
                print(
                    f"{SERVER_NAME}: SECRETARY_HYBRID_TEST_MODEL 不可用 ({type(exc).__name__})，改用词项检索",
                    file=sys.stderr,
                )

        archive = Archive(dataset, owner, allowed_kinds, encoder)
        if args.audit:
            _check_audit_path(args.audit, dataset)
        server = McpServer(archive, args.audit)
        return serve(server)
    except (CliError, SnapshotError) as exc:
        print(f"{SERVER_NAME}: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    finally:
        if archive is not None:
            archive.close()


if __name__ == "__main__":
    raise SystemExit(main())
