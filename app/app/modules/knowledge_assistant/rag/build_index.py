from __future__ import annotations

from typing import List
import logging

from app.modules.knowledge_assistant.rag.docx_loader import load_docx_folder
from app.modules.knowledge_assistant.rag.chunking import chunk_text
from app.modules.knowledge_assistant.rag.index_store import RagIndex, IndexedChunk, save_index
from app.modules.knowledge_assistant.rag.embeddings import EmbeddingService

logger = logging.getLogger(__name__)


def build_rag_index(
    *,
    docs_dir: str,
    index_path: str,
    embedding_model: str,
    chunk_chars: int,
    overlap: int,
    embedding_service: EmbeddingService,
) -> RagIndex:
    docs = load_docx_folder(docs_dir)
    all_chunks: List[IndexedChunk] = []

    for d in docs:
        chunks = chunk_text(
            source_name=d.source_name,
            text=d.text,
            chunk_chars=chunk_chars,
            overlap=overlap,
        )
        for c in chunks:
            emb = embedding_service.embed_text(c.text)
            all_chunks.append(IndexedChunk(
                chunk_id=c.chunk_id,
                source_name=c.source_name,
                text=c.text,
                embedding=emb,
            ))

    index = RagIndex(embedding_model=embedding_model, chunks=all_chunks)
    save_index(index_path, index)
    logger.info("RAG index built: %s chunks saved to %s", len(all_chunks), index_path)
    return index
