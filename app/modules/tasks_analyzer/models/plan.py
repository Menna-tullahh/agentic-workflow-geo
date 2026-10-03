"""Models of the planning step: which API calls answer each query."""
from __future__ import annotations

import json
from typing import Any, Literal

from pydantic import BaseModel

ApiOp = Literal["cards", "task_list", "counts_status", "counts_priority", "counts_site", "counts_employee",
                "details", "activity_log"]


class ApiCall(BaseModel):
    op: ApiOp
    filter: dict[str, Any] = {}       # TaskFilter.to_body() for cards / counts_*
    task_id: str | None = None        # details / activity_log
    tag: str                          # "base" | "assignee:<id>" | "overdue" | "total" | "detail"

    @property
    def cache_key(self) -> str:
        """Same key for the same call: the executor runs it once per request."""
        return f"{self.op}|{json.dumps(self.filter, sort_keys=True)}|{self.task_id or ''}"


class Enrichment(BaseModel):
    kind: Literal["activity", "details"]
    reasons: list[str]                # catalog names that triggered it, e.g. ["is_stale", "completed_count"]
    max_tasks: int                    # settings.tasks_max_enrich
    order_by: Literal["due_at_asc"] = "due_at_asc"


class QueryPlan(BaseModel):
    query_index: int
    strategy: Literal["R1", "R2", "R3a", "R3b", "R4", "R5"]
    calls: list[ApiCall]
    site_tagging: Literal["none", "per_site", "list_endpoint"]
    pushed_fields: list[str]          # catalog fields fully applied server-side
    residual_fields: list[str]        # catalog fields applied client-side (P07 re-applies everything anyway)
    enrichment: Enrichment | None
    notes: list[str]                  # short reasons (audit + preview)


class ExecutionPlan(BaseModel):
    queries: list[QueryPlan]
