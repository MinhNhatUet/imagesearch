"""Router A/B (user, 2026-11-26: a general way to dispatch search that still meets latency, 1 user first).

Test: db/eval/router/test_free_v1.jsonl, 120 free-form queries written by gemini-4-argon-medium, which
never saw the rules; 8 labels. Compared, offline (no API):
  rules   search.multihop.route as served today
  model   softmax regression on the e5-small vector the search computes anyway, trained on template queries
          written here (never on the test file) plus the single / multi queries of the older test sets
  hybrid  rules when they find a graph plan, else the model
Only the TYPE of the query is judged (and the anchor, for the rules); nothing here changes search.

Run:  PYTHONPATH=be/src be/.venv/bin/python -m imgsearch.eval.router_ab
"""
from __future__ import annotations

import collections
import json
import random
import re
import time

import numpy as np

from .. import config
from ..embed.onnx_encoders import OnnxTextEncoder
from ..graph.build import find_places
from ..graph.store import open_store
from ..search.entities import EntityLinker, fold
from ..search.multihop import MultiHop, route

DIR = config.DATA / "eval" / "router"
LABELS = ["single", "multi", "in_place", "same_province", "same_district", "same_diocese", "built_by", "year_built"]
KINDS = ["chùa", "nhà thờ", "đền", "chợ", "cầu", "công viên", "khu đô thị", "nhà máy", "bến cảng", "trường học",
         "tượng đài", "bảo tàng", "bãi biển", "tòa nhà", "khách sạn", "nghĩa trang", "đình làng", "sân golf"]
LOOKS = ["", " cổ", " lúc hoàng hôn", " nhìn từ trên cao", " mái ngói đỏ", " ban đêm", " ven sông", " kiến trúc Pháp"]
TEMPLATES = {
    "in_place": ["{k} ở {p}", "{k} tại {p}", "{p} có {k} nào", "tìm {k} thuộc {p}", "{k} {p}", "ảnh {k} khu vực {p}",
                 "cho xem {k} bên {p}", "về {p} thì có {k} gì", "{k} nằm trong địa bàn {p}", "o {p} co {k} nao"],
    "same_province": ["{k} cùng tỉnh với {a}", "{k} chung tỉnh với {a}", "{a} nằm ở tỉnh nào thì tìm {k} ở đó",
                      "gần {a}, cùng một tỉnh, có {k} không", "{k} khác trong tỉnh có {a}", "cùng tỉnh với {a} còn {k} nào"],
    "same_district": ["{k} cùng huyện với {a}", "{k} cùng quận với {a}", "quanh {a} cùng quận huyện có {k} gì",
                      "{k} chung quận với {a}", "cùng địa bàn quận với {a} thì có {k} nào", "{k} trong huyện có {a}"],
    "same_diocese": ["nhà thờ cùng giáo phận với {a}", "nhà thờ chung giáo phận {a}", "{a} thuộc giáo phận nào thì tìm nhà thờ khác ở đó",
                     "các nhà thờ khác của giáo phận có {a}", "thánh đường anh em cùng địa phận với {a}"],
    "built_by": ["{k} do {o} xây", "{k} của {o}", "{o} đầu tư những {k} nào", "công trình {o} làm chủ đầu tư",
                 "{k} thương hiệu {o} phát triển", "các dự án {k} mà {o} xây dựng"],
    "year_built": ["{k} xây trước năm {y}", "{k} xây sau năm {y}", "{k} khánh thành năm {y}", "{k} có từ trước {y}",
                   "công trình {k} hoàn thành trong năm {y}", "{k} được dựng khoảng năm {y}"],
}


def graph_names(store) -> dict:
    nodes = store.nodes
    places = [v["label"] for n, v in nodes.items() if n.startswith("place:") or v.get("level") in ("district", "commune")]
    anchors = [re.sub(r"\s*\([^)]*\)", "", v["label"]) for n, v in nodes.items() if n.startswith("entity:")]
    return {"p": places, "a": anchors,
            "o": ["Vingroup", "Vinhomes", "Sun Group", "Viettel", "Petrolimex", "Masan", "Becamex", "Novaland"]}


