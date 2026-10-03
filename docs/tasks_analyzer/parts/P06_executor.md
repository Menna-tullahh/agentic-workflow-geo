# P06: Executor + normalization (plan → canonical facts)

**Phase A, part 6 of 9.**
**Status:** ✅ done (2026-10-03).

## Goal

Run a `QueryPlan` against the client:
- in parallel, with a per-request cache and a time budget;
- tagging rows with sites when asked;
- enriching chosen tasks from the activity log or details.

Normalize every DTO into frozen **facts** with aware-UTC datetimes, so P07 never sees raw API shapes.

## Prerequisites

- P01–P05 done.
- **User action U1 done:** `tests/fixtures/taskmgmt/cards_p0_s1000.json` exists (all 269 unique tasks). See P01.
- Decisions: D-20, plus the Q-B4 hypothesis encoded in `dates.py`.

## Files

**Create:**
```
app/modules/tasks_analyzer/models/facts.py
app/modules/tasks_analyzer/execution/__init__.py
app/modules/tasks_analyzer/execution/normalize.py
app/modules/tasks_analyzer/execution/executor.py
tests/tasks_analyzer/test_normalize.py
tests/tasks_analyzer/test_executor.py
```

**Modify:** `app/core/config.py`.

## Settings

```python
tasks_concurrency: int = Field(default=8, alias="TASKS_CONCURRENCY")
tasks_time_budget_s: float = Field(default=10.0, alias="TASKS_TIME_BUDGET_S")
# already added: tasks_max_rows (P05), tasks_max_enrich (P05), tasks_max_site_calls (P04)
```

## Contracts

### `models/facts.py`

```python
@dataclass(frozen=True)
class PersonRef:
    id: str; name: str; lead: bool = False

@dataclass(frozen=True)
class TaskFact:
    id: str; title: str; status: str; priority: str | None
    is_overdue: bool                     # API flag (D-6)
    is_draft: bool
    start_at: datetime | None; due_at: datetime | None          # aware UTC
    assignees: tuple[PersonRef, ...]; lead_id: str | None
    site_id: str | None = None; site_name: str | None = None    # None unless tagged / from list or details
    sub_location: str | None = None; assignment_type: str | None = None
    subtasks_done: int = 0; subtasks_total: int = 0
    checklist_done: int = 0; checklist_total: int = 0; has_subtask_in_progress: bool = False
    # enrichment (None until enriched)
    enriched: bool = False
    created_at: datetime | None = None
    last_activity_at: datetime | None = None
    status_since: datetime | None = None
    completed_at: datetime | None = None
    activity_count: int | None = None    # counted (D-20) events

@dataclass(frozen=True)
class SubtaskFact:
    id: str; parent_id: str; parent_title: str
    title: str; status: str; due_at: datetime | None
    assignee: PersonRef | None
    site_id: str | None = None; site_name: str | None = None; parent_priority: str | None = None

@dataclass(frozen=True)
class TaskDetailFact:
    task: TaskFact                       # enriched=True (activity_log is part of details)
    subtasks: tuple[SubtaskFact, ...]
    events: tuple[ActivityEvent, ...]    # ActivityEvent from semantic/definitions.py
    approved_at: datetime | None
    description: str | None

@dataclass(frozen=True)
class FetchResult:
    query_index: int
    facts: tuple[TaskFact, ...]          # unique by id (union of per-assignee / per-site calls)
    subtasks: tuple[SubtaskFact, ...] = ()
    counts: Mapping[str, CountsResult] = field(default_factory=dict)   # by ApiCall.tag (R3)
    detail: TaskDetailFact | None = None # R1 / R2 with target
    caveats: tuple[Caveat, ...] = ()     # Caveat from models/resolved.py
    base_total: int | None = None        # totalElements of the base cards call (exact count for its server filter)
```

### `execution/normalize.py`

