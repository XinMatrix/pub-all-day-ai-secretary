"""Owner-bound local project cards. Only an operator can select files and ledger IDs."""

import argparse
import collections
import hashlib
import json
import os
from pathlib import Path
import posixpath
import re
import secrets
import stat
import threading
import unicodedata
from urllib.parse import unquote

from pc_archive import protect, unprotect
import project_db
from web_answer import SECRET, UNTRUSTED

LOCK = threading.RLock()
LIMIT = 256 * 1024
META = re.compile(r"^\s*[-*]?\s*(别名|编号|官网ID|aliases|id|ledger_id)\s*[:：]\s*(.+)$", re.I)
LINK = re.compile(r"(?<!!)\[([^\]]+)\]\(([^)]+)\)|\[\[([^\]]+)\]\]")
HIDDEN = {"node_modules", "venv", "build", "dist", "vendor", "private", "secrets", "__pycache__"}


def key(s):
    return re.sub(r"[\W_]+", "", unicodedata.normalize("NFKC", s).casefold())


def safe(s):
    return (
        bool(s)
        and not SECRET.search(s)
        and not UNTRUSTED.search(s)
        and not re.search(
            r"(?i)(?:password|api[ _-]?key|credential|secret|authorization)\s*[=:：]|-----BEGIN |https?://",
            s,
        )
    )


def linked(path):
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
    )


def regular(path):
    return not linked(path) and path.is_file() and path.stat().st_nlink == 1


def location(directory, owner):
    if not re.fullmatch("[a-f0-9]{24}", owner):
        raise ValueError("Owner required")
    parent = Path(directory).resolve() / owner
    if parent.is_symlink() or parent.exists() and (linked(parent) or not parent.is_dir()):
        raise ValueError("Unsafe project directory")
    return parent / "project-cards.d80"


def files(folder):
    if not folder.is_dir() or linked(folder) or folder.resolve() != folder:
        raise ValueError("Project folder unavailable")
    pending = [folder]
    inspected = size = 0
    while pending:
        current = pending.pop()
        for path in sorted(current.iterdir()):
            inspected += 1
            if inspected > 8000:
                raise ValueError("Too many entries")
            if path.name.startswith(".") or path.name.lower() in HIDDEN or linked(path):
                continue
            if path.is_dir():
                if len(path.relative_to(folder).parts) < 8:
                    pending.append(path)
                continue
            rel = path.relative_to(folder).as_posix()
            if (
                path.suffix.lower() != ".md"
                or not safe(rel)
                or not regular(path)
                or path.stat().st_size > LIMIT
            ):
                continue
            if not path.resolve().is_relative_to(folder):
                continue
            raw = path.read_bytes()
            size += len(raw)
            if size > 12 * 1024 * 1024 or len(raw) > LIMIT:
                raise ValueError("Project files too large")
            yield rel, raw


def parse(name, raw):
    try:
        lines = raw.decode("utf-8-sig").splitlines()
    except UnicodeError:
        return None
    title, code, ledger = "", "", ""
    aliases, body, links = [], [], []
    fence = comment = False
    for number, line in enumerate(lines, 1):
        line = line.strip()
        if line.startswith(("~~~", "\x60\x60\x60")):
            fence = not fence
            continue
        if "<!--" in line:
            comment = True
        if comment:
            if "-->" in line:
                comment = False
            continue
        if fence or not safe(line) or len(line) > 600:
            continue
        if line.startswith("# ") and not title:
            title = line[2:].strip()[:100]
            continue
        meta = META.match(line)
        if meta:
            label, value = meta[1].lower(), meta[2].strip()
            if label in ("别名", "aliases"):
                aliases.extend(
                    a.strip() for a in re.split("[、,，|]", value) if 1 < len(a.strip()) <= 55
                )
            elif label in ("编号", "id"):
                code = value[:40]
            elif re.fullmatch("[a-zA-Z0-9_-]{1,80}", value):
                ledger = value
            continue
        refs = list(LINK.finditer(line))
        if refs:
            for match in refs[:8]:
                kind = line[: refs[0].start()].strip("-* ：:")[:18] or "关联"
                if match[3]:
                    links.append([kind, match[3].split("|")[0], number, False])
                else:
                    target = unquote(match[2].split("#")[0]).replace("\\", "/")
                    dest = posixpath.normpath(posixpath.join(posixpath.dirname(name), target))
                    if dest.endswith(".md") and not dest.startswith(("../", "/")):
                        links.append([kind, dest, number, True])
            continue
        if not line.startswith("#"):
            body.append([number, line.lstrip("-* ")])
    if not title:
        title = Path(name).stem
    if not safe(title) or not key(title):
        return None
    return dict(
        name=name,
        title=title,
        code=code,
        aliases=aliases[:30],
        body=body[:160],
        links=links[:50],
        ledger=ledger,
    )


