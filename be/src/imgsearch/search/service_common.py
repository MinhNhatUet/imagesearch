"""Settings and small helpers of the basic search (search.service)."""
from __future__ import annotations

import os
import re
import threading
from .entities import fold


BRANCH_LIMIT = int(os.environ.get("IMGSEARCH_BRANCH_LIMIT", "50"))  # candidates each branch hands to fusion
RRF_K = 60
WHOLE_QUERY_FIRST = 4
# When one intent is only an entity name, it has as many answers as that entity has images and the others
# are taken to have few: the page is shared in that proportion. Without such a part nothing is known, and
# the whole query keeps its first places (a wrong split: "kệ trưng bày và bảng hiệu beauty box").
WHOLE_FIRST_ALLOCATED = int(os.environ.get("IMGSEARCH_WHOLE_FIRST", "0"))
SLOT_ALLOCATION = os.environ.get("IMGSEARCH_SLOT_ALLOCATION", "1") == "1"
UNNAMED_ANSWERS = 2
SURE_PART_WORDS = int(os.environ.get("IMGSEARCH_SURE_PART_WORDS", "4"))  # "A và B", both long: two requests, 0 = off
SURE_SPLIT = re.compile(r";|(?<!\w)(?:hoặc|hoac|cùng với|cung voi)(?!\w)", re.IGNORECASE)
ASK_WORDS = {"anh", "hinh", "tim", "cho", "toi", "xem", "cua", "cac", "nhung"}
# Entity focus: when a text names a few specific entities, their own images are ranked
# by the same text inside an entity filter and put in front of the general ranking.
# FOCUS_MODE: "off", "name" (full names only) or "all" (names and partial-name aliases).
FOCUS_MODE = os.environ.get("IMGSEARCH_FOCUS_MODE", "name")
# In "name" mode a partial name of at least this many words focuses too ("bảo tàng quang trung"); 0 = full
# names only. Dev half 26/11: single 0.911 -> 0.927, multi 0.738 -> 0.757; 2 words cost free-worded singles
# 0.07, 4 words lose the single gain.
FOCUS_ALIAS_WORDS = int(os.environ.get("IMGSEARCH_FOCUS_ALIAS_WORDS", "3"))
FOCUS_MAX_ENTITIES = 8
# A graph plan asks for many places ("nhà thờ ở Hà Nội"): at most this many images of one place
# (all its records: "Nhà thờ Lớn HN", "Tháp chuông Nhà thờ Lớn Hà Nội" ...) in the top k; 0 = off.
# Admin system of place words (user 28/11): "cu" 63 provinces, "moi" 34 from 01/07/2025 (graph/era_view.py).
# "cu_moi" (user 30/11, the default): old system first, then what the new one adds (_old_then_new).
DEFAULT_ERA = os.environ.get("IMGSEARCH_DIA_CHINH", "cu_moi")
NEW_TAIL = 0.3  # share of a "cu_moi" page left to the images only the new system adds
# Negation (user 30/11): "bãi biển không có người", "nhà thờ trừ Hà Nội", "chùa ở Huế không phải chùa Thiên Mụ".
# A clause runs to a comma, "và" or the end. "ngoài" is left out on purpose: "ngoài trời" is not a negation.
NEGATION = re.compile(r"\s*,?\s*\b(chứ không phải|không phải là|không phải|không có|không ở|không thuộc|không nằm ở|"
                      r"ngoại trừ|loại trừ|trừ)\s+(.+?)(?=\s*(?:,|;|\bvà\b|$))", re.IGNORECASE)
_negated = threading.local()  # .ids: entity ids the running request rules out (set by _without)
NEGATION_DEPTH = 4  # results asked for per wanted one, so that filtering still leaves a full page
# Material (user 01/12): "cầu gỗ" brought the Km0 marker by Hồ Gươm, "cầu bê tông" a steel arch. Images whose
# captions name the material come first (Qdrant full-text match on `captions`), plain results fill the page.
# ponytail: a caption word, not a per-image material attribute; "cầu thang gỗ" in a caption also counts.
MATERIAL = re.compile(r"(?<!\w)(gỗ|đá ong|đá|gạch|sắt|thép|bê tông|tre|nứa)(?!\w)", re.IGNORECASE)
_material = threading.local()  # .word: caption word the running request requires; "" = already handled


def find_material(query: str) -> str | None:
    m = MATERIAL.search(query)
    return m.group(1).lower() if m else None
NEGATION_WORDS = {"nguoi": ["nguoi", "du khach", "khach", "dong duc", "dong nguoi"]}  # folded -> caption words


