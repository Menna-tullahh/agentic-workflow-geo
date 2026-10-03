"""Status, priority and category vocabulary (decisions D-6, D-8, D-24). Pure data, no I/O."""
from __future__ import annotations

STORED_STATUSES: tuple[str, ...] = ("NOT_STARTED", "IN_PROGRESS", "ON_HOLD", "AWAITING_CLIENT_RESPONSE",
                                    "DONE_PENDING", "PENDING_VERIFICATION", "PENDING_APPROVAL", "COMPLETED")
OVERDUE_OVERLAY = "OVER_DUE"          # API filter/bucket only; never a stored status (D-6)
DONE_STATUSES = frozenset({"COMPLETED"})                      # D-8
OPEN_STATUSES = frozenset(STORED_STATUSES) - DONE_STATUSES

CATEGORIES: tuple[str, ...] = ("not_started", "active", "paused", "waiting_client", "in_review", "done")   # D-24
CATEGORY_OF: dict[str, str] = {
    "NOT_STARTED": "not_started", "IN_PROGRESS": "active", "ON_HOLD": "paused",
    "AWAITING_CLIENT_RESPONSE": "waiting_client",
    "DONE_PENDING": "in_review", "PENDING_VERIFICATION": "in_review", "PENDING_APPROVAL": "in_review",
    "COMPLETED": "done",
}
CATEGORY_VALUES: tuple[str, ...] = CATEGORIES + ("open",)    # "open" = OPEN_STATUSES (pseudo-category)

SUBTASK_STATUSES: tuple[str, ...] = ("NOT_STARTED", "IN_PROGRESS", "ON_HOLD", "DONE")
SUBTASK_DONE = "DONE"
PRIORITIES: tuple[str, ...] = ("URGENT", "HIGH", "MEDIUM", "LOW")
PRIORITY_RANK: dict[str, int] = {"URGENT": 0, "HIGH": 1, "MEDIUM": 2, "LOW": 3}   # for sorting
ASSIGNMENT_TYPES: tuple[str, ...] = ("INDIVIDUAL", "TEAM")


def statuses_for_category(category: str) -> frozenset[str]:
    """Stored statuses in a category; "open" → OPEN_STATUSES. An unknown category gives an empty set."""
    if category == "open":
        return OPEN_STATUSES
    return frozenset(status for status, cat in CATEGORY_OF.items() if cat == category)


def is_open(status: str) -> bool:
    return status in OPEN_STATUSES
