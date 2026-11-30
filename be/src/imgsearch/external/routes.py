"""Routes (metro lines, expressways, national roads, ring roads) and the places along them.

User request 2026-11-25: "trường này ở đường này, metro đi qua đường đấy là đi qua trường đấy";
then "làm thêm các tuyến cao tốc các tuyến đường".

  1. Catalog: the route names that occur in approved entity names ("Cầu cạn cao tốc Long Thành -
     Dầu Giây", "Ga Thái Hà tuyến Cát Linh", "Quốc lộ 20 Dầu Giây – Đà Lạt") are turned into exact
     Wikipedia titles ("Đường cao tốc Long Thành – Dầu Giây", "Quốc lộ 20", "Tuyến 2A (Đường sắt đô
     thị Hà Nội)"); redirects to the page give more names for the route.
  2. From the page text (sentences that describe the course: "chạy dọc theo", "đi qua", "theo
     đường" ...): the streets it runs along, its stations, and the provinces / districts / communes
     it crosses. Each item keeps the sentence it came from.
  3. Places: MEMBERS are entities named after the route (a viaduct, a station, a rest stop);
     ALONG are entities whose own name or address names one of the route's streets, in one of its
     provinces ("Tòa nhà Coninco Tower (Cát Linh, Hà Nội)" is along line 2A).

Streets and admin units are read by rules from free text, so they go to the user for checking
(db/eval/judging/routes_*.html) before search uses ALONG links; MEMBERS come from names alone.

Output: db/external/routes/routes.jsonl (one route per line), stats.json.
Run:    PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.external.routes
"""
from __future__ import annotations

import collections
import json
import re
import sys
import unicodedata

from .. import config, records
from ..graph import gazetteer
from ..search.entities import fold
from .knowledge import _cached, WP_API, wp_fulltext, wp_pages

OUT = config.DATA / "external" / "routes"
METRO = {  # how entity names refer to each line -> its page
    "Tuyến 2A (Đường sắt đô thị Hà Nội)": ["cat linh ha dong", "tuyen 2a", "metro 2a", "metro cat linh", "ga metro cat linh",
                                          "tuyen cat linh"],
    "Tuyến 3 (Đường sắt đô thị Hà Nội)": ["nhon ga ha noi", "metro nhon", "tuyen nhon", "tuyen 3 ha noi", "metro so 3"],
    "Tuyến 1 (Đường sắt đô thị Thành phố Hồ Chí Minh)": ["ben thanh suoi tien", "metro so 1", "tuyen metro so 1", "tuyen 1 tp hcm",
                                                         "metro ben thanh", "metro tuyen 1"],
}
COURSE = re.compile(r"chạy dọc|dọc theo|đi theo|theo (?:trục )?đường|đi qua|chạy qua|qua địa phận|điểm đầu|điểm cuối|"
                    r"bắt đầu (?:từ|tại)|kết thúc (?:tại|ở)|hướng tuyến|vượt (?:trên|qua)|rẽ theo", re.I)
STREET = re.compile(r"(?:các phố|các đường|trục đường|phố|đường|xa lộ|đại lộ|quốc lộ)\s+((?:[A-ZĐÀ-Ỹ0-9][\w]*\s?){1,4})", re.U)
LISTED = re.compile(r"(?:các phố|các đường|trục đường)\s+([^.;:()]+?)(?:\s+(?:tới|đến|và kết thúc|rồi|sau đó)|[.;()]|$)", re.U)
STATION = re.compile(r"\bga\s+((?:[A-ZĐÀ-Ỹ][\w]*\s?){1,4})", re.U)
ADMIN = re.compile(r"\b(quận|huyện|thị xã|phường|xã|thị trấn)\s+((?:[A-ZĐÀ-Ỹ0-9][\w]*\s?){1,4})", re.U)
NOT_NAMES = {"Hà", "Nội", "Trong", "Tuyến", "Ga", "Đường", "Phố", "Sau", "Hiện", "Dự", "Theo"}


def _nfc(text: str) -> str:
    return unicodedata.normalize("NFC", text)


