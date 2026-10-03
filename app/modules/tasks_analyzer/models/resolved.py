"""Models of the resolution step: a canonical request made executable (absolute periods, IDs, scope)."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel

from app.modules.tasks_analyzer.models.request import Sort


class EntityRef(BaseModel):
    kind: Literal["site", "employee", "task"]
    id: str
    name: str
    count: int | None = None          # task count (sites/employees from the board aggregates)


class Caveat(BaseModel):              # shared by P04–P08
    code: str                         # e.g. "site_name_duplicated", "rows_incomplete"
    params: dict[str, Any] = {}


class ResolvedFilter(BaseModel):
    field: str
    op: str
    values: list[str]                 # IDs for site/assignee/lead; codes for enums; numbers as strings; text for title
    labels: list[str]                 # display text, same order as values (names / localized labels / numbers)
    origin: Literal["llm", "default"]


class ResolvedWindow(BaseModel):
    on: str
    preset: str
    start: datetime | None            # aware UTC
    end: datetime | None              # aware UTC; end exclusive
    label_en: str
    label_ar: str


class ResolvedQuery(BaseModel):
    index: int
    section: str | None
    topic: str
    shape: Literal["metric", "breakdown", "list", "detail"]
    subject: Literal["task", "subtask"]
    metrics: list[str]
    filters: list[ResolvedFilter]
    window: ResolvedWindow | None
    group_by: list[str]
    sort: Sort | None
    limit: int | None
    yes_no: bool
    target_task: EntityRef | None     # resolved task (detail, or the subtask parent)
    stale_after_days: int             # default filled from settings
    defaults_applied: list[str]
    caveats: list[Caveat]             # e.g. site_name_duplicated


class Scope(BaseModel):
    role: str                         # canonical role (P02)
    kind: Literal["all", "sites", "own"]
    user_id: str
    employer_id: str
    site_ids: list[str] | None        # kind == "sites": the site IDs the server returns for this token
    assignee_id: str | None           # kind == "own": = user_id


class ResolvedRequest(BaseModel):
    language: Literal["en", "ar"]
    timezone: str
    now: datetime
    scope: Scope
    summary_topic: str | None
    queries: list[ResolvedQuery]
    entities: list[EntityRef]         # every entity resolved in this request (answer + P10 memory)


class ResolutionOutcome(BaseModel):
    status: Literal["ok", "clarify", "limitation"]
    request: ResolvedRequest | None              # status == "ok"
    message_key: str | None                      # i18n key (clarify / limitation)
    message_params: dict[str, str] = {}
    field: str | None = None                     # the slot that needs clarification (site / assignee / lead / task)
    options: list[EntityRef] = []                # clarification choices (max 5)
