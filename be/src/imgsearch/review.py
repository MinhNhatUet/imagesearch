"""Human-in-the-loop inbox of the automatic pipeline, in PostgreSQL (table review_items).

The pipeline never waits for a person: each step puts what needs a decision in a queue, carries on
with the safe default, and reads the answers on its next run. Admins answer on the web page
/admin (or with `review answer-set`). Every answer keeps who gave it and when; answers are never
deleted, so a question that comes back keeps its earlier answer.

Queues (choices accepted):
  gate                go / no-go of the pipeline: shrink, quality_drop     dong_y | tu_choi
  place               same-place groups (attributes.build)                 yes | no
  wikidata            unsure Wikidata matches (external.wikidata)          Q<number> | khong
  article_fact        samples of untrusted article relations (graph.build) 1 | 0
  knowledge_question  knowledge test questions (eval.build_knowledge_testset) 1 | 2
  dia_chi, giao_xu, nam_xay, nam_hoan_thanh, ai_xay, ton_giao, hang_muc_con   unsure graph
                      attributes (graph.admin_graph)                dong_y | bo | typed value
  trung_noi, quan_the same-place groups / complexes of the graph   yes | no
  su_kien, thoi_ky, nguoi_tuong_niem, tac_gia   unsure monument attributes   dong_y | bo | typed value

Run:  PYTHONPATH=be/src python3 -m imgsearch.review summary
      ... review gate <name> "<detail>" | answer <name> | clear <name>
      ... review import-files       (one time: answers kept in the former CSV files)
"""
from __future__ import annotations

import csv
import io
import json
import re
import sys
from datetime import datetime

from . import config, db

DIR = config.DATA / "review"
YES, NO = "dong_y", "tu_choi"
QUEUES = {
    "gate": {"title": "Quyết định của pipeline", "choices": [YES, NO]},
    "place": {"title": "Bản ghi có phải cùng một địa điểm", "choices": ["yes", "no"]},
    "wikidata": {"title": "Ghép Wikidata chưa chắc", "choices": ["khong"], "free": r"Q\d+"},
    "article_fact": {"title": "Mẫu quan hệ từ bài báo", "choices": ["1", "0"]},
    "knowledge_question": {"title": "Câu hỏi kiểm tra kiến thức", "choices": ["1", "2"]},
    # graph attributes the pipeline is unsure of (graph.admin_graph); text queues also take typed values
    "dia_chi": {"title": "Địa chỉ chưa rõ", "choices": [YES, "bo"], "text": r".{2,200}"},
    "giao_xu": {"title": "Giáo xứ, giáo phận chưa rõ", "choices": [YES, "bo"], "text": r".{2,200}"},
    "nam_xay": {"title": "Năm xây chưa rõ", "choices": [YES, "bo"], "text": r"1[5-9]\d\d|20[0-2]\d"},
    "nam_hoan_thanh": {"title": "Năm hoàn thành chưa rõ", "choices": [YES, "bo"], "text": r"1[5-9]\d\d|20[0-2]\d"},
    "ai_xay": {"title": "Ai xây chưa rõ", "choices": [YES, "bo"], "text": r".{2,200}"},
    "ton_giao": {"title": "Tôn giáo chưa rõ", "choices": [YES, "bo"], "text": r".{2,100}"},
    "hang_muc_con": {"title": "Hạng mục thuộc công trình nào", "choices": [YES, "bo"], "text": r".{2,200}"},
    "trung_noi": {"title": "Các bản ghi cùng một nơi (graph)", "choices": ["yes", "no"]},
    "quan_the": {"title": "Các entity thuộc một quần thể", "choices": ["yes", "no"]},
    "su_kien": {"title": "Sự kiện gắn với di tích", "choices": [YES, "bo"], "text": r".{2,200}"},
    "thoi_ky": {"title": "Thời kỳ chưa rõ", "choices": [YES, "bo"], "text": r".{2,100}"},
    "nguoi_tuong_niem": {"title": "Người được tưởng niệm (từ bài báo)", "choices": [YES, "bo"], "text": r".{2,200}"},
    "tac_gia": {"title": "Tác giả điêu khắc chưa rõ", "choices": [YES, "bo"], "text": r".{2,200}"},
}


