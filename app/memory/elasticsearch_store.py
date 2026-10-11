from __future__ import annotations

import copy
import json
import logging
from dataclasses import dataclass
from hashlib import sha256
from typing import Any, Dict, Optional
from elasticsearch import Elasticsearch

from app.core.time import utc_now_iso
from app.memory.store import StateStore
from app.memory.types import MemoryEnvelope, StateMemory

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ElasticsearchStoreConfig:
    url: str
    index: str
    api_key: str | None
    request_timeout_s: int
    username: str | None = None
    password: str | None = None


def build_es_client(cfg: ElasticsearchStoreConfig) -> Elasticsearch:
    """Also used by the export store (app/reporting/store.py)."""
    # NOTE: if your cluster uses HTTPS + self-signed certs locally, see TLS section below.
    if cfg.api_key:
        return Elasticsearch(cfg.url, api_key=cfg.api_key, request_timeout=cfg.request_timeout_s)

    # Username/password auth
    if getattr(cfg, "username", None) and getattr(cfg, "password", None):
        return Elasticsearch(
            cfg.url,
            basic_auth=(cfg.username, cfg.password),
            request_timeout=cfg.request_timeout_s,
        )

    return Elasticsearch(cfg.url, request_timeout=cfg.request_timeout_s)


def is_not_found(exc: Exception) -> bool:
    # Be defensive across client versions.
    name = exc.__class__.__name__.lower()
    if "notfound" in name:
        return True
    msg = str(exc).lower()
    return "404" in msg or "not found" in msg


class ElasticsearchStateStore(StateStore):
    """
    Elasticsearch-backed state store.

    Storage model:
      - One document per thread_id
      - ES document _id = thread_id
      - Fields: thread_id, version, updated_at_iso, etag, data
    """

    def __init__(self, cfg: ElasticsearchStoreConfig) -> None:
        self._cfg = cfg
        self._client = self._build_client(cfg)
        self._ensure_index_exists()

    def get(self, thread_id: str) -> Optional[MemoryEnvelope]:
        try:
            resp = self._client.get(index=self._cfg.index, id=thread_id)
        except Exception as e:
            # Not found is common; elasticsearch client raises on 404 depending on version/config.
            if self._is_not_found(e):
                return None
            raise

        src = resp.get("_source") or {}
        data = src.get("data") or {}
        return MemoryEnvelope(
            thread_id=src.get("thread_id", thread_id),
            version=int(src.get("version", 1)),
            data=copy.deepcopy(data),
            updated_at_iso=str(src.get("updated_at_iso", "")),
            etag=str(src.get("etag", "")),
        )

    def put(self, thread_id: str, data: StateMemory) -> MemoryEnvelope:
        # Compute next version (best-effort; last-write-wins)
        prev = self.get(thread_id)
        version = (prev.version + 1) if prev else 1

        updated_at = utc_now_iso()
        payload = json.dumps(data, sort_keys=True, separators=(",", ":"), default=str)
        etag = sha256(payload.encode("utf-8")).hexdigest()

        doc: Dict[str, Any] = {
            "thread_id": thread_id,
            "version": version,
            "updated_at_iso": updated_at,
            "etag": etag,
            "data": data,
        }

        # Use index() to replace the document atomically by _id.
        # For partial updates you could use update(doc_as_upsert=True), but we want a full snapshot.
        self._client.index(index=self._cfg.index, id=thread_id, document=doc, refresh=False)

        return MemoryEnvelope(
            thread_id=thread_id,
            version=version,
            data=copy.deepcopy(data),
            updated_at_iso=updated_at,
            etag=etag,
        )

    def delete(self, thread_id: str) -> None:
        try:
            self._client.delete(index=self._cfg.index, id=thread_id, refresh=False)
        except Exception as e:
            if self._is_not_found(e):
                return
            raise

    # --------------------
    # Internal helpers
    # --------------------

    def _build_client(self, cfg: ElasticsearchStoreConfig):
        return build_es_client(cfg)

    def _ensure_index_exists(self) -> None:
        """
        Create the index if it doesn't exist with a minimal mapping.

        Note: Elasticsearch can auto-create indices, but explicit mapping helps avoid surprises.
        """
        idx = self._cfg.index
        if self._client.indices.exists(index=idx):
            return

        body = {
            "mappings": {
                "properties": {
                    "thread_id": {"type": "keyword"},
                    "version": {"type": "integer"},
                    "updated_at_iso": {"type": "date"},  # ISO timestamps are supported as 'date'
                    "etag": {"type": "keyword"},
                    "data": {"type": "object", "dynamic": True},
                }
            }
        }
        self._client.indices.create(index=idx, **body)
        logger.info("Created Elasticsearch index for state memory: %s", idx)

    def _is_not_found(self, exc: Exception) -> bool:
        return is_not_found(exc)