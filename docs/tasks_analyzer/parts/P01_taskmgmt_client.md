# P01: Task Management client + test harness

**Phase A, part 1 of 9.**
**Status:** ✅ done (2026-10-03). User action **U1** (re-capture the single-page fixtures) is still open; it does not block P02–P05.

## Goal

A typed, **read-only** client for the Task Management service that hides every quirk we verified:
- no `Bearer` prefix;
- never page `board/cards`;
- `groupData` aggregates;
- two date formats.

Also builds the test harness every later part uses: pytest, a fixture loader, and a fake HTTP transport.

## Prerequisites

- Part 0 is done. The fixtures are in `tests/fixtures/taskmgmt/` (60 files from capture `20261003_080211`).
- Read `../PLAN.md` (Conventions, Settings) and `../api_notes.md` (all sections).
- Decisions: D-1, D-2, D-3, D-12, D-14.

## Files

**Create:**
```
app/integrations/taskmgmt/__init__.py      re-exports TaskMgmtClient, TaskFilter, RowsResult, CountsResult, errors
app/integrations/taskmgmt/errors.py
app/integrations/taskmgmt/transport.py
app/integrations/taskmgmt/dates.py
app/integrations/taskmgmt/dto.py
app/integrations/taskmgmt/client.py
tests/conftest.py
tests/helpers/__init__.py
tests/helpers/fixtures.py
tests/helpers/fake_transport.py
tests/integrations/test_taskmgmt_client.py
tests/integrations/test_taskmgmt_dates.py
```

**Modify:**
- `app/core/config.py`: the settings below.
- `app/orchestrator/state.py`: `build_initial_state(..., taskmgmt_api_base_url: Optional[str] = None)` → `ctx["integrations"]["taskmgmt_api_base_url"]`.
- `app/api/routes.py` and `app/api/ws.py`: pass `taskmgmt_api_base_url=settings.taskmgmt_api_base_url`.
- `pyproject.toml`: dev extras + pytest config (below).
- `scripts/taskmgmt_capture.py`: in `_probe_page_size`, change `save=False` to `save=True`, so the next capture also stores `cards_p0_s1000.json` (the full, correct row set needed from P06 on). See **User action U1** below.
- `scripts/taskmgmt_sanitize.py`: add `--only NAME[,NAME…]`. It writes only those fixtures, **without** deleting the others, and records each one's source capture in `_source.json` (`{"default": "<capture>", "files": {"cards_p0_s1000": "<capture>"}}`). The existing fixtures stay pinned to capture `20261003_080211`, so tests that hard-code their numbers keep passing.

**Don't touch:** `app/integrations/employee_tasks/` (deleted in P09), the other integrations, the workstyle module.

## Settings (`app/core/config.py`)

```python
taskmgmt_api_base_url: str = Field(default="https://stagingdev.geointime.com/taskmgmt", alias="TASKMGMT_API_BASE_URL")
taskmgmt_page_size: int = Field(default=1000, alias="TASKMGMT_PAGE_SIZE")
taskmgmt_timeout_s: float = Field(default=10.0, alias="TASKMGMT_TIMEOUT_S")
taskmgmt_list_timeout_s: float = Field(default=20.0, alias="TASKMGMT_LIST_TIMEOUT_S")
```

## `pyproject.toml` additions

```toml
[project.optional-dependencies]
dev = ["pytest>=8.0", "pyyaml>=6.0"]

[tool.pytest.ini_options]
testpaths = ["tests"]
pythonpath = ["."]
```

Install with `pip install -e ".[dev]"`, or simply `pip install pytest pyyaml`.

## Contracts

### `errors.py`

```python
class TaskMgmtError(RuntimeError):
    def __init__(self, message: str, *, status: int | None = None, path: str | None = None) -> None: ...
class TaskMgmtAuthError(TaskMgmtError): ...      # 401 / 403
class TaskMgmtNotFound(TaskMgmtError): ...       # 404
class TaskMgmtBadRequest(TaskMgmtError): ...     # other 4xx, or 200 with a non-empty "error" map
class TaskMgmtUnavailable(TaskMgmtError): ...    # 5xx, timeout, connection error, invalid JSON (after retries)
```

