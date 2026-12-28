"""Version-bound, owner-scoped hints for revisiting time-sensitive evidence."""
import datetime as dt

from memory_tree import key


def moment(raw):
    """Naive local time, inclusive start and exclusive end. Never guess a TTL."""
    if raw in (None, ""):
        return ""
    if not isinstance(raw, str):
        raise ValueError("Invalid local date")
    stamp = dt.datetime.fromisoformat(raw)
    if stamp.tzinfo or raw not in (stamp.isoformat(timespec="minutes"), stamp.date().isoformat()):
        raise ValueError("Expected local day or minute")
    return stamp.isoformat(timespec="minutes")


class Timeline:
    def __init__(self, tree, now):
        self.tree = tree
        self.now = now.isoformat(timespec="minutes")
        self.items = tree.saved["timeline"] = {
            k: v for k, v in tree.saved.get("timeline", {}).items()
            if all(uid in tree.rows and key(tree.rows[uid]) == version
                   for uid, version in v["basis"].items())}

    def sample(self, visible, changed, recalled, anchors, budget=4200, preferred=()):
        # Preserve complete records and show dated evidence chronologically.
        eligible = [k for k in visible if k in self.tree.rows]
        priority = [k for k in eligible if k in anchors or k in recalled]
        recent = [k for k in eligible if changed and k in changed]
        focus = set(priority + recent)
        order = [k for k in eligible if k in anchors] + list(preferred) + priority + recent[:4] + self.companions(focus) + eligible
        selected = {}
        for uid in order:
            if uid in selected or uid not in visible:
                continue
            row = visible[uid]
            size = len(row["source"]) + len(row["text"]) + len(uid)
            if size <= budget:
                selected[uid] = row
                budget -= size
        if changed is not None and not focus.intersection(selected):
            return {}
        return {k: selected[k] for k in sorted(selected, key=lambda k: self.tree.rows[k].get("recorded", ""))}

    def update(self, proposals, shown):
        """Use only complete, currently authorized originals. Ignore guesses about IDs."""
        if not isinstance(proposals, list):
            return False
        accepted = False
        for row in proposals:
            if not isinstance(row, dict):
                continue
            claim, reason, status = (row.get(k) for k in ("claim", "reason", "status"))
            ids = row.get("ids")
            if (not self.tree.clean(claim) or len(claim) > 80 or not self.tree.clean(reason)
                    or len(reason) > 200 or status not in ("confirmed", "limited", "ended", "unknown")
                    or not isinstance(ids, list) or not ids or not all(
                        isinstance(k, str) and k in shown and k in self.tree.rows for k in ids)):
                continue
            try:
                start, end = moment(row.get("start")), moment(row.get("end"))
            except ValueError:
                continue
            if start and end and start >= end:
                continue
            basis = {k: key(self.tree.rows[k]) for k in sorted(set(ids))}
            # Never silently replace a conflicting observation from a partial window.
            # Distinct scopes and namesakes keep independent evidence sets.
            prior = {k: v for k, v in self.items.items() if v["claim"] == claim and basis.keys() & v["basis"].keys()}
            if any(not old["basis"].keys() <= basis.keys() for old in prior.values()):
                continue
            for k in prior:
                del self.items[k]
            accepted = True
            self.items[key([claim, list(basis)])] = dict(claim=claim, reason=reason, status=status,
                start=start, end=end, basis=basis, assessed=self.now)
        return accepted

    def related(self, ids):
        for entry in self.items.values():
            if not entry["basis"].keys().isdisjoint(ids):
                yield entry

    def companions(self, ids):
        return list(dict.fromkeys(k for entry in self.related(ids) for k in entry["basis"] if k not in ids))

    def view(self, ids):
        hints = []
        for item in self.related(ids):
            start, end = item["start"], item["end"]
            status = item["status"]
            if end and end <= self.now:
                status = "expired"
            elif start and start > self.now:
                status = "future"
            hints.append(dict(claim=item["claim"], status=status, stated=item["status"], reason=item["reason"],
                              assessed=item["assessed"], ids=list(item["basis"]), start=start, end=end))
        return hints

    def deadline(self, timing, suggested):
        # Advice can become pointless before the resource itself expires.
        cutoff = moment(suggested)
        if cutoff and cutoff <= self.now:
            raise ValueError("The action window has closed")
        return min(filter(None, [cutoff, timing["boundary"]]), default="")

    def permits(self, timing, use, use_at):
        # A reservation can support planning, never proof of actual attendance.
        if use == "bounded":
            return True
        if use == "current":
            return not timing["restricted"]
        try:
            target = moment(use_at)
        except ValueError:
            return False
        return (use == "scheduled" and target >= self.now and all(
            h["stated"] == "confirmed" and h["start"] <= target and (not h["end"] or target < h["end"])
            for h in timing["hints"]))

    def check(self, cited, available):
        """The checker must see the competing versions before it can approve a claim."""
        items = self.view(cited)
        if not items:
            return None
        basis = set(k for item in items for k in item["ids"])
        boundary = min((item[field] for item in items for field in ("start", "end")
                        if item[field] > self.now), default="")
        return dict(hints=items, incomplete=not basis <= available,
                    restricted=any(item["status"] != "confirmed" for item in items),
                    boundary=boundary)
