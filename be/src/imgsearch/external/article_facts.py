"""Extract facts about an entity from its source article with offline NER + cue-word rules.

No LLM and no network. Input: db/external/articles/pages.jsonl (from external.articles).
Output (db/external/articles/):
  facts.jsonl              one fact per line, with the sentence it came from
  judging/facts_pilot.csv  the same facts for a person to mark 1 (right) / 2 (wrong)

Only sentences that mention the entity (its main name, the text in its parentheses, or
the main name without a leading generic word such as "Nhà thờ", "Bãi") are used, so
facts about other places in the same article are not attached to it.

Predicates
  LOCATED_IN   an administrative unit (xã/phường/quận/huyện/thị xã/thành phố/tỉnh … or a
               province name) found by NER in a mentioning sentence
  ADDRESS      street address by pattern ("số 12 đường …, phường …, quận …")
  PART_OF      "thuộc / trực thuộc / nằm trong / của" + an NER organisation or non-administrative place
  ALIAS        "còn gọi là / tên cũ là / tên gọi khác là …"
  BUILT_BY     "do <ORG/PER> đầu tư / xây dựng / thiết kế / quản lý", "chủ đầu tư là <ORG>"
  YEAR_BUILT   "xây dựng / khởi công / khánh thành / hoàn thành / thành lập (vào) năm 1866"

NER model: NlpHUST/ner-vietnamese-electra-base (VLSP 2016 labels), CPU.

Run:  PYTHONPATH=be/src python3 -m imgsearch.external.article_facts [--judge facts_pilot]
"""
from __future__ import annotations

import csv
import json
import os
import re

from .. import records
from ..graph import gazetteer
from ..search.entities import fold
from .articles import OUT

NER_MODEL = "NlpHUST/ner-vietnamese-electra-base"
GENERIC_HEADS = ["nhà thờ", "chùa", "đền", "bãi", "cửa hàng", "tòa nhà", "toà nhà", "khu", "trường", "chợ",
                 "cảng", "bến", "sân", "công viên", "bệnh viện", "khách sạn", "nhà hàng", "trung tâm", "cầu",
                 "tượng đài", "đình", "nghĩa trang", "bảo tàng", "nhà máy", "trạm", "bưu điện", "nhà ga", "ga"]
ADMIN = r"(?:xã|phường|thị trấn|quận|huyện|thị xã|thành phố|tp\.?|tỉnh|q\.|p\.)"
ADMIN_RE = re.compile(rf"^{ADMIN}\s", re.I)
PROVINCES = {fold(p) for p in gazetteer.PROVINCES} | {fold(s) for v in gazetteer.SPELLINGS.values() for s in v}
CITIES = {fold(c) for c in gazetteer.CITIES} | {"ha long", "buon me", "ban me", "sai gon"}
LOC_CUES = re.compile(r"(?:nằm (?:ở|tại|trên|trong|giữa)|tọa lạc(?: tại| ở)?|toạ lạc(?: tại| ở)?|tại|ở|thuộc|địa bàn|"
                      r"địa chỉ:?|vị trí:?|[(,–-])\s*$", re.I)
NOT_LOC_CUES = re.compile(r"(?:từ|cách|đến|tới|về|theo|sang|với|như|của)\s+$", re.I)
PART_CUES = re.compile(r"(?:trực thuộc|thuộc về|thuộc|nằm trong|là một phần của|của)\s*$", re.I)
BUILT_CUE = re.compile(r"^\s*(?:làm\s+)?(?:đầu tư|xây dựng|thiết kế|quản lý|thi công|vận hành)", re.I)
OWNER_CUE = re.compile(r"(?:chủ đầu tư(?:\s+là)?|do)\s*$", re.I)
ALIAS_RE = re.compile(r"(?:còn được gọi là|còn gọi là|hay còn gọi là|tên gọi khác là|tên cũ là|trước đây là|"
                      r"tên cũ|thường gọi là)\s+[\"“']?([^,.;:\"”()]{3,60})", re.I)
YEAR_RE = re.compile(r"(xây dựng|khởi công|khánh thành|hoàn thành|thành lập|xây|khởi dựng|đặt viên đá đầu tiên)"
                     r"(?:\s+(?:vào|từ|trong))?(?:\s+(?:khoảng|cuối|đầu|giữa))?(?:\s+(?:thế kỷ\s+\w+|năm))?\s+"
                     r"(1[5-9]\d\d|20[0-2]\d)", re.I)
ADDRESS_RE = re.compile(r"((?:số\s*)?\d+[A-Za-z]?(?:[/-]\d+[A-Za-z]?)*\s+(?:đường|phố|đại lộ)?\s*[A-ZĐÀ-Ỹ][^,.;()]{2,40}"
                        rf"(?:,\s*{ADMIN}\s*[^,.;()]{{2,30}}){{1,3}})")
SENT_SPLIT = re.compile(r"(?<=[.!?…])\s+(?=[A-ZĐÀ-Ỹ\"“])|\n+")


