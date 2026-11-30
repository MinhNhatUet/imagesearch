"""Build an SVG Vietnam map (province borders + outline) from GADM level 3, for the login page.
Usage: PYTHONPATH=<shapely> python3 vnmap.py <gadm.json> <out.json>"""
import json, math, sys
from collections import defaultdict
from shapely.geometry import shape, Polygon, MultiPolygon
from shapely.ops import unary_union
import unicodedata

# Terrain regions, for atlas-like colours on the login map (old 63-province names, accents ignored).
REGIONS = {
    "nui_bac": "Hà Giang, Cao Bằng, Lào Cai, Lai Châu, Điện Biên, Sơn La, Yên Bái, Bắc Kạn, Tuyên Quang, Lạng Sơn, Hòa Bình",
    "trung_du": "Thái Nguyên, Phú Thọ, Bắc Giang, Quảng Ninh, Vĩnh Phúc",
    "dong_bang_song_hong": "Hà Nội, Hải Phòng, Hải Dương, Hưng Yên, Bắc Ninh, Hà Nam, Nam Định, Thái Bình, Ninh Bình",
    "bac_trung_bo": "Thanh Hóa, Nghệ An, Hà Tĩnh, Quảng Bình, Quảng Trị, Thừa Thiên Huế",
    "duyen_hai_nam_trung_bo": "Đà Nẵng, Quảng Nam, Quảng Ngãi, Bình Định, Phú Yên, Khánh Hòa, Ninh Thuận, Bình Thuận",
    "tay_nguyen": "Kon Tum, Gia Lai, Đắk Lắk, Đắk Nông, Lâm Đồng",
    "dong_nam_bo": "Bình Phước, Tây Ninh, Bình Dương, Đồng Nai, Bà Rịa-Vũng Tàu, Hồ Chí Minh",
    "dbscl": "Long An, Tiền Giang, Bến Tre, Trà Vinh, Vĩnh Long, Đồng Tháp, An Giang, Kiên Giang, Cần Thơ, Hậu Giang, Sóc Trăng, Bạc Liêu, Cà Mau",
}


def key(name):
    t = unicodedata.normalize("NFD", name.replace("đ", "d").replace("Đ", "D"))
    return "".join(c for c in t if c.isalnum() and unicodedata.category(c) != "Mn").lower()


PROVINCE_REGION = {key(n): region for region, names in REGIONS.items() for n in names.split(", ")}
LON0, LAT1, KX, SCALE = 102.0, 23.6, math.cos(math.radians(16)), 40  # equirectangular around 16°N, 40 px/deg
def xy(lon, lat): return round((lon - LON0) * KX * SCALE, 1), round((LAT1 - lat) * SCALE, 1)

def path(geom):
    polys = geom.geoms if isinstance(geom, MultiPolygon) else [geom]
    out = []
    for p in polys:
        if p.area < 0.0015: continue  # drop specks
        pts = [xy(*c) for c in p.exterior.coords]
        out.append("M" + "L".join(f"{x} {y}" for x, y in pts[:-1]) + "Z")
    return "".join(out)

g = json.load(open(sys.argv[1]))
by, names = defaultdict(list), {}
for f in g["features"]:
    by[f["properties"]["GID_1"]].append(shape(f["geometry"]).buffer(0))
    names[f["properties"]["GID_1"]] = f["properties"]["NAME_1"]
provs = {k: unary_union(v) for k, v in by.items()}
region_of = {}
for gid, name in names.items():
    assert key(name) in PROVINCE_REGION, name  # every province has a region
    region_of[gid] = PROVINCE_REGION[key(name)]
country = unary_union(list(provs.values())).simplify(0.02)
paths = [{"n": names[k], "r": region_of[k], "d": path(p.simplify(0.025))} for k, p in provs.items()]
w, _ = xy(114.6, 0); _, h = xy(0, 7.4)
json.dump({"w": w, "h": h, "lon0": LON0, "lat1": LAT1, "kx": round(KX, 6), "scale": SCALE,
           "outline": path(country), "provinces": paths}, open(sys.argv[2], "w"), separators=(",", ":"))
assert 0 < xy(105.85, 21.03)[0] < w and 0 < xy(106.7, 10.78)[1] < h  # Hà Nội, TP HCM inside the frame
print("ok", len(paths), "provinces")
