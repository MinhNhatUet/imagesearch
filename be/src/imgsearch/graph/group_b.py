"""Group B (monuments, memorials, tombs) — the user's choices on docs/graph_mau_nhom_B.html (27/11).

  record -SAME_PLACE-> quan_the <-PART_OF- part     one complex ("Đồng Lộc"): same place-name and same
                                                    district (else province); built by itself
  entity -GAN_VOI-> su_kien (with its date)         from the name; from text only after approval
  entity -THOI_KY-> thoi_ky                         read freely from the name and the articles
  entity -TUONG_NIEM-> nguoi                        everyone the name states (and its Wikipedia subject);
                                                    people from articles only after approval
  entity -TUONG_NIEM-> tap_the <-THUOC- nguoi       "10 nữ thanh niên xung phong"
  YEAR_BUILT / YEAR_COMPLETED only from sentences naming this very entity; several years -> /admin
  entity -BUILT_BY-> / -TAC_GIA->                   builder and sculptor
Text: the article sentences that name the entity and its Wikipedia page (db/external/passages).
"""
from __future__ import annotations

import collections
import csv
import hashlib
import json
import re

from .. import config
from ..search.entities import CAP_WORD, fold
from . import enrich

GROUPS = config.INPUTS / "leaf_label_nhom_de_xuat.csv"
PASSAGES = config.DATA / "external" / "passages" / "meta.jsonl"
KNOWLEDGE = config.DATA / "external" / "wiki" / "knowledge.jsonl"
NAMES_CACHE = config.DATA / "external" / "wiki" / "name_persons.jsonl"
_W = CAP_WORD
_DYNASTY = r"(?:Hùng Vương|Tây Sơn|Pháp thuộc|Bắc thuộc|Đinh|Tiền Lê|Lê|Lý|Trần|Hồ|Mạc|Nguyễn|Ngô)(?![\w])"
_NAME = rf"({_W}(?:[ -]{_W}){{1,4}})"
EVENT = re.compile(rf"\b((?i:khởi nghĩa|chiến thắng|chiến dịch|thảm sát|xô viết|trận(?:\s+đánh)?(?!\s+địa)))\s+"
                   rf"(?!Đánh\b)({_W}(?:[ -](?:{_W}|\d+)){{0,3}})")
# a war is read freely; a reign only for a known dynasty ("triều Tiên", "thời CHMNVN" are not eras)
ERA = re.compile(rf"\b((?i:kháng chiến chống)(?=\s)|(?i:triều đại|triều|thời|nhà)(?=\s+{_DYNASTY}))\s+"
                 rf"((?<=chống ){_W}(?:[ -]{_W}){{0,1}}|{_DYNASTY}(?:(?:\s*[-–,]\s*|\s+và\s+|\s+){_DYNASTY})*)")
REIGN = re.compile(_DYNASTY)


def eras_in(text: str) -> list[str]:
    """"nhà Đinh Lê" -> ["nhà Đinh", "nhà Lê"]; a war keeps its own name."""
    out = []
    for lead, what in ERA.findall(text):
        lead = lead.lower()
        names = [what] if lead.endswith("chống") else REIGN.findall(what)
        out += [f"{lead} {n}" for n in names]
    return out
DATE = re.compile(r"\b(\d{1,2})\s*(?:[/.-]|\s+tháng\s+)\s*(\d{1,2})\s*(?:[/.-]|\s+năm\s+)\s*((?:1\d|20)\d\d)\b")
COLLECTIVE = re.compile(r"\b(\d{1,5})\s+(?:(?:nữ|cô)\s+)?(thanh niên xung phong|tnxp|cô gái|chiến sĩ|chiến sỹ|liệt sĩ|"
                        r"liệt sỹ|nghĩa sĩ|dân công)", re.I)
KIND = {"tnxp": "thanh niên xung phong", "cô gái": "thanh niên xung phong", "chiến sỹ": "chiến sĩ", "liệt sỹ": "liệt sĩ"}
PERSON_CUE = re.compile(rf"(?i:tưởng niệm|tưởng nhớ|phần mộ|mộ của|an táng)\s+(?:(?i:đồng chí|anh hùng|liệt sĩ|cụ|ông|bà|"
                        rf"vua|danh tướng|chủ tịch|đại tướng)\s+)*{_NAME}")