### `transport.py`

```python
@dataclass(frozen=True)
class HttpResponse:
    status: int
    json: Any            # parsed body, or None if the body isn't JSON
    text: str

class TransportError(RuntimeError): ...      # connection / timeout problems (retryable)

class Transport(Protocol):
    def request(self, method: str, url: str, *, headers: Mapping[str, str],
                params: Mapping[str, Any] | None, json_body: Any | None, timeout_s: float) -> HttpResponse: ...

class RequestsTransport:
    """Real transport using one requests.Session. Converts requests exceptions to TransportError."""
```

### `dates.py`

```python
DateField = Literal["due", "start", "subtask_due", "activity", "approved_at"]

# Q-B4 working hypothesis (api_notes §7): due/start/subtask_due/activity values are employer-local wall time;
# approved_at is UTC. Change ONLY these two sets once the DB check confirms or corrects it.
LOCAL_FIELDS: frozenset[str] = frozenset({"due", "start", "subtask_due", "activity"})
UTC_FIELDS: frozenset[str] = frozenset({"approved_at"})

def parse_api_datetime(value: Any, *, field: DateField, employer_tz: str) -> datetime | None:
    """Return an aware UTC datetime, or None for None / '' / unparseable input.
    Accepts:
      - "YYYY-MM-DD HH:mm:ss" (also with 'T', optional fractional seconds); interpreted per field TZ rule;
      - ISO strings WITH an offset or 'Z' (the offset wins over the field rule);
      - arrays [y, m, d] … [y, m, d, h, mi, s, ns] (ns = nanoseconds); interpreted per field TZ rule.
    Never raises."""
```

### `dto.py`

Pydantic v2, `model_config = ConfigDict(extra="ignore", populate_by_name=True, alias_generator=to_camel)` (`from pydantic.alias_generators import to_camel`). Raw dates stay raw (`Any`); P06 parses them with `dates.py`.

```python
class AssigneeRef(BaseModel):  id: str; name: str | None = None; lead: bool = False
class SiteRef(BaseModel):      id: str; name: str | None = None
class ActorRef(BaseModel):     id: str | None = None; name: str | None = None; role: str | None = None

class TaskCard(BaseModel):          # POST board/cards row
    id: str; title: str = ""; priority: str | None = None; status: str
    overdue: bool = False; draft_flag: bool = False
    assignees: list[AssigneeRef] = []; sub_location: str | None = None
    start_date_time: Any = None; due_date_time: Any = None
    subtask_done_count: int = 0; subtask_total_count: int = 0; has_subtask_in_progress: bool = False
    checklist_done_count: int = 0; checklist_total_count: int = 0

class TaskListRow(BaseModel):       # GET /api/v1/tasks row (inside the Spring Page)
    id: str; title: str = ""; priority: str | None = None; status: str; overdue: bool = False
    draft_flag: bool = False; site: SiteRef | None = None; assignment_type: str | None = None
    assignees: list[AssigneeRef] = []; lead: AssigneeRef | None = None; lead_employee_id: str | None = None
    start_date_time: Any = None; due_date_time: Any = None
    subtask_done_count: int = 0; subtask_total_count: int = 0

class ChecklistItem(BaseModel):    id: str; text: str = ""; order: int = 0
class ChecklistState(BaseModel):   item_id: str | None = None; checked: bool = False; checked_at: Any = None

class Subtask(BaseModel):
    id: str; title: str = ""; status: str; due_date_time: Any = None; assignee: AssigneeRef | None = None
    draft_flag: bool = False; checklist: list[ChecklistItem] = []; checklist_state: list[ChecklistState] = []

class Requirements(BaseModel):
    pre_start_checklist: list[ChecklistItem] = []; completion_checklist: list[ChecklistItem] = []

class Execution(BaseModel):
    pre_start_checklist_state: dict[str, ChecklistState] = {}; completion_checklist_state: dict[str, ChecklistState] = {}

class Approval(BaseModel):   approved_by_employee_id: str | None = None; approved_by_name: str | None = None; approved_at: Any = None

class Activity(BaseModel):   # activity-log row and details.activityLog row
    id: str | None = None; task_id: str | None = None; subtask_id: str | None = None
    action_type: str; actor: ActorRef | None = None; timestamp: Any = None; payload: dict[str, Any] = {}

class TaskDetails(BaseModel):
    id: str; title: str = ""; description: str | None = None; priority: str | None = None; status: str
    overdue: bool = False; draft_flag: bool = False; site: SiteRef | None = None; sub_location: str | None = None
    start_date_time: Any = None; due_date_time: Any = None; assignment_type: str | None = None
    assignees: list[AssigneeRef] = []; lead: AssigneeRef | None = None; lead_employee_id: str | None = None
    requirements: Requirements | None = None; execution: Execution | None = None
    subtasks: list[Subtask] = []; activity_log: list[Activity] = []; approval: Approval | None = None
    subtask_done_count: int = 0; subtask_total_count: int = 0

class SiteEmployee(BaseModel):  id: str; name: str = ""; work_style: str | None = None

class Enums(BaseModel):
    task_status: list[str] = []; subtask_status: list[str] = []; task_priority: list[str] = []; assignment_type: list[str] = []
```

