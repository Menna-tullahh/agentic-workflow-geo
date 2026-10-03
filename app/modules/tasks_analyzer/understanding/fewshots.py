"""Loads fewshots.json (a compact notation) and expands it into full AnalyticsRequest objects."""
from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from app.modules.tasks_analyzer.models.request import AnalyticsRequest

FEWSHOTS_PATH = Path(__file__).with_name("fewshots.json")

_QUERY_DEFAULTS: dict[str, Any] = {
    "subject": "task", "metrics": [], "filters": [], "time_window": None, "group_by": [], "sort": None,
    "limit": None, "target_task": None, "stale_after_days": None, "yes_no": False,
}
_REQUEST_DEFAULTS: dict[str, Any] = {
    "queries": [], "is_follow_up": False, "needs_clarification": False, "clarification_question": None,
    "out_of_scope": False, "out_of_scope_reason": None, "confidence": 0.9,
}


@dataclass(frozen=True)
class FewShot:
    id: str
    lang: str
    rules: tuple[str, ...]
    question: str
    previous: AnalyticsRequest | None
    output: AnalyticsRequest


def expand_compact(compact: dict) -> AnalyticsRequest:
    """Fill the omitted keys of a compact request (see the P03 spec, "Compact format") and validate it."""
    request: dict[str, Any] = {**_REQUEST_DEFAULTS, **compact}
    queries = []
    for query in compact.get("queries", []):
        full: dict[str, Any] = {**_QUERY_DEFAULTS, **query}
        full["filters"] = [{"field": f[0], "op": f[1], "values": list(f[2])} for f in query.get("filters", [])]
        if query.get("time_window") is not None:
            full["time_window"] = {"n_days": None, "from_date": None, "to_date": None, **query["time_window"]}
        queries.append(full)
    request["queries"] = queries
    return AnalyticsRequest.model_validate(request)


@lru_cache(maxsize=1)
def _load_all() -> tuple[tuple[str, FewShot], ...]:
    raw = json.loads(FEWSHOTS_PATH.read_text(encoding="utf-8"))
    outputs = {item["id"]: expand_compact(item["out"]) for item in raw}
    shots = []
    for item in raw:
        previous = outputs[item["previous"]] if item.get("previous") else None
        shots.append((item["phase"], FewShot(
            id=item["id"], lang=item["lang"], rules=tuple(item["rules"]), question=item["q"],
            previous=previous, output=outputs[item["id"]],
        )))
    return tuple(shots)


def load_fewshots(phase: Literal["A", "B"] = "A") -> list[FewShot]:
    """Phase A = the examples marked "phase": "A". Phase B adds the follow-up examples (A + B)."""
    return [shot for shot_phase, shot in _load_all() if phase == "B" or shot_phase == "A"]
