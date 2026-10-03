from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

import requests


class TaskApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class TaskLogEntry:
    description: str
    date_time: str


@dataclass(frozen=True)
class TaskRecord:
    """One task as returned by GET /employee/api/v1/task/by-assignee. Field names mirror the raw response."""

    id: str
    sequence: str
    name: str
    description: str
    due_date: Optional[str]
    creation_date: Optional[str]
    priority: Optional[str]
    status: str
    is_due_date: bool
    progress: int
    left_days: Optional[int]
    archived: bool
    assignee_id: Optional[str]
    assignee_name: Optional[str]
    logs: List[TaskLogEntry] = field(default_factory=list)


class EmployeeTaskApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        client_id: str,
        timeout_seconds: int = 10,
        max_retries: int = 3,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client_id = client_id
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._backoff = backoff_seconds

    def list_tasks_by_assignee(self, *, employee_id: str, bearer_token: Optional[str]) -> List[TaskRecord]:
        url = f"{self._base_url}/employee/api/v1/task/by-assignee"
        payload = self._get_json(url=url, bearer_token=bearer_token, params={"employeeId": employee_id})

        raw_list = ((payload.get("content") or {}).get("data")) or []
        if not isinstance(raw_list, list):
            return []
        return [self._parse_task(item) for item in raw_list if isinstance(item, dict)]

    @staticmethod
    def _parse_task(item: Dict[str, Any]) -> TaskRecord:
        assignee = item.get("assignee") or {}
        raw_logs = item.get("logs") or []
        logs = [
            TaskLogEntry(
                description=str(entry.get("description") or ""),
                date_time=str(entry.get("dateTime") or entry.get("DateTime") or ""),
            )
            for entry in raw_logs
            if isinstance(entry, dict)
        ]
        return TaskRecord(
            id=str(item.get("id") or ""),
            sequence=str(item.get("sequence") or ""),
            name=str(item.get("name") or ""),
            description=str(item.get("description") or ""),
            due_date=item.get("dueDate"),
            creation_date=item.get("creationDate"),
            priority=item.get("priority"),
            status=str(item.get("status") or ""),
            is_due_date=bool(item.get("isDueDate")),
            progress=int(item.get("progress") or 0),
            left_days=item.get("leftDays"),
            archived=bool(item.get("archived")),
            assignee_id=(str(assignee.get("id")) if assignee.get("id") else None),
            assignee_name=assignee.get("name"),
            logs=logs,
        )

    # -----------------
    # internal helpers
    # -----------------

    def _headers(self, *, bearer_token: Optional[str]) -> Dict[str, str]:
        headers = {
            "accept": "application/json",
            "clientid": self._client_id,
            "accept-language": "en",
        }
        if bearer_token:
            headers["Authorization"] = f"{bearer_token}"
        return headers

    def _get_json(
        self,
        *,
        url: str,
        bearer_token: Optional[str],
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                resp = requests.get(
                    url,
                    headers=self._headers(bearer_token=bearer_token),
                    params=params,
                    timeout=self._timeout,
                )
                if 500 <= resp.status_code < 600:
                    raise TaskApiError(f"Task API 5xx error ({resp.status_code}): {resp.text}")
                if resp.status_code >= 400:
                    raise TaskApiError(f"Task API error ({resp.status_code}): {resp.text}")
                return resp.json() if resp.content else {}
            except (requests.RequestException, TaskApiError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(self._backoff * attempt)

        raise TaskApiError(f"Failed to fetch tasks after retries: {last_exc}")