def split_negation(query: str) -> tuple[str, list[str]]:
    """("bãi biển", ["người"]) for "bãi biển không có người"; (query, []) when nothing is negated or
    nothing would be left to search."""
    negatives = [m.group(2).strip() for m in NEGATION.finditer(query)]
    positive = " ".join(NEGATION.sub(" ", query).split())
    return (positive, negatives) if negatives and positive else (query, [])


REGION_CAP = 4  # images per province on a "<what> miền X" page
HEAD_FIRST = os.environ.get("IMGSEARCH_HEAD_FIRST", "1") == "1"  # 28/11, see multihop.head_first
DIVERSIFY_CAP = int(os.environ.get("IMGSEARCH_DIVERSIFY_CAP", "3"))  # 2 cost 0.04 recall on one-answer queries
PREFER_MAX_ENTITIES = 20
NAME_ONLY = os.environ.get("IMGSEARCH_NAME_ONLY", "1") != "0"  # search.entities.named_by filter
# Architecture terms -> the words captions use for them (2026-11-25).
TERMS = {"cửa sổ hoa hồng": "cửa sổ tròn kính màu hoa văn", "cua so hoa hong": "cua so tron kinh mau hoa van",
         "phương đình": "phương đình gác chuông nhiều tầng mái", "nhà rường": "nhà rường nhà gỗ cổ mái ngói",
         "cổng tam quan": "cổng tam quan ba cửa", "mái chồng diêm": "mái nhiều tầng chồng lên nhau"}


def expand_terms(text: str) -> str:
    low = text.lower()
    for term, words in TERMS.items():
        if term in low:
            low = low.replace(term, words)
            text = low
    return text  # superlative preference larger than this is too vague to put first
# View attribute (attributes/build.py): when the query asks for a view ("mặt tiền", "ban đêm",
# "từ trên cao"...), images whose captions carry that view get a bonus equal to a rank-1 hit
# of a branch with this weight. Soft on purpose: a wrong tag only nudges, never removes.
# Off by default: on test set v1 weight 0 / 0.5 / 1.0 gave Recall@10 0.935 / 0.932 / 0.928
# (multi 0.878 / 0.864 / 0.864, visual 0.722 / 0.722 / 0.694).
VIEW_WEIGHT = float(os.environ.get("IMGSEARCH_VIEW_WEIGHT", "0"))
# The image branch cannot know names, so it gets half weight; with equal weights it
# lowered Recall@10 on test set v0 (0.985 -> 0.963). Revisit when the test set has
# queries about visual content that captions do not mention.
# BM25 2 for named texts: dev half of the 26/11 sweep (eval.rrf_sweep), small gain on the test half too.
BRANCH_WEIGHTS = {"cap": 1.0, "bm25": 2.0, "img": 1.0}
# A query that names an approved entity is answered by text: on test set v1 any image
# weight lowered entity Recall@10 (0.983 at 0, 0.965 at 0.25, 0.925 at 0.5). Such
# queries skip the image branch entirely, which also saves its ~65 ms encode.
# Descriptive queries (no linked name or alias) lean on the image branch: on 72 visual
# queries it alone found 56 targets in the top 10, captions 39, keywords 40. Sweep
# (image weight / keyword weight -> visual Recall@10): 1/1 0.694, 1.5/0.5 0.750,
# 2/0.5 0.750, 3/0.5 0.778. 2/0.5 is used: the top setting differs by two queries
# written by the same person who chose it, and it cost one entity query.
NAMED_QUERY_SKIPS = ("img",)
# 1 = a text the graph already narrowed ("chùa ở Hà Nội") skips the image-text branch. Off by default: it cut
# intent multihop Recall@10 0.683 -> 0.636 (plan doc 8.22); user turned it off 24/11.
SKIP_IMG_WHEN_PLANNED = os.environ.get("IMGSEARCH_IMG_SKIP_PLANNED", "0") != "0"
# 06/12 (testset_chot, sequential, user chose it): img 2 -> 3 gave single/visual 0.582 -> 0.595, ALL 0.877 -> 0.878,
# multi 0.858 -> 0.862, multihop 0.891 -> 0.889 (db/eval/results/ab_visual_20261206.json)
DESCRIPTIVE_WEIGHTS = {"cap": 1.0, "bm25": 0.5, "img": 3.0}
# IMGSEARCH_DESC_WEIGHTS="cap:2,bm25:1,img:1" overrides it, for A/B of how much the caption (mo_ta) counts (8.22)
# Pure-description branch (index/desc_index.py): captions without entity names, for texts that name no entity.
# 0 = off (default until measured, plan doc 8.22).
DESC_WEIGHT = float(os.environ.get("IMGSEARCH_DESC_WEIGHT", "0"))
for _kv in filter(None, os.environ.get("IMGSEARCH_DESC_WEIGHTS", "").split(",")):
    _k, _v = _kv.split(":")
    DESCRIPTIVE_WEIGHTS[_k.strip()] = float(_v)