SCULPTOR = re.compile(rf"(?i:tác giả (?:của )?(?:bức |cụm )?(?:tượng đài|tượng|phù điêu)(?: này)?|nhà điêu khắc|điêu khắc gia)\s+(?:(?i:là|ông|bà)\s+)?{_NAME}")
RECORD = ("khu tưởng niệm", "khu di tích", "quần thể", "khu lưu niệm", "di tích", "khu đền")
ALIASES = {"bac ho": "Hồ Chí Minh"}
NOT_PLACE = {"liet si", "anh hung", "thanh nien", "xung phong", "chu tich", "viet nam", "to quoc", "dai tuong", "quoc gia"}
QUEUES = ("quan_the", "su_kien", "thoi_ky", "nguoi_tuong_niem", "tac_gia")
_labels: set[str] | None = None


def member(leaf: str) -> bool:
    global _labels
    if _labels is None:
        with GROUPS.open(encoding="utf-8-sig", newline="") as fh:
            _labels = {r["leaf_label"] for r in csv.DictReader(fh) if r["nhom"].startswith("B ")}
    return leaf in _labels


def sentences(ids: set[str]) -> dict[str, list[dict]]:
    """entity -> sentences of its Wikipedia page and of articles that name it (headline without byline)."""
    out = collections.defaultdict(list)
    if PASSAGES.exists():
        for line in PASSAGES.open(encoding="utf-8"):
            p = json.loads(line)
            hit = ids.intersection(p["entity_ids"])
            if not hit:
                continue
            source = "wiki" if p["source"] == "wiki" else "bao"
            for s in re.split(r"(?<=[.!?…])\s+(?=[A-ZĐÀ-Ỹ\"“])|\n+", enrich.headline(p["text"])):
                for eid in hit:
                    out[eid].append({"text": s.strip(), "source": source, "url": p.get("url", "")})
    return out


def name_persons(names: dict[str, str], ner=None) -> dict[str, list[str]]:
    """entity -> people the NER finds in its name (cached by name)."""
    cache = {}
    if NAMES_CACHE.exists():
        for line in NAMES_CACHE.open(encoding="utf-8"):
            r = json.loads(line)
            cache[r["name"]] = r["persons"]
    todo = sorted(set(names.values()) - set(cache))
    if todo:
        if ner is None:
            from ..external import article_facts as AF
            ner = AF.load_ner()
        NAMES_CACHE.parent.mkdir(parents=True, exist_ok=True)
        with NAMES_CACHE.open("a", encoding="utf-8") as fh:
            for name, spans in zip(todo, ner(todo)):
                cache[name] = [w for sp in spans if sp["entity_group"] == "PERSON" and float(sp["score"]) >= 0.7
                               and len((w := name[sp["start"]:sp["end"]].strip(" -()")).split()) >= 2]
                fh.write(json.dumps({"name": name, "persons": cache[name]}, ensure_ascii=False) + "\n")
    return {e: cache[n] for e, n in names.items()}


def wiki_subjects(ids: set[str]) -> dict[str, list[tuple[str, str, str]]]:
    out = collections.defaultdict(list)
    if KNOWLEDGE.exists():
        for line in KNOWLEDGE.read_text(encoding="utf-8").splitlines():
            k = json.loads(line)
            if k["entity_id"] in ids:
                out[k["entity_id"]] += [(s["title"], s["qid"], s["url"]) for s in k["subjects"]]
    return out


def place_phrases(name: str, skip: set[str]) -> set[str]:
    """Proper-noun runs of two or more words ("Ngã ba Đồng Lộc" -> "Đồng Lộc"), without unit names in `skip`."""
    out = set()
    for piece in re.split(r"[(),;/–—-]", name):
        run: list[str] = []
        for word in piece.split() + [""]:
            if word[:1].isupper():
                run.append(word)
                continue
            while run and fold(run[0]) in {"khu", "tuong", "dai", "bia", "mo", "nghia", "nga", "den", "nha", "cum", "phu", "cong"}:
                run.pop(0)
            if len(run) >= 2:
                phrase = " ".join(run)
                if fold(phrase) not in skip | NOT_PLACE:
                    out.add(phrase)
            run = []
    return out


def complexes(ids: list[str], names: dict[str, str], areas: dict[str, tuple[str, set[str]]]) -> list[dict]:
    """Candidate complexes: entities of one area (district, else province) sharing a place phrase. An
    entity joins only its largest candidate. areas: entity -> (area label, folded unit names to skip)."""
    found = collections.defaultdict(set)
    for eid in ids:
        if eid in areas:
            area, skip = areas[eid]
            for phrase in place_phrases(names[eid], skip):
                found[(area, phrase)].add(eid)
    taken, out = set(), []
    for (area, phrase), members in sorted(found.items(), key=lambda kv: (-len(kv[1]), -len(kv[0][1]), kv[0])):
        free = sorted(members - taken)
        if len(free) > 1:
            taken |= set(free)
            out.append({"key": hashlib.sha1(",".join(free).encode()).hexdigest()[:16], "phrase": phrase, "area": area,
                        "members": free})
    return out