### `client.py`

```python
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

def strip_bearer(value: str | None) -> str | None:
    """'Bearer x' / 'bearer   x' → 'x'; 'x' → 'x'; None/'' → None. The gateway rejects the Bearer prefix."""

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
    def to_body(self) -> dict: ...            # model_dump(exclude_none=True); search truncated

T = TypeVar("T")

@dataclass(frozen=True)
class RowsResult(Generic[T]):
    rows: list[T]            # unique by id, first occurrence kept, server order preserved
    total: int | None        # server totalElements (None if absent)
    incomplete: bool         # total is not None and len(rows) < total
    duplicates: int          # rows dropped by dedupe
    requests_made: int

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
    def __init__(self, *, base_url: str, token: str | None, language: str = "en",
                 timeout_s: float = 10.0, list_timeout_s: float = 20.0, page_size: int = 1000,
                 max_retries: int = 2, backoff_s: float = 0.5, transport: Transport | None = None) -> None: ...

    def task_cards(self, flt: TaskFilter) -> RowsResult[TaskCard]: ...
    def task_list_all(self) -> RowsResult[TaskListRow]: ...
    def counts_by_status(self, flt: TaskFilter) -> CountsResult: ...
    def counts_by_priority(self, flt: TaskFilter) -> CountsResult: ...
    def counts_by_site(self, flt: TaskFilter) -> CountsResult: ...
    def counts_by_employee(self, flt: TaskFilter) -> CountsResult: ...
    def task_details(self, task_id: str) -> TaskDetails: ...
    def activity_log(self, task_id: str) -> list[Activity]: ...
    def site_employees(self, site_id: str) -> list[SiteEmployee]: ...
    def enums(self) -> Enums: ...
    @property
    def requests_made(self) -> int: ...        # total HTTP calls by this instance (for audit/tests)
```

## Behavior rules

1. **Headers on every call:**
   - `accept: application/json`;
   - `language: <language>` (`en` / `ar`);
   - `Authorization: <strip_bearer(token)>` (omit the header if the token is None);
   - **no `clientid`**;
   - `Content-Type: application/json` on POST.
2. **Allow-list:** every call goes through one private `_call(method, path, ...)`, which raises `RuntimeError` if `(method, path)` isn't in `READ_ONLY_ROUTES`.
3. **Status mapping:**
   - 401 / 403 → `TaskMgmtAuthError`;
   - 404 → `TaskMgmtNotFound`;
   - other 4xx → `TaskMgmtBadRequest`;
   - 5xx → retryable;
   - a 200 whose JSON has a non-empty top-level `error` map → `TaskMgmtBadRequest`.