def valid_answer(queue: str, value: str) -> str:
    """The normalised answer, or "" when it is not one the queue accepts."""
    spec = QUEUES[queue]
    v = (value or "").strip()
    if v.lower().replace(" ", "_") in spec["choices"]:
        return v.lower().replace(" ", "_")
    if spec.get("free") and re.fullmatch(spec["free"], v.upper()):
        return v.upper()
    if spec.get("text") and re.fullmatch(spec["text"], v):
        return v
    return ""


def put(queue: str, items: dict[str, dict], keep_others: bool = False) -> None:
    """Make `items` (key -> payload) the open questions of a queue. Unanswered questions not in
    `items` are closed (active = false) unless keep_others; answers are never touched."""
    with db.tx() as conn:
        for key, payload in items.items():
            conn.execute(
                "INSERT INTO review_items (queue, item_key, payload) VALUES (%s, %s, %s) "
                "ON CONFLICT (queue, item_key) DO UPDATE SET payload = EXCLUDED.payload, active = true, updated_at = now()",
                (queue, key, json.dumps(payload, ensure_ascii=False)))
        if not keep_others:
            conn.execute("UPDATE review_items SET active = false WHERE queue = %s AND answer IS NULL "
                         "AND NOT (item_key = ANY(%s))", (queue, list(items)))


def answers(queue: str) -> dict[str, dict]:
    """key -> {answer, payload, answered_by, answered_at} for every answered item of a queue."""
    with db.tx() as conn:
        rows = conn.execute("SELECT item_key, answer, payload, answered_by, answered_at FROM review_items "
                            "WHERE queue = %s AND answer IS NOT NULL", (queue,)).fetchall()
    return {r["item_key"]: {k: r[k] for k in ("answer", "payload", "answered_by", "answered_at")} for r in rows}


def set_answer(queue: str, key: str, value: str, actor: str, ip: str | None = None) -> str:
    """Record an answer ("" clears it). Raises ValueError for a value the queue does not accept."""
    answer = valid_answer(queue, value) if value else ""
    if value and not answer:
        raise ValueError(f"answer not accepted for {queue}: {value!r}")
    with db.tx() as conn:
        cur = conn.execute("UPDATE review_items SET answer = %s, answered_by = %s, answered_at = now() "
                           "WHERE queue = %s AND item_key = %s",
                           (answer or None, actor if answer else None, queue, key))
        if cur.rowcount != 1:
            raise KeyError(f"{queue}/{key}")
        db.audit(actor, "review.answer", {"queue": queue, "key": key, "answer": answer}, ip, conn)
    return answer


def pending(queue: str, limit: int = 50, offset: int = 0) -> tuple[int, list[dict]]:
    with db.tx() as conn:
        total = conn.execute("SELECT count(*) AS n FROM review_items WHERE queue = %s AND active AND answer IS NULL",
                             (queue,)).fetchone()["n"]
        rows = conn.execute("SELECT item_key, payload, created_at FROM review_items "
                            "WHERE queue = %s AND active AND answer IS NULL ORDER BY item_key LIMIT %s OFFSET %s",
                            (queue, limit, offset)).fetchall()
    return total, rows


def answered(queue: str, limit: int = 50) -> list[dict]:
    with db.tx() as conn:
        return conn.execute("SELECT item_key, payload, answer, answered_by, answered_at FROM review_items "
                            "WHERE queue = %s AND answer IS NOT NULL ORDER BY answered_at DESC NULLS LAST LIMIT %s",
                            (queue, limit)).fetchall()


def export_rows(queue: str) -> list[dict]:
    """Every item of a queue, open and answered, for the CSV download on /admin."""
    with db.tx() as conn:
        return conn.execute("SELECT item_key, payload, answer, answered_by, answered_at, created_at, active FROM review_items "
                            "WHERE queue = %s ORDER BY (answer IS NULL) DESC, item_key", (queue,)).fetchall()


_FORMULA = re.compile(r"^[=+@\t\r]|^-(?!\d)")  # cells a spreadsheet would run as a formula


def _cell(v) -> str:
    text = " | ".join(map(str, v)) if isinstance(v, list) else ("" if v is None else str(v))
    return "'" + text if _FORMULA.match(text) else text


