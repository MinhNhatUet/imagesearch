"""Read the synced image records and derive the text each image is indexed under."""
from __future__ import annotations

import json
import re
import unicodedata

from . import config


def load_images() -> list[dict]:
    with (config.CURRENT / "images.jsonl").open(encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]


def images_of_entities() -> dict[str, set[str]]:
    """"entity:<id>" -> its approved image ids (links of current/images.jsonl; the graph had them as DEPICTS until 28/11)."""
    out: dict[str, set[str]] = {}
    for r in load_images():
        for link in r["links"]:
            out.setdefault("entity:" + link["entity_id"], set()).add(r["image_id"])
    return out


def main_name(entity_name: str) -> str:
    """Entity name without the trailing parenthesised note."""
    return re.sub(r"\s*\([^)]*\)\s*$", "", entity_name).strip() or entity_name


def strip_accents(text: str) -> str:
    text = unicodedata.normalize("NFD", text.replace("đ", "d").replace("Đ", "D"))
    return "".join(ch for ch in text if unicodedata.category(ch) != "Mn")


KIND_HEADS = sorted(["nhà thờ", "chùa", "đền", "đình", "miếu", "lăng", "tháp", "bãi", "bãi biển", "cầu", "chợ", "cảng", "bến",
                     "sân", "công viên", "bệnh viện", "khách sạn", "nhà hàng", "trung tâm", "tượng đài", "tượng", "nghĩa trang",
                     "bảo tàng", "nhà máy", "trạm", "bưu điện", "nhà ga", "ga", "trường", "khu", "tòa nhà", "toà nhà", "cửa hàng",
                     "siêu thị", "quảng trường", "hồ", "núi", "đảo", "thác", "hang", "động", "vườn", "cột mốc", "nhà"], key=len, reverse=True)


def description_document(record: dict) -> str:
    """Only what the photo shows: the approved captions with every entity name (main name, the words in its
    parentheses) taken out, and no names or group labels appended. Used for descriptive queries (plan doc 8.22):
    in caption_document the names and long group labels outweigh the scene words."""
    names = set()
    for link in record["links"]:
        names.add(main_name(link["entity_name"]))
        names.update(p.strip() for p in re.findall(r"\(([^)]*)\)", link["entity_name"]) for p in re.split(r"[,;/–—]", p))
    names = sorted((n for n in names if len(n) >= 3), key=len, reverse=True)
    out = []
    for link in record["links"]:
        text = link["mo_ta"] or ""
        for n in names:  # "Cầu Bạch Đằng" -> "cầu": the kind of thing stays, the proper name goes
            low = n.lower()
            head = next((h for h in KIND_HEADS if low.startswith(h + " ")), "")
            text = re.sub(re.escape(n), f" {head} ", text, flags=re.IGNORECASE)
        text = re.sub(r"\s+([,.;:])", r"\1", re.sub(r"\s{2,}", " ", text)).strip(" ,.;:")
        if text and text not in out:
            out.append(text)
    return " ".join(out)


def caption_document(record: dict) -> str:
    """Text indexed for an image: its approved captions, entity names and group labels."""
    captions, names, labels = [], [], []
    for link in record["links"]:
        for value, bucket in ((link["mo_ta"], captions), (link["entity_name"], names), (link["leaf_label"], labels)):
            if value and value not in bucket:
                bucket.append(value)
    return " ".join(captions) + " | " + "; ".join(names) + " | " + "; ".join(labels)
