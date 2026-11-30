"""Place names used to recognise provinces in entity names, notes and queries.

Provinces are the 63 pre-2025 units, because that is how the source data names
places. A few well-known city names map to their province; edges created through
those carry evidence "gazetteer" so they can be told apart from literal matches.
"""
from __future__ import annotations

VERSION = 2

PROVINCES = [
    "An Giang", "Bà Rịa - Vũng Tàu", "Bắc Giang", "Bắc Kạn", "Bạc Liêu", "Bắc Ninh", "Bến Tre", "Bình Định",
    "Bình Dương", "Bình Phước", "Bình Thuận", "Cà Mau", "Cần Thơ", "Cao Bằng", "Đà Nẵng", "Đắk Lắk", "Đắk Nông",
    "Điện Biên", "Đồng Nai", "Đồng Tháp", "Gia Lai", "Hà Giang", "Hà Nam", "Hà Nội", "Hà Tĩnh", "Hải Dương",
    "Hải Phòng", "Hậu Giang", "Hòa Bình", "Hưng Yên", "Khánh Hòa", "Kiên Giang", "Kon Tum", "Lai Châu", "Lâm Đồng",
    "Lạng Sơn", "Lào Cai", "Long An", "Nam Định", "Nghệ An", "Ninh Bình", "Ninh Thuận", "Phú Thọ", "Phú Yên",
    "Quảng Bình", "Quảng Nam", "Quảng Ngãi", "Quảng Ninh", "Quảng Trị", "Sóc Trăng", "Sơn La", "Tây Ninh",
    "Thái Bình", "Thái Nguyên", "Thanh Hóa", "Thừa Thiên Huế", "Tiền Giang", "TP Hồ Chí Minh", "Trà Vinh",
    "Tuyên Quang", "Vĩnh Long", "Vĩnh Phúc", "Yên Bái",
]

# Literal alternative spellings of a province (same place, different writing).
SPELLINGS = {
    "TP Hồ Chí Minh": ["TP.HCM", "TPHCM", "TP HCM", "HCM", "Hồ Chí Minh", "TP. Hồ Chí Minh", "Thành phố Hồ Chí Minh",
                       "Sài Gòn", "Saigon", "SG"],
    "Bà Rịa - Vũng Tàu": ["Bà Rịa – Vũng Tàu", "Bà Rịa–Vũng Tàu", "Bà Rịa Vũng Tàu", "BR-VT"],
    "Thừa Thiên Huế": ["Thừa Thiên - Huế", "TT Huế"],
    "Đắk Lắk": ["Đăk Lăk", "Đắc Lắc"],
    "Hòa Bình": ["Hoà Bình"],
    "Thanh Hóa": ["Thanh Hoá"],
    "Khánh Hòa": ["Khánh Hoà"],
}

# City or well-known place -> province. External knowledge; edges cite "gazetteer".
CITIES = {
    "Huế": "Thừa Thiên Huế", "Vũng Tàu": "Bà Rịa - Vũng Tàu", "Đà Lạt": "Lâm Đồng", "Nha Trang": "Khánh Hòa",
    "Hạ Long": "Quảng Ninh", "Hội An": "Quảng Nam", "Sa Pa": "Lào Cai", "Sapa": "Lào Cai", "Phú Quốc": "Kiên Giang",
    "Quy Nhơn": "Bình Định", "Buôn Ma Thuột": "Đắk Lắk", "Phan Thiết": "Bình Thuận", "Mũi Né": "Bình Thuận",
    "Côn Đảo": "Bà Rịa - Vũng Tàu", "Thủ Đức": "TP Hồ Chí Minh", "Biên Hòa": "Đồng Nai", "Pleiku": "Gia Lai",
    "Vinh": "Nghệ An", "Hà Đông": "Hà Nội", "Tam Cốc": "Ninh Bình", "Cù Lao Chàm": "Quảng Nam",
    # Well-known nicknames (2026-11-25, "biệt thự cổ ở thành phố sương mù"); common knowledge, not data.
    "thành phố sương mù": "Lâm Đồng", "thành phố ngàn hoa": "Lâm Đồng", "xứ sở ngàn hoa": "Lâm Đồng",
    "cố đô": "Thừa Thiên Huế", "cố đô Huế": "Thừa Thiên Huế", "xứ Huế": "Thừa Thiên Huế", "phố Hội": "Quảng Nam",
    "phố núi": "Gia Lai", "thành phố hoa phượng đỏ": "Hải Phòng", "đất Cảng": "Hải Phòng", "thủ đô": "Hà Nội",
    "Hà thành": "Hà Nội", "thành phố đáng sống": "Đà Nẵng", "thành phố mang tên Bác": "TP Hồ Chí Minh",
    "Hòn ngọc Viễn Đông": "TP Hồ Chí Minh", "đảo ngọc": "Kiên Giang", "thành phố biển Nha Trang": "Khánh Hòa",
    "Tây Đô": "Cần Thơ", "đất võ": "Bình Định", "thành phố Thủ Dầu Một": "Bình Dương",
}