def _uncell(text) -> str:
    """Undo the quote _cell puts before cells a spreadsheet would run as a formula."""
    text = (text or "").strip()
    return text[1:] if text.startswith("'") and text[1:2] in ("=", "+", "@", "-", "\t", "\r") else text


def import_csv(queue: str, data: bytes, actor: str, ip: str | None = None, apply: bool = False) -> dict:
    """An edited export of a queue: rows whose `answer` was filled in or changed. A blank answer is skipped
    (nothing is cleared). Checked first; with apply=True the answers are recorded, only if there is no error."""
    try:
        reader = csv.DictReader(io.StringIO(data.decode("utf-8-sig")))
    except UnicodeDecodeError:
        return {"rows": 0, "changes": 0, "unchanged": 0, "errors": [{"line": 0, "reason": "file không phải UTF-8 (lưu lại bằng 'CSV UTF-8')"}],
                "error_count": 1, "applied": 0}
    if not {"item_key", "answer"} <= set(reader.fieldnames or []):
        return {"rows": 0, "changes": 0, "unchanged": 0, "errors": [{"line": 1, "reason": "thiếu cột item_key hoặc answer"}],
                "error_count": 1, "applied": 0}
    current = {r["item_key"]: r["answer"] for r in export_rows(queue)}
    changes, errors, rows, unchanged = [], [], 0, 0
    for line, r in enumerate(reader, start=2):
        given = _uncell(r.get("answer"))
        if not given:
            continue
        rows += 1
        key = _uncell(r.get("item_key"))
        value = valid_answer(queue, given)
        if key not in current:
            errors.append({"line": line, "reason": "không có mục này trong hàng đợi"})
        elif not value:
            errors.append({"line": line, "reason": f"câu trả lời “{given[:30]}” không hợp lệ cho hàng đợi này"})
        elif current[key] == value:
            unchanged += 1
        else:
            changes.append((key, value))
    applied = 0
    if apply and not errors:
        for key, value in changes:
            set_answer(queue, key, value, actor, ip)
            applied += 1
    return {"rows": rows, "changes": len(changes), "unchanged": unchanged, "errors": errors[:50],
            "error_count": len(errors), "applied": applied}


def to_csv(queue: str, rows: list[dict]) -> str:
    """One line per item: status and answer first, then every payload field seen in the queue.
    Starts with a BOM so Excel reads the Vietnamese text as UTF-8."""
    fields = list(dict.fromkeys(k for r in rows for k in (r.get("payload") or {})))
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(["queue", "item_key", "trang_thai", "answer", "answered_by", "answered_at", "created_at", *fields])
    for r in rows:
        status = "da_tra_loi" if r.get("answer") is not None else ("dang_cho" if r.get("active", True) else "da_dong")
        p = r.get("payload") or {}
        w.writerow([_cell(x) for x in (queue, r["item_key"], status, r.get("answer"), r.get("answered_by"),
                                        r.get("answered_at"), r.get("created_at"), *(p.get(f) for f in fields))])
    return "\ufeff" + out.getvalue()


# ---- gates: one question each, reopened with a fresh answer after it was handled

def gate(name: str, detail: str) -> None:
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO review_items (queue, item_key, payload) VALUES ('gate', %s, %s) "
            "ON CONFLICT (queue, item_key) DO UPDATE SET payload = EXCLUDED.payload, updated_at = now(), "
            "answer = CASE WHEN review_items.active THEN review_items.answer END, "
            "answered_by = CASE WHEN review_items.active THEN review_items.answered_by END, active = true",
            (name, json.dumps({"detail": detail, "opened": datetime.now().isoformat(timespec="minutes")},
                              ensure_ascii=False)))


def answer(name: str) -> str:
    with db.tx() as conn:
        r = conn.execute("SELECT answer FROM review_items WHERE queue = 'gate' AND item_key = %s AND active",
                         (name,)).fetchone()
    return (r or {}).get("answer") or ""


def clear(name: str) -> None:
    with db.tx() as conn:
        conn.execute("UPDATE review_items SET active = false WHERE queue = 'gate' AND item_key = %s", (name,))