def _clean(name: str) -> str:
    words = [w for w in name.strip().split() if w]
    while words and words[-1] in NOT_NAMES:
        words.pop()
    return " ".join(words)


def candidate_titles(entity_name: str) -> list[str]:
    """Exact Wikipedia titles a route mentioned in an entity name may have."""
    name = _nfc(records.main_name(entity_name))
    f = " " + re.sub(r"[-–—]", " ", fold(name)) + " "
    out = [title for title, keys in METRO.items() if any(f" {k} " in f for k in keys)]
    m = re.search(r"cao tốc\s+([A-ZĐÀ-Ỹ][^()\-–—,]*?)\s*[-–—]\s*([A-ZĐÀ-Ỹ][^()\-–—,]*?)(?:\s*[-–—]\s*([A-ZĐÀ-Ỹ][^()\-–—,]*?))?\s*(?:\(|,|$| đoạn| ra | trên)", name)
    if m:
        ends = [e.strip() for e in m.groups() if e]
        out.append("Đường cao tốc " + " – ".join(ends))
        for a, b in zip(ends, ends[1:]):
            out.append(f"Đường cao tốc {a} – {b}")
    if re.search(r"cao tốc\s+Bắc\s*[-–]\s*Nam", name):
        out.append("Đường cao tốc Bắc – Nam phía Đông")
    for n in re.findall(r"(?:Quốc lộ|QL)\s*(\d+[A-Z]?)", name):
        out.append(f"Quốc lộ {n}")
    if re.search(r"Vành đai\s*3", name):
        out.append("Đường vành đai 3 (Hà Nội)" if "Hồ Chí Minh" not in name and "HCM" not in name
                   else "Đường vành đai 3 (Thành phố Hồ Chí Minh)")
    if re.search(r"Vành đai\s*2", name):
        out.append("Đường vành đai 2 (Hà Nội)")
    if "Xa lộ Hà Nội" in name:
        out.append("Xa lộ Hà Nội")
    return list(dict.fromkeys(out))


def redirects(title: str) -> list[str]:
    data = _cached({"action": "query", "titles": title, "prop": "redirects", "rdlimit": "max"}, WP_API)
    pages = data.get("query", {}).get("pages", {})
    return [r["title"] for p in pages.values() for r in p.get("redirects", [])]


def course(text: str) -> dict:
    """Streets, stations and admin units named in the sentences that describe the route's course."""
    streets, stations, admins, provinces = {}, {}, {}, {}
    for sent in re.split(r"(?<=[.!?])\s+|\n", text):
        if not COURSE.search(sent):
            continue
        ev = sent.strip()[:300]
        for m in LISTED.finditer(sent):
            for part in re.split(r"\s*(?:,|–|-|—|và)\s*", m.group(1)):
                part = _clean(part)
                if part and part[:1].isupper() and len(part.split()) <= 4:
                    streets.setdefault(part, ev)
        for m in STREET.finditer(sent):
            part = _clean(m.group(1))
            if part and len(part) > 1:
                streets.setdefault(part, ev)
        for m in STATION.finditer(sent):
            part = _clean(m.group(1))
            if part:
                stations.setdefault(part, ev)
        for m in ADMIN.finditer(sent):
            part = _clean(m.group(2))
            if part:
                admins.setdefault(f"{m.group(1)} {part}", ev)
        for p in gazetteer.PROVINCES:
            if p in sent:
                provinces.setdefault(p, ev)
    return {"streets": streets, "stations": stations, "admins": admins, "provinces": provinces}


def station_list(text: str) -> dict:
    """Station names from the "Danh sách nhà ga" / "Nhà ga" sections, one per line."""
    out, take = {}, False
    for line in text.splitlines():
        h = re.match(r"^=+\s*(.*?)\s*=+$", line.strip())
        if h:
            take = bool(re.search(r"nhà ga|danh sách.*ga|hướng tuyến", h.group(1), re.I))
            continue
        if take:
            for m in STATION.finditer(line):
                name = _clean(m.group(1))
                if name:
                    out.setdefault(name, line.strip()[:200])
    return out