# Tried on the 10,506-image corpus (test set v2, 2026-11-14) and not adopted: image weight 3 or 4,
# and reserving every 2nd-4th slot for the image branch. Visual gained one query (0.662 -> 0.676)
# while multi fell 0.876 -> 0.866 and multihop 0.962 -> 0.937-0.955.
# Knowledge branch (search/knowledge.py): entities whose Wikipedia lead/categories cover the
# query ("lăng vua nhà Nguyễn", "mộ công thần nhà Mạc"); their images, ranked by the caption
# vector, are one more fused list with this weight. Skipped for texts that name an entity.
KNOWLEDGE_WEIGHT = float(os.environ.get("IMGSEARCH_KB_WEIGHT", "1.0"))
# Knowledge layers 1 and 2 (plan doc 8.16), same gate and same RRF list as the branch above:
# graph facts (search/facts.py) and passages by meaning (search/passages.py). 0 = off.
USE_FACTS = os.environ.get("IMGSEARCH_FACTS", "1") == "1"
USE_PASSAGES = os.environ.get("IMGSEARCH_PASSAGES", "1") == "1"
BRAND_DIVERSIFY = os.environ.get("IMGSEARCH_BRAND_DIVERSIFY", "1") == "1"
SPELLING = os.environ.get("IMGSEARCH_SPELLING", "on") != "off"
MAX_BATCH = 32
IMAGE_MAX_BATCH = 4
CAPTION_MAX_BATCH = 2  # several workers share the queue; small batches keep all of them busy
REQUIRED_ENCODE_TIMEOUT_S = 2.0
IMAGE_BRANCH_DEADLINE_S = float(os.environ.get("IMGSEARCH_IMG_DEADLINE_MS", "150")) / 1000
# The image-text encoder handles roughly 15-20 queries/s on this CPU and batching does not
# help it. When more than this many queries are already waiting, new requests skip the
# branch at once instead of queueing behind work that will miss its deadline anyway.
IMAGE_BRANCH_MAX_BACKLOG = 2
CACHE_SIZE = 10_000
RESULT_CACHE_SIZE = int(os.environ.get("IMGSEARCH_RESULT_CACHE", "5000"))  # whole answers; 0 = off


def soft_merge(filtered: list[dict], plain: list[dict], k: int) -> list[dict]:
    """The first half of the page from the graph-restricted search, then the unrestricted one;
    whatever room is left goes back to the restricted hits."""
    top, seen = [], set()
    for hits, limit in ((filtered, k - k // 2), (plain, k), (filtered, k)):
        for hit in hits:
            if len(top) < limit and hit["image_id"] not in seen:
                seen.add(hit["image_id"])
                top.append(hit)
    return top


def slot_quota(sizes: list[int], k: int) -> list[int]:
    """k slots over the intents: one each, then to whoever has the most answers still without a slot.
    Tried 28/11 and dropped: descriptions as unknown (whole page) with max-min fair slots, g3 multi
    0.779 -> 0.695 (a description's judged labels are few, so its extra slots found nothing labelled)."""
    quota = [1] * len(sizes)
    while sum(quota) < k:
        i = max(range(len(sizes)), key=lambda i: (sizes[i] - quota[i], -quota[i]))
        quota[i] += 1
    return quota


def share_page(whole: list, parts: list[list], sizes: list[int], k: int, whole_first: int) -> list:
    """The whole query's first results, each intent's quota, then turns (intents, then the whole
    query) until the page is full."""
    top = list(whole[:min(whole_first, k)])
    seen = set(top)

    def take(ranking, limit):
        for item in ranking:
            if limit <= 0 or len(top) >= k:
                return
            if item not in seen:
                seen.add(item)
                top.append(item)
                limit -= 1
    if len(top) < k:
        for ranking, n in zip(parts, slot_quota(sizes, max(k - len(top), len(parts)))):
            take(ranking, n)
    for group in (parts, [whole]):
        for depth in range(max(map(len, group), default=0)):
            for ranking in group:
                take(ranking[depth:depth + 1], 1)
    return top


def is_only_a_name(text: str, name: str) -> bool:
    rest = set(fold(text).split()) - set(fold(name).split()) - ASK_WORDS
    return not rest