def summary() -> dict:
    """Pending count per queue; also written to db/review/CAN_DUYET.md for the command line."""
    with db.tx() as conn:
        rows = conn.execute("SELECT queue, count(*) FILTER (WHERE answer IS NULL) AS pending, count(*) AS total "
                            "FROM review_items WHERE active GROUP BY queue").fetchall()
        gates = conn.execute("SELECT item_key, payload FROM review_items WHERE queue = 'gate' AND active "
                             "AND answer IS NULL").fetchall()
    counts = {q: {"pending": 0, "total": 0} for q in QUEUES}
    for r in rows:
        counts[r["queue"]] = {"pending": r["pending"], "total": r["total"]}
    lines = ["# Cần người duyệt", "",
             f"Cập nhật: {datetime.now().isoformat(timespec='minutes')}. Trả lời trên trang web /admin "
             "(tài khoản admin). Pipeline không dừng chờ: trong lúc chờ nó dùng lựa chọn an toàn.", "",
             "| Việc | Còn chờ / đang mở |", "|---|---|"]
    lines += [f"| {QUEUES[q]['title']} | {c['pending']} / {c['total']} |" for q, c in counts.items()]
    lines += [f"\n**{g['item_key']}**: {g['payload'].get('detail', '')}" for g in gates]
    DIR.mkdir(parents=True, exist_ok=True)
    (DIR / "CAN_DUYET.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return {q: c["pending"] for q, c in counts.items()}


def import_files() -> dict:
    """One time: answers typed in the CSV files used before 2026-11-24 become answered items."""
    def rows(path):
        if not path.exists():
            return []
        with path.open(encoding="utf-8-sig", newline="") as fh:
            return list(csv.DictReader(fh))

    found = {"place": {}, "wikidata": {}, "article_fact": {}, "knowledge_question": {}}
    for path in (config.DATA / "attributes" / "manual" / "place_answers.csv", config.DATA / "attributes" / "place_review.csv"):
        for r in rows(path):
            col = next((c for c in r if c and c.lower().startswith("same_place")), None)
            v = (r.get(col) or "").strip().lower() if col else ""
            v = {"y": "yes", "1": "yes", "co": "yes", "n": "no", "2": "no", "khong": "no"}.get(v, v)
            if v in ("yes", "no"):
                found["place"][r["entity_id"]] = (v, {"entity_name": r.get("entity_name", "")})
    for path in (config.DATA / "external" / "wikidata" / "manual" / "answers.csv", DIR / "wikidata_review.csv"):
        for r in rows(path):
            v = valid_answer("wikidata", r.get("qid_chon", ""))
            if v:
                found["wikidata"][r["entity_id"]] = (v, {"entity_name": r.get("entity_name", "")})
    for path in (config.DATA / "external" / "articles" / "manual" / "judged.csv", DIR / "article_facts_sample.csv"):
        for r in rows(path):
            v = (r.get("dung") or r.get("dung (1/0)") or "").strip()
            if v in ("0", "1"):
                found["article_fact"][r["id"]] = (v, {"loai": r.get("loai", "")})
    for r in rows(config.EVAL / "knowledge" / "judging" / "knowledge_questions.csv"):
        v = (r.get("dung (1/2)") or "").strip()
        if v in ("1", "2"):
            found["knowledge_question"][r["query"]] = (v, {"query": r["query"]})
    with db.tx() as conn:
        for queue, items in found.items():
            for key, (v, payload) in items.items():
                conn.execute(
                    "INSERT INTO review_items (queue, item_key, payload, active, answer, answered_by, answered_at) "
                    "VALUES (%s, %s, %s, false, %s, 'import', now()) ON CONFLICT (queue, item_key) DO UPDATE "
                    "SET answer = EXCLUDED.answer, answered_by = 'import', answered_at = now() WHERE review_items.answer IS NULL",
                    (queue, key, json.dumps(payload, ensure_ascii=False), v))
        db.audit("system", "review.import_files", {q: len(v) for q, v in found.items()}, None, conn)
    return {q: len(v) for q, v in found.items()}


def main() -> int:
    cmd, *args = sys.argv[1:] or ["summary"]
    if cmd == "gate":
        gate(args[0], args[1])
    elif cmd == "answer":
        print(answer(args[0]))
    elif cmd == "clear":
        clear(args[0])
    elif cmd == "import-files":
        print(json.dumps(import_files(), ensure_ascii=False))
    else:
        print(json.dumps(summary(), ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
