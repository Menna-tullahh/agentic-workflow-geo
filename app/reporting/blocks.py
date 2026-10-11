"""The generic report vocabulary. A module turns its own results into these blocks; the renderer only knows blocks.

Every value is already display-ready text in the entry's language (numbers formatted, labels translated), except the
bar values, which the renderer needs as numbers to size the bars."""
from __future__ import annotations

from typing import Annotated, Literal, Union

from pydantic import BaseModel, Field


class KpiItem(BaseModel):
    label: str
    value: str


class KpiBlock(BaseModel):
    type: Literal["kpis"] = "kpis"
    title: str | None = None
    items: list[KpiItem]


class TableBlock(BaseModel):
    type: Literal["table"] = "table"
    title: str | None = None
    columns: list[str]
    rows: list[list[str]]
    total_rows: int | None = None        # rows before the cap; None or == len(rows) → everything is shown


class BarItem(BaseModel):
    label: str
    value: float
    display: str


class BarsBlock(BaseModel):
    type: Literal["bars"] = "bars"
    title: str | None = None
    items: list[BarItem]


class TextBlock(BaseModel):
    type: Literal["text"] = "text"
    title: str | None = None
    lines: list[str]


class NotesBlock(BaseModel):
    type: Literal["notes"] = "notes"
    title: str | None = None
    lines: list[str]


ReportBlock = Annotated[Union[KpiBlock, TableBlock, BarsBlock, TextBlock, NotesBlock], Field(discriminator="type")]
