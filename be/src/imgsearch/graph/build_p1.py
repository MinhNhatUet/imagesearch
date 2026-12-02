"""Part 1 of build.py (split under 300 lines, 30/11); import from build, not from here."""
from __future__ import annotations

from . import gazetteer
from .. import config
from .. import records
from ..search.entities import fold
import collections
import hashlib
import json
import re
import unicodedata


VERSION = 1


GRAPH_DIR = config.DATA / "graph"


# Lists that name something other than places, even when an item equals a province name.
NON_PLACE_LISTS = [("giao tinh", "diocese")]


def norm(text: str) -> str:
    """Lower-case word sequence that KEEPS diacritics. Entity names are written with accents,
    and folding them merges different places ("Vĩnh" / "Vinh", "Huệ" / "Huế")."""
    text = unicodedata.normalize("NFC", text.lower())
    return " ".join(re.findall(r"\w+", text))


def _place_index() -> dict[str, tuple[str, str]]:
    """normalised spelling -> (province, evidence kind)."""
    index = {}
    for province in gazetteer.PROVINCES:
        index[norm(province)] = (province, "literal")
        for spelling in gazetteer.SPELLINGS.get(province, []):
            index[norm(spelling)] = (province, "literal")
    for city, province in gazetteer.CITIES.items():
        index.setdefault(norm(city), (province, "gazetteer"))
    return index


PLACES = _place_index()


def find_places(text: str) -> list[tuple[str, str, str, int]]:
    """(province, matched spelling, evidence kind, position) for each place in text, left to right."""
    padded = f" {norm(text)} "
    found, taken = [], []
    for phrase in gazetteer.NOT_PLACES:  # block these spans before matching
        start = padded.find(f" {norm(phrase)} ")
        while start != -1:
            taken.append((start, start + len(norm(phrase)) + 1))
            start = padded.find(f" {norm(phrase)} ", start + 1)
    for spelling in sorted(PLACES, key=len, reverse=True):
        start = padded.find(f" {spelling} ")
        while start != -1:
            # "đường Hạ Long" (Vũng Tàu), "phố Huế" (Hà Nội): a street named after a place is no location.
            street = re.search(r"(?:^| )(?:đường|duong|phố|pho|đại lộ|dai lo)$", padded[:start])
            if not street and not any(a <= start < b for a, b in taken):
                taken.append((start, start + len(spelling) + 1))
                province, evidence = PLACES[spelling]
                found.append((province, spelling, evidence, start))
            start = padded.find(f" {spelling} ", start + 1)
    return sorted(found, key=lambda f: f[3])


def parse_label(label: str) -> dict:
    head = re.sub(r"\s*\(.*$", "", label).strip()
    parts = [p.strip() for p in head.split(" — ")]
    items = []
    for inner in re.findall(r"\(([^)]*)\)", label):
        for item in re.split(r"[,;]", inner):
            item = item.replace("...", "").replace("…", "").strip()
            if 2 <= len(item) <= 40:
                items.append(item)
    return {"type": parts[0], "scope": parts[1] if len(parts) > 1 else None, "items": items}


def note_has_province(note: str) -> bool:
    return any(find_places(p) for p in re.split(r"\s*(?:,|;|—)\s*", note) if p)


def entity_note(name: str) -> str | None:
    m = re.search(r"\(([^)]*)\)\s*$", name)
    return m.group(1).strip() if m else None


ARTICLE_FACTS = config.DATA / "external" / "articles" / "facts.jsonl"


ARTICLE_TARGET = {"PART_OF": "org", "BUILT_BY": "org", "ALIAS": "text", "ADDRESS": "text", "YEAR_BUILT": "year"}


