"""Errors raised by the Task Management client. Callers only need to catch `TaskMgmtError`."""
from __future__ import annotations


class TaskMgmtError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, path: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.path = path


class TaskMgmtAuthError(TaskMgmtError):
    """401 / 403."""


class TaskMgmtNotFound(TaskMgmtError):
    """404."""


class TaskMgmtBadRequest(TaskMgmtError):
    """Other 4xx, or a 200 whose body has a non-empty "error" map."""


class TaskMgmtUnavailable(TaskMgmtError):
    """5xx, timeout, connection error or invalid JSON (after retries)."""