def ledger_rows(config):
    if not config.get("ledger"):
        return {}
    path = Path(config["ledger"])
    if not path.exists():
        return {}
    if not regular(path) or path.resolve() != path or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Invalid ledger")
    data = json.loads(path.read_text(encoding="utf-8-sig"))
    result = {}
    for r in data["ledgerRows"]:
        pid = r.get("id")
        if pid not in config["allow"]:
            continue
        if pid in result:
            raise ValueError("Duplicate ledger ID")
        result[pid] = {
            k: str(r[k])[:96]
            for k in ("name", "status", "progress", "updated", "seq")
            if k in r and safe(str(r[k]))
        }
    return result


def names(c):
    return (c["title"], re.split("[（(]", c["title"])[0], c["code"], c["ledger"], *c["aliases"])


def graph(cards):
    aliases = collections.defaultdict(set)
    for path, c in cards.items():
        for s in names(c):
            if s and key(s):
                aliases[key(s)].add(path)
    for path, c in cards.items():
        for kind, dest, line, relative in c["links"]:
            hits = (
                {dest}
                if relative and dest in cards
                else set() if relative else aliases.get(key(dest), set())
            )
            if len(hits) == 1 and path not in hits:
                target = next(iter(hits))
                edge = [path, target, kind, line]
                c["edges"].append(edge)
                cards[target]["edges"].append(edge)


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix("." + secrets.token_hex(12) + ".tmp")
    try:
        buf = project_db.encode(data)
        with temp.open("xb") as f:
            f.write(protect(buf))
        if unprotect(temp.read_bytes()) != buf:
            raise OSError("Unreadable project index")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def load(directory, owner, configure=None, *, grant=None, readonly=False, sql=None):
    with LOCK:
        path = location(directory, owner)
        if configure is None:
            if not path.exists():
                return {}
            if not regular(path) or path.stat().st_size > 32 * 1024 * 1024:
                raise ValueError("Bad index")
            raw_state = path.read_bytes()
            database = unprotect(raw_state)
            state = project_db.decode(database)
            if state["owner"] != owner or state["format"] != 1:
                raise ValueError("Project owner mismatch")
            config, old = state["config"], state["cards"]
            if grant is not None and config["registration"] != grant:
                raise ValueError("Project grant expired")
        else:
            config, old = configure, {}
        ledger = ledger_rows(config)
        cards = {}
        for name, raw in files(Path(config["root"])):
            if len(cards) >= 500:
                raise ValueError("Too many project cards")
            digest = hashlib.sha256(raw).hexdigest()
            prior = old.get(name)
            c = dict(prior) if prior and prior["hash"] == digest else parse(name, raw)
            if c:
                c.update(hash=digest, edges=[], site=ledger.get(c["ledger"], {}))
                cards[name] = c
        graph(cards)
        if configure is None and (not regular(path) or path.read_bytes() != raw_state):
            raise ValueError("Registration changed")
        if not readonly and (configure is not None or old != cards or state.get("legacy")):
            write(path, dict(format=1, owner=owner, config=config, cards=cards))
            if sql is not None:
                database = unprotect(path.read_bytes())
        if sql is not None:
            sql.append(database)
        return cards


def registration(directory, owner):
    path = location(directory, owner)
    if not regular(path) or path.stat().st_size > 32 * 1024 * 1024:
        raise ValueError("No project registration")
    state = project_db.decode(unprotect(path.read_bytes()))
    if state["owner"] != owner:
        raise ValueError("Project owner mismatch")
    return state["config"]["registration"]


def register(directory, owner, folder, ledger=None, allow=()):
    root = Path(folder).absolute()
    if root == Path(root.anchor) or not root.is_dir() or root.resolve() != root or linked(root):
        raise ValueError("Select a dedicated local folder")
    path = location(directory, owner)
    if path.exists():
        raise FileExistsError("Revoke the existing project folder before changing it")
    if (
        bool(ledger) != bool(allow)
        or len(allow) > 500
        or any(not re.fullmatch("[a-zA-Z0-9_-]{1,80}", i) for i in allow)
    ):
        raise ValueError("Specify a ledger and individual IDs together")
    config = dict(
        root=str(root),
        ledger=str(Path(ledger).resolve(strict=True)) if ledger else "",
        allow=list(allow),
        registration=secrets.token_hex(16),
    )
    return load(directory, owner, config)


def revoke(directory, owner):
    with LOCK:
        path = location(directory, owner)
        if path.exists() and regular(path):
            path.unlink()


def grams(s):
    return {s[i : i + 2] for i in range(len(s) - 1)}


def score(q, text):
    k = key(text)
    if len(q) < 2 or not k:
        return 0
    if q in k:
        return 1
    common = len(grams(q) & grams(k))
    return common / max(1, len(grams(q))) if common >= 2 else 0


