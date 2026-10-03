"""Loaders for the sanitized Task Management captures in tests/fixtures/taskmgmt/."""
from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "taskmgmt"


def load_fixture(name: str) -> dict:
    """The whole record: {name, request, status, elapsed_ms, response}."""
    return json.loads((FIXTURES_DIR / f"{name}.json").read_text(encoding="utf-8"))


def fixture_response(name: str) -> tuple[int, Any]:
    record = load_fixture(name)
    return record["status"], record["response"]


def merged_card_pages(*names: str) -> dict:
    """One board/cards response whose content.data is the concatenation of the named fixtures' rows.
    Everything else (including totalElements) comes from the first fixture."""
    if not names:
        raise ValueError("merged_card_pages needs at least one fixture name")
    merged = copy.deepcopy(load_fixture(names[0])["response"])
    rows: list = []
    for name in names:
        rows.extend(load_fixture(name)["response"]["content"]["data"])
    merged["content"]["data"] = rows
    return merged
