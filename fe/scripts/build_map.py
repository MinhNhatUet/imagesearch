"""Step 3: join candidates (curate.py) with the visual picks into
src/data/loginMap.json (map paths from vnmap.py) and src/data/loginWall.json. Places without a pick are dropped.
picks.json: place -> {"id": chosen image_id,
  "q": optional query a click searches for, only when the shown name does not find the place (the data's own
       entity name; each was checked against /search on 28/11),
  "as": optional display name when the photo shows a differently named place}.
Usage: python3 build_map.py <candidates.json> <vnmap.json>"""
import json, sys
from pathlib import Path

HERE = Path(__file__).parent
picks = json.load(open(HERE / "picks.json"))
areas, wall = [], []
for a in json.load(open(sys.argv[1])):
    places = []
    for p in a["places"]:
        pick = picks.get(p["title"])
        if not pick: continue
        c = next((x for x in p["cands"] if x["id"] == pick["id"]), None)
        assert c, f"picked image of {p['title']} is no longer a candidate (hidden or removed?)"
        text = (c["wiki"] or {}).get("extract") or c["mo_ta"]
        places.append({"title": pick.get("as", p["title"]), "q": pick.get("q", pick.get("as", p["title"])), "images": p["n"], "url": (c["wiki"] or {}).get("url"), "text": text[:240], "img": c["u"],
                       "r": round(c["h"] / c["w"], 2)})  # height/width, so grids can reserve the space before the photo loads
        wall.append({"t": pick.get("as", p["title"]), "u": c["u"], "r": round(c["h"] / c["w"], 2)})
    if places:
        areas.append({"name": a["name"], "lat": a["lat"], "lon": a["lon"], "places": places[:4]})
assert len(picks) == len(wall), "a pick names a place that has no candidates"
m = json.load(open(sys.argv[2])); m["areas"] = areas
out = HERE.parent / "src/data"
json.dump(m, open(out / "loginMap.json", "w"), ensure_ascii=False, separators=(",", ":"))
json.dump(wall, open(out / "loginWall.json", "w"), ensure_ascii=False, indent=0)
print(len(areas), "areas,", len(wall), "photos")