def identify(cards, query):
    q = key(query)
    if not q:
        return [], ""
    named = []
    for name, c in cards.items():
        labels = [key(t) for t in names(c) if key(t)]
        for label in labels:
            if label == q or (
                len(label) >= 2
                and label in q
                and (not label[0].isdigit() or re.search(r"(?<!\d)" + re.escape(label) + r"(?!\d)", q))
            ):
                named.append((len(label), name, label))
    if named:
        longest = max(n for n, _, _ in named)
        return sorted({name for n, name, _ in named if n == longest}), "name"
    ranked = []
    for name, c in cards.items():
        rank = max([score(q, c["title"]), *(score(q, s) for _, s in c["body"])])
        if rank >= 0.42:
            ranked.append((rank, name))
    if not ranked:
        return [], ""
    return sorted(name for value, name in ranked if value >= max(ranked)[0] - 0.08), "content"


def route(cards, start, end):
    queue = collections.deque([(start, [])])
    seen = {start}
    while queue:
        cur, trail = queue.popleft()
        if cur == end:
            return trail
        if len(trail) == 4:
            continue
        for e in cards[cur]["edges"]:
            other = e[1] if e[0] == cur else e[0]
            if other not in seen:
                seen.add(other)
                queue.append((other, trail + [e]))
    return []


def answer(directory, owner, query, view="projects", focus=""):
    if not directory or not safe(query) or focus and not safe(focus):
        return None
    sql = [] if view in project_db.VIEWS else None
    cards = load(directory, owner, sql=sql)
    if not cards:
        return None
    if view == "project_list":
        return (
            "已收录"
            + str(len(cards))
            + "张项目卡。"
            + "、".join(c["title"] for c in list(cards.values())[:24]),
            "\n".join("[项目/" + n + "]" for n in list(cards)[:24]),
        )
    if view in ("active_projects", "by_tool"):
        return project_db.query(sql[0], cards, view, query)
    hits, mode = identify(cards, query)

    def clarify(names):
        return (
            "有多个候选，请说编号或全名。"
            + "、".join((cards[n]["code"] + " " + cards[n]["title"]).strip() for n in names[:4]),
            "",
        )

    if not hits:
        return None
    if len(hits) > 1:
        return clarify(hits)
    name = hits[0]
    if view in ("tools", "images", "folders"):
        return project_db.query(sql[0], cards, view, query, name)
    c = cards[name]
    refs = ["[项目/" + name + "]"]
    lines = [(c["code"] + " " + c["title"]).strip()]

    def details(path, limit, term):
        card = cards[path]
        if card["site"]:
            site = card["site"]
            lines.append(
                "官网台账 "
                + " ".join(site.get(k, "") for k in ("seq", "name", "status", "progress")).strip()
            )
            refs.append("[官网台账/" + card["ledger"] + "]")
        for n, s in sorted(card["body"], key=lambda row: -score(key(term), row[1]))[:limit]:
            lines.append(s[:110].rstrip("。"))
            refs.append(f"[项目/{path}#L{n}]")

    if mode == "content":
        lines.append("按内容匹配")
    if view == "project_links":
        edges = c["edges"]
        if focus:
            others, _ = identify(cards, focus)
            if not others:
                return None
            if len(others) > 1:
                return clarify(others)
            if others[0] == name:
                return lines[0] + "，两个名称指向同一张卡。", refs[0]
            edges = route(cards, name, others[0])
        seen = set()
        for a, b, kind, n in edges[:10]:
            if (a, b, kind) in seen:
                continue
            seen.add((a, b, kind))
            lines.append(cards[a]["title"] + " → " + kind + " → " + cards[b]["title"])
            refs.append(f"[项目/{a}#L{n}]")
        if not edges:
            lines.append("没有找到可核实的连接路径")
        elif focus and len(edges) == 1:
            details(name, 2, query)
            details(others[0], 2, focus)
        elif not focus:
            details(name, 1, query)
    else:
        details(name, 4, focus or query)
    return "。".join(lines) + "。", "\n".join(refs)


def main():
    cli = argparse.ArgumentParser(description="Local project Markdown connector")
    cli.add_argument("mode", choices=("add", "list", "ask", "revoke"))
    cli.add_argument("--phone", type=Path, required=True)
    cli.add_argument("--documents", type=Path, required=True)
    cli.add_argument("--folder", type=Path)
    cli.add_argument("--ledger", type=Path)
    cli.add_argument("--allow-id", action="append", default=[])
    cli.add_argument("--query", default="")
    cli.add_argument("--focus", default="")
    from live_archive import identity

    a = cli.parse_args()
    owner = identity(a.phone)
    if a.mode == "add":
        if not a.folder:
            cli.error("Folder required")
        print("Cards", len(register(a.documents, owner, a.folder, a.ledger, a.allow_id)))
    elif a.mode == "revoke":
        revoke(a.documents, owner)
    else:
        out = answer(
            a.documents,
            owner,
            a.query or "目录",
            "project_list" if a.mode == "list" else "project_links" if a.focus else "projects",
            a.focus,
        )
        print("\n".join(out) if out else "没有找到匹配记录。")


if __name__ == "__main__":
    main()
