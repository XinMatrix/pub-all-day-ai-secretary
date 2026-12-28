"""Convert caller-supplied snapshots only. No archive discovery or database access."""

import datetime as dt

from hybrid_memory import Record


def voice_record(date, entry, raw, revision=1):
    """Use a single DayBook directory entry and its verified timestamped source."""
    from day_book import MEALS

    if not entry.useful or entry.kind == "提问" or entry.title == "未提取":
        return None
    if entry.value:
        raw = entry.excerpt
    at = dt.datetime.combine(date, dt.time.fromisoformat(entry.stamp))
    state = {"安排": "confirmed", "待定": "tentative", "取消": "cancelled", "待确认": "tentative"}.get(
        entry.kind, "observed"
    )
    series = ""
    if entry.topic in MEALS.values():
        series = "meal/" + date.isoformat() + "/" + entry.topic
    return Record(
        "voice-" + entry.uid,
        "voice",
        at,
        raw,
        state,
        revision,
        series,
        " ".join((entry.topic, entry.title, entry.tags)),
    )


def diary_record(day, summary, revision):
    # A summary is derived and cannot substitute for a speech timestamp.
    return Record(
        "day-" + day.isoformat(), "diary", dt.datetime.combine(day, dt.time()), summary, "observed", revision
    )


def memory_record(item, zone):
    """Accept a validated, explicitly shared note. Never import phone snapshots."""
    if item["source"] not in ("manual", "voice", "memo", "text"):
        return None
    confirmed = dt.datetime.fromtimestamp(item["confirmed"] / 1000, zone).replace(tzinfo=None)
    return Record("memory-" + item["id"], "memory", confirmed, item["text"], "confirmed", item["revision"])


def task_record(row, captured, revision):
    if row.get("kind") != "task":
        return None
    status = (
        "done"
        if row.get("done") or row.get("closed_at")
        else ("tentative" if row.get("candidate") else "open")
    )
    due = dt.datetime.fromisoformat(row.get("later") or row["at"])
    return Record("task-" + row["id"], "task", captured, row["text"], status, revision, due=due)
