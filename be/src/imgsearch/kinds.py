"""Kinds of things, with diacritics: one vocabulary for search and the offline steps.

  KIND_HEADS   the kind a name starts with ("Cầu Bạch Đằng" -> "cầu"; records.description_document keeps it
               when it takes the proper name out of a caption)
  KINDS        every kind a query can ask about ("tượng Phật lớn nhất" -> "tượng"; search.multihop.kind_of)
  KIND_GROUPS  kinds that are one kind for "<adj> nhất": "tháp cao nhất" is Landmark 81, typed "Tòa nhà ..."
  TALL_KINDS   groups whose "lớn / to nhất" is the height, not an area (search.multihop.order_attr)
  PART_NOUNS   parts of or things near an entity in article text: "mái / tháp chuông cao 14m" in a church
               article is not the church (external.sizes.page_height)
"""
from __future__ import annotations

KIND_HEADS = sorted(["nhà thờ", "chùa", "đền", "đình", "miếu", "lăng", "tháp", "bãi", "bãi biển", "cầu", "chợ", "cảng", "bến",
                     "sân", "công viên", "bệnh viện", "khách sạn", "nhà hàng", "trung tâm", "tượng đài", "tượng", "nghĩa trang",
                     "bảo tàng", "nhà máy", "trạm", "bưu điện", "nhà ga", "ga", "trường", "khu", "tòa nhà", "toà nhà", "cửa hàng",
                     "siêu thị", "quảng trường", "hồ", "núi", "đảo", "thác", "hang", "động", "vườn", "cột mốc", "nhà"], key=len, reverse=True)

KIND_GROUPS = {**{k: "tượng" for k in ("tượng", "tượng đài", "pho tượng", "bức tượng")},
               **{k: "tháp" for k in ("tháp", "bảo tháp", "tòa tháp", "tòa nhà", "toà nhà", "tòa", "toà", "cao ốc", "tổ hợp",
                                      "chung cư")}}

TALL_KINDS = ("tượng", "tháp", "cột cờ", "hải đăng")

KINDS = sorted({*KIND_HEADS, *KIND_GROUPS, *TALL_KINDS, "nhà hát", "đường", "phố", "sân vận động", "sân bay", "đại học",
                "khu đô thị", "biệt thự", "trung tâm thương mại", "vịnh"}, key=len, reverse=True)

PART_NOUNS = ["tháp chuông", "tháp nghiêng", "cột", "mái", "bệ", "cây", "trụ", "tường", "đồi", "đỉnh", "trần", "phù điêu",
              "mộ", "bia", "đài", "khối", "cửa", "cổng", "đập", "mực nước", "hòn non bộ", "biểu tượng", "nền", "tĩnh không",
              "công trình"]


def group(kind: str | None) -> str | None:
    return KIND_GROUPS.get(kind, kind)


def same_kind(kind: str | None) -> set[str]:
    """Every kind of the same group ("tòa nhà" -> tháp, cao ốc, chung cư ...), the kind alone when it has none."""
    g = group(kind)
    return {k for k, v in KIND_GROUPS.items() if v == g} or {kind}