def mention_keys(entity_name: str) -> list[str]:
    main = records.main_name(entity_name)
    keys = {fold(main)}
    note = re.search(r"\(([^)]*)\)\s*$", entity_name)
    if note:
        # Only other names, not the places or roles written in the note ("Xuân Trường", "đền thánh").
        keys |= {fold(p) for p in re.split(r"[,—–/]", note.group(1))
                 if len(p.split()) >= 3 and not ADMIN_RE.match(p.strip().lower() + " ")}
    low = main.lower()
    for head in GENERIC_HEADS:
        if low.startswith(head + " ") and len(main.split()) - len(head.split()) >= 2:
            keys.add(fold(main[len(head):]))
    # Proper-noun runs of the name ("Bể bơi Khách sạn Sofitel Metropole Hà Nội" -> "sofitel metropole hà nội",
    # "Bãi container cảng Cái Lân" -> "cái lân"); the first word is skipped because names start upper-case.
    words = main.split()
    run: list[str] = []
    for w in words[1:] + [""]:
        if w[:1].isupper() or (run and w[:1].isdigit()):
            run.append(w)
        else:
            if run:
                keys.add(fold(" ".join(run)))
            run = []
    for place in sorted(PROVINCES | CITIES, key=len, reverse=True):  # drop a trailing province or city
        for k in list(keys):
            if k.endswith(" " + place):
                keys.add(k[: -len(place)].strip())
    return sorted(k for k in keys if k not in PROVINCES | CITIES and (len(k.split()) >= 2 or len(k) >= 7))


def mentions(sentence: str, keys: list[str]) -> bool:
    f = f" {fold(sentence)} "
    return any(f" {k} " in f for k in keys)


def is_admin(span: str) -> bool:
    return bool(ADMIN_RE.match(span.lower())) or fold(span) in PROVINCES


def pick(sentences: list[str], keys: list[str], header: str = "", neighbours: bool = False) -> set[int]:
    """Sentences NER reads: the article header and the intro under it (`header`) and every sentence that mentions
    the entity. The sentence before / after (neighbours=True) is for showing context only: as NER input it brought
    in facts about other places (year built 0.92 -> 0.60 on the 24/11 sample); user chose header + mentions (1a)."""
    head = {fold(x) for x in SENT_SPLIT.split(header) if x.strip()}
    out = {i for i, s in enumerate(sentences) if fold(s) in head}
    for i, s in enumerate(sentences):
        if mentions(s, keys):
            out |= {j for j in ((i - 1, i, i + 1) if neighbours else (i,)) if 0 <= j < len(sentences)}
    return out


def header_of(text: str) -> str:
    """Header line (title · source · date) + the intro line under it, as the shared extraction writes them."""
    return "\n".join(text.split("\n")[:2])


def extract_page(page: dict, ner) -> list[dict]:
    keys = mention_keys(page["entity_name"])
    sentences = [s.strip() for s in SENT_SPLIT.split((page.get("title") or "") + ".\n" + page["text"]) if 20 <= len(s.strip()) <= 600]
    picked = [sentences[i] for i in sorted(pick(sentences, keys, page.get("header") or ""))]
    facts = []

    def add(pred, value, sentence, method, label=None):
        value = " ".join(value.strip(" ,.;:-–—\"“”'").split())
        if len(value) < 2 or fold(value) in keys or any(fold(value) == k for k in keys):
            return
        facts.append({"entity_id": page["entity_id"], "entity_name": page["entity_name"], "predicate": pred,
                      "value": value, "ner_label": label, "method": method, "sentence": sentence, "url": page["url"]})

    for s, spans in zip(picked, ner(picked) if picked else []):
        for m in ALIAS_RE.finditer(s):
            add("ALIAS", m.group(1), s, "regex")
        for m in YEAR_RE.finditer(s):
            add("YEAR_BUILT", m.group(2), s, "regex")
        for m in ADDRESS_RE.finditer(s):
            add("ADDRESS", m.group(1), s, "regex")
        for sp in spans:
            word, label = s[sp["start"]:sp["end"]], sp["entity_group"]
            if float(sp["score"]) < 0.7 or mentions(word, keys) and fold(word) in keys:
                continue
            before, after = s[: sp["start"]], s[sp["end"]:]
            if label == "LOCATION" and is_admin(word) and LOC_CUES.search(before[-30:]) \
                    and not NOT_LOC_CUES.search(before[-12:]):
                add("LOCATED_IN", word, s, "ner", label)
            elif label in ("ORGANIZATION", "LOCATION") and not is_admin(word) and fold(word) != "viet nam" \
                    and PART_CUES.search(before[-25:]):
                add("PART_OF", word, s, "ner+cue", label)
            elif label in ("ORGANIZATION", "PERSON") and (OWNER_CUE.search(before[-25:]) and BUILT_CUE.search(after[:30])
                                                         or re.search(r"chủ đầu tư(?:\s+là)?\s*$", before[-25:], re.I)):
                add("BUILT_BY", word, s, "ner+cue", label)
    seen, out = set(), []
    for f in facts:
        k = (f["predicate"], fold(f["value"]))
        if k not in seen:
            seen.add(k)
            out.append(f)
    return out


