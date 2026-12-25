"""S11 partial: export the paired owner's real archive for the read-only MCP.

``archive_mcp_bridge.export_dataset(lab, owner, path, days=7)`` reads the same
records as ``ArchiveBridge`` (DayBook voice entries and diary summaries,
attributed MemoryStore items, attributed Planner reminders) and writes the
``secretary-mcp-archive/1`` JSON dataset consumed by ``mcp_archive.py``.  The
export contains only that owner's records; it is written to a caller-chosen
private file (never into the repository by default) and must be treated as
sensitive.

This is a bridge, not a new trust boundary: ``mcp_archive.py`` still checks
the source snapshot and SHA-256 on every read, owner isolation stays by
``--owner`` and source checks, and there are still no write/send/delete tools.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

from archive_bridge import ArchiveBridge

DATASET_FORMAT = "secretary-mcp-archive/1"


def _source_id(record_id):
    return "src-" + record_id


def _source_digest(source):
    payload = {
        "id": source["id"],
        "owner": source["owner"],
        "kind": source["kind"],
        "at": source["at"],
        "revision": source["revision"],
        "text": source["text"],
    }
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def export_dataset(lab, owner, path, *, days=7, now=None, max_records=5000):
    """Write the paired owner's archive as an MCP dataset JSON file.

    Returns ``{"path", "records", "sources", "owner", "truncated"}``.  Records
    over 4000 chars are truncated consistently in record and source so the
    fingerprint stays valid; the source text keeps up to 8000 chars.
    """
    if not owner:
        raise ValueError("Missing owner")
    if now is None:
        import datetime as dt

        now = dt.datetime.now().replace(microsecond=0)
    bridge = ArchiveBridge(lab, owner, days=days)
    records = bridge._load(now)
    out_records = []
    out_sources = []
    truncated = 0
    for r in list(records.values())[:max_records]:
        text = r.text
        if len(text) > 4000:
            text = text[:4000]
            truncated += 1
        rec = {
            "id": r.id,
            "owner": r.owner,
            "kind": r.kind,
            "at": r.at.isoformat(timespec="seconds"),
            "text": text,
            "state": r.state,
            "revision": r.revision,
            "source": _source_id(r.id),
        }
        if r.series:
            rec["series"] = r.series
        if r.tags:
            rec["tags"] = r.tags
        if r.due is not None:
            rec["due"] = r.due.isoformat(timespec="seconds")
        src = {
            "id": _source_id(r.id),
            "owner": r.owner,
            "kind": r.kind,
            "at": r.at.isoformat(timespec="seconds"),
            "revision": r.revision,
            "text": text,
            "sha256": "",
        }
        src["sha256"] = _source_digest(src)
        out_records.append(rec)
        out_sources.append(src)
    data = {
        "format": DATASET_FORMAT,
        "description": "Exported read-only archive snapshot for the paired owner; treat as sensitive.",
        "records": out_records,
        "sources": out_sources,
    }
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    os.replace(tmp, path)
    return {
        "path": str(path),
        "records": len(out_records),
        "sources": len(out_sources),
        "owner": owner,
        "truncated": truncated,
    }

def _cli(argv=None):
    """Operator CLI: export the paired owner's archive to a private MCP dataset.

    Explicit opt-in; writes a **plaintext** dataset to a caller-chosen private
    path (outside the repository).  Prints counts only.
    """
    import argparse
    import datetime as dt
    from types import SimpleNamespace

    from day_book import DayBook
    from memory_store import MemoryStore
    from planner import Planner
    from archive_bridge import ArchiveBridge  # noqa: F401  (ensures imports work)

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive-dir", type=Path, required=True, help="private Audio dir (DayBook)")
    parser.add_argument("--phone-file", type=Path, required=True, help="paired phone.pub (owner hash)")
    parser.add_argument("--memory-dir", type=Path)
    parser.add_argument("--plan-dir", type=Path, help="dir holding plan.d80 (optional)")
    parser.add_argument("--out", type=Path, required=True, help="private output dataset path (plaintext)")
    parser.add_argument("--days", type=int, default=7)
    args = parser.parse_args(argv)
    try:
        owner = hashlib.sha256(args.phone_file.read_bytes()).hexdigest()[:24]
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:160])
        return 2
    agent = None
    if args.plan_dir is not None:
        plan = Planner(args.plan_dir)
        # ArchiveBridge reads reminders through lab.agent.plan + lab.agent.lock.
        import threading
        agent = SimpleNamespace(plan=plan, lock=threading.Lock())
    lab = SimpleNamespace(
        day=DayBook(args.archive_dir, args.phone_file),
        phone=SimpleNamespace(file=args.phone_file),
        memory=MemoryStore(args.memory_dir) if args.memory_dir else None,
        agent=agent,
    )
    try:
        info = export_dataset(lab, owner, args.out, days=max(1, min(180, args.days)))
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:200])
        return 1
    print(f"已导出 {info['records']} 条记录 / {info['sources']} 个来源（截断 {info['truncated']} 条）→ {info['path']}")
    print("提醒：这是明文快照，仅保存在这台电脑的私有目录；--owner 是启动参数而非认证。")
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
