"""Read-only Task Management client (see docs/tasks_analyzer/parts/P01_taskmgmt_client.md)."""
from .client import CountItem, CountsResult, RowsResult, TaskFilter, TaskMgmtClient
from .errors import (
    TaskMgmtAuthError,
    TaskMgmtBadRequest,
    TaskMgmtError,
    TaskMgmtNotFound,
    TaskMgmtUnavailable,
)

__all__ = [
    "CountItem",
    "CountsResult",
    "RowsResult",
    "TaskFilter",
    "TaskMgmtClient",
    "TaskMgmtAuthError",
    "TaskMgmtBadRequest",
    "TaskMgmtError",
    "TaskMgmtNotFound",
    "TaskMgmtUnavailable",
]
