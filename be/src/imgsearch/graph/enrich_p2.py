"""Part 2 of enrich.py (split under 300 lines, 30/11); import from enrich, not from here."""
from __future__ import annotations

from . import group_a
from .. import config
from ..search.entities import fold
import collections
import hashlib
import json
import re
from .enrich_p1 import Index, WIKI, WIKI_CACHE, _CAP, address
from . import enrich as _f  # names of later parts, read at call time


def wiki_pages(ids: set[str], ner=None) -> dict[str, list[dict]]:
    """Every sentence of the place's own Wikipedia page, plus NER facts on all of them (cached by text)."""
    path = WIKI / "knowledge.jsonl"
    if not path.exists():
        return {}
    chunks = collections.defaultdict(list)
    if (WIKI / "passages.jsonl").exists():
        for line in (WIKI / "passages.jsonl").open(encoding="utf-8"):
            p = json.loads(line)
            chunks[p["title"]].append(p["text"])
    cache = {}
    if WIKI_CACHE.exists():
        for line in WIKI_CACHE.open(encoding="utf-8"):
            r = json.loads(line)
            cache[r["key"]] = r["facts"]
    out = {}
    from ..external import article_facts as AF
    for line in path.read_text(encoding="utf-8").splitlines():
        k = json.loads(line)
        page = k.get("place")
        if k["entity_id"] not in ids or not page:
            continue
        text = "\n".join([page.get("extract") or ""] + chunks.get(page["title"], []))
        key = hashlib.sha1(f"{k['entity_id']}|{text}".encode()).hexdigest()
        if key not in cache:
            ner = ner or AF.load_ner()
            item = {"entity_id": k["entity_id"], "entity_name": k["entity_name"], "title": page["title"],
                    "text": text, "header": text, "url": page.get("url", "")}  # header = all: read every sentence
            cache[key] = AF.extract_page(item, ner)
            with WIKI_CACHE.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps({"key": key, "facts": cache[key]}, ensure_ascii=False) + "\n")
        url = page.get("url", "")
        sentences = dict.fromkeys(s.strip() for s in AF.SENT_SPLIT.split(text) if len(s.strip()) >= 20)
        out[k["entity_id"]] = [{"text": s, "source": "wiki", "url": url} for s in sentences] + \
            [{"text": f["sentence"], "source": "wiki", "url": url, "predicate": f["predicate"], "value": f["value"]}
             for f in cache[key]]
    return out


def wikidata_years(ids: set[str]) -> dict[str, list[dict]]:
    path = WIKI / "wiki_facts.jsonl"
    if not path.exists():
        return {}
    place = collections.defaultdict(set)
    for line in (WIKI / "knowledge.jsonl").read_text(encoding="utf-8").splitlines():
        k = json.loads(line)
        if k["entity_id"] in ids and (k.get("place") or {}).get("qid"):
            place[k["place"]["qid"]].add(k["entity_id"])
    out = collections.defaultdict(list)
    for line in path.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        for pid, pred in (("P571", "YEAR_BUILT"), ("P1619", "YEAR_COMPLETED")):
            if pid in row.get("values", {}):
                for eid in place.get(row["qid"], ()):
                    out[eid].append({"predicate": pred, "value": int(row["values"][pid]["value"]), "source": "wikidata",
                                     "url": f"https://www.wikidata.org/wiki/{row['qid']}#{pid}", "text": row["title"]})
    return out


def chain_of(uid: str, index: Index) -> str:
    if uid.startswith("place:"):
        return index.districts[uid][0]["province"]
    u = index.by_id[uid]
    return ", ".join([u["label"]] + ([index.by_id[u["district"]]["label"]] if u["district"] != uid else []) + [u["province"]])


def within(inner: str, outer: str, index: Index) -> bool:
    """`inner` is `outer` or lies in it."""
    return outer in (inner, *index.unit(inner))


