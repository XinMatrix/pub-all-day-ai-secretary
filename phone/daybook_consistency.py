"""S4: consistency checks for late AI annotations over the DayBook directory.

0.30 lets the background model annotate a directory entry after the fact
(``DayBook.annotate``).  A late answer for an older clip can arrive after a
newer plan or correction is already recorded.  This module is a pure,
read-only checker that reports mismatches; it never edits the DayBook.

Checks:

* ``stale_annotations(rows)``: AI-annotated rows whose title/tags no longer
  appear in the raw text of that row (e.g. the directory was rewritten or the
  model returned text from another clip).  The caller can ignore/re-annotate.
* ``late_plan_overwrite(rows)``: an AI ``安排/待定/待确认`` row whose offset is
  earlier than a later human-recorded row for the same topic (the later row
  must stay the current plan; the annotator must not promote the old one).
* ``overview_consistent(rows)``: whether the computed ``overview`` contains
  any AI-annotated ``日常`` title that is no longer in the current rows.
* ``check(rows, raw_by_uid=None)``: returns a small report dict.

Nothing here executes tools, calls models or modifies files.
"""

from __future__ import annotations

import datetime as dt

from day_book import current, describe, overview


def _raw(rows, uid, raw_by_uid):
    if raw_by_uid is None:
        return None
    return raw_by_uid.get(uid)


def stale_annotations(rows, raw_by_uid=None):
    """AI-annotated rows whose title is not a substring of their raw text."""
    out = []
    for row in rows:
        if row.source != "AI":
            continue
        raw = _raw(rows, row.uid, raw_by_uid)
        if raw is None:
            continue
        if row.title and row.title not in raw:
            out.append({"uid": row.uid, "kind": row.kind, "title": row.title, "reason": "title_not_in_raw"})
    return out


def late_plan_overwrite(rows):
    """An AI plan row that is older than a later human row of the same topic."""
    out = []
    for i, row in enumerate(rows):
        if row.source != "AI" or row.kind not in ("安排", "待定", "待确认"):
            continue
        for later in rows[i + 1 :]:
            if later.source == "AI":
                continue
            if later.topic == row.topic and later.kind in ("安排", "待定", "待确认", "取消"):
                out.append(
                    {
                        "uid": row.uid,
                        "topic": row.topic,
                        "title": row.title,
                        "later_uid": later.uid,
                        "later_kind": later.kind,
                        "reason": "older_ai_plan_after_later_human",
                    }
                )
                break
    return out


def overview_consistent(rows):
    """The overview only shows current plans plus the last AI daily titles."""
    text = overview(rows)
    bad = []
    for row in rows:
        if row.source == "AI" and row.kind == "日常" and row.title and row.title not in text:
            bad.append({"uid": row.uid, "title": row.title, "reason": "ai_daily_title_missing_from_overview"})
    return not bad, bad


def audit_daybook(day, now=None):
    """Run the checks on one day's DayBook rows and return counts only.

    Never returns titles or raw text.  A missing day file is a clean empty
    report (not an error).  ``day`` is a ``day_book.DayBook`` instance.
    """
    now = now or dt.datetime.now()
    with day.lock:
        path = day.path(now.date())
        if not path.exists():
            return {"available": False, "rows": 0, "stale": 0, "late_plan": 0, "overview_ok": True}
        try:
            rows, start = day.directory(path)
        except (OSError, ValueError):
            return {"available": False, "rows": 0, "stale": 0, "late_plan": 0, "overview_ok": True}
        raw = {}
        for row in rows:
            try:
                raw[row.uid] = day.original(path, start, row)
            except Exception:
                continue
    report = check(rows, raw, now)
    return {
        "available": True,
        "rows": len(rows),
        "stale": len(report["stale"]),
        "late_plan": len(report["late_plan"]),
        "overview_ok": bool(report["overview_ok"]),
        "ok": bool(report["ok"]),
    }


def check(rows, raw_by_uid=None, now=None):
    stale = stale_annotations(rows, raw_by_uid)
    late = late_plan_overwrite(rows)
    ok_overview, overview_issues = overview_consistent(rows)
    # A later human plan must be what current() returns for that topic.
    latest = {}
    for row in current(rows):
        if row.topic in ("早餐", "午餐", "晚餐", "日程"):
            latest[row.topic] = row.uid
    return {
        "ok": not stale and not late and ok_overview,
        "stale": stale,
        "late_plan": late,
        "overview_ok": ok_overview,
        "overview_issues": overview_issues,
        "current": latest,
        "at": (now or dt.datetime.now()).isoformat(timespec="seconds"),
    }
