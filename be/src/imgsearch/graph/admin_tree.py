"""Administrative tree: commune -> district -> province (user, 2026-11-25: "nối node từ thôn, làng rồi
xã rồi quận huyện rồi lên tỉnh thành phố").

Before this, a district / commune was a node named only by its text ("admin:xa tan phu"), so the
many "xã Tân Phú" of different provinces were one node, and nothing linked a commune to its district
or province. Here each such node is matched to the official list of units (db/external/admin_units/
dvhcvn.json: 63 provinces, 696 districts, 10,047 communes, the units before the 2025 merger, which
is what the data uses) and replaced by a node per unit ("admin:00001") with PART_OF edges up to the
province node ("place:ha noi"). A match must be unique once the entity's province and the other
units named for the same entity are taken into account; otherwise the old node stays as it was.

The entity -> province edge stays as well: search uses it directly, and the chain is how a person
(and same-district / same-commune queries) reads where a place is.
"""
from __future__ import annotations

import collections
import json
import re

from .. import config
from ..search.entities import fold
from .admin_tree_p1 import ANSWERS, DISTRICT_TYPES, RENAMED, SOURCE, TYPES, _COMMUNE_RE, _DISTRICT_RE, _STREET_LEAD, link, load, resolve, split, street_of  # noqa: F401
from .admin_tree_p2 import _ADDRESS_WORDS, _COUNTRIES, _FEATURE, _UNIT_TYPED, classify_note, ensure_chain, is_unit_name, known_streets, link_addresses, link_regions, unit_cores  # noqa: F401


if __name__ == "__main__":
    assert split("huyện Gia Lâm") == ("huyen", "gia lam")
    assert split("Phường 05") == ("phuong", "5")
    assert split("TP. Biên Hòa") == ("thanh pho", "bien hoa")
    print("ok")
