"""S15 foundation: read-only maintenance summary for the local monitor page.

Combines what the maintenance page may show without exposing private text:
archive counters (encrypted files only), per-owner persistent index stats,
recent audit summary, and tool version/status.

``summary(lab, index_dir=None, audit=None)`` returns plain JSON-serialisable
counts; it never returns page/record content, user questions or draft bodies.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path


def _dir_stats(path, suffix):
    path = Path(path) if path else None
    if not path or not path.is_dir():
        return {"exists": False, "files": 0, "bytes": 0}
    files = [p for p in path.rglob("*") if p.is_file() and (not suffix or p.name.endswith(suffix))]
    return {"exists": True, "files": len(files), "bytes": sum(p.stat().st_size for p in files)}


def _single_file(path):
    if not path:
        return {"exists": False, "files": 0, "bytes": 0}
    path = Path(path)
    if not path.is_file():
        return {"exists": False, "files": 0, "bytes": 0}
    return {"exists": True, "files": 1, "bytes": path.stat().st_size}


def audit_summary(path):
    """Count audit lines by outcome; never return raw entries."""
    if not path:
        return {"enabled": False}
    path = Path(path)
    if not path.is_file():
        return {"enabled": True, "exists": False, "lines": 0, "outcomes": {}}
    outcomes = {}
    lines = 0
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            lines += 1
            try:
                item = json.loads(line)
            except ValueError:
                outcomes["invalid"] = outcomes.get("invalid", 0) + 1
                continue
            key = str(item.get("outcome", "unknown"))
            outcomes[key] = outcomes.get(key, 0) + 1
    except OSError:
        return {"enabled": True, "exists": False, "lines": 0, "outcomes": {}}
    return {"enabled": True, "exists": True, "lines": lines, "outcomes": outcomes}


_AUDIT_FIELDS = ("ts", "action", "outcome", "ticket", "reason", "chars", "body_chars")


def recent_audit(path, limit=10):
    """Last ``limit`` tool-audit records, whitelisted metadata only (no text).

    Used by the maintenance page so the ticket hash shown on the phone can be
    compared with the computer's ``tools.jsonl``.  Unknown keys are dropped.
    """
    if not path:
        return []
    path = Path(path)
    if not path.is_file():
        return []
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            row = {}
            for key in _AUDIT_FIELDS:
                if key in item and isinstance(item[key], (str, int)):
                    row[key] = item[key]
            if row:
                rows.append(row)
    except OSError:
        return []
    return rows[-max(0, min(50, int(limit))):]


def _audit_chain(path):
    """Tamper-evident chain check for the tool audit file (counts only)."""
    if not path:
        return {"enabled": False, "ok": True, "lines": 0, "chained": 0, "legacy": 0}
    try:
        from action_audit import verify_chain
        report = verify_chain(path)
    except Exception:
        return {"enabled": True, "ok": False, "lines": 0, "chained": 0, "legacy": 0, "reason": "unreadable"}
    return {"enabled": True, **report}


def index_summary(index_dir):
    """Per-file owner prefix / size / counts, no text."""
    if not index_dir:
        return {"enabled": False, "files": []}
    path = Path(index_dir)
    if not path.is_dir():
        return {"enabled": True, "files": []}
    from contextlib import closing
    import sqlite3

    files = []
    for f in sorted(path.glob("archive-*.sqlite3")):
        row = {"name": f.name, "bytes": f.stat().st_size, "records": 0, "kinds": {}}
        try:
            db = sqlite3.connect(f"file:{f}?mode=ro", uri=True, timeout=1)
            with closing(db):
                counts = {k: n for k, n in db.execute(
                    "SELECT kind, COUNT(*) FROM catalog WHERE revoked=0 AND state!='deleted' GROUP BY kind")}
                row["records"] = sum(counts.values())
                row["kinds"] = counts
        except Exception:
            row["error"] = "unreadable"
        files.append(row)
    return {"enabled": True, "files": files}


def document_summary(document_dir, owner):
    """Counts of extracted document pages for the current owner (no text)."""
    if not document_dir or not owner:
        return {"enabled": False, "files": 0, "pages": 0}
    root = Path(document_dir) / owner
    if not root.is_dir():
        return {"enabled": True, "files": 0, "pages": 0}
    files = 0
    pages = 0
    try:
        from document_source import load_documents

        _catalog, stats = load_documents(document_dir, owner)
        files, pages = stats["files"], stats["pages"]
    except Exception:
        return {"enabled": True, "files": 0, "pages": 0, "error": "unreadable"}
    return {"enabled": True, "files": files, "pages": pages}


def snapshot_summary(snapshot_dir):
    """Counts/dates of local encrypted snapshots from their plaintext headers."""
    if not snapshot_dir:
        return {"enabled": False, "count": 0, "latest": ""}
    try:
        from snapshot_service import snapshot_status
        status = snapshot_status(snapshot_dir)
    except Exception:
        return {"enabled": True, "count": 0, "latest": "", "error": "unreadable"}
    return {"enabled": bool(status.get("enabled")), "count": status.get("count", 0),
            "latest": status.get("latest", "")}


def mcp_export_summary(export_dir):
    """Counts for the maintenance-page MCP dataset export (no record text)."""
    if not export_dir:
        return {"enabled": False, "exists": False, "records": 0, "sources": 0, "bytes": 0}
    path = Path(export_dir) / "dataset.json"
    if not path.is_file():
        return {"enabled": True, "exists": False, "records": 0, "sources": 0, "bytes": 0}
    records = sources = 0
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        records = len(data.get("records", [])) if isinstance(data, dict) else 0
        sources = len(data.get("sources", [])) if isinstance(data, dict) else 0
    except (OSError, ValueError):
        return {"enabled": True, "exists": True, "records": 0, "sources": 0, "bytes": 0, "error": "unreadable"}
    return {"enabled": True, "exists": True, "records": records, "sources": sources,
            "bytes": path.stat().st_size}


def portable_summary(portable_dir):
    """Counts of password-protected portable snapshot files (no decryption)."""
    if not portable_dir:
        return {"enabled": False, "count": 0, "latest": "", "bytes": 0}
    try:
        from portable_service import portable_status
        return portable_status(portable_dir)
    except Exception:
        return {"enabled": True, "count": 0, "latest": "", "bytes": 0, "error": "unreadable"}


def restore_summary(restore_dir):
    """Counts of snapshot restores in the private restore directory (no text)."""
    if not restore_dir:
        return {"enabled": False, "count": 0, "latest": ""}
    root = Path(restore_dir)
    if not root.is_dir():
        return {"enabled": True, "count": 0, "latest": ""}
    dirs = sorted(p.name for p in root.iterdir() if p.is_dir() and p.name.startswith("restored-"))
    return {"enabled": True, "count": len(dirs), "latest": dirs[-1] if dirs else ""}


def mcp_audit_summary(path):
    """Counts of the read-only MCP server's tool-call audit (no query text)."""
    if not path:
        return {"enabled": False, "exists": False, "lines": 0, "ok": 0, "failed": 0, "tools": {}}
    path = Path(path)
    if not path.is_file():
        return {"enabled": True, "exists": False, "lines": 0, "ok": 0, "failed": 0, "tools": {}}
    lines = ok = failed = 0
    tools = {}
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            lines += 1
            try:
                item = json.loads(line)
            except ValueError:
                failed += 1
                continue
            tool = str(item.get("tool", "unknown"))[:40]
            tools[tool] = tools.get(tool, 0) + 1
            if item.get("ok"):
                ok += 1
            else:
                failed += 1
    except OSError:
        return {"enabled": True, "exists": False, "lines": 0, "ok": 0, "failed": 0, "tools": {}}
    return {"enabled": True, "exists": True, "lines": lines, "ok": ok, "failed": failed, "tools": tools}


