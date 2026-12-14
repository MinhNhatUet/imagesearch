"""Paraphrase -> canonical wording, before the multi-hop rules read a query (no LLM, 08/12).

The rules of multihop.py know one wording per form ("nhà thờ ở Huế", "chùa cùng tỉnh với X",
"khu đô thị do X xây"). People also write "Huế có những nhà thờ nào", "nhà thờ trong giáo phận của X",
"khu đô thị được X phát triển", "công trình từ thời Đinh". Each rule here rewrites one such family to
the canonical wording; the graph rules then run unchanged. Measured on db/eval/paraphrase_multihop_v1.tsv
(120 paraphrases of testset_chot multihop queries).

Patterns match the folded text (no accents), so unaccented typing works. A connector word the user typed
WITH accents must be one of the rule's accented spellings: "toàn cảnh" is not "cạnh", "ô tô" is not "ở".
Captured names keep the user's own words.
"""
from __future__ import annotations

import re

from .entities import fold, has_accents, norm

REL = r"(?P<r>giao phan|dia phan|tinh|thanh pho)"
REL_CANON = {"giao phan": "giáo phận", "dia phan": "giáo phận", "tinh": "tỉnh", "thanh pho": "thành phố"}
DYN_WORDS = " đinh lý trần hồ mạc nguyễn lê hậu tiền tây sơn sơ"
DYN = r"(?P<d>tien le|hau le|le so|tay son|dinh|ly|tran|ho|mac|nguyen|le)"

# (folded pattern, template, accented spellings allowed for the connector words). Order matters.
RULES: list[tuple[re.Pattern, str, set[str]]] = [(re.compile(p), t, set(a.split())) for p, t, a in [
    # leading filler: "cho tôi xem", "danh sách", "các bức", "những ngôi"
    (r"^(?:(?:cho toi xem|tim|anh|hinh anh|danh sach|cac|nhung|buc|ngoi) )+(?P<rest>.+)$", "{rest}",
     "cho tôi xem tìm ảnh hình danh sách các những bức ngôi"),
    # "<what> [nằm] chung|cùng|thuộc cùng|ở cùng <rel> với|như <anchor>"
    (rf"^(?P<k>.+?) (?:khac )?(?:nam |o |thuoc )?(?:chung|cung|thuoc cung|o cung) {REL} (?:voi |nhu )?(?P<a>.+)$",
     "{k} cùng {r} với {a}", "khác nằm ở thuộc chung cùng với như giáo phận địa tỉnh thành phố"),
    # "<what> [khác] thuộc|trong|ở <rel> của|có <anchor>"
    (rf"^(?P<k>.+?) (?:khac )?(?:thuoc |trong |o )(?:cung )?{REL} (?:cua|co) (?P<a>.+)$",
     "{k} cùng {r} với {a}", "khác thuộc trong ở cùng của có giáo phận địa tỉnh thành phố"),
    # "<rel> của <anchor> có những <what> nào"
    (rf"^{REL} cua (?P<a>.+) co (?:nhung |cac )?(?P<k>.+?) nao$", "{k} cùng {r} với {a}",
     "của có những các nào giáo phận địa tỉnh thành phố"),
    # "giáo phận <g> có những <what> nào", "nhà thờ [của|trong|nằm trong] giáo phận|địa phận <g>"
    (r"^(?:giao phan|dia phan|gp|tgp) (?P<g>.+) co (?:nhung |cac )?(?P<k>.+?) nao$", "{k} thuộc giáo phận {g}",
     "giáo phận địa có những các nào"),
    (r"^(?P<k>nha tho) (?:cua |trong |nam trong |thuoc )?(?:giao phan|dia phan) (?P<g>.+)$", "{k} thuộc giáo phận {g}",
     "nhà thờ của trong nằm thuộc giáo phận địa"),
    # "<brand> ở <place> có <what> nào", then "<place> có những <what> nào"
    (r"^(?P<b>.+?) (?:o|tai) (?P<p>.+) co (?:nhung |cac )?(?P<k>.+?) nao$", "{k} {b} ở {p}", "ở tại có những các nào"),
    (r"^(?P<p>.+) co (?:nhung |cac )?(?P<k>.+?) nao$", "{k} ở {p}", "có những các nào"),
    # place connectors -> "ở": "nằm trên địa bàn", "thuộc địa phận", "ở khu vực", "của tỉnh"
    (r"^(?P<k>.+?) (?:nam )?(?:tren dia ban|thuoc dia phan|o khu vuc|thuoc khu vuc|o trong|nam o|nam tai|nam trong)"
     r" (?P<p>.+)$", "{k} ở {p}", "nằm trên địa bàn thuộc phận ở khu vực trong tại"),
    (r"^(?P<k>.+?) cua (?P<p>(?:tinh|thanh pho) .+)$", "{k} ở {p}", "của tỉnh thành phố"),
    # organisations: "được X xây dựng", "mà X xây", "của chủ đầu tư X", "do X đầu tư|phát triển"
    (r"^(?P<k>.+) (?:duoc|ma|do) (?P<o>.+?) (?:xay dung|xay|phat trien|dau tu)$", "{k} do {o} xây",
     "được mà do xây dựng phát triển đầu tư"),
    (r"^(?P<k>.+?) (?:cua )?chu dau tu (?P<o>.+)$", "{k} do {o} xây", "của chủ đầu tư"),
    # near: "ở gần", "quanh", "xung quanh", "nằm cạnh", "bên cạnh", "lân cận", "gần chỗ"; not a bare "canh":
    # unaccented it is also "cảnh" ("toan canh cang ..." is a view, not "near")
    (r"^(?P<k>.+?) (?:o gan|nam gan|nam canh|ben canh|xung quanh|quanh|lan can|gan cho|gan khu vuc) (?P<a>.+)$",
     "{k} gần {a}", "ở gần nằm cạnh bên xung quanh lân cận chỗ khu vực"),
    # dynasty: "xây [dựng] thời", "có từ thời", "dưới triều", "từ thời", "đời"
    (rf"^(?P<k>.+?) (?:duoc xay |xay dung |xay |co tu |co |tu |duoi |vao )+(?:thoi|trieu|doi) (?:nha )?{DYN}$",
     "{k} thời nhà {d}", "được xây dựng có từ dưới vào thời triều đời nhà" + DYN_WORDS),
    (rf"^(?P<k>.+?) (?:trieu|doi) (?:nha )?{DYN}$", "{k} thời nhà {d}", "triều đời nhà" + DYN_WORDS),
    # kin: "phụ thân", "thân phụ", "cha đẻ" -> "bố"
    (r"^(?P<k>.+?) (?:phu than|than phu|cha de) (?:cua )?(?P<a>.+)$", "{k} bố {a}", "phụ thân cha đẻ của"),
    # chains: "chi nhánh|showroom X", "cửa hàng thuộc chuỗi|của X"
    (r"^(?:chi nhanh|showroom|cua hang (?:thuoc chuoi|cua|thuoc)) (?P<b>.+)$", "cửa hàng {b}",
     "chi nhánh showroom cửa hàng thuộc chuỗi của"),
]]


