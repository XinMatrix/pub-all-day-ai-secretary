"""Opt-in, item-scoped MCP access to current records, with no plaintext export."""
import argparse
import datetime as dt
import hashlib
import json
import re
from pathlib import Path
import secrets
import sys

from day_book import DayBook
from diary_index import DiaryIndex
from document_ingest import load_json, load_text_file
from mcp_archive import Archive, MAX_DATASET_BYTES, McpServer, SnapshotError, serve, source_digest
from pc_archive import protect, unprotect
from planner import Planner, token
from relations_source import RelationsStore
from web_answer import SECRET

MAGIC = "secretary-scoped-access/1"
GROUPS = ("document", "person", "item", "subject", "task", "project")
ROOTS = dict(document="documents", project="documents", person="relations", item="relations", subject="audio", task="plans")


def identity(file):
    raw = Path(file).read_bytes()
    if not raw:
        raise ValueError("Pairing unavailable")
    return hashlib.sha256(raw).hexdigest()[:24]


def read_access(path):
    path = Path(path)
    if path.is_symlink() or path.stat().st_size > 131072:
        raise ValueError("Invalid access file")
    data = json.loads(unprotect(path.read_bytes()))
    if (data["format"] != MAGIC or identity(data["phone"]) != data["owner"]
            or Path(data["phone"]).stat().st_mtime_ns != data["paired"]):
        raise ValueError("Grant unavailable")
    return data


def issue(path, phone, **selection):
    """A new grant needs a new private file. Never overwrite an existing one."""
    path = Path(path)
    phone = Path(phone).resolve(strict=True)
    owner = identity(phone)
    grant = dict(format=MAGIC, owner=owner, phone=str(phone), paired=phone.stat().st_mtime_ns,
                 session=secrets.token_hex(16),
                 created=dt.datetime.now().isoformat(timespec="seconds"))
    if set(selection)-set(GROUPS)-set(ROOTS.values()):
        raise ValueError("Unknown collection")
    for group in GROUPS:
        values = selection.get(group) or []
        if not isinstance(values, (list,tuple)) or len(values)>100 or any(
                not isinstance(x,str) or not x.strip() or len(x)>160 or
                (not re.fullmatch("[a-f0-9]{32}",x) if group=="task" else SECRET.search(x)) for x in values):
            raise ValueError("Bad selection")
        grant[group] = list(dict.fromkeys(values))
        if values:
            root = ROOTS[group]
            base = Path(selection[root]).resolve(strict=True)
            if not base.is_dir():
                raise ValueError("Missing directory")
            grant[root] = str(base)
    if not any(grant[g] for g in GROUPS):
        raise ValueError("Select individual records first")
    if grant["project"]:
        from project_index import registration
        grant["registration"] = registration(grant["documents"], owner)
    rows = list(records(grant, strict=True))
    if not rows:
        raise ValueError("No allowed records")
    encode(grant,rows)
    if path.suffix != ".d80" or any((p/".git").exists() for p in path.resolve().parents):
        raise ValueError("Use a private .d80 file outside Git")
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = protect(json.dumps(grant,ensure_ascii=False).encode())
    if len(payload)>131072:
        raise ValueError("Grant too large")
    with path.open("xb") as out:
        out.write(payload)
    return len(rows)


def revoke(path):
    path = Path(path)
    if path.is_symlink() or path.suffix != ".d80" or path.stat().st_size > 131072:
        raise ValueError("Invalid grant")
    raw = path.read_bytes()
    if json.loads(unprotect(raw))["format"] != MAGIC:
        raise ValueError("Not a grant")
    if raw != path.read_bytes():
        raise ValueError("Grant changed")
    path.unlink()


