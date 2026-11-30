"""Step 1 of the login map data: hand-picked famous places per area -> candidate photos from approved data.
Usage (from imgsearch/): python3 curate.py <hidden_ids.txt> <candidates.json>
Step 2 is a visual pick (picks.json: place title -> chosen image_id); build_map.py joins both."""
import json, re, sys
from collections import defaultdict

# area, lat, lon, [(place title, entity-name regex)]
AREAS = [
    ("Hà Nội", 21.028, 105.854, [("Hồ Hoàn Kiếm", r"Thê Húc|Tháp Rùa|Hồ Hoàn Kiếm sáng"), ("Văn Miếu – Quốc Tử Giám", r"Sân Văn Miếu HN|Hồ Văn \(Văn Miếu"),
                                  ("Nhà hát Lớn Hà Nội", r"Nhà hát Lớn Hà Nội|Nhà Hát Lớn Hà Nội"), ("Cầu Long Biên", r"Cầu Long Biên"), ("Lăng Chủ tịch Hồ Chí Minh", r"Lăng (Chủ tịch|Bác)")]),
    ("Hạ Long", 20.951, 107.080, [("Vịnh Hạ Long", r"[Vv]ịnh Hạ Long|Cửa Vạn|Bái Tử Long|Sửng Sốt|Ti Tốp"), ("Bãi Cháy", r"Bãi Cháy"), ("Tuần Châu", r"Tuần Châu")]),
    ("Điện Biên Phủ", 21.386, 103.023, [("Tượng đài Chiến thắng Điện Biên Phủ", r"Tượng đài [Cc]hiến thắng Điện Biên"), ("Đồi A1", r"Đồi A1"), ("Hầm Đờ Cát", r"Đờ Cát|De Castries")]),
    ("Sa Pa", 22.336, 103.844, [("Nhà thờ đá Sa Pa", r"Nhà thờ (đá )?Sa ?[Pp]a"), ("Bản Cát Cát", r"Cát Cát"), ("Đỉnh Fansipan", r"Fansipan")]),
    ("Hà Giang", 22.823, 104.984, [("Cột cờ Lũng Cú", r"Lũng Cú"), ("Đèo Mã Pí Lèng", r"Mã Pí Lèng|Đường Hạnh Phúc"), ("Phố cổ Đồng Văn", r"Đồng Văn")]),
    ("Ninh Bình", 20.250, 105.975, [("Tràng An", r"Tràng An"), ("Chùa Bái Đính", r"Bái Đính"), ("Tam Cốc – Bích Động", r"Tam Cốc|Bích Động"), ("Nhà thờ đá Phát Diệm", r"Phát Diệm")]),
    ("Phong Nha", 17.590, 106.283, [("Phong Nha – Kẻ Bàng", r"Phong Nha|Thiên Đường|Sơn Đoòng")]),
    ("Huế", 16.464, 107.591, [("Chùa Thiên Mụ", r"Thiên Mụ"), ("Đại Nội Huế", r"Đại Nội|Kinh thành Huế|Ngọ Môn|Kỳ đài"), ("Lăng Tự Đức", r"Lăng Tự Đức|lăng Tự Đức"),
                                ("Lăng Minh Mạng", r"Lăng Minh Mạng"), ("Cầu Trường Tiền", r"Cầu Trường Tiền")]),
    ("Đà Nẵng", 16.054, 108.202, [("Cầu Rồng", r"Cầu Rồng|cầu Rồng"), ("Chùa Linh Ứng Sơn Trà", r"Linh Ứng"), ("Bà Nà Hills", r"Bà Nà|Cầu Vàng"), ("Ngũ Hành Sơn", r"Ngũ Hành Sơn")]),
    ("Hội An", 15.880, 108.338, [("Phố cổ Hội An", r"Phố cổ Hội An|phố cổ Hội An"), ("Chùa Cầu", r"Chùa Cầu"), ("Thánh địa Mỹ Sơn", r"Mỹ Sơn")]),
    ("Quy Nhơn", 13.776, 109.223, [("Eo Gió", r"Eo Gió"), ("Ghềnh Ráng", r"Ghềnh Ráng"), ("Tháp Đôi", r"Tháp Đôi"), ("Kỳ Co", r"Kỳ Co")]),
    ("Nha Trang", 12.238, 109.196, [("Tháp Bà Ponagar", r"Po ?[Nn]agar|Tháp Bà"), ("Chùa Long Sơn", r"Long Sơn.*Nha Trang|chùa Long Sơn"), ("Biển Nha Trang", r"[Bb]iển Nha Trang|Trần Phú.*Nha Trang")]),
    ("Đà Lạt", 11.940, 108.458, [("Hồ Xuân Hương", r"Hồ Xuân Hương|hồ Xuân Hương"), ("Ga Đà Lạt", r"Ga Đà Lạt"), ("Quảng trường Lâm Viên", r"Lâm Viên"), ("Thung lũng Tình Yêu", r"Thung lũng Tình Yêu")]),
    ("Vũng Tàu", 10.346, 107.084, [("Tượng Chúa Kitô Vua", r"Chúa Ki[tô]|Kitô Vua|Núi Nhỏ"), ("Bãi Sau", r"Bãi Sau"), ("Ngọn hải đăng Vũng Tàu", r"[Hh]ải đăng Vũng Tàu")]),
    ("Côn Đảo", 8.683, 106.607, [("Nghĩa trang Hàng Dương", r"Hàng Dương"), ("Nhà tù Côn Đảo", r"Côn Đảo.*(tù|Chuồng cọp)|Nhà tù Côn Đảo")]),
    ("TP Hồ Chí Minh", 10.776, 106.700, [("Nhà thờ Đức Bà", r"Nhà thờ Đức Bà|Nhà thờ chính tòa Đức Bà"), ("Bưu điện Thành phố", r"Bưu điện (Trung tâm|Thành phố) Sài Gòn|Bưu điện Thành phố"),
                                         ("Phố đi bộ Nguyễn Huệ", r"Nguyễn Huệ"), ("Dinh Độc Lập", r"Dinh Độc Lập|Hội trường Thống Nhất"), ("Landmark 81", r"Landmark 81")]),
    ("Cần Thơ", 10.045, 105.746, [("Chợ nổi Cái Răng", r"Cái Răng"), ("Bến Ninh Kiều", r"Ninh Kiều")]),
    ("Phú Quốc", 10.227, 103.964, [("Hòn Thơm", r"Hòn Thơm"), ("Dinh Cậu", r"Dinh Cậu"), ("Bãi Sao", r"Bãi Sao")]),
]
PRODUCTION = re.compile(r"nuôi|lồng bè|nhà máy|công trường|thi công|bể chứa|bồn|khu công nghiệp|container|logistics|thủy điện|cảng cạn|xưởng|sản xuất|ống khói|trạm |cống|kênh|metro|bãi xe", re.I)
PER_PLACE = 6