# Kinds of article fact ("strata") search trusts. Defaults: judged on the 2026-11-20 sample (plan
# doc 8.12): year built 12/13, built by 14/15, district/commune named in 2+ articles 12/12. Any other
# kind becomes trusted once a person has judged >= TRUST_MIN_JUDGED samples of it in
# the review queue "article_fact" (PostgreSQL, /admin) with precision >= TRUST_MIN_PRECISION (human in the loop).
# ADDRESS: the user, 2026-11-25 ("chuỗi địa chỉ là đáng tin"); addresses that put the entity in
# another district are dropped by graph.admin_tree.link_addresses.
TRUSTED_DEFAULT = {"YEAR_BUILT", "BUILT_BY", "LOCATED_IN quận/xã, 2+ bài", "ADDRESS"}


TRUST_MIN_JUDGED, TRUST_MIN_PRECISION, SAMPLE_PER_STRATUM = 20, 0.9, 25


def article_judgments() -> dict[str, dict]:
    """id -> {loai, dung}: answers to the review queue "article_fact"."""
    from .. import review
    return {k: {"id": k, "loai": a["payload"].get("loai", ""), "dung": a["answer"]}
            for k, a in review.answers("article_fact").items()}


def trusted_strata(judged: dict[str, dict]) -> set[str]:
    by = collections.defaultdict(list)
    for r in judged.values():
        by[r["loai"]].append(r["dung"] == "1")
    return TRUSTED_DEFAULT | {k for k, v in by.items()
                              if len(v) >= TRUST_MIN_JUDGED and sum(v) / len(v) >= TRUST_MIN_PRECISION}


def add_article_facts(entities: dict, node, edge, edges: list[dict]) -> dict:
    """Edges from article facts; skipped silently when the facts file does not exist."""
    stats = collections.Counter()
    if not ARTICLE_FACTS.exists():
        return {}
    judged = article_judgments()
    trusted = trusted_strata(judged)
    pools = collections.defaultdict(list)  # untrusted stratum -> facts a person could judge
    name_province = {e["src"]: e["dst"] for e in edges
                     if e["predicate"] == "LOCATED_IN" and e["evidence_source"] != "article"}
    for line in ARTICLE_FACTS.open(encoding="utf-8"):
        f = json.loads(line)
        if f["entity_id"] not in entities:
            continue
        enode = "entity:" + f["entity_id"]
        extra = {"evidence_url": f["url"], "n_articles": f.get("n_articles", 1)}
        pred, value = f["predicate"], f["value"]
        if pred == "LOCATED_IN":
            places = find_places(value)
            if places and norm(value).endswith(places[-1][1]) and len(norm(value).split()) - len(places[-1][1].split()) <= 2:
                target = "place:" + fold(places[-1][0])
                if enode in name_province and name_province[enode] != target:
                    stats["conflict_province"] += 1
                    continue
                dst = node(target, "place", places[-1][0])
            else:
                dst = node("admin:" + fold(value), "admin", value)
        else:
            kind = ARTICLE_TARGET.get(pred)
            if kind is None:
                continue
            dst = node(f"{kind}:" + fold(value), kind, value)
        if pred == "LOCATED_IN":
            stratum = "LOCATED_IN tỉnh" if dst.startswith("place:") else \
                f"LOCATED_IN quận/xã, {'2+ bài' if f.get('n_articles', 1) >= 2 else '1 bài'}"
        else:
            stratum = pred
        # Search uses only trusted kinds unless IMGSEARCH_GRAPH_ARTICLE=1 (graph.store).
        confident = stratum in trusted
        edge(enode, pred, dst, "article", f["sentence"], confident=confident, **extra)
        stats[pred] += 1
        stats["confident"] += confident
        if not confident:
            fid = hashlib.sha1(f"{f['entity_id']}|{pred}|{value}|{f['url']}".encode()).hexdigest()[:12]
            if fid not in judged:
                pools[stratum].append({"id": fid, "loai": stratum, "dia_diem": f["entity_name"], "gia_tri": value,
                                       "cau": f["sentence"][:400], "url": f["url"]})
    _write_article_sample(pools, judged)
    stats["trusted_kinds"] = sorted(trusted)
    return dict(stats)


