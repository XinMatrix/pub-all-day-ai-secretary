"""Derived five-level archive. The caller supplies a fresh, owner-scoped snapshot."""
from collections import defaultdict
import hashlib
import json
import unicodedata


def key(value):
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True).encode()
    return hashlib.sha256(raw).hexdigest()[:24]


def fold(text):
    return unicodedata.normalize("NFKC", text).casefold()


def excerpt(text, query, limit=126):
    # Preserve the source spelling and keep the actual match in long pages.
    pos = max(0, fold(text).find(fold(query)) - 24) if query else 0
    if pos and len(fold(text)) != len(text):
        target = pos
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi) // 2
            if len(fold(text[:mid])) < target:
                lo = mid + 1
            else:
                hi = mid
        pos = lo
    return ("…" if pos else "") + text[pos:pos+limit] + ("…" if len(text) > pos+limit else "")


class Archive:
    def __init__(self, records, saved, suppressed, clean):
        self.clean = clean
        self.rows = {k: r for k, r in records.items() if k not in suppressed and not r.get("uncertain")}
        self.saved = saved
        self.entries = saved["entries"] = {
            k: item for k, item in saved.get("entries", {}).items()
            if k in self.rows and item["version"] == key(self.rows[k])}
        self.links = {}
        self.nodes = {"": ()}
        self.members = defaultdict(dict)
        self.children = defaultdict(dict)
        for uid, row in self.rows.items():
            # Unfiled evidence remains searchable and browsable without model calls.
            item = self.entries.get(uid)
            paths = item["paths"] if item else [["待整理", row["source"].split(" ")[0], row["source"]]]
            self.links[uid] = []
            for path in paths:
                parent = ""
                for level in range(1, 4):
                    prefix = tuple(path[:level])
                    node = key(prefix)
                    self.nodes[node] = prefix
                    self.children[parent][node] = None
                    self.members[node][uid] = None
                    parent = node
                self.links[uid].append(parent)

    def overview(self, node):
        members = self.members[node]
        sample = next(reversed(members))
        row = self.rows[sample]
        start = self.entries.get(sample, {}).get("start", 0)
        return dict(id=node, name=self.nodes[node][-1], count=len(members),
                    topics=[self.nodes[k][-1] for k in list(self.children[node])[:4]],
                    example=row["text"][start:start+68])

    def hints(self, visible, changed, routine):
        # Reserve slots for older, previously skipped material even under constant writes.
        pending = [k for k in self.rows if k not in self.entries]
        fresh = [k for k in reversed(pending) if changed is None or k in changed]
        batch = 4 if routine else 8
        order = list(self.rows)
        pool = pending or order
        start = self.saved.get("cursor", 0) % max(1, len(pool))
        picks = list(dict.fromkeys(fresh[:batch//2] + pool[start:] + pool[:start]))[:batch]
        self.saved["cursor"] = start + max(1, batch//2)
        # A long import must not indefinitely defer reconsidering old labels.
        if not routine and pending and self.entries:
            filed = list(self.entries)
            review = self.saved.get("review", 0) % len(filed)
            picks = picks[:batch-1] + [filed[review]]
            self.saved["review"] = review + 1
        self.offered = {}
        for uid in picks:
            row = self.rows[uid]
            self.offered[uid] = dict(previous=self.entries.get(uid, {}).get("paths", []))
            if uid not in visible:
                self.offered[uid].update(source=row["source"], text=row["text"][:480])
        self.visible = visible
        branches = [node for node, path in self.nodes.items() if path and path[0] != "待整理"]
        # Prefer paths linked to the current discussion, then rotate the remainder.
        focus = {node for uid in visible for node in self.links.get(uid, ())}
        offset = self.saved.get("branch_cursor", 0) % max(1, len(branches))
        branches = branches[offset:] + branches[:offset]
        limit = 18 if routine else 54
        self.saved["branch_cursor"] = offset + limit//2
        choices = list(dict.fromkeys([k for k in branches if k in focus][:limit//2] + branches))
        return dict(total=len(order), pending=len(pending), to_file=self.offered,
                    branches={n: [self.nodes[n], len(self.members[n])] for n in choices[:limit]})

    def apply(self, proposals):
        # Replace a membership set atomically, only for material the model actually saw.
        # The current retrieval keeps the pre-analysis graph until the next snapshot.
        if not isinstance(proposals, list):
            return
        updates = {}
        invalid = set()
        for item in proposals:
            if not isinstance(item, dict):
                continue
            uid, quote = item.get("id"), item.get("quote")
            if not isinstance(uid, str) or uid not in self.offered:
                continue
            text = self.offered[uid].get("text") or self.visible[uid]["text"]
            paths = [[item.get(k) for k in ("area", "topic", "event")]]
            if item.get("also_area") or item.get("also_topic"):
                paths.append([item.get("also_area"), item.get("also_topic"), item.get("event")])
            if (not self.clean(quote) or quote not in text or any(p[0] == "待整理" for p in paths)
                    or not all(self.clean(s) and len(s) <= 48 and s == " ".join(s.split())
                               for path in paths for s in path)):
                invalid.add(uid)
                continue
            entry = updates.setdefault(uid, dict(version=key(self.rows[uid]), start=text.index(quote), paths=[]))
            for path in paths:
                if path not in entry["paths"]:
                    entry["paths"].append(path)
        self.entries.update({k: v for k, v in updates.items() if k not in invalid and len(v["paths"]) <= 4})

    def matches(self, query):
        term = fold(query.strip())
        if not term or len(query) > 120 or not self.clean(query):
            return
        indirect = []
        for uid in reversed(self.rows):
            row = self.rows[uid]
            if term in fold(row["text"]):
                yield uid
            elif term in fold(row["source"]) or any(
                    term in fold(" ".join(self.nodes[n])) for n in self.links[uid]):
                indirect.append(uid)
        yield from indirect

    def retrieve(self, lookup, visible):
        """Interleave keyword and branch hits, then follow shared leaves by one hop."""
        if not isinstance(lookup, dict):
            return []
        def strings(name):
            values = lookup.get(name)
            return [v for v in values[:6] if isinstance(v, str) and v.strip()] if isinstance(values, list) else []
        streams = [self.matches(q) for q in strings("queries")]
        branches = [k for k in strings("branches") if k in self.members]
        streams.extend(iter(reversed(self.members[k])) for k in branches)
        hits, bridges = {}, {}
        for _ in range(6):
            for stream in streams:
                for uid in stream:
                    for n in self.links[uid]:
                        # The same event may join two topics. Read other events in
                        # the linked topic, without treating co-membership as proof.
                        if uid in self.entries:
                            topic = key(self.nodes[n][:2])
                            if topic not in branches:
                                bridges[topic] = None
                    if uid not in visible and uid not in hits:
                        hits[uid] = None
                        break
        result = list(hits)[:12]
        linked = [iter(reversed(self.members[n])) for n in bridges]
        for _ in range(3):
            for stream in linked:
                for uid in stream:
                    if uid not in visible and uid not in hits and uid not in result:
                        result.append(uid)
                        break
                if len(result) >= 16:
                    return result
        return result

    def page(self, req):
        node, query, offset = req.get("node", ""), req.get("query", ""), req.get("offset", 0)
        if (not isinstance(node, str) or node not in self.nodes or type(offset) is not int or offset < 0
                or not isinstance(query, str) or len(query) > 120 or query and not self.clean(query)):
            raise ValueError("Invalid archive selection")
        path = self.nodes[node]
        if "leaf" in req:
            leaf = req["leaf"]
            if not isinstance(leaf, str) or leaf not in self.rows or node or query:
                raise ValueError("Stale source")
            row = self.rows[leaf]
            return dict(source=row["source"], text=row["text"][offset:offset+2000], count=len(row["text"]))
        if query:
            if node:
                raise ValueError("Search is global")
            items = list(self.matches(query))
        elif len(path) == 3:
            items = list(reversed(self.members[node]))
        else:
            items = list(self.children[node])
        result = dict(total=len(self.rows), filed=len(self.entries), count=len(items),
                      path=path, parent=key(path[:-1]) if len(path) > 1 else "", items=[])
        for k in items[offset:offset+12]:
            if not query and len(path) < 3:
                result["items"].append(self.overview(k))
            else:
                row = self.rows[k]
                result["items"].append(dict(id=k, source=row["source"], text=excerpt(row["text"], query, 260),
                    links=[dict(id=n, path=self.nodes[n]) for n in self.links[k]]))
        return result
