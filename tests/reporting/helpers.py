"""Small builders for the reporting tests."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from app.reporting.blocks import BarItem, BarsBlock, KpiBlock, KpiItem, NotesBlock, TableBlock, TextBlock
from app.reporting.history import HistoryEntry
from app.reporting.store import ExportRecord

NOW = datetime(2026, 10, 3, 5, 0, tzinfo=timezone.utc)


def entry(n: int = 1, *, language: str = "en", question: str | None = None, blocks: list | None = None) -> HistoryEntry:
    return HistoryEntry(
        id=f"e{n}", module="tasks_analyzer", asked_at=(NOW + timedelta(minutes=n)).isoformat(), language=language,
        question=question or f"Question number {n}?", answer_text=f"Answer {n}.\nSecond line.",
        blocks=blocks if blocks is not None else [KpiBlock(items=[KpiItem(label="Tasks", value=str(n))])],
        data_as_of=NOW.isoformat())


def all_blocks() -> list:
    return [
        KpiBlock(title="Overview", items=[KpiItem(label="Overdue", value="123")]),
        TableBlock(title="By status", columns=["Status", "Tasks"], rows=[["Open", "10"], ["Done", "5"]], total_rows=7),
        BarsBlock(title="Tasks", items=[BarItem(label="Open", value=10, display="10"),
                                        BarItem(label="Done", value=5, display="5")]),
        TextBlock(title="Any on hold?", lines=["Yes."]),
        NotesBlock(title="Notes", lines=["Draft tasks are excluded."]),
    ]


def record(entries: list[HistoryEntry], *, export_id: str = "a" * 32, language: str = "en",
           employer_id: str = "employer-1", user_id: str = "u-1", ttl_hours: int = 24) -> ExportRecord:
    return ExportRecord(export_id=export_id, employer_id=employer_id, user_id=user_id, language=language,
                        timezone="Africa/Cairo", filename="analytics-report-20261003-0800.pdf", created_at=NOW,
                        expires_at=NOW + timedelta(hours=ttl_hours), entries=entries)
