"""Read-only client for the GeoInTime Task Management service.

Hides the quirks verified in docs/tasks_analyzer/api_notes.md: no `Bearer` prefix, `board/cards` is never
paged, `groupData` shapes differ per aggregate. Never logs the token or response bodies.
"""
from __future__ import annotations

import copy
import logging
import re
import time
from dataclasses import dataclass
from typing import Any, Callable, Generic, TypeVar

from pydantic import BaseModel, ConfigDict, ValidationError

from .dto import Activity, Enums, SiteEmployee, TaskCard, TaskDetails, TaskListRow
from .errors import (
    TaskMgmtAuthError,
    TaskMgmtBadRequest,
    TaskMgmtNotFound,
    TaskMgmtUnavailable,
)
from .transport import HttpResponse, RequestsTransport, Transport, TransportError

log = logging.getLogger(__name__)

# The ONLY routes this client may call. A test asserts nothing else is reachable.
READ_ONLY_ROUTES: frozenset[tuple[str, str]] = frozenset({
    ("GET",  "/api/v1/lookups/enums"),
    ("GET",  "/api/v1/lookups/sites/employees"),
    ("GET",  "/api/v1/tasks"),
    ("GET",  "/api/v1/tasks/details"),
    ("GET",  "/api/v1/tasks/activity-log"),
    ("GET",  "/api/v1/tasks/board/statistics"),     # employee tokens only (401 for managers)
    ("GET",  "/api/v1/tasks/home-summary"),         # employee tokens only
    ("POST", "/api/v1/tasks/board/cards"),
    ("POST", "/api/v1/tasks/board/by-status"),
    ("POST", "/api/v1/tasks/board/by-priority"),
    ("POST", "/api/v1/tasks/board/by-site"),
    ("POST", "/api/v1/tasks/board/by-employee"),
    ("POST", "/api/v1/tasks/board/subtasks"),       # employee tokens only
})

_CARDS = "/api/v1/tasks/board/cards"
_BY_STATUS = "/api/v1/tasks/board/by-status"
_BY_PRIORITY = "/api/v1/tasks/board/by-priority"
_BY_SITE = "/api/v1/tasks/board/by-site"
_BY_EMPLOYEE = "/api/v1/tasks/board/by-employee"
_TASKS = "/api/v1/tasks"
_DETAILS = "/api/v1/tasks/details"
_ACTIVITY_LOG = "/api/v1/tasks/activity-log"
_SITE_EMPLOYEES = "/api/v1/lookups/sites/employees"
_ENUMS = "/api/v1/lookups/enums"

MAX_PAGES = 20
SEARCH_MAX_CHARS = 100

_BEARER_RE = re.compile(r"^\s*bearer\s+(.*)$", re.IGNORECASE | re.DOTALL)


def strip_bearer(value: str | None) -> str | None:
    """'Bearer x' / 'bearer   x' → 'x'; 'x' → 'x'; None/'' → None. The gateway rejects the Bearer prefix."""
    if value is None:
        return None
    match = _BEARER_RE.match(value)
    token = (match.group(1) if match else value).strip()
    return token or None


class TaskFilter(BaseModel):
    """Subset of TaskFilterRequest we use. employeeName / groupBy / cascade are deliberately absent."""
    model_config = ConfigDict(extra="forbid")
    id: str | None = None
    siteIds: list[str] | None = None
    status: str | None = None                 # single stored status OR "OVER_DUE" (overlay)
    excludeStatuses: list[str] | None = None
    priority: str | None = None
    assigneeEmployeeId: str | None = None
    search: str | None = None                 # title search; client truncates to 100 chars

    def to_body(self) -> dict:
        body = self.model_dump(exclude_none=True)
        if "search" in body:
            body["search"] = body["search"][:SEARCH_MAX_CHARS]
        return body


T = TypeVar("T")
M = TypeVar("M", bound=BaseModel)


@dataclass(frozen=True)
class RowsResult(Generic[T]):
    rows: list[T]            # unique by id, first occurrence kept, server order preserved
    total: int | None        # server totalElements (None if absent)
    incomplete: bool         # total is not None and len(rows) < total
    duplicates: int          # rows dropped by dedupe
    requests_made: int       # requests this call issued (retries not counted)


@dataclass(frozen=True)
class CountItem:
    key: str                 # status/priority code, or site/employee id
    label: str               # same as key for status/priority; name for site/employee
    count: int


