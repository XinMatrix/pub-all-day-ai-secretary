"""Bounded document walk over one live, authorized memory snapshot."""
from collections import defaultdict
import heapq
import math

from hybrid_memory import words
from memory_tree import excerpt, fold


TRACE = """独立追溯眼前事项的来龙去脉。current 是眼前的原件，candidates 是来自各处的候选摘录，可能重复、缺漏或完全无关。
先分清人和物，再按实际发生时间找出起点、中间变化和最后能核实的状态。找会推翻旧说法、缩小适用范围或恢复资格的原件。
标题相近、同名、时间接近都不足以认定同一件事。留意转述、别人的事、回忆、计划和一次性例外。不要靠想象补上缺口。
只返回 {"chain":["按实际先后选取有关的候选编号，保留连接前后事物的中间环节"],"changes":["按实际先后列出能改变判断的关键编号，最后一个放决定眼前结论的原件"],"queries":["若仍需补查，自己从新发现的线索拟出能定位其他原件的短语"]}。
不作建议，不用公开搜索，无关则返回空数组。"""


def fragments(text):
    return {t for t in words(text) if len(t) > 1}


class Trail:
    """Postings are transient. No copies of originals or cross-owner cache on disk."""

    def __init__(self, tree, timeline=None):
        self.tree = tree
        self.index = defaultdict(list)
        self.links = defaultdict(list)
        # Reuse only version-checked source groups from the live snapshot.
        if timeline is not None:
            for item in timeline.items.values():
                members = item["basis"].keys()
                for uid in members:
                    self.links[uid].append(members)
        self.order = sorted(tree.rows, key=lambda k: tree.rows[k].get("recorded", ""))
        for uid in self.order:
            for t in self.terms(uid):
                self.index[t].append(uid)

    def terms(self, uid):
        row = self.tree.rows[uid]
        features = fragments(row["text"])
        if uid in self.tree.cues:
            for node in self.tree.links[uid]:
                features.update(fragments(" ".join(self.tree.nodes[node])))
        return features

    def neighbours(self, tokens, excluded):
        # Sample across the entire posting list, including old and recent endpoints.
        # High-frequency terms should not dominate by sheer volume.
        scores, best = defaultdict(float), {}
        total = len(self.order)
        terms = sorted((t for t in tokens if t in self.index),
                       key=lambda t: (len(self.index[t]), t))
        for t in terms[:128]:
            items = self.index[t]
            df = len(items)
            weight = math.log1p(total / df) ** 2 / math.sqrt(df)
            if df > 96:
                items = [items[i*(df-1)//95] for i in range(96)]
            for uid in items:
                if uid not in excluded:
                    scores[uid] += weight
                    best.setdefault(uid, t)
        for uid in heapq.nlargest(12, scores, key=scores.get):
            yield uid, scores[uid], best[uid]

    def candidates(self, anchors, hits, queries, visible, budget=4200):
        # A best-first walk follows newly introduced names, aliases and identifiers.
        # Do not spend the prompt budget repeating the same wording.
        roots = [k for k in visible if k in anchors or k in hits]
        queue, seen = [], set(visible)
        def extend(tokens, strength, origin=None):
            for members in self.links.get(origin, ()):
                for uid in members:
                    if uid in self.tree.rows and uid not in seen:
                        heapq.heappush(queue, (-strength, uid, ""))
            for uid, score, term in self.neighbours(tokens, seen):
                # The weakest edge limits the path. Discount very long chains.
                heapq.heappush(queue, (-min(strength, score), uid, term))
        for uid in roots:
            extend(self.terms(uid), math.inf, uid)
        extend(fragments(" ".join(queries)), math.inf)
        previews, known = {}, set()
        def offer(uid, term):
            nonlocal budget
            row = self.tree.rows[uid]
            text = excerpt(row["text"], term, 200)
            identity = (row["source"], fold(text))
            source = row["source"][:120]
            cost = len(text) + len(source) + len(uid)
            if cost <= budget and identity not in known:
                previews[uid] = dict(source=source, text=text)
                known.add(identity)
                budget -= cost
        reserve = budget // 2
        for k in roots:
            if k in hits and budget > reserve:
                offer(k, "")
        steps = 0
        while queue and budget > 0 and steps < 64:
            negative, uid, term = heapq.heappop(queue)
            if uid in seen:
                continue
            seen.add(uid)
            steps += 1
            offer(uid, term)
            extend(self.terms(uid), -negative * .78, uid)
        return {k: previews[k] for k in self.order if k in previews}

    def follow(self, reply, candidates, visible):
        """Only allow identifiers actually offered, plus local search on new terms."""
        if not isinstance(reply, dict):
            return [], []
        def strings(field):
            values = reply.get(field)
            return [v for v in values if isinstance(v, str)] if isinstance(values, list) else []
        chain = list(dict.fromkeys(k for k in strings("chain") if k in candidates))
        changes = list(dict.fromkeys(k for k in strings("changes") if k in candidates))
        chosen = list(dict.fromkeys(chain + changes))
        # Search only *unseen* material. Do not reintroduce rejected candidates.
        excluded = visible.keys() | candidates.keys()
        for q in strings("queries")[:5]:
            if not q.strip() or len(q) > 100 or not self.tree.clean(q):
                continue
            other = [k for k in self.tree.matches(q) if k not in excluded]
            for uid in other[:2] + other[-2:]:
                if uid not in chosen:
                    chosen.append(uid)
        return chosen, changes
