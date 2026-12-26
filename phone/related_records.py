"""Evidence for one explicitly requested cross-collection subject. No cloud calls."""
from diary_index import DiaryIndex, key, qualified, citation
from document_source import load_documents
from planner import token
from web_answer import SECRET


def collect(lab, store, documents, owner, query, now):
    name = key(query)
    if len(name)<2 or SECRET.search(query):
        return None
    lines, refs = [], []
    def add(text, ref):
        if text and not SECRET.search(text) and ref not in refs:
            lines.append(text[:168].rstrip("。； "))
            refs.append(ref)
    people = [p for p in store.relations.people if name in {key(x) for x in (p.name,*p.aliases)}] if store else []
    terms = {name}
    if len(people)>1:
        return "称呼对应多人，请说一个能区分的全名。", ""
    if people:
        p = people[0]
        terms.update(key(x) for x in (p.name,*p.aliases) if len(key(x))>=2)
        if p.note:
            add(p.name+"，"+p.note,"[relation/"+p.name+"]")
    if lab.day:
        index = DiaryIndex(lab.day,owner)
        with lab.day.lock:
            index._load()
            facts = index.current_facts()
        if any(qualified(r["fact"]["subject"], name) for r in facts):
            return "请补充区分同名者的部门或身份。", ""
        hits = [r for r in facts if key(r["fact"]["subject"]) in terms]
        for r in hits[-2:]:
            f = r["fact"]
            add(f["subject"]+"，"+f["field"]+"是"+f["value"],citation(r))
    def matched(text):
        content = key(text)
        return any(t in content for t in terms if len(t)>=2)
    if documents:
        catalog, stats = load_documents(documents, owner)
        if not stats["errors"]:
            hits = sorted((p for p in catalog._pages.values() if matched(p.title+" "+p.text)),
                          key=lambda p:(p.at,p.page),reverse=True)
            for p in hits[:2]:
                if p.owner==owner and not SECRET.search(p.text):
                    add(p.title+"第"+str(p.page)+"页，"+p.text[:120],p.cite())
    if lab.agent:
        with lab.agent.lock:
            state = lab.agent.plan.load()
        items = [r for r in state["added"] if r.get("owner")==owner and token(r) not in state["closed"]
                 and not r.get("candidate") and matched(r["text"])]
        for row in items[-2:]:
            due = state["later"].get(token(row),row["at"])
            add("待办 "+due.replace("T"," ")[:16]+" "+row["text"],"[task/"+row["id"]+"]")
    if not lines:
        return None
    return "。".join(lines)+"。", "\n".join(refs)
