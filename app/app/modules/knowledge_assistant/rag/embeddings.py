from __future__ import annotations

from typing import List
import logging

logger = logging.getLogger(__name__)


class EmbeddingService:
    def __init__(self, openai_client, model: str) -> None:
        self._client = openai_client
        self._model = model

    def embed_text(self, text: str) -> List[float]:
        """
        OpenAI embeddings call. Returns a vector list[float].
        """
        resp = self._client.embeddings.create(
            model=self._model,
            input=text,
        )
        # OpenAI Python SDK returns data items with .embedding
        return list(resp.data[0].embedding)
