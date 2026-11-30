"""Derived attributes: added fields only, kept apart from the synced records.

Nothing here deletes, merges or rewrites entities or images. A shared place id is a
new field; every entity keeps its own id and its own images.

Outputs (db/attributes/):
  entities.jsonl   per entity: place_id, place_confidence, note fields, province
  images.jsonl     per image: view tags with the caption words that triggered them
  place_review.csv place groups the rules could not decide, for a person to check.
                   Answers already typed in it are read back and kept on every rebuild.
  manual/place_answers.csv   durable copy of those answers (entity_id -> yes/no)
  manual/place_same.json     place ids a person said are one place, e.g. the three Phú Nhai keys
  stats.json       counts and the rule version

Attributes
  place_id        Entities that are the same real place written differently share one id.
                  Key = main name (parentheses and a trailing province removed), split further
                  when the provinces found in the names disagree. confidence:
                    single     the only entity with that key
                    same       all notes agree or are absent (e.g. "Bưu điện Trung Tâm SG" x4)
                    review     notes differ in a way the rules cannot judge; listed in place_review.csv
                    confirmed  a person answered yes (1) or listed the group in place_same.json
                    separate   a person answered no (2): the entity gets its own place id
  note_*          The text in the entity's trailing parentheses, split on "," "—" "–" "/":
                    note_places     segments that are provinces or known cities
                    note_districts  segments starting with Q., Quận, Huyện, Phường, TP, Thị xã, xã
                    note_other      everything else (other names, roles, descriptors), verbatim
  province        Right-most province in the whole entity name (same rule as the graph builder).
  view tags       From the image's approved captions (mo_ta) by keyword rules, with evidence:
                    mat_tien, toan_canh, tren_cao, noi_that, can_canh, ban_dem, co_nguoi, phoi_canh

Run:  PYTHONPATH=be/src python3 -m imgsearch.attributes.build
"""
from __future__ import annotations

import collections
import csv
import json
import re

from .. import config, records
from ..graph.build import find_places
from ..search.entities import fold

VERSION = 2
REVIEW_COLUMN = "same_place (yes/no)"
def load_answers() -> dict[str, str]:
    """entity id -> yes / no: answers to the review queue "place" (PostgreSQL, /admin)."""
    from .. import review
    return {e: a["answer"] for e, a in review.answers("place").items()}


def load_same_groups() -> list[list[str]]:
    path = OUT / "manual" / "place_same.json"
    if not path.exists():
        return []
    return [g["place_ids"] for g in json.loads(path.read_text(encoding="utf-8"))["groups"]]
OUT = config.DATA / "attributes"

VIEW_RULES = {
    "mat_tien": r"\b(mặt tiền|cổng chính|cổng vào|lối vào|biển hiệu|bảng hiệu|cửa hàng nhìn từ ngoài)\b",
    "toan_canh": r"\b(toàn cảnh|bao quát|tổng thể|panorama)\b",
    "tren_cao": r"\b(từ trên cao|nhìn từ trên|góc nhìn trên cao|flycam|drone|trên không)\b",
    "noi_that": r"\b(nội thất|bên trong|không gian trong|sảnh|phòng ngủ|phòng khách|phòng học|quầy|kệ)\b",
    "can_canh": r"\b(cận cảnh)\b",
    "ban_dem": r"\b(ban đêm|về đêm|buổi tối|đêm|ánh đèn|lên đèn)\b",
    "co_nguoi": r"\b(người dân|du khách|khách hàng|học sinh|trẻ em|các bé|công nhân|nhân viên|đám đông|người)\b",
    "phoi_canh": r"\b(phối cảnh|bản vẽ|mô hình|sơ đồ|bản đồ)\b",
}
VIEW_PATTERNS = {tag: re.compile(rx, re.IGNORECASE) for tag, rx in VIEW_RULES.items()}
DISTRICT = re.compile(r"^(q\.|quận|huyện|phường|p\.|tp\.?|thành phố|thị xã|thị trấn|tt\.|xã)\s*", re.IGNORECASE)


def view_tags(text: str) -> dict[str, str]:
    """tag -> the words that triggered it."""
    out = {}
    for tag, pattern in VIEW_PATTERNS.items():
        m = pattern.search(text)
        if m:
            out[tag] = m.group(0)
    return out


def parse_note(name: str) -> dict:
    m = re.search(r"\(([^)]*)\)\s*$", name)
    fields = {"note": m.group(1).strip() if m else None, "note_places": [], "note_districts": [], "note_other": []}
    if not m:
        return fields
    for segment in re.split(r"\s*(?:,|—|–|/)\s*", m.group(1)):
        segment = segment.strip()
        if not segment:
            continue
        places = find_places(segment)
        if places and fold(segment) == fold(places[0][1]):
            fields["note_places"].append(places[0][0])
        elif DISTRICT.match(segment):
            fields["note_districts"].append(segment)
        else:
            fields["note_other"].append(segment)
    return fields