4. **Retries:** retry only on `TransportError` and 5xx, up to `max_retries` times (total calls = `max_retries + 1`), sleeping `backoff_s * attempt` between attempts. Then raise `TaskMgmtUnavailable`. A body that isn't valid JSON on a 2xx → `TaskMgmtUnavailable("invalid_json")`. Tests set `backoff_s=0`.
5. **Envelope parsing:**
   - board / details / activity / enums / lookups data is at `body["content"]["data"]`;
   - `GET /api/v1/tasks` rows are at `body["content"]["data"]["content"]`, and its total at `body["content"]["data"]["totalElements"]`.
6. **`task_cards` single-page guard** (never page cards; api_notes §5):
   1. `POST board/cards?page=0&size=<page_size>` with `flt.to_body()`.
   2. If `totalElements` is greater than the number of rows returned, re-request **once** with `size=totalElements`.
   3. Dedupe by `id` (keep the first) and fill `RowsResult` (`incomplete`, `duplicates`, `requests_made` = 1 or 2).
7. **`task_list_all`:** `GET /api/v1/tasks?page=N&size=<page_size>` from N = 0 until `content.data.last` is true or a page is empty, max 20 pages. Dedupe by `id`. Uses `list_timeout_s`.
8. **`counts_by_status` / `counts_by_priority`:** a single call (not paginated). `groupData` is a string, so `key = label = groupData`. `total = content.total` for by-status, None for by-priority.
9. **`counts_by_site` / `counts_by_employee`:** `?page=N&size=<page_size>` until `lastPage` is true or a page is empty, max 20 pages. `groupData` is `{id, name, …}`, so `key = id`, `label = name`. Merge pages by key (keep the first). `total = None`.
10. **`task_details(id)` / `activity_log(id)`:** `?id=<id>`. `site_employees(site_id)` → `?siteId=<id>`.
11. **Never log** the token or full response bodies. A debug log line may include the method, path, status and elapsed ms.

## Test harness

**`tests/helpers/fixtures.py`:**
```python
FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "taskmgmt"
def load_fixture(name: str) -> dict           # the whole record {name, request, status, elapsed_ms, response}
def fixture_response(name: str) -> tuple[int, Any]
def merged_card_pages(*names: str) -> dict    # one board/cards response whose content.data = concatenation
                                              # of the named fixtures' rows, totalElements from the first
```

**`tests/helpers/fake_transport.py`:**
```python
class FakeTransport:
    """No network. Routes are (method, path) → queue of responses (consumed in order; the last one repeats).
    Optional `match(params, body) -> bool` to pick between routes on the same path.
    Unmatched calls raise AssertionError naming the call."""
    calls: list[RecordedCall]                 # method, path, params, json_body, headers
    def add(self, method: str, path: str, response: str | tuple[int, Any], *,
            match: Callable[[dict, Any], bool] | None = None) -> "FakeTransport": ...
            # response = fixture name, or (status, json)
```

**`tests/conftest.py`:** fixtures `fake_transport()` and `client(fake_transport)`, where the client is built with `TaskMgmtClient(base_url="https://x/taskmgmt", token="Bearer TESTTOKEN", backoff_s=0, transport=fake_transport)`. Tests never read `.env`: when a test needs `Settings`, use `Settings(_env_file=None)`.

## Tests

