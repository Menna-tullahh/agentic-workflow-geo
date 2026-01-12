from __future__ import annotations

import os
import pickle
from dataclasses import dataclass
from typing import List, Optional, Tuple


@dataclass
class IndexedChunk:
    chunk_id: str
    source_name: str
    text: str
    embedding: List[float]  # stored as python list


@dataclass
class RagIndex:
    embedding_model: str
    chunks: List[IndexedChunk]


def save_index(path: str, index: RagIndex) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        pickle.dump(index, f)


def load_index(path: str) -> RagIndex:
    with open(path, "rb") as f:
        return pickle.load(f)
