"""Retrieval metrics. Three different things, never to be reported under one name."""
from __future__ import annotations


def recall_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    """Semantic Recall@k: relevant items found in the top k / min(k, number of relevant items)."""
    if not relevant:
        raise ValueError("query has no relevant items")
    return len(set(ranked[:k]) & relevant) / min(k, len(relevant))


def hit_at_k(ranked: list[str], relevant: set[str], k: int = 10) -> float:
    """Hit@k: 1 if at least one relevant item is in the top k."""
    return 1.0 if set(ranked[:k]) & relevant else 0.0


def ann_recall_at_k(approx: list[str], exact: list[str], k: int = 10) -> float:
    """ANN Recall@k: overlap between the index's top k and the exact (brute-force) top k."""
    return len(set(approx[:k]) & set(exact[:k])) / min(k, len(exact)) if exact else 1.0


def rrf(rankings: list[list[str]], k: int = 60, weights: list[float] | None = None) -> list[str]:
    """Reciprocal rank fusion of several ranked id lists."""
    scores: dict[str, float] = {}
    for n, ranking in enumerate(rankings):
        w = weights[n] if weights else 1.0
        for rank, item in enumerate(ranking):
            scores[item] = scores.get(item, 0.0) + w / (k + rank + 1)
    return sorted(scores, key=lambda i: (-scores[i], i))