def _tokens(query: str, accented: set[str]) -> tuple[list[str], str, list[tuple[int, int, int]]]:
    """Original words, their folded text, and (start, end, word index) of every folded word. A word typed with
    accents that is none of the rule's connector spellings gets a "~" so no connector literal matches it
    ("khu đô thị do X" -> "khu do~ thi do X": only the second "do" can be the connector)."""
    words = query.split()
    spans, parts, pos = [], [], 0
    for i, w in enumerate(words):
        mark = "~" if has_accents(w) and norm(w) not in accented else ""
        for f in fold(w).split():
            f += mark
            spans.append((pos, pos + len(f), i))
            parts.append(f)
            pos += len(f) + 1
    return words, " ".join(parts), spans


def _words_in(words, spans, a: int, b: int) -> list[int]:
    return sorted({i for s, e, i in spans if s >= a and e <= b})


def _apply(query: str, pat: re.Pattern, tmpl: str, accented: set[str]) -> str | None:
    words, text, spans = _tokens(query, accented)
    m = pat.match(text)
    if not m:
        return None
    groups = {k: v for k, v in m.groupdict().items() if v is not None}
    out = {}
    for k in groups:
        idx = _words_in(words, spans, m.start(k), m.end(k))
        out[k] = REL_CANON[groups[k]] if k == "r" else " ".join(words[idx[0]:idx[-1] + 1]) if idx else groups[k]
    return tmpl.format(**out)


def normalize(query: str) -> str:
    """The canonical wording of a paraphrased multi-hop query; any other query comes back unchanged."""
    for _ in range(3):  # a rewrite can expose another: "X có những bức tượng nào" -> "bức tượng ở X" -> "tượng ở X"
        before = query
        for pat, tmpl, accented in RULES:
            new = _apply(query, pat, tmpl, accented)
            if new is not None:
                query = new
        if query == before:
            break
    return query


if __name__ == "__main__":
    for q, want in [("Đồng Tháp có những bức tượng nào", "tượng ở Đồng Tháp"),
                    ("nha tho chung giao phan nha tho giao xu dung vi", "nha tho cùng giáo phận với nha tho giao xu dung vi"),
                    ("tòa nhà được A&B Group xây dựng", "tòa nhà do A&B Group xây"),
                    ("công trình từ thời Đinh", "công trình thời nhà Đinh"),
                    ("cảng nằm cạnh Green sân Vinpearl Golf Hải Phòng", "cảng gần Green sân Vinpearl Golf Hải Phòng"),
                    ("chợ ở Khánh Hòa toàn cảnh", "chợ ở Khánh Hòa toàn cảnh"),
                    ("toan canh cang van phong tu tren cao", "toan canh cang van phong tu tren cao"),
                    ("nhà thờ Giáo phận Hải Phòng", "nhà thờ thuộc giáo phận Hải Phòng"),
                    ("công viên của tỉnh Đồng Nai", "công viên ở tỉnh Đồng Nai"),
                    ("khu đô thị được APEC Construction phát triển", "khu đô thị do APEC Construction xây"),
                    ("Vincom Hạ Long trưng bày ô tô", "Vincom Hạ Long trưng bày ô tô")]:
        got = normalize(q)
        assert got == want, (q, got)
    print("ok")
