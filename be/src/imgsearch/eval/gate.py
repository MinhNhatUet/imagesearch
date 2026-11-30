"""Quality gate of the automatic pipeline (update.sh): after a rebuild, compare Recall@10 with the
last accepted run and ask a person when it dropped.

  check RESULT.json ...  read intent_bench results; store them as the last run; when a test set's
                         Recall@10 ALL is more than MAX_DROP below the baseline, open the gate
                         "quality_drop" in db/review/gates.csv (dong_y = keep the new build,
                         tu_choi = roll the graph back); otherwise the run becomes the baseline
  accept                 the last run becomes the baseline (a person said dong_y)

Recall also moves when new images arrive (their right answers are not all in the test labels),
so a drop is a question for a person, never an automatic rollback.
"""
from __future__ import annotations

import json
import sys

from .. import config, review

MAX_DROP = 0.01
BASELINE = review.DIR / "quality_baseline.json"
LAST = review.DIR / "quality_last.json"


def _read(path) -> dict:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def check(paths: list[str]) -> dict:
    last = {}
    for p in paths:
        r = json.loads((config.EVAL / "results" / p).read_text(encoding="utf-8"))
        last[r["testset"]] = round(r["quality"]["ALL"]["recall@10"], 4)
    review.DIR.mkdir(parents=True, exist_ok=True)
    LAST.write_text(json.dumps(last, indent=1), encoding="utf-8")
    base = _read(BASELINE)
    drops = {t: (base[t], v) for t, v in last.items() if t in base and base[t] - v > MAX_DROP}
    if drops:
        detail = "; ".join(f"{t}: {b} -> {v}" for t, (b, v) in drops.items())
        review.gate("quality_drop", f"Recall@10 giảm sau lần cập nhật ({detail}). dong_y = giữ bản mới "
                                    "(có thể do ảnh mới chưa có trong đáp án), tu_choi = quay lại graph trước")
    else:
        BASELINE.write_text(json.dumps({**base, **last}, indent=1), encoding="utf-8")
    return {"last": last, "baseline": base, "drops": {t: list(v) for t, v in drops.items()}}


def accept() -> dict:
    base = {**_read(BASELINE), **_read(LAST)}
    BASELINE.write_text(json.dumps(base, indent=1), encoding="utf-8")
    return base


if __name__ == "__main__":
    cmd, *rest = sys.argv[1:]
    print(json.dumps(check(rest) if cmd == "check" else accept(), ensure_ascii=False))
