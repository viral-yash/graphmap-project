"""Pluggable embedding & Reciprocal Rank Fusion (RRF) interfaces (P2 scaffold).

Dense semantic embeddings are intentionally NOT faked in local mode when no
embedding model / vector DB (e.g., Qdrant + sentence-transformers / OpenAI /
Bedrock) is configured. Wire a concrete ``EmbeddingProvider`` here when enabled.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class EmbeddingProvider(ABC):
    """Abstract dense embedding provider for hybrid lexical + vector search."""

    @property
    @abstractmethod
    def model_name(self) -> str: ...

    @property
    @abstractmethod
    def dimension(self) -> int: ...

    @abstractmethod
    def embed_texts(self, texts: list[str]) -> list[list[float]]: ...


def reciprocal_rank_fusion(
    ranked_lists: list[list[dict[str, Any]]],
    *,
    id_key: str = "chunk_id",
    k: int = 60,
    limit: int = 25,
) -> list[dict[str, Any]]:
    """Fuse multiple ranked result lists (e.g., lexical BM25/TF-IDF + dense vector) via RRF."""
    scores: dict[str, float] = {}
    items: dict[str, dict[str, Any]] = {}
    for result_list in ranked_lists:
        for rank, item in enumerate(result_list, start=1):
            item_id = str(item.get(id_key) or "")
            if not item_id:
                continue
            scores[item_id] = scores.get(item_id, 0.0) + 1.0 / (k + rank)
            if item_id not in items:
                items[item_id] = item
    fused = sorted(scores.items(), key=lambda pair: pair[1], reverse=True)
    out: list[dict[str, Any]] = []
    for item_id, rrf_score in fused[:limit]:
        entry = {**items[item_id], "rrf_score": round(rrf_score, 6)}
        out.append(entry)
    return out
