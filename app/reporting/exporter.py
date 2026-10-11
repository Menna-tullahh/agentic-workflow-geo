"""Creating an export: pick the entries, snapshot them to the store, hand back what the client needs to download."""
from __future__ import annotations

import re
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, tzinfo
from typing import Any, Literal, Sequence
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.reporting.history import HistoryEntry
from app.reporting.store import ExportRecord, ExportStore

DOWNLOAD_PATH = "/v1/exports/{export_id}"
EXPORT_ID = re.compile(r"^[0-9a-f]{32}$")

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_LAST_K = re.compile(r"(?:\blast|\blatest|آخر|اخر)\s+(\d{1,3})\b", re.IGNORECASE)


@dataclass(frozen=True)
class ExportInfo:
    export_id: str
    download_url: str
    filename: str
    questions: int
    expires_at: str                      # ISO UTC

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def parse_scope(text: str, available: int) -> int:
    """How many of the latest entries to export: "last 3" / «آخر ٣» → 3 (clamped to 1..available); else all."""
    match = _LAST_K.search((text or "").translate(_DIGITS))
    if not match:
        return available
    return max(1, min(int(match.group(1)), available))


def zone(name: str | None) -> tzinfo:
    try:
        return ZoneInfo(name or "UTC")
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def filename_for(created_at: datetime, timezone: str | None = None) -> str:
    return f"analytics-report-{created_at.astimezone(zone(timezone)):%Y%m%d-%H%M}.pdf"


def create_export(store: ExportStore, entries: Sequence[HistoryEntry], *, employer_id: str, user_id: str,
                  language: Literal["en", "ar"], timezone: str, now: datetime, ttl_hours: int) -> ExportInfo:
    export_id = uuid.uuid4().hex         # unguessable: it is also the download capability when auth is off
    record = ExportRecord(
        export_id=export_id, employer_id=employer_id, user_id=user_id, language=language, timezone=timezone,
        filename=filename_for(now, timezone), created_at=now, expires_at=now + timedelta(hours=ttl_hours),
        entries=list(entries))
    store.put(record)
    return ExportInfo(export_id=export_id, download_url=DOWNLOAD_PATH.format(export_id=export_id),
                      filename=record.filename, questions=len(record.entries),
                      expires_at=record.expires_at.isoformat())