```python
def fact_from_card(c: TaskCard, *, tz: str) -> TaskFact
def fact_from_list_row(r: TaskListRow, *, tz: str) -> TaskFact
def events_from_activity(rows: Sequence[Activity], *, tz: str) -> list[ActivityEvent]   # unparseable timestamps skipped
def enrich_fact(f: TaskFact, events: Sequence[ActivityEvent], *, approved_at: datetime | None) -> TaskFact
def detail_from_details(d: TaskDetails, *, tz: str) -> TaskDetailFact
def subtasks_from_details(d: TaskDetails, *, tz: str) -> list[SubtaskFact]
def with_site(f: TaskFact, site_id: str, site_name: str) -> TaskFact                      # dataclasses.replace
```

### `execution/executor.py`

```python
class ExecutionError(RuntimeError):
    def __init__(self, kind: Literal["no_access", "unavailable", "bad_request"], message: str = "") -> None: ...

class Executor:
    def __init__(self, client: TaskMgmtClient, *, settings, clock: Clock, timezone: str) -> None: ...
    def fetch(self, qp: QueryPlan) -> FetchResult
    def enrich(self, fr: FetchResult, task_ids: Sequence[str], kind: Literal["activity", "details"]) -> FetchResult
    @property
    def calls_made(self) -> int: ...
    @property
    def elapsed_ms(self) -> int: ...
```

## Behavior rules

### Normalization

1. **Dates:** always `dates.parse_api_datetime`.
   - Cards / list / details `startDateTime` → `field="start"`, `dueDateTime` → `field="due"`.
   - Subtask `dueDateTime` → `field="subtask_due"`.
   - Activity `timestamp` → `field="activity"`.
   - `approval.approvedAt` → `field="approved_at"`.
   - `employer_tz` = the request timezone.
2. **Assignees:** `PersonRef(id, name or "", lead)`. `lead_id` = list/details `leadEmployeeId`, else the first assignee with `lead=True`, else None.
3. **List rows** set `site_id` / `site_name` and `assignment_type`. Card rows leave them None.
4. **Details:**
   - checklist totals = `len(requirements.pre_start_checklist) + len(requirements.completion_checklist)`;
   - done = number of `checked` entries in `execution.pre_start_checklist_state` + `execution.completion_checklist_state`;
   - subtasks come from `subtasks[]` (skip drafts);
   - `events` from `activity_log`;
   - the returned `task` is already passed through `enrich_fact`.
5. **`enrich_fact`** uses P02 `definitions`:
   - `created_at` = the first `TASK_CREATED` event (or None);
   - `last_activity_at = last_activity_at(events, fallback=created_at or start_at)`;
   - `status_since = status_since(events, fallback=created_at or start_at)`;
   - `completed_at = completed_at(events, approved_at)` **only if** status is COMPLETED, else None;
   - `activity_count` = the number of events in `COUNTED_ACTIVITY`;
   - `enriched=True`.

### Fetch (`Executor.fetch`)

6. **Calls:** run `qp.calls` concurrently (`ThreadPoolExecutor(max_workers=settings.tasks_concurrency)`) through a **request-scoped cache** keyed by `ApiCall.cache_key`. The cache is shared across all `fetch` / `enrich` calls of one `Executor` instance, so compound queries reuse results.
7. **Op mapping:**
   - `cards` → `client.task_cards(TaskFilter(**filter))`;
   - `task_list` → `client.task_list_all()`;
   - `counts_*` → the matching client method;
   - `details` → `task_details`;
   - `activity_log` → `activity_log`.
8. **Union:** facts from several `cards` calls (`base` or `assignee:*` tags) are unioned by id (first wins).
9. **`site_tagging == "per_site"`:**
   1. Call `counts_by_site(base filter)`.
   2. Keep the sites with count > 0.
   3. If there are more than `tasks_max_site_calls` sites, switch to `task_list_all()` and add `Caveat("slow_site_lookup")`.
   4. Otherwise run one `cards(base + siteIds=[site])` per site concurrently and tag each fact with `with_site`.
   5. A fact seen at two sites keeps the first.