def records(g, strict=False):
    """Only selected pages, latest facts and open, owner-attributed tasks."""
    owner = g["owner"]
    created = dt.datetime.fromisoformat(g["created"])
    def missing():
        if strict:
            raise ValueError("A selected record is unavailable")
    if g.get("project"):
        from project_index import load
        cards = load(g["documents"], owner, grant=g["registration"], readonly=True)
        for name in g["project"]:
            if name not in cards:
                missing()
                continue
            c=cards[name]
            prefix=" ".join([c["title"],c["code"],*c["aliases"]])[:450]
            for n,line in c["body"] or [(1,"")]:
                yield ("project",name+"#"+str(n),created,f"{prefix} {line} [{name}#L{n}]",None)
            for src,dst,label,n in c["edges"]:
                if src==name and dst in g["project"]:
                    yield ("project",name+"#edge"+str(n)+dst,created,
                           f"{prefix} {label} {cards[dst]['title']} [{name}#L{n}]",None)
    for name in g["document"]:
        base = Path(g["documents"])/owner
        path = base/name
        if (not name or name.startswith(".") or any(c in name for c in "/\\:") or path.name != name
                or path.suffix.lower() not in (".txt",".json") or base.is_symlink()
                or base.resolve().parent != Path(g["documents"]) or path.is_symlink()
                or path.resolve().parent != base.resolve()):
            raise ValueError("Invalid document")
        if not path.is_file():
            missing()
            continue
        if path.stat().st_size > MAX_DATASET_BYTES:
            raise ValueError("Oversized document")
        pages = (load_json(path,owner=owner) if path.suffix.lower()==".json" else
                 load_text_file(path,owner=owner,doc_id="text-"+hashlib.sha256(name.encode()).hexdigest()[:16]))
        if not pages:
            missing()
        for p in pages:
            yield ("doc",name+"#"+str(p.page),p.at,p.cite()+" "+p.text,None)
    if g["person"] or g["item"]:
        rel = RelationsStore(Path(g["relations"]),owner).relations
        for name in g["person"]:
            hits = [p for p in rel.people if p.name==name]
            if len(hits)!=1:
                missing()
                continue
            p = hits[0]
            yield ("person",name,p.confirmed_at or created," ".join([p.name,*p.aliases,p.note]),None)
        for name in g["item"]:
            item = rel.items.get(name)
            if not item or not item.location:
                missing()
                continue
            yield ("item",name,item.confirmed_at or created," ".join([name,*item.aliases,item.location]),None)
    if g["subject"]:
        index = DiaryIndex(DayBook(Path(g["audio"]),Path(g["phone"])),owner)
        with index.day.lock:
            index._load()
            rows = index.current_facts()
        for name in g["subject"]:
            hits = [r for r in rows if r["fact"]["subject"]==name]
            if not hits:
                missing()
            for r in hits:
                f = r["fact"]
                yield ("fact",r["uid"],dt.datetime.fromisoformat(r["said"]),
                       " ".join((name,f["field"],f["value"])),None)
    if g["task"]:
        state = Planner(Path(g["plans"])).load()
        for wanted in g["task"]:
            matches = [t for t in state["added"] if t.get("owner")==owner and t["id"]==wanted
                       and token(t) not in state["closed"]]
            if len(matches)!=1:
                missing()
                continue
            task = matches[0]
            due = dt.datetime.fromisoformat(state["later"].get(token(task),task["at"]))
            yield ("task",wanted,created,task["text"],due)


def encode(g, rows):
    data = dict(format="secretary-mcp-archive/1",records=[],sources=[])
    for label, rid, stamp, text, due in rows:
        text = text.strip()
        if not text or len(text)>4000 or SECRET.search(text) or len(data["records"])>=5000:
            raise ValueError("Source outside limits")
        key = json.dumps([g["session"],label,rid,text,str(due)],ensure_ascii=False)
        ident = label+"-"+hashlib.sha256(key.encode()).hexdigest()[:32]
        common = dict(kind="task" if due else "memory", owner=g["owner"],text=text,
                      revision=1,at=stamp.isoformat(timespec="seconds"))
        source = dict(common,id="src-"+ident)
        source["sha256"] = source_digest(source)
        row = dict(common,id=ident,source=source["id"],state="open" if due else "confirmed")
        if due:
            row["due"] = due.isoformat(timespec="seconds")
        data["records"].append(row)
        data["sources"].append(source)
    raw = json.dumps(data,ensure_ascii=False).encode()
    if len(raw)>MAX_DATASET_BYTES:
        raise ValueError("Selection too large")
    return raw


class LiveArchive(Archive):
    def __init__(self, path):
        grant = read_access(path)
        self.session = grant["session"]
        kinds = set()
        if grant["task"]:
            kinds.add("task")
        if any(grant.get(key) for key in GROUPS if key!="task"):
            kinds.add("memory")
        super().__init__(Path(path),grant["owner"],frozenset(kinds))

    def _read_bytes(self):
        try:
            grant = read_access(self.dataset)
            if grant["session"] != self.session or grant["owner"] != self.owner:
                raise ValueError()
            raw = encode(grant,records(grant))
            if grant != read_access(self.dataset):
                raise ValueError()
            return raw
        except Exception:
            self.close()
            raise SnapshotError("Access unavailable") from None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode",required=True)
    auth = commands.add_parser("grant")
    auth.add_argument("--phone",type=Path,required=True)
    for root in set(ROOTS.values()):
        auth.add_argument("--"+root,type=Path)
    for name in GROUPS:
        auth.add_argument("--"+name,action="append")
    for sub in (auth,commands.add_parser("serve"),commands.add_parser("revoke")):
        sub.add_argument("--grant",type=Path,required=True)
    args = vars(parser.parse_args())
    mode, path = args.pop("mode"),args.pop("grant")
    try:
        if mode=="grant":
            print("Granted records",issue(path,**args))
        elif mode=="revoke":
            revoke(path)
            print("Revoked")
        else:
            archive=LiveArchive(path)
            try:
                return serve(McpServer(archive))
            finally:
                archive.close()
        return 0
    except Exception as err:
        print("Grant unavailable:",type(err).__name__,file=sys.stderr)
        return 1


if __name__=="__main__":
    sys.exit(main())
