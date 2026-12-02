"""Part 2 of group_b.py (split under 300 lines, 30/11); import from group_b, not from here."""
from __future__ import annotations

from . import enrich
from .. import config
from ..search.entities import fold
import collections
import re
from .group_b_p1 import ALIASES, COLLECTIVE, EVENT, KIND, PERSON_CUE, QUEUES, RECORD, SCULPTOR, _dates, complexes, eras_in, name_persons, sentences, wiki_subjects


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