10. **`site_tagging == "list_endpoint"`:** facts come from `task_list_all()`, which already includes sites. All server-side filtering is skipped, because its filters are broken; P07 applies every filter.
11. **R1 / R2 with a target:** `detail = detail_from_details(...)`. For R2, `subtasks = detail.subtasks`, with `site_id` / `site_name` / `parent_priority` copied from the parent.
12. **Caveats from the client:**
    - `RowsResult.incomplete` → `Caveat("rows_incomplete", {"got": n, "total": t})`;
    - more facts than `tasks_max_rows` → keep the first `tasks_max_rows` in server order and add `Caveat("rows_capped", {"kept": max, "total": n})`.
    - `base_total` = the base call's `RowsResult.total`.
13. **Errors (base calls):**
    - `TaskMgmtAuthError` → `ExecutionError("no_access")`;
    - `TaskMgmtUnavailable` → `ExecutionError("unavailable")`;
    - `TaskMgmtBadRequest` → `ExecutionError("bad_request")`;
    - `TaskMgmtNotFound` on details → `ExecutionError("bad_request", "task_not_found")`.

### Enrich (`Executor.enrich`)

14. `task_ids` are already chosen and ordered by the caller (P07). Take at most `qp.enrichment.max_tasks`. If more were passed, add `Caveat("enrichment_capped", {"checked": max, "candidates": n})`.
15. **`kind == "activity"`:** call `activity_log(id)` per task concurrently, then `enrich_fact`. `approved_at` is None here. For COMPLETED tasks without a completion event, `completed_at` stays None and P07 treats them as "completion time unknown".
16. **`kind == "details"`:**
    - call `task_details(id)` per task;
    - enrich the parent fact;
    - for R2, append `subtasks_from_details`;
    - `approved_at` comes from details.
17. **Failures and the time budget:** a single failed enrichment call is skipped with `Caveat("enrichment_partial", {"failed": k})` and never raises. **Time budget:** before submitting each enrichment call, check `clock.now() < start + tasks_time_budget_s`. Calls not started in time count as skipped (`enrichment_partial`).
18. The result is a **new** `FetchResult`: facts are replaced by their enriched versions, and the order is unchanged.

## Tests (FakeTransport + fixtures; `backoff_s=0`)

| Test | Fixture(s) | Assertion |
|---|---|---|
| `test_fact_from_card_dates` | `cards_p0_s1000` | every fact with a due string has an aware-UTC `due_at` equal to that string read as Africa/Cairo local time; spot check: `"2026-08-11 01:14:22"` → `2026-08-10T22:14:22Z` (built inline) |
| `test_fact_from_list_row_site` | `tasks_list_p0_s100` | `site_id` / `site_name` / `assignment_type` set; dates from arrays |
| `test_detail_checklist_counts` | `details_5` | checklist total 2 (1 pre-start + 1 completion); subtasks 1; enriched; `completed_at` ≈ the `COMPLETED_BY_OVERRIDE` time |
| `test_enrich_fact_counted_actions` | `activity_log_3` (CLIENT_PIN_SENT only after its last STATUS_CHANGED) | `last_activity_at` ignores CLIENT_PIN_* (D-20); `status_since` = last STATUS_CHANGED |
| `test_fetch_cards_base` | `cards_p0_s1000` | facts == the unique ids in the fixture; `base_total` == its `totalElements`; no caveats (computed from the fixture, not hard-coded) |
| `test_fetch_union_assignees` | two `cards` routes (match on `assigneeEmployeeId`) → `cards_employee` + `cards_search` | union by id; overlapping ids counted once |
| `test_fetch_per_site` | `by_site_all` + `cards` matched by `siteIds` → `cards_site` for one site, an empty page for the others | facts tagged with the site id/name; 1 + 17 calls |
| `test_fetch_rows_incomplete_caveat` | `cards_p0_s100`, then `merged_card_pages(p0, p1, p2)` | `Caveat("rows_incomplete", {"got": 216, "total": 269})` |
| `test_fetch_cache_shared` | two QueryPlans with the same base call | 1 HTTP call |
| `test_fetch_auth_error` | `(401, …)` | `ExecutionError("no_access")` |
| `test_enrich_activity` | `activity_log_*` routes by `id` | enriched facts; `calls_made` = number of ids |
| `test_enrich_cap_and_budget` | 200 ids, `max_tasks` 150; FixedClock advanced past the budget mid-way | `enrichment_capped` and `enrichment_partial` present; no exception |
| `test_enrich_details_subtasks` | `details_0`, `details_1` | subtasks appended with parent title and site |