def cross(ner: str, question: dict | None, model: str, index: Index) -> tuple[str, str, dict | None]:
    """The two address flows together: (unit to add, its source, question). Agreement enters by itself;
    the NER flow alone keeps its own rule; a model value alone, or a disagreement, is asked."""
    if not model:
        return ner, "auto_address", question
    ask = {"goi_y": chain_of(model, index), "ly_do": "model đoán, chưa có nguồn thứ hai"}
    if ner:
        if within(model, ner, index) or within(ner, model, index):
            return (model if within(model, ner, index) else ner), "ner+model", None
        return "", "", {**ask, "ly_do": f"hai luồng khác nhau, NER: {chain_of(ner, index)}"}
    guess = index.parse(question.get("goi_y", "")) if question else ""
    if guess and guess == model:
        return model, "ner+model", None
    return "", "", {**(question or {}), **ask}


_SKIP_WORDS = set("nha tho chua den khu bia vung nuoi ca long be ban buon lang trang trai pho di bo song xom do "
                  "cuoi tuan sang toi ha noi tinh thanh huyen xa quan tp ho chi minh va cua tai o ve".split())


def _words(text: str) -> set[str]:
    return {w for w in fold(text).split() if w not in _SKIP_WORDS and len(w) > 1}


def from_system(eid: str, name: str, have: list[str], communes: dict[str, str], names: dict[str, str],
                siblings: dict[str, list[str]], index: Index) -> tuple[str, dict | None]:
    """The xã other records already give (user, 27/11: "tra trong hệ thống có mà").
    communes: entity -> its one xã unit. Records of the same place (siblings) whose xã lies inside this
    entity's unit are taken by themselves; a sibling xã outside it is a data error, asked with a note.
    Entities with a similar name (2+ distinctive words) in the same unit only give a suggestion."""
    unit = have[0] if have else ""
    sib = {communes[s] for s in siblings.get(eid, []) if s in communes}
    inside = {c for c in sib if not unit or within(c, unit, index)}
    if len(inside) == 1:
        return next(iter(inside)), None
    if sib - inside:
        bad = ", ".join(chain_of(c, index) for c in sorted(sib - inside))
        return "", {"goi_y": "", "ly_do": f"bản ghi cùng nơi ghi xã ở chỗ khác: {bad}, cần kiểm lại"}
    mine = _words(name) - (_words(nodes_label(unit, index)) if unit else set())
    votes = collections.Counter()
    for other, c in communes.items():
        if other != eid and (not unit or within(c, unit, index)) and len(mine & _words(names.get(other, ""))) >= 2:
            votes[c] += 1
    if votes:
        best, n = votes.most_common(1)[0]
        return "", {"goi_y": chain_of(best, index), "ly_do": f"{n} entity tên giống trong cùng huyện ghi xã này"}
    return "", None


def nodes_label(uid: str, index: Index) -> str:
    return chain_of(uid, index) if uid else ""


def add_addresses(nodes: dict, edges: list[dict], index: Index, evidence: dict, answers: dict,
                  shared: dict | None = None, siblings: dict | None = None) -> tuple[dict, dict]:
    """Narrow each entity's address; the user's CSV edges are only replaced by a unit inside them.
    shared: entity_id -> row of entity_dia_chi_chung.csv (the model flow, graph.address_file)."""
    located = collections.defaultdict(list)
    for e in edges:
        if e["predicate"] == "LOCATED_IN":
            located[e["src"]].append(e)
    stats, questions, drop, new = collections.Counter(), {}, set(), []
    communes = {nid.split(":", 1)[1]: es[0]["dst"] for nid, es in located.items()
                if len(es) == 1 and es[0]["dst"] in index.by_id and index.unit(es[0]["dst"])[2]}
    names = {nid.split(":", 1)[1]: n["label"] for nid, n in nodes.items() if n["kind"] == "entity"}
    for nid, n in nodes.items():
        if n["kind"] != "entity":
            continue
        eid = nid.split(":", 1)[1]
        have = [e["dst"] for e in located[nid]]
        if len(have) > 1 or have and index.unit(have[0])[2]:
            continue
        given = answers.get(eid, {})
        answer = given.get("answer", "")
        if answer == "bo":
            continue
        question, source, text, url = None, "user", "", ""
        if answer:
            text = given.get("payload", {}).get("goi_y", "") if answer == "dong_y" else answer
            target = index.parse(text)
            stats["address_answer_unmatched"] += not target
        else:
            # addresses come from the CSV files only (user, 27/11); NER is for the other attributes
            target, question = address(n["label"], have, evidence.get(eid, []), index) if _f.FROM_TEXT else ("", None)
            row = (shared or {}).get(eid) or {}
            model = index.parse(", ".join(v for k in ("xa_phuong", "huyen_quan", "tinh_thanh") if (v := row.get(k))))
            if model and have and (model == have[0] or not within(model, have[0], index)):
                model = ""  # nothing finer than what the graph already has, or outside it
            target, source, question = cross(target, question, model, index)
            text = n["label"]
            if not target and siblings is not None:
                found, note = from_system(eid, n["label"], have, communes, names, siblings, index)
                if found:
                    target, source, question = found, "same_place", None
                elif note and not (question and question.get("goi_y")):
                    question = note
        if target and target not in have:
            if have and index.unit(target)[0] != index.unit(have[0])[0] and source != "user":
                continue
            drop.update(id(e) for e in located[nid])
            new.append({"src": nid, "predicate": "LOCATED_IN", "dst": target, "tenant_id": config.DEFAULT_TENANT,
                        "evidence_source": source, "evidence_text": text, **({"evidence_url": url} if url else {})})
            stats["address_" + source] += 1
        final = target or (have[0] if have else "")
        island = final and (d := index.unit(final)[1]) and not index.communes[d]  # huyện đảo: no xã level
        if not answer and not question and not island and not (final and index.unit(final)[2]):
            question = {"goi_y": "", "ly_do": "không tìm ra xã"}  # user: what is not found goes to /admin
        if question:
            questions[eid] = {"dia_diem": n["label"], "hien_co": ", ".join(nodes[t]["label"] for t in have),
                              **question, "dinh_dang": "Xã …, Huyện …, Tỉnh …"}
    edges[:] = [e for e in edges if id(e) not in drop] + new
    return dict(stats), questions