# Phrases that contain a province name but are not that place (streets, events).
NOT_PLACES = ["Điện Biên Phủ"]


# Regions -> provinces (the 63 units above). External knowledge, not from the data: the three
# regions of Vietnam (Bắc Bộ 25, Trung Bộ 19 incl. Tây Nguyên, Nam Bộ 19) and the usual names of
# their sub-regions. Plans built from these cite "gazetteer:region" as evidence.
_NORTH = ["Hà Nội", "Hải Phòng", "Quảng Ninh", "Vĩnh Phúc", "Bắc Ninh", "Hải Dương", "Hưng Yên", "Thái Bình",
          "Hà Nam", "Nam Định", "Ninh Bình", "Hà Giang", "Cao Bằng", "Bắc Kạn", "Tuyên Quang", "Lào Cai",
          "Yên Bái", "Thái Nguyên", "Lạng Sơn", "Bắc Giang", "Phú Thọ", "Điện Biên", "Lai Châu", "Sơn La", "Hòa Bình"]
_RED_RIVER_DELTA = _NORTH[:11]
_CENTRAL_HIGHLANDS = ["Kon Tum", "Gia Lai", "Đắk Lắk", "Đắk Nông", "Lâm Đồng"]
_CENTRAL = ["Thanh Hóa", "Nghệ An", "Hà Tĩnh", "Quảng Bình", "Quảng Trị", "Thừa Thiên Huế", "Đà Nẵng", "Quảng Nam",
            "Quảng Ngãi", "Bình Định", "Phú Yên", "Khánh Hòa", "Ninh Thuận", "Bình Thuận"] + _CENTRAL_HIGHLANDS
_MEKONG = ["Long An", "Tiền Giang", "Bến Tre", "Trà Vinh", "Vĩnh Long", "Đồng Tháp", "An Giang", "Kiên Giang",
           "Cần Thơ", "Hậu Giang", "Sóc Trăng", "Bạc Liêu", "Cà Mau"]
_SOUTH = ["Bình Phước", "Bình Dương", "Đồng Nai", "Tây Ninh", "Bà Rịa - Vũng Tàu", "TP Hồ Chí Minh"] + _MEKONG
# Region label -> (spellings as typed, provinces). Spellings are matched accent-insensitively
# on whole words; "phía bắc" is left out on purpose ("phía bắc hồ Gươm" is a direction).
REGIONS = {
    "miền Bắc": (["miền Bắc", "Bắc Bộ", "ngoài Bắc"], _NORTH),
    "Đồng bằng sông Hồng": (["đồng bằng sông Hồng", "ĐBSH"], _RED_RIVER_DELTA),
    "miền Trung": (["miền Trung", "Trung Bộ"], _CENTRAL),
    "Tây Nguyên": (["Tây Nguyên"], _CENTRAL_HIGHLANDS),
    "miền Nam": (["miền Nam", "Nam Bộ", "trong Nam"], _SOUTH),
    "miền Tây": (["miền Tây", "miền Tây Nam Bộ", "đồng bằng sông Cửu Long", "ĐBSCL"], _MEKONG),
}
# The 8 geographic zones (vùng) under the three regions (miền), for the graph's place tree
# (user, 2026-11-25: "làm thêm vùng rồi miền"): tỉnh -> vùng -> miền. ĐBSH keeps Quảng Ninh as
# in the table above (2008 definition), so Tây Bắc + Đông Bắc + ĐBSH = the 25 of miền Bắc.
_NORTH_WEST = ["Điện Biên", "Lai Châu", "Sơn La", "Hòa Bình", "Lào Cai", "Yên Bái"]
_NORTH_EAST = ["Hà Giang", "Cao Bằng", "Bắc Kạn", "Tuyên Quang", "Thái Nguyên", "Lạng Sơn", "Bắc Giang", "Phú Thọ"]
_NORTH_CENTRAL = ["Thanh Hóa", "Nghệ An", "Hà Tĩnh", "Quảng Bình", "Quảng Trị", "Thừa Thiên Huế"]
_SOUTH_CENTRAL = ["Đà Nẵng", "Quảng Nam", "Quảng Ngãi", "Bình Định", "Phú Yên", "Khánh Hòa", "Ninh Thuận", "Bình Thuận"]
_SOUTH_EAST = ["Bình Phước", "Bình Dương", "Đồng Nai", "Tây Ninh", "Bà Rịa - Vũng Tàu", "TP Hồ Chí Minh"]
ZONES = {  # vùng -> (miền, provinces)
    "Tây Bắc": ("miền Bắc", _NORTH_WEST), "Đông Bắc": ("miền Bắc", _NORTH_EAST),
    "Đồng bằng sông Hồng": ("miền Bắc", _RED_RIVER_DELTA),
    "Bắc Trung Bộ": ("miền Trung", _NORTH_CENTRAL), "Duyên hải Nam Trung Bộ": ("miền Trung", _SOUTH_CENTRAL),
    "Tây Nguyên": ("miền Trung", _CENTRAL_HIGHLANDS),
    "Đông Nam Bộ": ("miền Nam", _SOUTH_EAST), "Đồng bằng sông Cửu Long": ("miền Nam", _MEKONG),
}
assert sorted(p for _, ps in ZONES.values() for p in ps) == sorted(PROVINCES)
# Search spellings for the new zones; bare "Tây Bắc" / "Đông Bắc" are left out (directions).
REGIONS.update({
    "Tây Bắc": (["vùng Tây Bắc", "Tây Bắc Bộ", "miền núi Tây Bắc"], _NORTH_WEST),
    "Đông Bắc": (["vùng Đông Bắc", "Đông Bắc Bộ"], _NORTH_EAST),
    "Bắc Trung Bộ": (["Bắc Trung Bộ"], _NORTH_CENTRAL),
    "Duyên hải Nam Trung Bộ": (["Nam Trung Bộ", "duyên hải Nam Trung Bộ", "duyên hải miền Trung"], _SOUTH_CENTRAL),
    "Đông Nam Bộ": (["Đông Nam Bộ", "miền Đông", "miền Đông Nam Bộ"], _SOUTH_EAST),
})
assert len(set(_NORTH) | set(_CENTRAL) | set(_SOUTH)) == len(PROVINCES) == 63
assert set(_NORTH + _CENTRAL + _SOUTH) == set(PROVINCES)