def training(store, test: set[str]) -> list[tuple[str, str]]:
    rnd, names, out = random.Random(1), graph_names(store), []
    for label, forms in TEMPLATES.items():
        for _ in range(220):
            q = rnd.choice(forms).format(k=rnd.choice(KINDS) + rnd.choice(LOOKS[:3] if rnd.random() < .8 else LOOKS),
                                         p=rnd.choice(names["p"]), a=rnd.choice(names["a"]), o=rnd.choice(names["o"]),
                                         y=rnd.randint(1850, 2024))
            out.append((fold(q) if rnd.random() < .15 else q, label))
    singles, multis = [], []
    for f in ("testset_v2.jsonl", "testset_intents_v1.jsonl"):
        for t in map(json.loads, (config.DATA / "eval" / f).open(encoding="utf-8")):
            (singles if t["type"] not in ("multi", "multihop") else multis if t["type"] == "multi" else []).append(t["query"])
    out += [(q, "single") for q in rnd.sample(singles, min(300, len(singles)))]
    out += [(rnd.choice(KINDS) + rnd.choice(LOOKS), "single") for _ in range(60)]
    out += [(q, "multi") for q in rnd.sample(multis, min(200, len(multis)))]
    joins = [" và ", ", ", " hoặc ", " với ", " ; ", " thêm ", " kèm cả "]
    out += [(rnd.choice(singles) + rnd.choice(joins) + rnd.choice(singles), "multi") for _ in range(100)]
    return [(q, y) for q, y in out if fold(q) not in test]


def fit(x: np.ndarray, y: np.ndarray, n: int, l2: float = 1e-4, steps: int = 600, lr: float = 0.5):
    w, b = np.zeros((x.shape[1], n)), np.zeros(n)
    onehot = np.eye(n)[y]
    weight = (len(y) / (n * np.bincount(y, minlength=n)))[y][:, None]  # classes are uneven
    for _ in range(steps):
        z = x @ w + b
        p = np.exp(z - z.max(1, keepdims=True))
        p /= p.sum(1, keepdims=True)
        g = (p - onehot) * weight / len(y)
        w -= lr * (x.T @ g + l2 * w)
        b -= lr * g.sum(0)
    return w, b


class Spotter:
    """Which known names a query holds (gazetteer provinces / districts / communes, entity names): general
    features, no sentence pattern. Added after reading the v1 errors, so v1 is development, v2 the clean test."""

    def __init__(self, store, linker):
        self.linker = linker
        self.units = {" " + fold(re.sub(r"^(Quận|Huyện|Thị xã|Thị trấn|Thành phố|Phường|Xã)\s+", "", v["label"])) + " "
                      for v in store.nodes.values() if v.get("level") in ("district", "commune")}
        self.units = {u for u in self.units if len(u.split()) >= 2}

    def place_in(self, q: str) -> str | None:
        """The longest district / commune name in the query."""
        f = " " + " ".join(fold(q).split()) + " "
        hits = [u for u in self.units if u in f]
        return max(hits, key=len).strip() if hits else None

    def __call__(self, q: str) -> list[float]:
        f = " " + " ".join(fold(q).split()) + " "
        place = bool(find_places(q) or find_places(f))
        unit = any(u in f for u in self.units)
        entity = any(l.kind == "name" for l in self.linker.link(q))
        cung = " cung " in f or " chung " in f
        return [float(place), float(unit), float(entity), float(cung and entity), float(place and not cung and not entity)]


def cues(q: str) -> list[float]:
    """Cheap word cues next to the vector (not routing rules: the model weighs them)."""
    f = " " + fold(q) + " "
    keys = [" cung ", " chung ", " giao phan ", " dia phan ", " tinh ", " huyen ", " quan ", " nam ", " xay ", " do ",
            " cua ", " va ", " hoac ", " o ", " tai ", ","]
    return [float(k in f) for k in keys] + [float(bool(re.search(r"\b(1[89]|20)\d\d\b", f)))]


def build_model(store, linker, exclude: set[str]):
    """(predict(query) -> label, spotter): the softmax model, trained on the template queries."""
    enc = OnnxTextEncoder(config.CAPTION_MODEL, "fp32", config.CAPTION_QUERY_THREADS)
    spot = Spotter(store, linker)

    def extra(q):
        return 0.5 * np.array(cues(q) + spot(q))
    train = training(store, exclude)
    qs = [q for q, _ in train]
    x = np.hstack([np.vstack([enc.encode_queries(qs[i:i + 32]) for i in range(0, len(qs), 32)]),
                   np.array([extra(q) for q in qs])])
    w, b = fit(x * 4, np.array([LABELS.index(l) for _, l in train]), len(LABELS))

    def predict(q: str) -> str:
        return LABELS[int(((np.hstack([enc.encode_queries([q])[0], extra(q)]) * 4) @ w + b).argmax())]
    return predict, spot