| Test | Fixture(s) | Assertion |
|---|---|---|
| `test_strip_bearer` | – | `"Bearer x"→"x"`, `"bearer   x"→"x"`, `"x"→"x"`, `None→None`, `""→None` |
| `test_headers` | `cards_search` | `Authorization == "TESTTOKEN"`, no `clientid`, `language == "en"` |
| `test_cards_single_page_complete` | `cards_search` (12 of 12) | 1 request, 12 rows, `incomplete False`, `duplicates 0` |
| `test_cards_rerequests_once_with_total` | 1st `cards_p0_s100`, 2nd `merged_card_pages(p0,p1,p2)` | 2nd request has `size=269`; result 216 rows, `duplicates 53`, `incomplete True`, `requests_made 2` |
| `test_cards_body_from_filter` | `cards_site` | the body sent equals `{"siteIds": [...]}` (no None keys); `search` is truncated to 100 chars |
| `test_counts_by_status` | `by_status_all` | 6 items, `total 269`, `OVER_DUE` 123, `COMPLETED` 145 |
| `test_counts_by_employee_pages` | `by_employee_all`, `by_employee_all_p1` | 70 items, 2 calls, labels are names |
| `test_counts_by_site_single_page` | `by_site_all` | 17 items, 1 call |
| `test_task_list_all` | `tasks_list_p0_s100`, `p1`, `p2`, `p3` | 269 unique rows, every row has `site.id` and `assignment_type` |
| `test_task_details_dto` | `details_5` | `status == "COMPLETED"`, `approval.approved_at` is a list, 1 subtask, activity log includes `COMPLETED_BY_OVERRIDE` |
| `test_activity_log_dto` | `activity_log_1` | 18 rows, every row has `action_type`; `STATUS_CHANGED` payload has `"to"` |
| `test_site_employees_dto` | `lookup_site_employees` | 38 rows with id, name and `work_style` |
| `test_enums_dto` | `lookups_enums` | `task_status` has 9 values including `OVER_DUE` |
| `test_auth_error` | `board_statistics` (401) | `TaskMgmtAuthError`, 1 call (no retry) |
| `test_5xx_retries_then_unavailable` | `(500, {})` | `TaskMgmtUnavailable` after 3 calls |
| `test_404_not_found` | `(404, {})` | `TaskMgmtNotFound` |
| `test_only_read_only_routes` | – | every route in `READ_ONLY_ROUTES` is GET, or POST under `/board/`; `_call("DELETE", "/api/v1/tasks")` raises `RuntimeError` |
| `test_dates_local_string` | – | `parse_api_datetime("2026-08-11 13:44:48", field="activity", employer_tz="Africa/Cairo") == 2026-08-11T10:44:48Z` |
| `test_dates_array_utc` | – | `[2026,8,11,10,44,48,777000000]` with `approved_at` → `10:44:48.777Z` |
| `test_dates_offset_wins` | – | `"2026-08-11T13:44:48+03:00"` with any field → `10:44:48Z` |
| `test_dates_bad_input` | – | `None`, `""`, `"garbage"`, `[2026]` → `None` |
| `test_dates_hypothesis_on_fixture` | `details_5` | the activity `COMPLETED_BY_OVERRIDE` time (local) and `approval.approvedAt` (UTC) are < 2 s apart after parsing |
| `test_initial_state_has_taskmgmt_url` | – | `build_initial_state(..., taskmgmt_api_base_url="u")["context"]["integrations"]["taskmgmt_api_base_url"] == "u"` |

## User action U1 (after this part merges; not blocking P02–P05)

Run the capture once more with a fresh EMPLOYER token, then add **only** the two single-page fixtures (the others stay pinned):

```bash
TASKMGMT_TOKEN='<fresh token>' python scripts/taskmgmt_capture.py
```
```bash
python scripts/taskmgmt_sanitize.py --only cards_p0_s1000,tasks_list_p0_s1000
```

P06, P07 and P09 tests use `cards_p0_s1000.json` as the full, correct row set. Staging data may have changed since `20261003_080211`, so **tests on this fixture compute their expected numbers from the fixture itself** (they never hard-code 269 / 145 / …).

## Done checklist

- [x] All files above exist; `python -m pytest tests/integrations -q` passes with no network access.
- [x] `TaskMgmtClient` has no method that calls a route outside `READ_ONLY_ROUTES`.
- [x] `routes.py` and `ws.py` both pass `taskmgmt_api_base_url`.
- [x] Capture script saves the single-page probes; the sanitizer supports `--only` (and a test or manual run shows the other fixtures are left untouched).
- [x] No `.pyc`, `.env`, logs or `raw/` fixtures staged.
- [x] Status line at the top of this file set to ✅ and the PLAN.md index updated.

## Kickoff prompt (paste to Sonnet)

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P01_taskmgmt_client.md`, and skim `docs/tasks_analyzer/api_notes.md`. Implement P01 exactly as specified: the contracts, behavior rules and tests. Don't change anything outside the listed files. If a contract can't be implemented as written, stop and explain before deviating. When done, run `python -m pytest tests -q`, paste the summary, and update the P01 status line. Don't commit.