def _write_article_sample(pools: dict[str, list], judged: dict[str, dict]) -> None:
    """Up to SAMPLE_PER_STRATUM unjudged facts per untrusted kind still short of TRUST_MIN_JUDGED,
    picked by id hash so the sample stays stable between runs -> review queue "article_fact"."""
    from .. import review
    done = collections.Counter(r["loai"] for r in judged.values())
    items = {}
    for stratum, pool in sorted(pools.items()):
        need = max(0, TRUST_MIN_JUDGED + 5 - done[stratum])
        for r in sorted(pool, key=lambda r: r["id"])[:min(need, SAMPLE_PER_STRATUM)]:
            items[r["id"]] = {k: v for k, v in r.items() if k != "id"}
    review.put("article_fact", items)


_SUPERLATIVE = re.compile(r"\b(" + "|".join(sorted(gazetteer.SUPERLATIVE_WORDS, key=len, reverse=True))
                          + r") nhất\b((?: [\w-]+){0,3})")


def add_superlatives(images, entities, node, edge) -> dict:
    """entity -SUPERLATIVE-> "<word> nhất" when the page title of the entity's own image calls it
    that ("Nhà thờ Phú Nhai – Tiểu Vương cung Thánh đường lớn nhất Đông Dương"). The text must
    also contain the last two words of the entity's main name ("Phú Nhai"), so a page title about
    something else on the same page is not taken. Search uses these only to rank, not to filter."""
    counts = collections.Counter()
    for r in images:
        for link in r["links"]:
            eid = link["entity_id"]
            core = norm(records.main_name(entities[eid][0])).split()[-2:]
            if len(core) < 2:
                continue
            # Captions are left out: "biển hiệu trên tầng cao nhất" is a position, not a record.
            for source in ("page_title",):
                text = unicodedata.normalize("NFC", (link.get(source) or "").lower())
                if f" {' '.join(core)} " not in f" {norm(text)} ":
                    continue
                for m in _SUPERLATIVE.finditer(text):
                    key = gazetteer.SUPERLATIVE_WORDS[m.group(1)]
                    target = node("superlative:" + fold(key), "superlative", f"{key} nhất")
                    edge("entity:" + eid, "SUPERLATIVE", target, source, link.get(source), scope=m.group(2).strip())
                    counts[key] += 1
    return dict(counts)


def add_wiki_people(entities, node, edge) -> dict:
    """From db/external/wiki/knowledge.jsonl (external.knowledge): entity -COMMEMORATES-> person
    (the person a tomb, temple or memorial is named for, confirmed human on Wikidata) and
    person -CHILD_OF-> father along the Wikidata P22 chain. Evidence: the Wikipedia / Wikidata page."""
    path = config.DATA / "external" / "wiki" / "knowledge.jsonl"
    counts = collections.Counter()
    if not path.exists():
        return {}
    for line in path.read_text(encoding="utf-8").splitlines():
        k = json.loads(line)
        if k["entity_id"] not in entities:
            continue
        for sub in k["subjects"]:
            person = node("person:" + sub["qid"], "person", sub["title"])
            edge("entity:" + k["entity_id"], "COMMEMORATES", person, "entity_name+wikipedia",
                 f"{k['entity_name']} | {sub['url']}")
            counts["COMMEMORATES"] += 1
            child = person
            for anc in sub["ancestors"]:
                father = node("person:" + anc["qid"], "person", anc["label"])
                edge(child, "CHILD_OF", father, "wikidata", f"https://www.wikidata.org/wiki/{child.split(':', 1)[1]} P22")
                child = father
    return dict(counts)


WIKI_YEAR_PROPS = ("P571", "P1619")  # inception, official opening


WIKI_NUMBER_PROPS = {"P2048": "height_m", "P2043": "length_m", "P2049": "width_m", "P2046": "area", "P1083": "capacity"}
