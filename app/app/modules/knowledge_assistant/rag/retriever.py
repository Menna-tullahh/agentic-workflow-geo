from __future__ import annotations

import math
from dataclasses import dataclass
from typing import List, Tuple

from app.modules.knowledge_assistant.rag.index_store import RagIndex, IndexedChunk


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: str
    source_name: str
    text: str
    score: float


def _cosine(a: List[float], b: List[float]) -> float:
    # pure-python cosine similarity
    dot = 0.0
    na = 0.0
    nb = 0.0
    for x, y in zip(a, b):
        dot += x * y
        na += x * x
        nb += y * y
    if na <= 0.0 or nb <= 0.0:
        return 0.0
    return dot / (math.sqrt(na) * math.sqrt(nb))


class RagRetriever:
    def __init__(self, index: RagIndex) -> None:
        self._index = index

    @property
    def embedding_model(self) -> str:
        return self._index.embedding_model

    def search(self, query_embedding: List[float], top_k: int, min_score: float) -> List[RetrievedChunk]:
        scored: List[RetrievedChunk] = []
        for ch in self._index.chunks:
            s = _cosine(query_embedding, ch.embedding)
            if s >= min_score:
                scored.append(RetrievedChunk(
                    chunk_id=ch.chunk_id,
                    source_name=ch.source_name,
                    text=ch.text,
                    score=s,
                ))
        scored.sort(key=lambda x: x.score, reverse=True)
        return scored[:top_k]