# "<adjective> nhất" in a page title or caption -> the key it is stored under ("to" and "lớn"
# are one size word). Used only to rank, never to filter, until its precision is measured.
SUPERLATIVE_WORDS = {"lớn": "lớn", "to": "lớn", "cao": "cao", "dài": "dài", "rộng": "rộng", "cổ": "cổ",
                     "lâu đời": "cổ", "đẹp": "đẹp", "nhỏ": "nhỏ", "hiện đại": "hiện đại", "nổi tiếng": "nổi tiếng"}


# The 2025 merger (63 -> 34 units): new unit -> the old provinces it took in (common knowledge).
# Sources written after mid-2025 name the new unit ("Hồ Tràm thuộc Thành phố Hồ Chí Minh"); the
# data uses the 63 old provinces, so a new name only narrows the old one to this set.
MERGED_2025 = {
    "Tuyên Quang": ["Tuyên Quang", "Hà Giang"], "Lào Cai": ["Lào Cai", "Yên Bái"],
    "Thái Nguyên": ["Thái Nguyên", "Bắc Kạn"], "Phú Thọ": ["Phú Thọ", "Vĩnh Phúc", "Hòa Bình"],
    "Bắc Ninh": ["Bắc Ninh", "Bắc Giang"], "Hưng Yên": ["Hưng Yên", "Thái Bình"],
    "Hải Phòng": ["Hải Phòng", "Hải Dương"], "Ninh Bình": ["Ninh Bình", "Hà Nam", "Nam Định"],
    "Quảng Trị": ["Quảng Trị", "Quảng Bình"], "Đà Nẵng": ["Đà Nẵng", "Quảng Nam"],
    "Quảng Ngãi": ["Quảng Ngãi", "Kon Tum"], "Gia Lai": ["Gia Lai", "Bình Định"],
    "Khánh Hòa": ["Khánh Hòa", "Ninh Thuận"], "Lâm Đồng": ["Lâm Đồng", "Đắk Nông", "Bình Thuận"],
    "Đắk Lắk": ["Đắk Lắk", "Phú Yên"], "TP Hồ Chí Minh": ["TP Hồ Chí Minh", "Bình Dương", "Bà Rịa - Vũng Tàu"],
    "Đồng Nai": ["Đồng Nai", "Bình Phước"], "Tây Ninh": ["Tây Ninh", "Long An"],
    "Cần Thơ": ["Cần Thơ", "Sóc Trăng", "Hậu Giang"], "Vĩnh Long": ["Vĩnh Long", "Bến Tre", "Trà Vinh"],
    "Đồng Tháp": ["Đồng Tháp", "Tiền Giang"], "Cà Mau": ["Cà Mau", "Bạc Liêu"], "An Giang": ["An Giang", "Kiên Giang"],
}
