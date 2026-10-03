from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Type

from pydantic import BaseModel

from app.integrations.employee_tasks.client import TaskRecord
from app.modules.tasks_analyzer.contracts import OverdueStaleParams
from app.modules.tasks_analyzer.facts import build_overdue_stale_facts, build_status_progress_facts
from app.modules.tasks_analyzer.prompts import OVERDUE_STALE_PARAMS_PROMPT
from app.modules.tasks_analyzer.queries import (
    build_overdue_stale_query,
    build_status_progress_query,
)


@dataclass(frozen=True)
class AnalysisSpec:
    """Registers one analysis_type: its optional extra-params schema, its deterministic
    query builder, and its facts computation. Adding a new analysis type (workload,
    delivery_risk, ...) means adding one entry here — the router and graph wiring stay untouched."""

    key: str
    param_model: Optional[Type[BaseModel]]
    param_prompt: Optional[str]
    build_query: Callable[..., Dict[str, object]]
    compute_facts: Callable[[List[TaskRecord]], Dict[str, object]]


ANALYSIS_REGISTRY: Dict[str, AnalysisSpec] = {
    "status_progress": AnalysisSpec(
        key="status_progress",
        param_model=None,
        param_prompt=None,
        build_query=build_status_progress_query,
        compute_facts=build_status_progress_facts,
    ),
    "overdue_stale": AnalysisSpec(
        key="overdue_stale",
        param_model=OverdueStaleParams,
        param_prompt=OVERDUE_STALE_PARAMS_PROMPT,
        build_query=build_overdue_stale_query,
        compute_facts=build_overdue_stale_facts,
    ),
}