## Done checklist

- [x] No raw DTO leaves `execution/`: only facts.
- [x] Every datetime is aware UTC; there are no naive datetimes (a test asserts `tzinfo` on every fact date).
- [x] Status line set to ✅ and the PLAN.md index updated.

## Implementation notes (2026-10-03)

**Found in the data:** the list endpoint's date arrays have **5, 6 or 7 parts**, not always 6: the API drops zero seconds (`[y, m, d, h, mi]`, 25 of 100 rows) and adds nanoseconds when it has them (2 rows). The P01 date parser already pads missing parts, so this works; the P06 tests read all three shapes.

**Where the code clarifies the spec text:**
- `enrich(fr, task_ids, kind)` has no plan argument, but rule 14 caps at `qp.enrichment.max_tasks`. The executor remembers each query's cap when `fetch(qp)` runs (by `query_index`) and falls back to `settings.tasks_max_enrich`.
- **Time budget:** the clock starts when the `Executor` is created, so one request shares one budget (fetch time is already used up when enrichment starts). The check happens in the submission loop, one task at a time, so it is deterministic. `enrichment_partial.failed` counts failed **and** skipped calls together.
- `calls_made` counts client calls actually made (cache hits don't count), not HTTP requests: the client may make a second request for one incomplete cards page.
- **The cache is race-safe:** if two threads ask for the same call at the same moment, one makes it and the other waits for its result (tested). Errors are cached too, so a failing call fails the same way everywhere in that request.
- **`base_total` is set only for a plain base `cards` call.** It is `None` for the list endpoint (unfiltered total), for per-site fetches and for per-assignee unions, where no single total describes the result.
- R1, and R2 with a target, return `facts=(the task,)` and the detail; R2 subtasks come from the detail.
- **Any failing fetch call fails the whole fetch** (no partial base data); only enrichment degrades gracefully. A 404 on details becomes `bad_request` / `task_not_found`; a 404 elsewhere becomes `bad_request` / `not_found`; any other client error becomes `unavailable`.
- Enriching with `kind="details"` also fills a parent's missing site from its details, so a site filter in P07 can work on those tasks.
- `per_site` with several per-assignee calls looks up the sites of each call; if any call has more than `tasks_max_site_calls` sites, the whole query falls back to the list endpoint with `slow_site_lookup`.

**Things P07 and P09 must know:**
- The list endpoint (assignment type, or the too-many-sites fallback) ignores every server filter, **including the role scope**. P07 must re-apply the scope (`ResolvedRequest.scope`), as P05's `scope_client_side` note says.
- `TaskMgmtClient._requests_made` (P01) is a plain `+= 1` and is shared by the executor's threads, so under concurrency it can under-count. It is only an audit number; the executor's `calls_made` is exact.
- `ExecutionError.kind` (`no_access`, `unavailable`, `bad_request`) is what P09 turns into `ta.error.*` messages.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P06_executor.md`. Implement normalization and the executor exactly: concurrency, the shared cache, site tagging, enrichment, caps, the time budget and the error mapping. Confirm `tests/fixtures/taskmgmt/cards_p0_s1000.json` exists first; if it doesn't, stop and ask me to run user action U1. Run `python -m pytest tests -q`, paste the summary and update the status line. Don't commit.