def load_ner():
    import torch
    from transformers import pipeline
    torch.set_num_threads(int(os.environ.get("IMGSEARCH_NER_THREADS", "6")))
    pipe = pipeline("token-classification", model=NER_MODEL, aggregation_strategy="simple", device=-1)
    return lambda sentences: pipe(sentences, batch_size=8)


PRED_VI = {"LOCATED_IN": "nằm ở", "ADDRESS": "địa chỉ", "PART_OF": "thuộc về", "ALIAS": "tên khác",
           "BUILT_BY": "do ai đầu tư/xây", "YEAR_BUILT": "năm xây/khánh thành"}


def run(judge_name: str | None = None) -> dict:
    """Facts for every (fetched page, approved entity on that page). A fact found in several
    articles is kept once, with the number of articles that support it."""
    import collections

    from .articles import page_entities
    def ok_pages():
        """Every page with text, from all passes (first fetch, recall, retry, HTML fallback);
        the longest text per URL (articles.text_pages)."""
        from .articles import text_pages
        yield from text_pages().items()

    import sys
    import time

    entities_of = page_entities()
    # Checkpoint: one line per finished (page, entity) pair, so a killed run resumes where it stopped.
    ckpt = OUT / "facts_raw.jsonl"
    done = {}
    if ckpt.exists():
        for line in ckpt.open(encoding="utf-8"):
            try:
                r = json.loads(line)
            except json.JSONDecodeError:  # a line cut off when the run was killed
                continue
            done[(r["url"], r["entity_id"])] = r
    from .articles import SHARED_NER
    if SHARED_NER.exists():  # NER loc_anh already ran on the shared text (with header): use it, do not recompute
        for line in SHARED_NER.open(encoding="utf-8"):
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            ent = next((e for e in entities_of.get(r["url"], []) if e["entity_id"] == r["entity_id"]), None)
            if ent:  # approved pairs only; facts get the fields extract_page gives them
                done[(r["url"], r["entity_id"])] = {**r, "facts": [{**f, "entity_name": ent["entity_name"]} for f in r["facts"]]}
    ner = None
    pairs = mentioned = n_pages = 0
    t0 = time.monotonic()
    with ckpt.open("a", encoding="utf-8") as out:
        for url, page in ok_pages():
            n_pages += 1
            for ent in entities_of.get(url, []):  # pages of images no longer approved are skipped
                pairs += 1
                if (url, ent["entity_id"]) in done:
                    continue
                if ner is None:
                    ner = load_ner()
                item = {**page, **ent, "header": header_of(page["text"]) if page.get("status") == "ok_shared" else ""}
                m = any(mentions(x, mention_keys(ent["entity_name"])) for x in SENT_SPLIT.split(page["text"]))
                r = {"url": url, "entity_id": ent["entity_id"], "mentioned": m, "facts": extract_page(item, ner)}
                out.write(json.dumps(r, ensure_ascii=False) + "\n")
                out.flush()
                done[(url, ent["entity_id"])] = r
            if n_pages % 200 == 0:
                print(f"pages {n_pages} pairs_done {len(done)} {time.monotonic() - t0:.0f}s", file=sys.stderr, flush=True)
    merged: dict[tuple, dict] = {}
    for (url, eid), r in done.items():
        if url not in entities_of or eid not in {e["entity_id"] for e in entities_of[url]}:
            continue  # image no longer approved
        mentioned += r["mentioned"]
        for f in r["facts"]:
            k = (f["entity_id"], f["predicate"], fold(f["value"]))
            if k in merged:
                merged[k]["n_articles"] += 1
            else:
                merged[k] = {**f, "n_articles": 1}
    facts = list(merged.values())
    (OUT / "facts.jsonl").write_text("".join(json.dumps(f, ensure_ascii=False) + "\n" for f in facts), encoding="utf-8")
    stats = {"pages_ok": n_pages, "page_entity_pairs": pairs, "pairs_mentioning_entity": mentioned,
             "entities_with_facts": len({f["entity_id"] for f in facts}), "facts": len(facts),
             "by_predicate": dict(collections.Counter(f["predicate"] for f in facts))}
    (OUT / "facts_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    if judge_name:
        judge = OUT / "judging" / f"{judge_name}.csv"
        judge.parent.mkdir(parents=True, exist_ok=True)
        if judge.exists():
            with judge.open(encoding="utf-8-sig") as fh:
                if any((r.get("dung (1/2)") or "").strip() for r in csv.DictReader(fh)):
                    raise SystemExit(f"{judge} already has answers; not overwriting")
        with judge.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.DictWriter(fh, fieldnames=["stt", "entity_name", "quan_he", "gia_tri", "cau_trich", "url", "dung (1/2)"])
            w.writeheader()
            for i, f in enumerate(facts, 1):
                w.writerow({"stt": i, "entity_name": f["entity_name"], "quan_he": PRED_VI[f["predicate"]],
                            "gia_tri": f["value"], "cau_trich": f["sentence"], "url": f["url"], "dung (1/2)": ""})
        stats["judge_file"] = str(judge)
    return stats


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--judge", help="also write judging/<name>.csv for a person to mark 1/2")
    print(json.dumps(run(ap.parse_args().judge), ensure_ascii=False, indent=1))
