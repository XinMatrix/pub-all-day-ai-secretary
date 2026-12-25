"""S4 wiring: guarded application of late AI annotations to the DayBook.

``DayBook.annotate`` trusts whoever calls it.  In the product the annotation
comes from a background model that may be late, may be for another clip, or
may return a title that is not in the raw text.  ``apply_annotations`` adds a
write-path guard on top of the read-only checker in ``daybook_consistency``:

* an annotation whose title is not a substring of the row's original text is
  rejected (``title_not_in_raw``) and nothing is written;
* a late AI *plan* (安排/待定/待确认) for a topic that already has a later
  human-recorded plan/cancel row is rejected (``late_plan``) — the later human
  arrangement stays current;
* unknown/annotated/deleted rows are skipped; the rest are applied through
  ``DayBook.annotate`` one by one.

The return value is counts/reasons only (no record text), so it is safe to
show on the maintenance page.
"""

from __future__ import annotations

import datetime as dt

PLAN_KINDS = ("安排", "待定", "待确认")
VALID_KINDS = ("安排", "待定", "待确认", "取消", "日常", "提问", "承诺")


def _raw_text(day, date, rows, row):
    path = day.path(date)
    try:
        return day.original(path, day.directory(path)[1], row)
    except Exception:
        return None


def apply_annotations(day, date, annotations, now=None, *, write=True):
    """Apply candidate annotations with S4 guards.  Returns counts only.

    ``annotations`` is an iterable of dicts
    ``{"uid": str, "kind": str, "title": str, "tags": str|list}``.
    """
    now = now or dt.datetime.now()
    report = {"candidates": 0, "applied": 0, "rejected": 0, "skipped": 0, "late_plan": 0,
              "title_not_in_raw": 0, "invalid": 0}
    with day.lock:
        path = day.path(date)
        if not path.exists():
            report["skipped"] += 1
            return report
        rows, start = day.directory(path)
        by_uid = {r.uid: (i, r) for i, r in enumerate(rows)}
        for item in annotations or []:
            report["candidates"] += 1
            if not isinstance(item, dict):
                report["invalid"] += 1
                continue
            uid = item.get("uid")
            kind = item.get("kind")
            title = item.get("title")
            tags = item.get("tags", "")
            if not isinstance(uid, str) or kind not in VALID_KINDS or not isinstance(title, str) or not title.strip():
                report["invalid"] += 1
                continue
            if isinstance(tags, (list, tuple)):
                tags = " ".join(str(t) for t in tags)
            if not isinstance(tags, str):
                report["invalid"] += 1
                continue
            entry = by_uid.get(uid)
            if entry is None:
                report["skipped"] += 1
                continue
            index, row = entry
            # Only a still-unannotated "听到" row can receive an AI annotation
            # (same rule as DayBook.annotate).
            if row.source != "听到":
                report["skipped"] += 1
                continue
            raw = _raw_text(day, date, rows, row)
            if raw is None:
                report["skipped"] += 1
                continue
            raw_text = raw if isinstance(raw, str) else str(raw)
            # 1) AI title must be grounded in the original text.
            if title.strip() not in raw_text:
                report["rejected"] += 1
                report["title_not_in_raw"] += 1
                continue
            # 2) A late AI plan must not override a later human arrangement for
            #    the same topic (human-recorded rows are source "对话"/"听到").
            if kind in PLAN_KINDS:
                topic = row.topic if row.kind != "日常" else ("承诺" if kind == "待确认" else "其他")
                # annotate() may change the topic for plan kinds; compute the
                # candidate's new topic the same way.
                if row.kind == "日常" and row.title != "未提取":
                    topic = "承诺" if kind == "待确认" else "其他"
                conflict = False
                for later in rows[index + 1:]:
                    if later.source == "AI":
                        continue
                    if later.topic == topic and later.kind in (*PLAN_KINDS, "取消"):
                        conflict = True
                        break
                if conflict:
                    report["rejected"] += 1
                    report["late_plan"] += 1
                    continue
            if write:
                try:
                    day.annotate(date, uid, (kind, title, tags))
                except Exception:
                    report["invalid"] += 1
                    continue
            report["applied"] += 1
    return report

def main(argv=None):
    """Explicit operator CLI: apply guarded AI annotations from a JSON file.

    Dry-run by default (counts what would be applied/rejected); add --apply
    to write.  The annotations file is a JSON list of
    ``{"uid","kind","title","tags"}``.  Never prints raw record text.
    """
    import argparse
    import json
    from pathlib import Path

    from day_book import DayBook

    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--archive-dir", type=Path, required=True, help="private Audio dir (holds Daily/)")
    parser.add_argument("--phone-file", type=Path, required=True, help="paired phone.pub (owner hash)")
    parser.add_argument("--date", required=True, help="YYYY-MM-DD")
    parser.add_argument("--annotations", type=Path, required=True, help="JSON list of candidates")
    parser.add_argument("--apply", action="store_true", help="actually write (default: dry-run report)")
    args = parser.parse_args(argv)
    try:
        date = dt.date.fromisoformat(args.date)
        candidates = json.loads(args.annotations.read_text(encoding="utf-8-sig"))
        if not isinstance(candidates, list):
            raise ValueError("annotations must be a JSON list")
    except Exception as exc:  # noqa: BLE001
        print("失败:", type(exc).__name__, str(exc)[:160])
        return 2
    day = DayBook(args.archive_dir, args.phone_file)
    if not args.apply:
        report = apply_annotations(day, date, candidates, write=False)
        print("预览（未写入；加 --apply 才应用）：可应用 %(applied)d / 候选 %(candidates)d，拒绝 %(rejected)d（标题不在原文 %(title_not_in_raw)d，晚到计划 %(late_plan)d），跳过 %(skipped)d，非法 %(invalid)d" % report)
        return 0
    report = apply_annotations(day, date, candidates)
    print("已应用 %(applied)d / 候选 %(candidates)d，拒绝 %(rejected)d（标题不在原文 %(title_not_in_raw)d，晚到计划 %(late_plan)d），跳过 %(skipped)d，非法 %(invalid)d" % report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
