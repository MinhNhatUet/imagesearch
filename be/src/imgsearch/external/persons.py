"""People the graph names, resolved to Wikidata humans (user 28/11: "xây xong entity thì xây người").

Names come from three places:
  - the emperors of db/attributes/manual/dynasties.json;
  - person nodes of db/graph2 that have no QID (newspaper authors, builders, related people);
  - WORSHIPS / COMMEMORATES values once titles are dropped ("vua Minh Mạng" -> "Minh Mạng").
A name is accepted only when a Wikidata item is a human (P31 Q5), its vi/en label or a vi alias equals
the name, and it is tied to Vietnam (P27 Vietnam, or a description naming Việt Nam / a dynasty).
Fathers (P22) are fetched too, up to FATHER_DEPTH generations, so CHILD_OF chains reach the emperors.

Cache: db/external/wikidata/persons/<QID>.json (one slim item each), search answers as in wikidata.py.
Output: db/external/wikidata/persons.json = {"names": {folded name: QID}, "people": {QID: {...}}}.
Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.persons
"""
from __future__ import annotations

import json

from .. import config
from ..graph2.build import TITLE, nf
from . import wikidata as wd

OUT = wd.OUT / "persons.json"
CACHE = wd.OUT / "persons"
PROPS = ("P31", "P22", "P569", "P570", "P106", "P39", "P53", "P27", "P40", "P26", "P25")  # + child, spouse, mother (28/11)
VIETNAM = "Q881"
TIED = ("việt", "vietnam", "đại nam", "đại việt", "annam", "an nam", "nhà nguyễn", "nhà lê", "nhà trần", "nhà lý", "nhà đinh",
        "nhà mạc", "nhà hồ", "tây sơn", "nguyen dynasty", "le dynasty", "tran dynasty", "ly dynasty")
FATHER_DEPTH = 4


def fetch(qids) -> dict[str, dict]:
    """Slim person items by QID: labels, aliases, descriptions and PROPS claims (cached)."""
    out, missing = {}, []
    for q in sorted(set(qids)):
        path = CACHE / f"{q}.json"
        cached = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        if cached is not None and set(cached.get("props", ())) >= set(PROPS):
            out[q] = cached
        else:
            missing.append(q)  # new, or cached before PROPS grew
    for n in range(0, len(missing), 50):
        body = wd._get({"action": "wbgetentities", "ids": "|".join(missing[n:n + 50]),
                        "props": "labels|aliases|descriptions|claims", "languages": "vi|en"})
        for q, item in body.get("entities", {}).items():
            if "missing" in item:
                continue
            slim = {"id": q, "labels": item.get("labels", {}), "aliases": item.get("aliases", {}),
                    "descriptions": item.get("descriptions", {}),
                    "claims": {p: item["claims"][p] for p in PROPS if p in item.get("claims", {})}, "props": list(PROPS)}
            CACHE.mkdir(parents=True, exist_ok=True)
            (CACHE / f"{q}.json").write_text(json.dumps(slim, ensure_ascii=False), encoding="utf-8")
            out[q] = slim
    return out


def values(item: dict, prop: str) -> list:
    out = []
    for c in item.get("claims", {}).get(prop, []):
        v = c.get("mainsnak", {}).get("datavalue", {}).get("value")
        if isinstance(v, dict) and "id" in v:
            out.append(v["id"])
        elif isinstance(v, dict) and "time" in v:
            out.append(v["time"])
    return out


def year(time: str | None) -> int | None:
    """"+1791-05-25T00:00:00Z" -> 1791; BCE dates and unknown precision give None."""
    if not time or not time.startswith("+"):
        return None
    try:
        return int(time[1:5])
    except ValueError:
        return None


def label(item: dict) -> str:
    return (item.get("labels", {}).get("vi") or item.get("labels", {}).get("en") or {}).get("value", item.get("id", ""))


def names_of(item: dict) -> set[str]:
    out = {nf(item.get("labels", {}).get(lang, {}).get("value", "")) for lang in ("vi", "en")}
    out |= {nf(a["value"]) for a in item.get("aliases", {}).get("vi", [])}
    return out - {""}


HONORIFIC = ("vua", "bác", "cụ", "chủ tịch", "hoàng đế", "cựu hoàng", "cựu hòang", "hòang đế", "chúa", "thánh")


def good_alias(alias: str, label: str) -> bool:
    """An alias safe for matching text (28/11: Hồ Chí Minh's Wikidata aliases include "hồ", "nguyễn", "tân trào",
    "chiến thắng", "x"): 3+ real words, or 2 words sharing a word with the label or opening with an honorific."""
    words = [w for w in alias.split() if len(w) >= 2]
    if len(words) >= 3:
        return True
    if len(words) != 2 or len(alias.split()) != 2:
        return False
    return bool(set(words) & set(nf(label).split())) or alias.startswith(HONORIFIC)