def build() -> dict:
    ents = {}
    for r in records.load_images():
        for link in r["links"]:
            ents.setdefault(link["entity_id"], {"entity_id": link["entity_id"], "entity_name": link["entity_name"]})
    wanted = collections.defaultdict(set)
    for eid, e in ents.items():
        for t in candidate_titles(e["entity_name"]):
            wanted[t].add(eid)
    pages = wp_pages(sorted(wanted))
    # Provinces of each entity (graph LOCATED_IN, plus the province named in the entity's own name).
    places_of = collections.defaultdict(set)
    gpath = config.DATA / "graph" / "edges.jsonl"
    nodes = {}
    if gpath.exists():
        nodes = {json.loads(l)["id"]: json.loads(l) for l in (config.DATA / "graph" / "nodes.jsonl").open(encoding="utf-8")}
        for line in gpath.open(encoding="utf-8"):
            e = json.loads(line)
            if e["predicate"] == "LOCATED_IN" and e["dst"].startswith("place:") and e["src"].startswith("entity:"):
                places_of[e["src"].split(":", 1)[1]].add(nodes.get(e["dst"], {}).get("label", ""))
    addresses = collections.defaultdict(list)
    if gpath.exists():
        for line in gpath.open(encoding="utf-8"):
            e = json.loads(line)
            if e["predicate"] == "ADDRESS" and e["src"].startswith("entity:"):
                addresses[e["src"].split(":", 1)[1]].append(nodes.get(e["dst"], {}).get("label", ""))
    routes = {}
    for asked, eids in wanted.items():
        page = pages.get(asked)
        if not page:
            continue
        r = routes.setdefault(page["title"], {"route_id": "route:" + fold(page["title"]), "title": page["title"],
                                              "url": page.get("url", ""), "qid": page.get("qid"), "asked_as": [],
                                              "members": set()})
        r["asked_as"].append(asked)
        r["members"] |= eids
    counts = collections.Counter()
    OUT.mkdir(parents=True, exist_ok=True)
    with (OUT / "routes.jsonl").open("w", encoding="utf-8") as fh:
        for title, r in sorted(routes.items()):
            text = wp_fulltext(title)
            c = course(text)
            stations = {**station_list(text), **c["stations"]}
            names = [title] + redirects(title)
            provinces = set(c["provinces"]) | {p for eid in r["members"] for p in places_of.get(eid, ())}
            # ALONG: a route street named in the entity's own name or address, in one of the route's provinces.
            along = []
            street_keys = {s: " " + fold(s) + " " for s in c["streets"] if len(fold(s).split()) >= 2}
            for eid, e in ents.items():
                if eid in r["members"]:
                    continue
                texts = [e["entity_name"]] + addresses.get(eid, [])
                hay = " " + " ".join(fold(t) for t in texts) + " "
                hit = next((s for s, k in street_keys.items() if k in hay), None)
                if hit and (not provinces or places_of.get(eid, set()) & provinces or
                            any(fold(p) in hay for p in provinces)):
                    along.append({"entity_id": eid, "entity_name": e["entity_name"], "via": hit})
            out = {"route_id": r["route_id"], "title": title, "url": r["url"], "qid": r["qid"], "names": names,
                   "asked_as": sorted(set(r["asked_as"])), "provinces": sorted(provinces),
                   "streets": [{"name": k, "evidence": v} for k, v in c["streets"].items()],
                   "stations": [{"name": k, "evidence": v} for k, v in stations.items()],
                   "admins": [{"name": k, "evidence": v} for k, v in c["admins"].items()],
                   "members": [{"entity_id": e, "entity_name": ents[e]["entity_name"]} for e in sorted(r["members"])],
                   "along": along}
            counts["routes"] += 1
            counts["members"] += len(out["members"])
            counts["along"] += len(along)
            counts["streets"] += len(out["streets"])
            fh.write(json.dumps(out, ensure_ascii=False) + "\n")
    stats = {**counts, "titles_asked": len(wanted), "titles_found": sum(t in pages for t in wanted)}
    (OUT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False))
    sys.exit(0)