@dataclass(frozen=True)
class CountsResult:
    items: list[CountItem]   # deduped by key (pages merged)
    total: int | None        # by-status: content.total; others: None (sums may exceed the task total)


class TaskMgmtClient:
    def __init__(
        self,
        *,
        base_url: str,
        token: str | None,
        language: str = "en",
        timeout_s: float = 10.0,
        list_timeout_s: float = 20.0,
        page_size: int = 1000,
        max_retries: int = 2,
        backoff_s: float = 0.5,
        transport: Transport | None = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = strip_bearer(token)
        self._language = language
        self._timeout_s = timeout_s
        self._list_timeout_s = list_timeout_s
        self._page_size = page_size
        self._max_retries = max_retries
        self._backoff_s = backoff_s
        self._transport: Transport = transport if transport is not None else RequestsTransport()
        self._requests_made = 0
        self._observer: Callable[[dict[str, Any]], None] | None = None

    @property
    def requests_made(self) -> int:
        """Total HTTP calls by this instance, retries included (for audit/tests)."""
        return self._requests_made

    def observe(self, callback: Callable[[dict[str, Any]], None] | None) -> None:
        """Debug tracing: `callback(entry)` runs after every HTTP attempt (retries included) with the method, path,
        url, params, body, status, error, timing and a small summary of the response. Entries never carry headers or
        the token. A failing callback is ignored; `None` switches tracing off."""
        self._observer = callback

    def describe(self) -> dict[str, Any]:
        """The client's configuration, safe to show (the token itself is never included)."""
        return {
            "base_url": self._base_url,
            "language": self._language,
            "timeout_s": self._timeout_s,
            "list_timeout_s": self._list_timeout_s,
            "page_size": self._page_size,
            "max_retries": self._max_retries,
            "backoff_s": self._backoff_s,
            "authorization": {
                "present": self._token is not None,
                "sent_with_bearer_prefix": self._token is not None and bool(_BEARER_RE.match(self._token)),
            },
            "read_only_routes": len(READ_ONLY_ROUTES),
        }

    # ------------------------------------------------------------------ public API

    def task_cards(self, flt: TaskFilter) -> RowsResult[TaskCard]:
        """All matching cards as ONE page (api_notes §5: paging `board/cards` loses rows)."""
        body = flt.to_body()
        requests_made = 1
        response = self._call("POST", _CARDS, params={"page": 0, "size": self._page_size}, body=body)
        raw = _data_list(response, _CARDS)
        total = _as_int(response.get("totalElements"))
        if total is not None and total > len(raw):
            requests_made = 2
            response = self._call("POST", _CARDS, params={"page": 0, "size": total}, body=body)
            raw = _data_list(response, _CARDS)
            total = _as_int(response.get("totalElements"), default=total)
        return _rows_result(raw, TaskCard, _CARDS, total, requests_made)

    def task_list_all(self) -> RowsResult[TaskListRow]:
        """Every task via `GET /api/v1/tasks` (slow, but carries site and assignment type)."""
        raw: list[Any] = []
        total: int | None = None
        requests_made = 0
        for page in range(MAX_PAGES):
            response = self._call(
                "GET", _TASKS,
                params={"page": page, "size": self._page_size},
                timeout_s=self._list_timeout_s,
            )
            requests_made += 1
            data = _content_data(response, _TASKS)
            if not isinstance(data, dict) or not isinstance(data.get("content"), list):
                raise TaskMgmtUnavailable("unexpected_response: tasks page", path=_TASKS)
            if total is None:
                total = _as_int(data.get("totalElements"))
            if not data["content"]:
                break
            raw.extend(data["content"])
            if data.get("last"):
                break
        return _rows_result(raw, TaskListRow, _TASKS, total, requests_made)

    def counts_by_status(self, flt: TaskFilter) -> CountsResult:
        return self._flat_counts(_BY_STATUS, flt, with_total=True)

    def counts_by_priority(self, flt: TaskFilter) -> CountsResult:
        return self._flat_counts(_BY_PRIORITY, flt, with_total=False)

    def counts_by_site(self, flt: TaskFilter) -> CountsResult:
        return self._paged_counts(_BY_SITE, flt)

    def counts_by_employee(self, flt: TaskFilter) -> CountsResult:
        return self._paged_counts(_BY_EMPLOYEE, flt)

    def task_details(self, task_id: str) -> TaskDetails:
        response = self._call("GET", _DETAILS, params={"id": task_id})
        return _validate(TaskDetails, _content_data(response, _DETAILS), _DETAILS)

    def activity_log(self, task_id: str) -> list[Activity]:
        response = self._call("GET", _ACTIVITY_LOG, params={"id": task_id})
        return [_validate(Activity, item, _ACTIVITY_LOG) for item in _data_list(response, _ACTIVITY_LOG)]

    def site_employees(self, site_id: str) -> list[SiteEmployee]:
        response = self._call("GET", _SITE_EMPLOYEES, params={"siteId": site_id})
        return [_validate(SiteEmployee, item, _SITE_EMPLOYEES) for item in _data_list(response, _SITE_EMPLOYEES)]

    def enums(self) -> Enums:
        response = self._call("GET", _ENUMS)
        return _validate(Enums, _content_data(response, _ENUMS), _ENUMS)

    # ------------------------------------------------------------------ aggregates

    def _flat_counts(self, path: str, flt: TaskFilter, *, with_total: bool) -> CountsResult:
        """by-status / by-priority: one unpaginated call, `groupData` is the code string."""
        response = self._call("POST", path, body=flt.to_body())
        items: dict[str, CountItem] = {}
        for row in _data_list(response, path):
            group = row.get("groupData") if isinstance(row, dict) else None
            if group is None:
                continue
            key = str(group)
            items.setdefault(key, CountItem(key=key, label=key, count=_as_int(row.get("count"), default=0)))
        total = _as_int(response["content"].get("total")) if with_total else None
        return CountsResult(items=list(items.values()), total=total)

    def _paged_counts(self, path: str, flt: TaskFilter) -> CountsResult:
        """by-site / by-employee: paginated, `groupData` is `{id, name, …}`; pages merged by id."""
        body = flt.to_body()
        items: dict[str, CountItem] = {}
        for page in range(MAX_PAGES):
            response = self._call("POST", path, params={"page": page, "size": self._page_size}, body=body)
            rows = _data_list(response, path)
            if not rows:
                break
            for row in rows:
                group = row.get("groupData") if isinstance(row, dict) else None
                if not isinstance(group, dict) or group.get("id") is None:
                    continue
                key = str(group["id"])
                label = group.get("name") or key
                items.setdefault(key, CountItem(key=key, label=str(label), count=_as_int(row.get("count"), default=0)))
            if response.get("lastPage"):
                break
        return CountsResult(items=list(items.values()), total=None)

    # ------------------------------------------------------------------ transport

    def _headers(self, method: str) -> dict[str, str]:
        headers = {"accept": "application/json", "language": self._language}
        if self._token is not None:
            headers["Authorization"] = self._token  # wrapped token, no "Bearer"; no clientid
        if method == "POST":
            headers["Content-Type"] = "application/json"
        return headers

    def _call(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None = None,
        body: Any | None = None,
        timeout_s: float | None = None,
    ) -> Any:
        """The only way out to the network. Returns the parsed JSON body (a dict)."""
        if (method, path) not in READ_ONLY_ROUTES:
            raise RuntimeError(f"Route not allowed (read-only client): {method} {path}")

        url = f"{self._base_url}{path}"
        headers = self._headers(method)
        timeout = self._timeout_s if timeout_s is None else timeout_s
        attempts = self._max_retries + 1
        failure = "unavailable"
        failed_status: int | None = None

        for attempt in range(1, attempts + 1):
            started = time.monotonic()
            self._requests_made += 1
            try:
                response = self._transport.request(
                    method, url, headers=headers, params=params, json_body=body, timeout_s=timeout
                )
            except TransportError as exc:
                failure, failed_status = f"transport_error: {exc}", None
                log.debug("taskmgmt %s %s transport error (attempt %d/%d)", method, path, attempt, attempts)
                self._notify(method, url, path, params, body, attempt, attempts, started, None, failure, None)
            else:
                log.debug(
                    "taskmgmt %s %s -> %d in %d ms",
                    method, path, response.status, int((time.monotonic() - started) * 1000),
                )
                if response.status < 500:
                    self._notify(method, url, path, params, body, attempt, attempts, started, response.status, None,
                                 response.json)
                    return self._parse(response, path)
                failure, failed_status = f"http_{response.status}", response.status
                self._notify(method, url, path, params, body, attempt, attempts, started, response.status, failure,
                             response.json)
            if attempt < attempts and self._backoff_s > 0:
                time.sleep(self._backoff_s * attempt)

        raise TaskMgmtUnavailable(failure, status=failed_status, path=path)

    def _notify(self, method: str, url: str, path: str, params: dict[str, Any] | None, body: Any, attempt: int,
                attempts: int, started: float, status: int | None, error: str | None, parsed: Any) -> None:
        observer = self._observer
        if observer is None:
            return
        entry = {
            "method": method,
            "path": path,
            "url": url,
            "params": dict(params) if params else None,
            "body": copy.deepcopy(body) if body is not None else None,
            "attempt": attempt,
            "max_attempts": attempts,
            "status": status,
            "error": error,
            "will_retry": error is not None and attempt < attempts,
            "elapsed_ms": int((time.monotonic() - started) * 1000),
            "response": _response_summary(parsed),
        }
        try:
            observer(entry)
        except Exception:  # tracing must never break a call
            log.debug("taskmgmt observer failed", exc_info=True)

    @staticmethod
    def _parse(response: HttpResponse, path: str) -> Any:
        status = response.status
        body = response.json
        if not 200 <= status < 300:
            message = _error_message(body) or f"http_{status}"
            if status in (401, 403):
                raise TaskMgmtAuthError(message, status=status, path=path)
            if status == 404:
                raise TaskMgmtNotFound(message, status=status, path=path)
            raise TaskMgmtBadRequest(message, status=status, path=path)
        if body is None:
            raise TaskMgmtUnavailable("invalid_json", status=status, path=path)
        if isinstance(body, dict) and isinstance(body.get("error"), dict) and body["error"]:
            raise TaskMgmtBadRequest(_error_message(body) or "error", status=status, path=path)
        if not isinstance(body, dict):
            raise TaskMgmtUnavailable("unexpected_response: body is not an object", status=status, path=path)
        return body


# ---------------------------------------------------------------------- envelope helpers


def _response_summary(body: Any) -> dict[str, Any] | None:
    """What a response held, without keeping it: row count and the server's totals (for debug tracing)."""
    if not isinstance(body, dict):
        return None
    out: dict[str, Any] = {}
    content = body.get("content")
    data = content.get("data") if isinstance(content, dict) else None
    if isinstance(data, list):
        out["rows"] = len(data)
    elif isinstance(data, dict) and isinstance(data.get("content"), list):
        out["rows"] = len(data["content"])
        for key in ("totalElements", "totalPages", "last"):
            if key in data:
                out[key] = data[key]
    for key in ("totalElements", "totalPages", "lastPage"):
        if key in body:
            out[key] = body[key]
    if isinstance(content, dict) and isinstance(content.get("total"), int):
        out["total"] = content["total"]
    message = _error_message(body)
    if message:
        out["error_message"] = message
    return out or None


def _error_message(body: Any) -> str | None:
    error = body.get("error") if isinstance(body, dict) else None
    if isinstance(error, dict):
        message = error.get("errorMessage")
        if isinstance(message, str) and message:
            return message[:200]
    return None


def _content(response: dict, path: str) -> dict:
    content = response.get("content")
    if not isinstance(content, dict):
        raise TaskMgmtUnavailable("unexpected_response: missing content", path=path)
    return content


def _content_data(response: dict, path: str) -> Any:
    content = _content(response, path)
    if "data" not in content:
        raise TaskMgmtUnavailable("unexpected_response: missing content.data", path=path)
    return content["data"]


def _data_list(response: dict, path: str) -> list:
    data = _content_data(response, path)
    if not isinstance(data, list):
        raise TaskMgmtUnavailable("unexpected_response: content.data is not a list", path=path)
    return data


def _as_int(value: Any, default: int | None = None) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else default


def _validate(model: type[M], raw: Any, path: str) -> M:
    try:
        return model.model_validate(raw)
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_context=False, include_input=False)[0]
        where = ".".join(str(p) for p in first["loc"])
        raise TaskMgmtUnavailable(
            f"unexpected_response: {model.__name__} {first['type']} at {where}", path=path
        ) from exc


def _rows_result(
    raw: list[Any], model: type[BaseModel], path: str, total: int | None, requests_made: int
) -> RowsResult:
    unique: list[Any] = []
    seen: set[str] = set()
    for item in raw:
        row = _validate(model, item, path)
        if row.id in seen:  # type: ignore[attr-defined]
            continue
        seen.add(row.id)  # type: ignore[attr-defined]
        unique.append(row)
    return RowsResult(
        rows=unique,
        total=total,
        incomplete=total is not None and len(unique) < total,
        duplicates=len(raw) - len(unique),
        requests_made=requests_made,
    )