def tied_to_vietnam(item: dict) -> bool:
    if VIETNAM in values(item, "P27"):
        return True
    text = " ".join(d.get("value", "") for d in item.get("descriptions", {}).values()).lower()
    return any(t in text for t in TIED)


def resolve(name: str) -> str | None:
    """QID of the Vietnamese human whose label or alias is exactly this name, else None."""
    hits = wd.search(name)
    items = fetch([h["id"] for h in hits])
    key = nf(name)
    for h in hits:
        it = items.get(h["id"])
        if it and "Q5" in values(it, "P31") and key in names_of(it) and tied_to_vietnam(it):
            return h["id"]
    return None


def known_qids() -> dict[str, str]:
    """Person nodes of db/graph2 that already carry a QID: folded label -> QID (kept on every run)."""
    out = {}
    for line in open(config.DATA / "graph2" / "nodes.jsonl", encoding="utf-8"):
        n = json.loads(line)
        if n["kind"] == "person" and n.get("qid"):
            out[nf(n["label"])] = n["qid"]
    return out


def wanted_names() -> set[str]:
    """Names to resolve: emperors, graph person nodes without a QID, title-stripped WORSHIPS/COMMEMORATES values."""
    dyn = json.loads((config.DATA / "attributes" / "manual" / "dynasties.json").read_text(encoding="utf-8"))
    names = {k for key, d in dyn.items() if not key.startswith("_") for k in d["kings"]}
    g2 = config.DATA / "graph2"
    nodes = {n["id"]: n for n in map(json.loads, open(g2 / "nodes.jsonl", encoding="utf-8"))}
    names |= {n["label"] for n in nodes.values() if n["kind"] == "person" and not n.get("qid")}
    for l in open(g2 / "edges.jsonl", encoding="utf-8"):
        e = json.loads(l)
        if e["predicate"] in ("WORSHIPS", "COMMEMORATES") and nodes.get(e["dst"], {}).get("kind") == "value":
            names.add(TITLE.sub("", nodes[e["dst"]]["label"]).strip())
    return {n for n in names if 2 <= len(n.split()) <= 6}


def run() -> dict:
    names = sorted(wanted_names())
    resolved = known_qids()
    for i, name in enumerate(names, 1):
        q = resolve(name)
        if q:
            resolved[nf(name)] = q
        if i % 50 == 0:
            print(f"{i}/{len(names)} names, {len(resolved)} resolved", flush=True)
    people: dict[str, dict] = {}

    def add(items: dict) -> None:
        for q, it in items.items():
            if "Q5" not in values(it, "P31"):
                continue  # a child / spouse value that is not a human item
            people[q] = {"label": label(it), "aliases": sorted(a for a in names_of(it) if good_alias(a, label(it))),
                         "father": (values(it, "P22") or [None])[0], "mother": (values(it, "P25") or [None])[0],
                         "spouses": values(it, "P26"), "children": values(it, "P40"),
                         "birth_year": year((values(it, "P569") or [None])[0]),
                         "death_year": year((values(it, "P570") or [None])[0]),
                         "occupations": values(it, "P106"), "positions": values(it, "P39"), "family": values(it, "P53")}

    core = set(resolved.values())
    todo, depth = set(core), 0
    while todo and depth <= FATHER_DEPTH:  # the people, then their fathers, generation by generation
        add(fetch(todo))
        todo = {p["father"] for q, p in people.items() if p["father"] and p["father"] not in people}
        depth += 1
    # one generation around the people the graph names (28/11 "xây tiếp lớp người"): their children, spouses and
    # mothers, so "con vua Minh Mạng" knows more than the one son Wikidata links by P22
    around = {r for q in core if q in people for k in ("children", "spouses") for r in people[q][k]}
    around |= {people[q]["mother"] for q in core if q in people and people[q]["mother"]}
    add(fetch(around - set(people)))
    # readable labels for occupations, positions and families
    refs = {r for p in people.values() for k in ("occupations", "positions", "family") for r in p[k]}
    refs -= set(people)
    labels = {q: label(it) for q, it in fetch(refs).items()}
    for p in people.values():
        for k in ("occupations", "positions", "family"):
            p[k] = [labels.get(r, r) for r in p[k]]
    OUT.write_text(json.dumps({"names": resolved, "people": people}, ensure_ascii=False, indent=0), encoding="utf-8")
    return {"names": len(names), "resolved": len(resolved), "people_with_fathers": len(people)}


if __name__ == "__main__":
    print(json.dumps(run()))