hidden = set(open(sys.argv[1]).read().split())
wiki = {}
for l in open("data/external/wiki/knowledge.jsonl"):
    r = json.loads(l)
    if (r.get("place") or {}).get("extract"): wiki[r["entity_id"]] = r["place"]
cands = defaultdict(list)  # (area, title) -> images
for l in open("data/current/images.jsonl"):
    r = json.loads(l)
    if r["image_id"] in hidden or not r["image_url"].startswith("https") or (r.get("width") or 0) < 500: continue
    for k in r["links"]:
        if PRODUCTION.search(k["entity_name"] + " " + k.get("mo_ta", "")): continue  # caption = what the photo shows
        for area, _, _, places in AREAS:
            for title, rx in places:
                if re.search(rx, k["entity_name"]):
                    cands[(area, title)].append({"id": r["image_id"], "u": r["image_url"], "w": r["width"], "h": r["height"],
                                                 "mo_ta": k.get("mo_ta", ""), "wiki": wiki.get(k["entity_id"])})
out = []
for area, lat, lon, places in AREAS:
    ps = []
    for title, _ in places:
        c = {x["id"]: x for x in cands[(area, title)]}.values()
        c = sorted(c, key=lambda x: -x["w"])[:PER_PLACE]
        if c: ps.append({"title": title, "n": len(cands[(area, title)]), "cands": c})
        print(f"{area:16} {title:32} {len(cands[(area, title)])}")
    out.append({"name": area, "lat": lat, "lon": lon, "places": ps})
json.dump(out, open(sys.argv[2], "w"), ensure_ascii=False, indent=1)