def recent_mcp_audit(path, limit=10):
    """Last ``limit`` MCP tool calls, whitelisted metadata only (no params)."""
    if not path:
        return []
    path = Path(path)
    if not path.is_file():
        return []
    rows = []
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if not isinstance(item, dict):
                continue
            row = {"ts": str(item.get("ts", ""))[:40], "tool": str(item.get("tool", ""))[:40],
                   "ok": bool(item.get("ok")), "resultCount": int(item.get("resultCount") or 0),
                   "reason": str(item.get("reason", ""))[:80]}
            rows.append(row)
    except (OSError, TypeError, ValueError):
        return []
    return rows[-max(0, min(50, int(limit))):]


def summary(lab, *, index_dir=None, audit=None, memory_audit=None, document_dir=None, owner=None, snapshot_dir=None, mcp_export_dir=None, portable_dir=None, restore_dir=None, mcp_audit=None, now=None, deep=False):
    archive = getattr(lab, "archive", None)
    memory = getattr(lab, "memory", None)
    day_dir = Path(archive.path) / "Daily" if archive else None
    report = {
        "at": (now or dt.datetime.now()).isoformat(timespec="seconds"),
        "archive_daily": _dir_stats(day_dir, ".txt"),
        "memory_db": _single_file(memory.db if memory else None),
        "index": index_summary(index_dir),
        "audit": audit_summary(audit),
        "audit_recent": recent_audit(audit),
        "audit_chain": _audit_chain(audit),
        "memory_audit": audit_summary(memory_audit),
        "documents": document_summary(document_dir, owner),
        "nightly": getattr(lab, "nightly", {}),
        "snapshots": snapshot_summary(snapshot_dir),
        "mcp_export": mcp_export_summary(mcp_export_dir),
        "portable": portable_summary(portable_dir),
        "restores": restore_summary(restore_dir),
        "mcp_audit": mcp_audit_summary(mcp_audit),
        "mcp_recent": recent_mcp_audit(mcp_audit),
    }
    # A full recursive scan of the archive root is opt-in: /state is polled
    # every few seconds and the root may hold many recordings.
    report["archive_files"] = (
        _dir_stats(Path(archive.path) if archive else None, None) if deep else {"skipped": True}
    )
    return report