def _dates(items: list[dict], event: str) -> dict[str, list[dict]]:
    out = collections.defaultdict(list)
    for e in items:
        if fold(event) in fold(e["text"]):
            for d, m, y in DATE.findall(e["text"]):
                if 1 <= int(d) <= 31 and 1 <= int(m) <= 12:
                    out[f"{int(d)}/{int(m)}/{y}"].append(e)
    return out


def flow(nodes, edges, entities, ids, evidence, answered, ner=None, text=None, wiki=None) -> tuple[dict, dict, dict]:
    ids = {e for e in ids if "entity:" + e in nodes}
    names = {e: nodes["entity:" + e]["label"] for e in ids}
    text = sentences(ids) if text is None else text
    wiki = wiki_subjects(ids) if wiki is None else wiki
    in_name = name_persons(names, ner)
    stats, seen = collections.Counter(), set()
    questions: dict[str, dict] = {q: {} for q in QUEUES}

    def node(kind: str, key: str, label: str, **extra) -> str:
        nid = f"{kind}:{key}"
        nodes.setdefault(nid, {"id": nid, "kind": {"person": "nguoi"}.get(kind, kind), "label": label,
                               "tenant_id": config.DEFAULT_TENANT, **extra})
        return nid

    def edge(src: str, pred: str, dst: str, source: str, ev: dict) -> None:
        if (src, pred, dst) not in seen and src != dst:
            seen.add((src, pred, dst))
            edges.append({"src": src, "predicate": pred, "dst": dst, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": source, "evidence_text": ev["text"][:400], "evidence_url": ev.get("url", "")})
            stats[pred] += 1

    def given(queue: str, key: str) -> str | None:
        """The answer on /admin: None = not answered, "" = rejected."""
        a = answered.get(queue, {}).get(key)
        if not a:
            return None
        return "" if a["answer"] in ("bo", "no") else a["payload"].get("goi_y", "") if a["answer"] == "dong_y" else a["answer"]

    def ask(queue: str, eid: str, found: dict, **extra) -> None:
        best = max(found, key=lambda v: len({e["url"] for e in found[v]}))
        questions[queue][eid] = {"dia_diem": names[eid], "goi_y": best, "gia_tri_khac": [v for v in found if v != best][:8],
                                 "cau": found[best][0]["text"][:400], "url": found[best][0]["url"], **extra}

    for eid in sorted(ids):
        ent, name = "entity:" + eid, names[eid]
        own = {"text": name, "url": ""}
        items = text.get(eid, [])
        # events
        events = {f"{lead.capitalize()} {what}": own for lead, what in EVENT.findall(name)}
        answer = given("su_kien", eid)
        if answer:
            events.update({answer: {"text": answer, "url": ""}})
        for label, ev in events.items():
            event = node("su_kien", fold(label), label)
            edge(ent, "GAN_VOI", event, "user" if label == answer else "entity_name", ev)
            dates = _dates(items, label.split(" ", 2)[-1] if len(label.split()) > 3 else label)
            when, sure = enrich.decide(dates, min_articles=2)
            if sure:
                nodes[event].setdefault("date", when)
        if not events and answer is None:
            found = collections.defaultdict(list)
            for e in items:
                for lead, what in EVENT.findall(e["text"]):
                    found[f"{lead.capitalize()} {what}"].append(e)
            if found:
                ask("su_kien", eid, found)
        # era
        eras = {era: [own] for era in eras_in(name)}
        named = bool(eras)
        if not eras:
            for e in items:
                for era in eras_in(e["text"]):
                    eras.setdefault(era, []).append(e)
        answer = given("thoi_ky", eid)
        if answer:
            eras, sure = {answer: [{"text": answer, "url": ""}]}, True
        else:
            sure = named or len(eras) == 1 and len({e["url"] for v in eras.values() for e in v}) >= 2
        if eras and answer != "":
            if sure:
                for label, ev in eras.items():
                    source = "user" if answer else "entity_name" if named else "text"
                    edge(ent, "THOI_KY", node("thoi_ky", fold(label), label), source, ev[0])
            else:
                ask("thoi_ky", eid, eras)
        # collectives
        groups = []
        for count, kind in COLLECTIVE.findall(name):
            kind = KIND.get(kind.lower(), kind.lower())
            area = next((e["dst"] for e in edges if e["src"] == ent and e["predicate"] == "LOCATED_IN"), "")
            up = next((e["dst"] for e in edges if e["src"] == area and e["predicate"] == "PART_OF"), area)
            where = up if nodes.get(area, {}).get("kind") == "xa" else area
            label = f"{count} {kind}" + (f" ({nodes[where]['label']})" if where in nodes else "")
            gid = node("tap_the", f"{count}|{fold(kind)}|{where}", label)
            edge(ent, "TUONG_NIEM", gid, "entity_name", own)
            groups.append(gid)
        # people
        people = {}
        for title, qid, url in wiki.get(eid, []):
            people[fold(title)] = (node("person", qid, title), "wikipedia", {"text": title, "url": url})
        for who in (ALIASES.get(fold(w), w) for w in in_name.get(eid, [])):
            people.setdefault(fold(who), (node("person", fold(who), who), "entity_name", own))
        answer = given("nguoi_tuong_niem", eid)
        for who in [w.strip() for w in (answer or "").split(",") if w.strip()]:
            people.setdefault(fold(who), (node("person", fold(who), who), "user", {"text": who, "url": ""}))
        for pid, source, ev in people.values():
            edge(ent, "TUONG_NIEM", pid, source, ev)
            for gid in groups if source == "user" else []:
                edge(pid, "THUOC", gid, source, ev)
        if answer is None:
            found = collections.defaultdict(list)
            for e in items:
                for who in PERSON_CUE.findall(e["text"]):
                    if fold(who) not in people and fold(who) not in fold(name):
                        found[who].append(e)
            if found:
                top = sorted(found, key=lambda w: -len(found[w]))[:10]
                questions["nguoi_tuong_niem"][eid] = {"dia_diem": name, "goi_y": ", ".join(top),
                                                      "cau": found[top[0]][0]["text"][:400], "url": found[top[0]][0]["url"],
                                                      "dinh_dang": "Tên A, Tên B"}
        # sculptor
        found = collections.defaultdict(list)
        for e in (e for e in items if re.search(r"(?i)tượng|phù điêu", e["text"])):
            for who in SCULPTOR.findall(e["text"]):
                found[who].append(e)
        answer = given("tac_gia", eid)
        best, sure = enrich.decide(found, min_articles=2)
        if answer:
            best, sure = answer, True
            found[best] = found.get(best) or [{"text": best, "url": "", "source": "user"}]
        if best and answer != "":
            if sure:
                edge(ent, "TAC_GIA", node("person", fold(best), best), found[best][0]["source"], found[best][0])
            else:
                ask("tac_gia", eid, found)

    # complexes: only the groups a person approved become nodes
    areas = {}
    up = {e["src"]: e["dst"] for e in edges if e["predicate"] == "PART_OF" and e["src"].startswith("admin:")}
    for e in edges:
        eid = e["src"].split(":", 1)[-1]
        if e["predicate"] == "LOCATED_IN" and eid in ids:
            unit = e["dst"]
            area = up.get(unit, unit) if nodes[unit]["kind"] == "xa" else unit
            province = up.get(area, area)
            skip = {fold(nodes[u]["label"]) for u in (area, province) if u in nodes}
            skip |= {fold(f"{nodes[u].get('type', '')} {nodes[u]['label']}") for u in (area, province) if u in nodes}
            label = nodes[area]["label"] + (f", {nodes[province]['label']}" if province != area else "")
            areas.setdefault(eid, (label, skip))
    # A complex is built by itself (user, 27/11: "hỏi thừa, rõ ràng rồi"); a "no" given earlier on /admin
    # still keeps that group apart.
    refused = {k for k, a in answered.get("quan_the", {}).items() if a["answer"] == "no"}
    for g in complexes(sorted(ids), names, areas):
        if g["key"] in refused:
            continue
        cid = node("quan_the", g["key"], "Khu di tích " + g["phrase"])
        for m in g["members"]:
            pred = "SAME_PLACE" if names.get(m, "").lower().startswith(RECORD) else "PART_OF"
            edge("entity:" + m, pred, cid, "name_rule", {"text": f"{names.get(m, m)} | {g['phrase']}, {g['area']}"})
    facts, asked = enrich.add_facts(nodes, edges, ids, evidence, enrich.wikidata_years(ids), answered,
                                    strict=text)
    questions.update(asked)
    return {"nhom_b": dict(stats), "facts_b": facts}, questions, {}
