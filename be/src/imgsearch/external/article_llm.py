"""Extract facts about an entity from its source article with a small LOCAL LLM (llama.cpp, CPU, no network).

Plan approved 2026-11-24: NER + cue rules mislabel relations (LOCATED_IN province 0.54, PART_OF 0.37 on a sample),
so an offline LLM reads the chosen sentences and names the relation; NER / gazetteer / the sentence itself then
check every value. The LLM runs only offline; search never calls it.

Sentences: article header + the intro under it + every sentence mentioning the entity + the one before and after
(article_facts.pick). Output JSON is forced by a grammar (llama.cpp json schema). A value is kept only if
  - it appears in the sentence it cites (no invented values),
  - LOCATED_IN is an administrative unit or a known province / city,
  - YEAR_BUILT is a year 1500-2030 written in that sentence.

Run (benchmark on a fixed sample, both models, plus NER for comparison):
  PYTHONPATH=be/src python -m imgsearch.external.article_llm bench --sample 200
Output: db/external/articles/llm/bench_<model>.jsonl, bench_ner.jsonl, judging/llm_bench.csv
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import random
import re
import time

from .. import config
from ..search.entities import fold
from . import article_facts as AF
from .articles import OUT, page_entities, text_pages

LLM_DIR = OUT / "llm"
MODELS = {
    "qwen2.5-1.5b": config.DATA / "models" / "llm" / "qwen2.5-1.5b-instruct-q4_k_m.gguf",
    "qwen2.5-3b": config.DATA / "models" / "llm" / "qwen2.5-3b-instruct-q4_k_m.gguf",
}
PREDICATES = ["LOCATED_IN", "ADDRESS", "PART_OF", "ALIAS", "BUILT_BY", "YEAR_BUILT"]
SCHEMA = {"type": "object", "properties": {"facts": {"type": "array", "maxItems": 8, "items": {
    "type": "object", "properties": {"quan_he": {"type": "string", "enum": PREDICATES},
                                     "gia_tri": {"type": "string", "maxLength": 80},
                                     "cau": {"type": "integer"}},
    "required": ["quan_he", "gia_tri", "cau"]}}}, "required": ["facts"]}
SYSTEM = ("Bạn trích dữ kiện về MỘT địa điểm từ các câu của một bài báo tiếng Việt. Chỉ ghi dữ kiện nói về chính "
          "địa điểm đó và có ghi rõ trong câu. Không suy đoán, không dùng hiểu biết ngoài bài.")
GUIDE = """Các quan hệ:
- LOCATED_IN: đơn vị hành chính nơi địa điểm nằm (xã/phường/thị trấn, quận/huyện/thị xã, tỉnh/thành phố). Không ghi nơi khác được nhắc trong câu.
- ADDRESS: địa chỉ có số nhà hoặc tên đường của chính địa điểm.
- PART_OF: tổ chức hoặc quần thể mà địa điểm trực thuộc (giáo phận, giáo xứ, khu di tích, đơn vị quản lý). Không ghi tôn giáo, quốc gia, tên tờ báo.
- ALIAS: tên gọi khác của chính địa điểm.
- BUILT_BY: người hoặc tổ chức đầu tư, xây dựng, thiết kế công trình.
- YEAR_BUILT: năm xây dựng, khởi công, khánh thành hoặc hoàn thành công trình (không phải năm thành lập tổ chức, năm trùng tu, năm sự kiện khác).
Trả JSON {"facts": [{"quan_he", "gia_tri", "cau"}]}: gia_tri chép NGUYÊN VĂN một cụm ngắn từ câu, cau là số thứ tự câu. Mỗi đơn vị hành chính là một dữ kiện riêng. Không có dữ kiện thì "facts": [].
Ví dụ: Địa điểm "Nhà thờ Sở Kiện", câu [1] "Nhà thờ Sở Kiện nằm ở thị trấn Kiện Khê, huyện Thanh Liêm, khởi công năm 1877."
-> {"facts": [{"quan_he": "LOCATED_IN", "gia_tri": "thị trấn Kiện Khê", "cau": 1}, {"quan_he": "LOCATED_IN", "gia_tri": "huyện Thanh Liêm", "cau": 1}, {"quan_he": "YEAR_BUILT", "gia_tri": "1877", "cau": 1}]}"""
MAX_CHARS = 2400  # sentences sent per pair; keeps the prompt within a 2k-token context on CPU
YEAR = re.compile(r"\b(1[5-9]\d\d|20[0-2]\d|2030)\b")


def sentences_for(page: dict, ent: dict) -> list[str]:
    sents = [s.strip() for s in AF.SENT_SPLIT.split((page.get("title") or "") + ".\n" + page["text"])
             if 20 <= len(s.strip()) <= 600]
    keys = AF.mention_keys(ent["entity_name"])
    header = AF.header_of(page["text"]) if page.get("status") == "ok_shared" else ""
    out, n = [], 0
    for i in sorted(AF.pick(sents, keys, header)):
        if n + len(sents[i]) > MAX_CHARS:
            break
        out.append(sents[i])
        n += len(sents[i])
    return out


def check(pred: str, value: str, sentence: str, keys: list[str]) -> str:
    """'' when the value passes, else why it was dropped."""
    v = " ".join(value.strip(" ,.;:-–—\"“”'").split())
    if len(v) < 2:
        return "empty"
    if fold(v) not in fold(sentence):
        return "not_in_sentence"
    if fold(v) in keys:
        return "is_the_entity"
    if pred == "LOCATED_IN" and not (AF.is_admin(v) or fold(v) in AF.PROVINCES | AF.CITIES):
        return "not_admin"
    if pred == "YEAR_BUILT" and not YEAR.fullmatch(v):
        return "not_year"
    return ""


def load_llm(name: str, threads: int):
    from llama_cpp import Llama
    # No LlamaRAMCache: in 0.3.2 it copies the whole state each call (41 s/pair vs 16 s without, 2026-11-24)
    return Llama(model_path=str(MODELS[name]), n_ctx=2048, n_threads=threads, verbose=False)


def extract(llm, ent: dict, sents: list[str]) -> tuple[list[dict], list[dict]]:
    if not sents:
        return [], []
    user = f"Địa điểm: {ent['entity_name']}\nCác câu:\n" + "\n".join(f"[{i + 1}] {s}" for i, s in enumerate(sents))
    r = llm.create_chat_completion(messages=[{"role": "system", "content": SYSTEM + "\n\n" + GUIDE}, {"role": "user", "content": user}],
                                   response_format={"type": "json_object", "schema": SCHEMA},
                                   temperature=0, max_tokens=400)
    try:
        raw = json.loads(r["choices"][0]["message"]["content"]).get("facts", [])
    except (ValueError, KeyError, TypeError):
        return [], [{"why": "bad_json"}]
    keys = AF.mention_keys(ent["entity_name"])
    kept, dropped, seen = [], [], set()
    for f in raw:
        pred = f.get("quan_he", "")
        parts = [str(f.get("gia_tri", ""))]
        if pred == "LOCATED_IN":  # "Hóc Môn, TP.HCM" = two units
            parts = [p for p in re.split(r"[,;]", parts[0]) if p.strip()]
        for value in parts:
            value = " ".join(value.split())
            i = f.get("cau", 0) - 1
            cited = [sents[i]] if isinstance(i, int) and 0 <= i < len(sents) else []
            # the cited sentence first; a wrong index is common with small models, so any sent sentence may hold it
            s = next((x for x in cited + sents if fold(value) and fold(value) in fold(x)), cited[0] if cited else "")
            why = check(pred, value, s, keys) if s else "bad_sentence_index"
            item = {"predicate": pred, "value": value, "sentence": s}
            k = (pred, fold(value))
            if why:
                dropped.append({**item, "why": why})
            elif k not in seen:
                seen.add(k)
                kept.append(item)
    return kept, dropped


def sample_pairs(n: int, seed: int = 20261124) -> list[tuple[dict, dict]]:
    """n (page, approved entity) pairs whose article mentions the entity, one per entity, shared pages first."""
    pages, ents = text_pages(), page_entities()
    pairs = []
    for url, page in pages.items():
        for e in ents.get(url, []):
            keys = AF.mention_keys(e["entity_name"])
            if any(AF.mentions(s, keys) for s in AF.SENT_SPLIT.split(page["text"])):
                pairs.append((page, e))
    rnd = random.Random(seed)
    rnd.shuffle(pairs)
    pairs.sort(key=lambda p: p[0].get("status") != "ok_shared")  # stable: pages with the header first
    out, used = [], set()
    for page, e in pairs:
        if e["entity_id"] not in used:
            used.add(e["entity_id"])
            out.append((page, e))
        if len(out) == n:
            break
    return out


def pairs_from(path, n: int) -> list[tuple[dict, dict]]:
    """The first n pairs an earlier run used, in its order (the sample must not move while pages change)."""
    pages, ents = text_pages(), page_entities()
    out = []
    for r in map(json.loads, open(path, encoding="utf-8")):
        e = next((x for x in ents.get(r["url"], []) if x["entity_id"] == r["entity_id"]), None)
        if r["url"] in pages and e:
            out.append((pages[r["url"]], e))
        if len(out) == n:
            break
    return out


def bench(n: int, models: list[str], threads: int, with_ner: bool = True, same_as: str = "") -> dict:
    """Run NER (unless with_ner=False) and each model on the same n pairs; per-model files are rewritten."""
    LLM_DIR.mkdir(parents=True, exist_ok=True)
    pairs = pairs_from(same_as, n) if same_as else sample_pairs(n)
    path = LLM_DIR / "bench_stats.json"
    stats = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    if with_ner:
        ner = AF.load_ner()
        t0, nf = time.time(), 0
        with (LLM_DIR / "bench_ner.jsonl").open("w", encoding="utf-8") as fh:
            for page, e in pairs:
                item = {**page, **e, "header": AF.header_of(page["text"]) if page.get("status") == "ok_shared" else ""}
                facts = AF.extract_page(item, ner)
                nf += len(facts)
                fh.write(json.dumps({"url": page["url"], "entity_id": e["entity_id"], "facts": facts}, ensure_ascii=False) + "\n")
        stats["ner"] = {"pairs": len(pairs), "facts": nf, "sec_per_pair": round((time.time() - t0) / max(1, len(pairs)), 2)}
        del ner
    for name in models:
        llm = load_llm(name, threads)
        t0, nf, nd = time.time(), 0, 0
        with (LLM_DIR / f"bench_{name}.jsonl").open("w", encoding="utf-8") as fh:
            for k, (page, e) in enumerate(pairs, 1):
                s0 = time.time()
                kept, dropped = extract(llm, e, sentences_for(page, e))
                nf, nd = nf + len(kept), nd + len(dropped)
                fh.write(json.dumps({"url": page["url"], "entity_id": e["entity_id"], "sec": round(time.time() - s0, 2),
                                     "facts": kept, "dropped": dropped}, ensure_ascii=False) + "\n")
                fh.flush()
                if k % 20 == 0:
                    print(f"{name}: {k}/{len(pairs)} {(time.time() - t0) / k:.1f}s/cặp", flush=True)
        stats[name] = {"pairs": len(pairs), "facts": nf, "dropped_by_checks": nd,
                       "sec_per_pair": round((time.time() - t0) / max(1, len(pairs)), 2)}
        del llm
        path.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    path.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    return stats


def judge_file() -> dict:
    """judging/llm_bench.csv from every bench_*.jsonl, over the pairs ALL methods ran (fair comparison):
    one row per distinct fact; which method found it is the last column, for scoring after judging."""
    names = {u: {e["entity_id"]: e["entity_name"] for e in ents} for u, ents in page_entities().items()}
    runs = {}
    for f in sorted(LLM_DIR.glob("bench_*.jsonl")):
        runs[f.stem[len("bench_"):]] = {(r["url"], r["entity_id"]): r for r in map(json.loads, f.open(encoding="utf-8"))}
    common = set.intersection(*(set(r) for r in runs.values()))
    rows = {}
    for method, recs in runs.items():
        for key in common:
            for f in recs[key]["facts"]:
                rows.setdefault(key + (f["predicate"], fold(f["value"])),
                                {"entity_name": names.get(key[0], {}).get(key[1], key[1]), "url": key[0],
                                 "predicate": f["predicate"], "value": f["value"], "sentence": f["sentence"],
                                 "by": set()})["by"].add(method)
    judge = OUT / "judging" / "llm_bench.csv"
    judge.parent.mkdir(parents=True, exist_ok=True)
    with judge.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=["stt", "entity_name", "quan_he", "gia_tri", "cau_trich", "url", "dung (1/0)", "nguon"])
        w.writeheader()
        for i, r in enumerate(sorted(rows.values(), key=lambda r: (r["entity_name"], r["predicate"], r["value"])), 1):
            w.writerow({"stt": i, "entity_name": r["entity_name"], "quan_he": AF.PRED_VI[r["predicate"]], "gia_tri": r["value"],
                        "cau_trich": r["sentence"], "url": r["url"], "dung (1/0)": "", "nguon": "+".join(sorted(r["by"]))})
    return {"judge_file": str(judge), "pairs_compared": len(common), "methods": sorted(runs), "distinct_facts": len(rows)}


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["bench", "judge"])
    ap.add_argument("--no-ner", action="store_true", help="bench: keep bench_ner.jsonl from an earlier run")
    ap.add_argument("--same-as", default="", help="bench: take the pairs (in order) from this earlier bench_*.jsonl")
    ap.add_argument("--sample", type=int, default=200)
    ap.add_argument("--models", default=",".join(MODELS))
    ap.add_argument("--threads", type=int, default=int(os.environ.get("IMGSEARCH_LLM_THREADS", "8")))
    a = ap.parse_args()
    out = judge_file() if a.cmd == "judge" else bench(a.sample, a.models.split(","), a.threads, not a.no_ner, a.same_as)
    print(json.dumps(out, ensure_ascii=False, indent=1))
