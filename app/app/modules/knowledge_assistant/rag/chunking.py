from __future__ import annotations

from dataclasses import dataclass
from typing import List


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    source_name: str
    text: str


def chunk_text(
    *,
    source_name: str,
    text: str,
    chunk_chars: int,
    overlap: int,
) -> List[Chunk]:
    """
    Simple char-based chunker with overlap.
    Good enough for help-center docs; can be replaced later with semantic chunking.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return []

    if overlap >= chunk_chars:
        raise ValueError("overlap must be < chunk_chars")

    chunks: List[Chunk] = []
    start = 0
    idx = 0

    while start < len(cleaned):
        end = min(len(cleaned), start + chunk_chars)
        chunk = cleaned[start:end].strip()
        if chunk:
            chunks.append(Chunk(chunk_id=f"{source_name}::c{idx}", source_name=source_name, text=chunk))
            idx += 1
        if end == len(cleaned):
            break
        start = end - overlap

    return chunks
