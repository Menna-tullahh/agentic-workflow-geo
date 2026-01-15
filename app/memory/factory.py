from __future__ import annotations

from app.core.config import Settings
from app.memory.elasticsearch_store import ElasticsearchStateStore, ElasticsearchStoreConfig
from app.memory.in_memory_store import InMemoryStateStore
from app.memory.store import StateStore


def build_state_store(settings: Settings) -> StateStore:
    backend = (settings.memory_backend or "in_memory").strip().lower()

    if backend == "in_memory":
        return InMemoryStateStore()

    if backend == "elasticsearch":
        cfg = ElasticsearchStoreConfig(
            url=settings.es_url,
            index=settings.es_index,
            api_key=settings.es_api_key,
            request_timeout_s=settings.es_request_timeout_s,
            username=settings.es_username,
            password=settings.es_password,
        )
        return ElasticsearchStateStore(cfg)

    raise ValueError(f"Unsupported MEMORY_BACKEND={settings.memory_backend!r}")
