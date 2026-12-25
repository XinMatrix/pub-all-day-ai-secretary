"""S6 CLI: explicit local memory listing, correction, forgetting and retention.

The phone page (0.38) covers PC memory list/correct/forget for the paired
device.  This CLI is the PC-side equivalent for the operator (owner) and adds
retention, which the phone page does not expose:

    python memory_cli.py --memory-dir <private Memory dir> --owner <owner> list [--limit N]
    python memory_cli.py ... retention --days 30 [--source voice ...] [--apply]
    python memory_cli.py ... forget <id> [--apply]
    python memory_cli.py ... correct <id> <new text>

* ``retention``/``forget`` are **dry-run by default**: they print how many
  records would be affected and only change anything with ``--apply``.
* Every applied change appends a line to ``--audit`` (id hash/action/time only,
  never text) when given.
* The owner is always required; other owners' records are never touched.
* Output never prints memory text except ``list`` (explicit operator request),
  and even then truncated.

Nothing here calls a model or the network.  Data is read/written only through
``MemoryStore`` (encrypted at rest by the OS protection layer it uses).
"""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from memory_governance import audit, correct, forget, retention
from memory_store import MemoryStore


def _now():
    return dt.datetime.now().replace(microsecond=0)


def _items(store, owner, limit):
    return store.scoped(owner, limit)


def cmd_list(store, owner, limit, show_text):
    items = _items(store, owner, limit)
    print(f"当前 owner 的记忆 {len(items)} 条（最多 {limit}）")
    for item in items:
        when = dt.datetime.fromtimestamp(item["confirmed"] / 1000).strftime("%Y-%m-%d %H:%M")
        text = item["text"].replace("\n", " ")
        if not show_text:
            text = text[:20] + ("…" if len(text) > 20 else "")
        print(f"  {item['id']}  v{item['revision']}  {item['source']:<8} {when}  {text}")
    return 0


def cmd_retention(store, owner, days, sources, apply, audit_path):
    # Count candidates first (dry run uses the same predicate as retention).
    now = _now()
    cutoff = int(now.timestamp() * 1000) - days * 24 * 60 * 60 * 1000
    items = _items(store, owner, 100000)
    candidates = [
        it for it in items
        if it["confirmed"] < cutoff and (not sources or it["source"] in sources)
    ]
    print(f"保留期 {days} 天，来源 {list(sources) if sources else '全部'}：将影响 {len(candidates)} 条")
    if not apply:
        print("（预览；加 --apply 才会执行遗忘）")
        return 0
    forgotten = retention(store, keep_days=days, sources=tuple(sources) if sources else None, owner=owner, now=now)
    for item_id in forgotten:
        if audit_path:
            audit(store, audit_path, "retention", item_id, owner=owner, now=now)
    print(f"已遗忘 {len(forgotten)} 条（墓碑保留；旧副本不会再被接受）")
    return 0


def cmd_forget(store, owner, item_id, apply, audit_path):
    # Check ownership without deleting: a foreign id must be refused.
    items = _items(store, owner, 100000)
    owned = next((it for it in items if it["id"] == item_id), None)
    if owned is None:
        print("没有找到属于当前 owner 的这条记忆。")
        return 1
    print(f"将遗忘 {item_id}（{owned['source']}，第 {owned['revision']} 版）")
    if not apply:
        print("（预览；加 --apply 才会执行）")
        return 0
    forget(store, item_id, owner=owner)
    if audit_path:
        audit(store, audit_path, "forget", item_id, owner=owner, now=_now())
    print("已遗忘（墓碑）。")
    return 0


def cmd_correct(store, owner, item_id, text, audit_path):
    try:
        new = correct(store, item_id, text, owner=owner, now=_now())
    except Exception as exc:  # noqa: BLE001
        print("更正失败:", type(exc).__name__, str(exc)[:120])
        return 1
    if audit_path:
        audit(store, audit_path, "correct", item_id, owner=owner, now=_now())
    print(f"已更正为第 {new['revision']} 版。")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--memory-dir", type=Path, required=True)
    parser.add_argument("--owner", required=True)
    parser.add_argument("--audit", type=Path)
    sub = parser.add_subparsers(dest="command", required=True)
    ls = sub.add_parser("list")
    ls.add_argument("--limit", type=int, default=20)
    ls.add_argument("--show-text", action="store_true")
    ret = sub.add_parser("retention")
    ret.add_argument("--days", type=int, required=True)
    ret.add_argument("--source", action="append", default=[])
    ret.add_argument("--apply", action="store_true")
    fg = sub.add_parser("forget")
    fg.add_argument("id")
    fg.add_argument("--apply", action="store_true")
    co = sub.add_parser("correct")
    co.add_argument("id")
    co.add_argument("text")
    args = parser.parse_args(argv)
    if not args.memory_dir.is_dir():
        print("记忆目录不存在:", args.memory_dir)
        return 2
    store = MemoryStore(args.memory_dir)
    if args.command == "list":
        return cmd_list(store, args.owner, max(1, min(500, args.limit)), args.show_text)
    if args.command == "retention":
        if args.days < 0:
            print("days 不能为负")
            return 2
        return cmd_retention(store, args.owner, args.days, args.source, args.apply, args.audit)
    if args.command == "forget":
        return cmd_forget(store, args.owner, args.id, args.apply, args.audit)
    if args.command == "correct":
        return cmd_correct(store, args.owner, args.id, args.text, args.audit)
    return 2


if __name__ == "__main__":
    sys.exit(main())