def parishes(entities: dict[str, tuple[str, str]], chains: dict, evidence: dict, answers: dict) -> tuple[dict, dict]:
    """Catholic entities the CSV does not list. Clear: the name is a parish already known in exactly one
    diocese. Returns (chains to add, questions)."""
    known = collections.defaultdict(set)
    for c in chains.values():
        if c.get("parish"):
            known[fold(c["parish"].replace("Giáo xứ", "").strip())].add((c["parish"], c.get("diocese", "")))
    add, questions = {}, {}
    for eid, (name, leaf) in entities.items():
        if eid in chains or not leaf.startswith("Nhà thờ Công giáo"):
            continue
        given = answers.get(eid, {})
        answer = given.get("answer", "")
        if answer == "dong_y":
            answer = given.get("payload", {}).get("goi_y", "")
        if answer and answer != "bo":
            parts = [p.strip() for p in answer.split(",")]
            add[eid] = {"parish": parts[0], "diocese": parts[1] if len(parts) > 1 else ""}
            continue
        if answer == "bo":
            continue
        core = fold(group_a.church_name(group_a.CHILD.sub("", name), set()))
        if len(known.get(core, ())) == 1:
            parish, diocese = next(iter(known[core]))
            add[eid] = {"parish": parish, "diocese": diocese}
            continue
        text = " ".join(e["text"] for e in evidence.get(eid, []))
        found = {kind: collections.Counter(re.findall(rf"(?i:{kind})\s+({_CAP}(?:\s+{_CAP}){{0,3}})", text))
                 for kind in ("giáo xứ", "giáo phận")}
        guess = [f"{kind.capitalize()} {c.most_common(1)[0][0]}" for kind, c in found.items() if c]
        questions[eid] = {"dia_diem": name, "goi_y": ", ".join(guess), "dinh_dang": "Giáo xứ …, Giáo phận …"}
    return add, questions


TIER_NAMES = {0: "wikidata", 1: "wiki_co_ten", 2: "bao_co_ten", 3: "khong_co_ten"}


CONFLICTS: list[dict] = []  # entities whose lower tier disagrees with the one used (for a person to judge)


def tier_of(e: dict, keys: list[str]) -> int:
    """0 Wikidata, 1 a Wikipedia sentence naming the entity, 2 an article sentence naming it,
    3 a sentence without the name (rest of the wiki page, article context)."""
    from ..external import article_facts as AF
    if e["source"] == "wikidata":
        return 0
    named = AF.mentions(e["text"], keys) and not e.get("context")
    if e["source"] == "wiki":
        return 1 if named else 3
    if e["source"] == "user":
        return 0
    return 2 if named else 3