def place_key(name: str) -> str:
    """Main name without parentheses and without a trailing province ("…, Nam Định")."""
    key = fold(records.main_name(name))
    for province, spelling, _, _ in reversed(find_places(records.main_name(name))):
        sp = fold(spelling)
        if key.endswith(" " + sp) and len(key) > len(sp) + 4:
            key = key[: -len(sp) - 1].strip()
            break
    return key


ADDRESSES = config.INPUTS / "entity_dia_chi_day_du.csv"


def address_area() -> dict[str, str]:
    """entity -> its district (else province) from the user's address file; "" when it has neither."""
    if not ADDRESSES.exists():
        return {}
    with ADDRESSES.open(encoding="utf-8-sig", newline="") as fh:
        return {r["entity_id"]: f"{r['tinh_thanh'].strip()}|{r['huyen_quan'].strip()}" for r in csv.DictReader(fh)}


def same_area(members: list[str], area: dict[str, str]) -> bool:
    """User, 27/11: namesakes in the same province (or district) are one place. Every member needs a
    province; a district, when two members both give one, must agree too."""
    got = [area.get(e, "|").split("|") for e in members]
    if not all(p for p, _ in got) or len({p for p, _ in got}) != 1:
        return False
    return len({d for _, d in got if d}) <= 1


def build() -> dict:
    images = records.load_images()
    entities, images_of = {}, collections.Counter()
    for r in images:
        for link in r["links"]:
            entities[link["entity_id"]] = link["entity_name"]
            images_of[link["entity_id"]] += 1

    rows = {}
    for eid, name in entities.items():
        places = find_places(name)
        rows[eid] = {"entity_id": eid, "entity_name": name, "province": places[-1][0] if places else None,
                     **parse_note(name)}

    groups = collections.defaultdict(list)
    for eid, name in entities.items():
        groups[place_key(name)].append(eid)
    answers = load_answers()
    area = address_area()
    review = []
    for key, eids in groups.items():
        # Split a name group by province when provinces disagree; entities without one join
        # the group only if the group has a single province.
        by_province = collections.defaultdict(list)
        for eid in eids:
            by_province[rows[eid]["province"]].append(eid)
        known = [p for p in by_province if p]
        if len(known) > 1:
            parts = [(p, by_province[p]) for p in known]
            if by_province.get(None):
                parts.append((None, by_province[None]))
        else:
            parts = [(known[0] if known else None, eids)]
        for province, members in parts:
            place_id = "place:" + key + (f"|{fold(province)}" if province and len(known) > 1 else "")
            if len(members) == 1:
                confidence = "single"
            else:
                others = {tuple(sorted(fold(x) for x in rows[e]["note_other"])) for e in members}
                confidence = "same" if len(others) <= 1 or all(not o for o in others if o != ()) else "review"
                if len(known) > 1 and province is None:
                    confidence = "review"  # no province while namesakes are in different provinces
                if confidence == "review" and same_area(members, area):
                    confidence = "same"
            for e in members:
                rows[e]["place_id"] = place_id
                rows[e]["place_confidence"] = confidence
            if confidence == "review":
                for e in sorted(members):
                    review.append({"place_id": place_id, "entity_id": e, "entity_name": entities[e],
                                   "images": images_of[e], "answer": answers.get(e, "")})

    # Human decisions. Groups a person declared one place share the first listed id.
    for group in load_same_groups():
        target = group[0]
        for r in rows.values():
            if r["place_id"] in group:
                r["place_id"] = target
                r["place_confidence"] = "confirmed"
    for eid, answer in answers.items():
        if eid not in rows:
            continue
        if answer == "yes":
            rows[eid]["place_confidence"] = "confirmed"
        else:
            rows[eid]["place_id"] = f"{rows[eid]['place_id']}#{eid[:8]}"
            rows[eid]["place_confidence"] = "separate"

    image_rows = []
    for r in images:
        captions = " ".join(l["mo_ta"] for l in r["links"])
        image_rows.append({"image_id": r["image_id"], "view": view_tags(captions)})

    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "entities.jsonl").write_text("".join(json.dumps(rows[e], ensure_ascii=False) + "\n" for e in sorted(rows)),
                                        encoding="utf-8")
    (OUT / "images.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in image_rows),
                                      encoding="utf-8")
    from .. import review as inbox
    inbox.put("place", {r["entity_id"]: {k: r[k] for k in ("place_id", "entity_name", "images")}
                        for r in review if not r["answer"]})
    place_sizes = collections.Counter(r["place_id"] for r in rows.values())
    stats = {
        "version": VERSION, "entities": len(rows), "places": len(place_sizes),
        "places_with_several_entities": sum(1 for c in place_sizes.values() if c > 1),
        "confidence": dict(collections.Counter(r["place_confidence"] for r in rows.values())),
        "entities_with_province": sum(1 for r in rows.values() if r["province"]),
        "entities_with_note": sum(1 for r in rows.values() if r["note"]),
        "images": len(image_rows),
        "view_tags": dict(collections.Counter(t for r in image_rows for t in r["view"])),
        "images_with_any_view_tag": sum(1 for r in image_rows if r["view"]),
        "review_rows": len(review),
        "review_answered": sum(1 for r in review if r["answer"]),
    }
    (OUT / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=1))
