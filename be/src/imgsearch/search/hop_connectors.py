"""Unknown connector words -> the canonical one, by sentence-embedding similarity (no LLM, 08/12).

hop_paraphrase.py rewrites the paraphrases someone wrote a rule for. A wording nobody wrote down
("trường mầm non kế bên X", "nơi thờ hậu thế của Y", "nơi thờ có niên đại thời Hậu Lê") still has no plan.
Here every window of 1-3 words inside the query is compared, with the caption encoder (e5-small), against
a few example phrasings of each canonical connector and of words that are NOT connectors ("bên trong",
"toàn cảnh", ...). The best windows above THRESHOLD are replaced by their canonical connector and the
graph rules run again: a rewrite counts only when they then find a plan (a known place, person or group
after the connector), so nothing is invented.

Only called when the rules found no plan; one encoder call per such query (all windows in one batch).
"""
from __future__ import annotations

import numpy as np

THRESHOLD = 0.90   # e5-small cosine; connectors scored 0.90-0.96, non-connectors 0.87-0.93 (closest: "bên trong")
TRIES = 6          # rewrites tried per query, best first (a wrong one finds no plan and costs one rules pass)
MAX_WORDS = 3

CANONICAL = {  # canonical connector -> example phrasings (the canonical one included)
    "ở": ["ở", "tại", "nằm ở", "thuộc", "trên địa bàn"],
    "gần": ["gần", "cạnh", "bên cạnh", "lân cận", "xung quanh"],
    "cùng": ["cùng", "chung", "cùng thuộc"],
    "thời": ["thời", "triều", "đời"],
    "con cháu": ["con cháu", "hậu duệ", "dòng dõi"],
    "bố": ["bố", "cha", "thân phụ"],
    "do": ["do", "được", "bởi"],
}
NOT_CONNECTOR = ["bên trong", "bên ngoài", "toàn cảnh", "ban đêm", "về đêm", "từ trên cao", "nhìn từ xa", "mặt tiền",
                 "cổng", "trưng bày", "ô tô", "lễ hội", "mùa xuân", "kiến trúc", "cận cảnh", "đẹp"]


class ConnectorGuesser:
    def __init__(self, encoder):
        self.encoder = encoder
        phrases, self.labels = [], []
        for canon, examples in CANONICAL.items():
            phrases += examples; self.labels += [canon] * len(examples)
        phrases += NOT_CONNECTOR; self.labels += [None] * len(NOT_CONNECTOR)
        self.protos = np.asarray(encoder.encode_queries(phrases), dtype=np.float32)

    def rewrites(self, query: str, blocked: set[int] = frozenset()) -> list[str]:
        """Up to TRIES rewrites of the query, the most confident first; [] when no window looks like a connector.
        blocked: indexes of words inside a linked name ("thể thao" of "nhà thi đấu thể thao tỉnh Quảng Trị")."""
        words = query.split()
        spans = [(i, j) for i in range(1, len(words) - 1) for j in range(i + 1, min(i + MAX_WORDS, len(words) - 1) + 1)
                 if not blocked & set(range(i, j))]
        if not spans:
            return []
        vecs = np.asarray(self.encoder.encode_queries([" ".join(words[i:j]) for i, j in spans]), dtype=np.float32)
        sims = vecs @ self.protos.T
        scored = []
        for (i, j), row in zip(spans, sims):
            best = int(row.argmax())
            canon = self.labels[best]
            if canon is not None and row[best] >= THRESHOLD and " ".join(words[i:j]).lower() != canon:
                scored.append((float(row[best]), " ".join(words[:i] + [canon] + words[j:])))
        return [q for _, q in sorted(scored, reverse=True)[:TRIES]]
