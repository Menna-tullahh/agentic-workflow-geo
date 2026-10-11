"""Where export snapshots live until they are downloaded (the PDF is rendered on download, from the snapshot).

Storing the snapshot instead of the PDF keeps the documents small, lets every replica serve a download, and means a
template fix also applies to exports that already exist."""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime
from typing import Literal, Protocol

from pydantic import BaseModel

from app.reporting.history import HistoryEntry

logger = logging.getLogger(__name__)


class ExportRecord(BaseModel):
    export_id: str
    employer_id: str
    user_id: str
    language: Literal["en", "ar"]
    timezone: str
    filename: str
    created_at: datetime                 # aware
    expires_at: datetime                 # aware
    entries: list[HistoryEntry]

    def is_expired(self, now: datetime) -> bool:
        return now >= self.expires_at


class ExportStore(Protocol):
    def put(self, record: ExportRecord) -> None:
        ...

    def get(self, export_id: str) -> ExportRecord | None:
        ...


class InMemoryExportStore:
    """Single-process store (dev/tests). Expired records are dropped whenever a new one is added."""

    def __init__(self) -> None:
        self._records: dict[str, ExportRecord] = {}
        self._lock = threading.Lock()

    def put(self, record: ExportRecord) -> None:
        with self._lock:
            self._records = {k: r for k, r in self._records.items() if not r.is_expired(record.created_at)}
            self._records[record.export_id] = record

    def get(self, export_id: str) -> ExportRecord | None:
        with self._lock:
            return self._records.get(export_id)


class ElasticsearchExportStore:
    """One document per export (_id = export_id). The snapshot is stored as an opaque JSON string, so the entries never
    reach the index mapping. Expired documents are not served; clean them up with an ILM/delete-by-query on expires_at."""

    def __init__(self, client, index: str) -> None:
        self._client = client
        self._index = index
        if not self._client.indices.exists(index=index):
            self._client.indices.create(index=index, mappings={"properties": {
                "export_id": {"type": "keyword"}, "employer_id": {"type": "keyword"},
                "user_id": {"type": "keyword"}, "created_at": {"type": "date"}, "expires_at": {"type": "date"},
                "snapshot": {"type": "text", "index": False},
            }})
            logger.info("Created Elasticsearch index for exports: %s", index)

    def put(self, record: ExportRecord) -> None:
        self._client.index(index=self._index, id=record.export_id, refresh=False, document={
            "export_id": record.export_id, "employer_id": record.employer_id, "user_id": record.user_id,
            "created_at": record.created_at.isoformat(), "expires_at": record.expires_at.isoformat(),
            "snapshot": record.model_dump_json(),
        })

    def get(self, export_id: str) -> ExportRecord | None:
        from app.memory.elasticsearch_store import is_not_found

        try:
            resp = self._client.get(index=self._index, id=export_id)
        except Exception as exc:  # noqa: BLE001 - the client raises on 404 depending on version
            if is_not_found(exc):
                return None
            raise
        snapshot = (resp.get("_source") or {}).get("snapshot")
        return ExportRecord.model_validate(json.loads(snapshot)) if snapshot else None


def build_export_store(settings) -> ExportStore:
    backend = (getattr(settings, "export_backend", None) or settings.memory_backend or "in_memory").strip().lower()
    if backend == "in_memory":
        return InMemoryExportStore()
    if backend == "elasticsearch":
        from app.memory.elasticsearch_store import ElasticsearchStoreConfig, build_es_client

        client = build_es_client(ElasticsearchStoreConfig(
            url=settings.es_url, index=settings.export_es_index, api_key=settings.es_api_key,
            request_timeout_s=settings.es_request_timeout_s, username=settings.es_username,
            password=settings.es_password))
        return ElasticsearchExportStore(client, settings.export_es_index)
    raise ValueError(f"Unsupported EXPORT_BACKEND={backend!r}")