def rules_label(q: str, hop: MultiHop) -> tuple[str, str]:
    r = route(q, hop, config.DEFAULT_TENANT)
    plans = [p for p in r.plans if p is not None]
    if not plans:
        return ("multi" if len(r.texts) > 1 else "single"), ""
    p = plans[0]
    kind = p.kind
    if kind.startswith("in_") and kind != "in_member" or kind == "in_member":
        return "in_place", p.anchor
    if kind in ("same_as", "same_as_unknown"):
        low = " " + fold(q) + " "
        for word, label in ((" giao phan ", "same_diocese"), (" huyen ", "same_district"), (" quan ", "same_district"),
                            (" tinh ", "same_province"), (" thanh pho ", "same_province")):
            if f" cung{word}" in low or f" chung{word}" in low:
                return label, p.anchor
        return "same_province", p.anchor
    return {"by_org": "built_by", "by_brand": "built_by", "by_year": "year_built"}.get(kind, "single"), p.anchor


def main() -> None:
    store, _, _ = open_store()
    hop = MultiHop(store, EntityLinker())
    tests = {p.stem: [json.loads(l) for l in p.open(encoding="utf-8")] for p in sorted(DIR.glob("test_free_v*.jsonl"))}
    train = training(store, {fold(t["q"]) for ts in tests.values() for t in ts})
    enc = OnnxTextEncoder(config.CAPTION_MODEL, "fp32", config.CAPTION_QUERY_THREADS)

    spot = Spotter(store, hop.linker)

    def extra(q):
        return 0.5 * np.array(cues(q) + spot(q))

    def feats(qs):
        v = np.vstack([enc.encode_queries(qs[i:i + 32]) for i in range(0, len(qs), 32)])
        return np.hstack([v, np.array([extra(q) for q in qs])])
    x = feats([q for q, _ in train])
    y = np.array([LABELS.index(l) for _, l in train])
    w, b = fit(x * 4, y, len(LABELS))
    enc.encode_queries(["khởi động"])
    result = {"train": len(train), **{name: score(name, t, enc, extra, w, b, hop) for name, t in tests.items()}}
    (DIR / "router_ab.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=1))


def score(name_, test, enc, extra, w, b, hop) -> dict:
    pred = {"rules": [], "model": [], "hybrid": []}
    ms = collections.defaultdict(list)
    for t in test:
        q = t["q"]
        t0 = time.perf_counter()
        r, _ = rules_label(q, hop)
        ms["rules"].append((time.perf_counter() - t0) * 1000)
        t0 = time.perf_counter()
        vec = enc.encode_queries([q])
        ms["encode"].append((time.perf_counter() - t0) * 1000)
        t0 = time.perf_counter()
        z = (np.hstack([vec[0], extra(q)]) * 4) @ w + b
        m = LABELS[int(z.argmax())]
        ms["classify"].append((time.perf_counter() - t0) * 1000)
        pred["rules"].append(r)
        pred["model"].append(m)
        pred["hybrid"].append(r if r not in ("single", "multi") else m)
    gold = [t["label"] for t in test]
    coarse = lambda l: l if l in ("single", "multi") else "multihop"
    out = {"test": len(test)}
    for name, p in pred.items():
        out[name] = {"label_acc": round(np.mean([a == b for a, b in zip(p, gold)]), 3),
                     "type_acc_single_multi_multihop": round(np.mean([coarse(a) == coarse(b) for a, b in zip(p, gold)]), 3),
                     "per_label": {l: round(np.mean([a == l for a, g in zip(p, gold) if g == l]), 2) for l in LABELS},
                     "single_sent_to_graph": sum(g in ("single", "multi") and coarse(a) == "multihop" for a, g in zip(p, gold))}
    out["latency_ms"] = {k: {"p50": round(float(np.percentile(v, 50)), 2), "p90": round(float(np.percentile(v, 90)), 2),
                             "max": round(max(v), 2)} for k, v in ms.items()}
    (DIR / f"errors_{name_}.jsonl").write_text("".join(json.dumps(
        {"q": t["q"], "gold": g, "rules": a, "model": m}, ensure_ascii=False) + "\n"
        for t, g, a, m in zip(test, gold, pred["rules"], pred["model"]) if a != g or m != g), encoding="utf-8")
    return out


if __name__ == "__main__":
    assert fit(np.eye(2), np.array([0, 1]), 2)[0].argmax(0).tolist() == [0, 1]
    main()
