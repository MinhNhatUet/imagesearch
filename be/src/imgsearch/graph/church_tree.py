"""Catholic hierarchy from the user's answers (db/attributes/manual/church_answers.json, 2026-11-25):
nhà thờ -> giáo xứ -> giáo hạt -> giáo phận -> giáo tỉnh (tổng giáo phận Hà Nội). All edges are PART_OF
with evidence "user"; the existing MEMBER_OF edge to the diocese (read from the name) stays, so
"cùng giáo phận" keeps working. A level the user left out is skipped."""
from __future__ import annotations

import json

from .. import config
from ..search.entities import fold

ANSWERS = config.DATA / "attributes" / "manual" / "church_answers.json"
TOP = "Giáo tỉnh Hà Nội"


def link(nodes: dict, edges: list[dict], node) -> dict:
    if not ANSWERS.exists():
        return {}
    answers = json.loads(ANSWERS.read_text(encoding="utf-8"))
    diocese_node = {}  # reuse the member node the church names already created ("Phát Diệm")
    for e in edges:
        if e["predicate"] == "MEMBER_OF" and e["src"].split(":", 1)[-1] in answers:
            diocese_node.setdefault(nodes[e["dst"]]["label"], e["dst"])
    seen, added = set(), 0

    def part_of(src, dst, text):
        nonlocal added
        if (src, dst) not in seen and src != dst:
            seen.add((src, dst))
            edges.append({"src": src, "predicate": "PART_OF", "dst": dst, "tenant_id": config.DEFAULT_TENANT,
                          "evidence_source": "user", "evidence_text": text})
            added += 1
    top = node("diocese:" + fold(TOP), "diocese", TOP)
    for eid, a in answers.items():
        church = "entity:" + eid
        if church not in nodes:
            continue
        ko = lambda x: fold(x) in ("ko", "")
        dio = a["diocese"]
        d = diocese_node.get(dio) or node("diocese:" + fold(dio), "diocese", dio)
        part_of(d, top, f"{dio} thuộc giáo tỉnh Hà Nội")
        parent = d
        for kind, key in (("deanery", "deanery"), ("parish", "parish")):
            if ko(a[key]):
                continue
            n = node(f"{kind}:{fold(a[key])}|{fold(dio)}", kind, a[key])
            part_of(n, parent, f"{a[key]} ({dio})")
            parent = n
        part_of(church, parent, nodes[church]["label"])
    # The direct church -> diocese edge (read from the name) stays for search ("cùng giáo phận") but
    # is marked a shortcut, so the viewer shows nhà thờ -> giáo xứ -> giáo hạt -> giáo phận only.
    chained = {e["src"] for e in edges if e["predicate"] == "PART_OF" and e["src"].startswith("entity:")
               and nodes.get(e["dst"], {}).get("kind") in ("parish", "deanery")}
    dioceses = set(diocese_node.values())
    hidden = 0
    for e in edges:
        if e["predicate"] == "MEMBER_OF" and e["src"] in chained and e["dst"] in dioceses:
            e["via_chain"] = True
            hidden += 1
    return {"church_direct_hidden": hidden, "church_part_of": added, "church_parishes": sum(1 for n in nodes.values() if n["kind"] == "parish")}
