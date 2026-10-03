# P07: Compute engine (facts → `ResultSet`)

**Phase A, part 7 of 9.**
**Status:** ✅ done (2026-10-03).

## Goal

Turn facts into exact numbers:
1. derive the per-task fields (P02 formulas);
2. apply **every** filter and the time window client-side;
3. pick enrichment candidates and call the executor;
4. group, aggregate, sort and limit;
5. produce a `ResultSet` with caveats, definitions and a deterministic EN/AR interpretation.

This part also owns the **pipeline** that ties plan → executor → compute together.

## Prerequisites

- P01–P06 done.
- Decisions: D-6, D-7, D-8, D-9, D-16, D-17, D-18, D-20, D-25.

## Files

**Create:**
```
app/modules/tasks_analyzer/models/result.py
app/modules/tasks_analyzer/compute/__init__.py
app/modules/tasks_analyzer/compute/derive.py
app/modules/tasks_analyzer/compute/filters.py
app/modules/tasks_analyzer/compute/aggregate.py
app/modules/tasks_analyzer/compute/describe.py
app/modules/tasks_analyzer/compute/pipeline.py
tests/tasks_analyzer/test_derive.py
tests/tasks_analyzer/test_filters.py
tests/tasks_analyzer/test_aggregate.py
tests/tasks_analyzer/test_describe.py
tests/tasks_analyzer/test_pipeline.py
```

## Contracts

### `models/result.py`

```python
class MetricValue(BaseModel):
    name: str; value: float | None; unit: Literal["count", "pct", "days"]

class GroupResult(BaseModel):
    key: dict[str, str]               # dimension → code/id (e.g. {"status": "ON_HOLD"})
    label: dict[str, str]             # dimension → display label in the request language
    metrics: list[MetricValue]

class RowResult(BaseModel):           # display-ready, no raw DTO
    id: str                           # kept for structured results (D-22); never put in response_text (D-21)
    title: str
    status: str; status_label: str
    priority: str | None; priority_label: str | None
    due_at: str | None; start_at: str | None          # local ISO "YYYY-MM-DDTHH:MM" in the request TZ
    site_name: str | None; assignees: list[str]; lead_name: str | None
    days_overdue: int | None; due_in_days: int | None
    idle_days: int | None; days_in_status: int | None; stale_reason: str | None
    progress_pct: float | None
    completed_at: str | None; completed_late: bool | None

class SubtaskRow(BaseModel):
    id: str; title: str; status: str; status_label: str; due_at: str | None
    assignee: str | None; is_overdue: bool; days_overdue: int | None; parent_title: str

class DetailResult(BaseModel):
    task: RowResult
    description: str | None
    subtasks: list[SubtaskRow]
    subtasks_done: int; subtasks_total: int
    checklist_done: int; checklist_total: int
    last_activity_at: str | None; status_since: str | None; activity_count: int | None

class ResultSet(BaseModel):
    query_index: int; section: str | None; topic: str
    shape: Literal["metric", "breakdown", "list", "detail"]; subject: Literal["task", "subtask"]
    interpretation: str               # describe.py, request language
    totals: list[MetricValue]
    groups: list[GroupResult]         # after sort + limit
    group_count_total: int
    rows: list[RowResult]             # list shape, after sort + limit
    subtask_rows: list[SubtaskRow]    # subtask list shape
    row_count_total: int              # matching rows before limit
    detail: DetailResult | None
    yes_no: bool | None               # only when the query asked yes/no
    caveats: list[Caveat]
    definitions_used: list[str]
    defaults_applied: list[str]
    data_as_of: str                   # ISO UTC of clock.now()
```

### `compute/derive.py`

```python
@dataclass(frozen=True)
class DeriveContext:
    now: datetime; tz: ZoneInfo; thresholds: Thresholds; stale_after_days: int

@dataclass(frozen=True)
class DerivedTask:
    fact: TaskFact
    category: str; is_open: bool
    days_overdue: int | None; due_in_days: int | None
    is_due_soon: bool; is_late_start: bool
    idle_days: int | None; days_in_status: int | None
    is_stale: bool | None             # None = not enriched (unknown)
    stale_reason: str | None
    progress_pct: float | None
    overdue_bucket: str | None
    completed_late: bool | None       # None = completion time unknown
    due_date_local: str | None        # "YYYY-MM-DD"

def derive(fact: TaskFact, ctx: DeriveContext) -> DerivedTask
def derive_all(facts: Sequence[TaskFact], ctx: DeriveContext) -> list[DerivedTask]
def derive_subtask(s: SubtaskFact, ctx: DeriveContext) -> DerivedSubtask   # is_overdue = due_at < now and status != DONE; days_overdue
```

### `compute/filters.py`

```python
ENRICHMENT_FIELDS = frozenset({"is_stale", "idle_days", "days_in_status", "completed_late"})
def matches(d: DerivedTask, f: ResolvedFilter) -> bool
def apply_filters(items: Sequence[DerivedTask], filters: Sequence[ResolvedFilter], *, skip: frozenset[str] = frozenset()) -> list[DerivedTask]
def apply_window(items: Sequence[DerivedTask], window: ResolvedWindow | None, *, skip_enrichment_anchors: bool = False) -> list[DerivedTask]
def matches_subtask(s: DerivedSubtask, f: ResolvedFilter) -> bool
```

### `compute/aggregate.py`

```python
def compute_metric(name: str, items: Sequence[DerivedTask], *, distinct_total: int | None = None) -> MetricValue
def group_items(items: Sequence[DerivedTask], dims: Sequence[str], lang: str) -> list[tuple[dict, dict, list[DerivedTask]]]
def build_result(q: ResolvedQuery, items: list[DerivedTask], *, fetch: FetchResult, ctx: DeriveContext, lang: str) -> ResultSet
def build_result_from_counts(q: ResolvedQuery, fetch: FetchResult, *, lang: str) -> ResultSet    # R3a / R3b
def build_detail_result(q: ResolvedQuery, fetch: FetchResult, ctx: DeriveContext, lang: str) -> ResultSet  # R1
```

### `compute/describe.py`

```python
def interpretation(q: ResolvedQuery, scope: Scope, lang: str) -> str
def definitions_for(q: ResolvedQuery) -> list[str]
```

### `compute/pipeline.py`

```python
def run_all(req: ResolvedRequest, plan: ExecutionPlan, executor: Executor, *, settings, clock: Clock) -> list[ResultSet]
```

## Behavior rules

### Derive

1. Use P02 `definitions` only; no new formulas here.
2. `category = CATEGORY_OF[status]`; `is_open = status in OPEN_STATUSES`; `days_overdue` only if `fact.is_overdue`, else None.
3. `idle_days = day_diff(now, last_activity_at)`, None if not enriched. `days_in_status` likewise from `status_since`.
4. `(is_stale, stale_reason) = stale_state(is_open, idle_days, days_in_status, stale_after_days)` when enriched, else `(None, None)`.
5. `completed_late = completed_at > due_at` when both are known and status is COMPLETED, else None.

### Filters

6. **Every** `ResolvedFilter` is re-applied client-side, even the ones pushed to the server. Exception: `site` filters on facts with `site_id is None` are skipped, because those rows came from a `siteIds`-filtered call.
7. **Semantics:**
   - `in` / `not_in` on enums use exact codes;
   - `status_category in [open]` uses `OPEN_STATUSES`;
   - `assignee in [ids]` matches if **any** assignee id is in the list (subtask subject: the subtask assignee);
   - `lead in [ids]` uses `lead_id`;
   - `title contains` is a casefolded substring;
   - number ops compare the derived value (None never matches);
   - `between` is inclusive;
   - bool `is_true` / `is_false` compare the derived bool. An unknown value (None, e.g. `is_stale` not enriched) never matches either op.
8. **Window:** `on` is one of
   - `scheduled` → `overlaps(start_at, due_at, period)`;
   - `due_date` → `in_period(due_at)`;
   - `start_date` → `in_period(start_at)`;
   - `completed_date` → `in_period(completed_at)`;
   - `last_activity` → `in_period(last_activity_at)`.

### Pipeline (`run_all`), per query plan

9. **R3a / R3b:** `fetch` → `build_result_from_counts`.
10. **R1:** `fetch` → `build_detail_result`.
11. **R2 / R5:**
    1. `fetch`.
    2. `derive_all`.
    3. **Pre-filter** with `skip=ENRICHMENT_FIELDS` and `apply_window(skip_enrichment_anchors=True)`. The completed_date and last_activity windows are deferred.
    4. If `plan.enrichment` is set: candidates = the pre-filtered ids ordered by `due_at` asc (None last), then `executor.enrich(fetch, ids, kind)`, then `derive_all` again.
    5. Full filter, including the enrichment fields and every window.
    6. `build_result`.
12. **R2:** subtask rows come from `fetch.subtasks` (after `derive_subtask`), filtered with `matches_subtask`. Parents are pre-filtered by the parent-level filters (site, priority, status category, drafts, …) before details enrichment; `title` is NOT one of them: for a subtask query it is the subtask's title (decision 2026-10-03).

### Aggregation (`build_result`)

13. **Metrics** (`value` rounded to 1 decimal; `pct` is 0–100; None when the denominator is 0 or there are no known values):
    - `task_count` = items;
    - `open_count` = open items;
    - `completion_rate` = COMPLETED / items;
    - `overdue_count` = overdue items;
    - `overdue_rate` = overdue / open;
    - `avg_days_overdue` / `max_days_overdue` over overdue items;
    - `avg_progress_pct` over non-null `progress_pct`;
    - `subtask_completion_rate` = Σ `subtasks_done` / Σ `subtasks_total`;
    - `due_soon_count` / `late_start_count` / `stale_count` = count of True;
    - `avg_idle_days` / `max_idle_days` / `avg_days_in_status` over non-null values;
    - `completed_count` = COMPLETED items (after the window);
    - `completed_late_count` = `completed_late` True;
    - `on_time_rate` = (completed with known completion − late) / completed with known completion;
    - `share_pct` (groups only) = group items / **distinct** items in scope.
14. **Totals** = the metrics over all filtered items.
15. **Grouping:**
    - **One key per dimension:** `status` (exact, D-9), `status_category`, `priority`, `site` (`site_id`; label `site_name`; missing → `"unknown"`), `assignment_type`, `overdue_bucket` (non-overdue items are excluded from this dimension), `due_date` (local date), `subtask_status`, `parent_task`.
    - **`assignee`:** one group per assignee id (multi-assignee tasks appear in several groups; an unassigned task → `"unassigned"`).
    - **Two dims:** the cartesian key of both.
16. **Group order:**
    - with `sort` → by that metric (None last);
    - otherwise natural order: status in `STORED_STATUSES` order, priority by `PRIORITY_RANK`, `overdue_bucket` by band, `due_date` ascending, everything else by `task_count` desc then label.
    - Then `limit`. `group_count_total` = groups before the limit.
17. **Status overlay (D-9):** status breakdowns always include `overdue_count` per group (the canonicalizer already added it), and totals include `task_count` and `overdue_count`.
18. **Rows (list shape):**
    - sort by `sort.by` (LIST_SORT_FIELDS; `priority` by rank; None last);
    - stable tie-break by `due_at` then `title`;
    - `row_count_total` = before the limit; `rows` = after the limit;
    - date fields are formatted as local `YYYY-MM-DDTHH:MM`; labels in the request language (P02 `label`).
19. **`yes_no`:** True if the first count-type metric in totals is > 0, else False. Only set when `q.yes_no`.
20. **`build_result_from_counts`:** map the R3 counts as described in P05 (R3a / R3b). `group_count_total` = the number of items. Shares for `assignee` divide by the `total`-tagged `counts_status.total`.
21. **`build_detail_result`:**
    - `detail.task` from the enriched fact;
    - subtasks sorted by due (None last);
    - `last_activity_at` / `status_since` formatted locally;
    - totals: `progress_pct`, `subtasks_done` and `subtasks_total` (as counts), `checklist_done` and `checklist_total`, `days_overdue`.

### Caveats and definitions

22. **Caveats** = resolution caveats (`ResolvedQuery.caveats`) + fetch caveats + compute caveats:
    - `stale_unknown` {count}: enrichment was capped and some items have `is_stale is None`;
    - `completion_time_unknown` {count}: COMPLETED items without `completed_at` when completion metrics are asked.
    - Each code appears at most once per ResultSet.
23. **`definitions_used`** (codes):
    - `overdue_api_flag` (any overdue field, metric or OS topic);
    - `stale_{N}d` (any stale field or metric, N = `stale_after_days`);
    - `progress_subtasks_else_checklist` (progress);
    - `scheduled_overlap` (window `on: scheduled`);
    - `week_starts_sunday` (week presets);
    - `drafts_excluded` (`drafts_excluded` in `defaults_applied`);
    - `exact_statuses` (status dimension);
    - `completed_at_from_activity` (completion metrics or window);
    - `assignee_multi_count` (assignee dimension);
    - `aggregate_counts` (R3).

### Interpretation (`describe.py`)

24. A deterministic sentence assembled from parts, in this order:
    1. **scope:** EN "All tasks" / "Tasks at your sites" / "Your tasks"; AR «جميع المهام» / «المهام في مواقعك» / «مهامك»;
    2. **status / category:** "open", "completed", "on hold", … (from labels);
    3. **flags** (before the priority, as in the examples; decision 2026-10-03): "overdue", "due soon", "not started on time", "stale (14+ days without activity or status change)";
    4. **priority:** "urgent";
    5. **numbers:** "more than 3 days overdue", "on hold for more than 5 days", "under 50% progress";
    6. **assignee:** "assigned to Lara Mohamed";
    7. **lead:** "led by …";
    8. **site:** "at maadi";
    9. **title:** "matching \"HVAC\"";
    10. **window:** "scheduled this week (27 Sep – 3 Oct)" / "due …" / "starting …" / "completed …" / "updated …".
    - Parts are joined with ", " (EN) or «، » (AR).
    - Default filters (origin `default`) are **not** in the sentence; they appear as assumptions in P08.
    - Example EN: "All tasks, overdue, urgent, more than 3 days overdue, at maadi." Example AR: «جميع المهام، المتأخرة، العاجلة، المتأخرة بأكثر من 3 أيام، في maadi».

## Tests (synthetic facts unless stated; `FixedClock(FIXTURE_NOW)`, `Africa/Cairo`)

| Test | Assertion |
|---|---|
| `test_derive_overdue_days` | due 3 local days ago, flag True → `days_overdue 3`, bucket `2-3d` |
| `test_derive_not_enriched_stale_unknown` | not enriched → `is_stale None`; a filter `is_stale is_true` never matches |
| `test_filter_all_reapplied` | rows that violate a pushed `priority` filter are removed client-side |
| `test_filter_site_skip_untagged` | `site` filter on untagged rows → kept |
| `test_filter_assignee_any` | a multi-assignee task matches any of its assignees |
| `test_window_scheduled_overlap` | task Thu→Mon is in `this_week`; a task that ended last Saturday is not |
| `test_metric_rates_and_none` | completion 1/4 → 25.0; overdue_rate with 0 open → None |
| `test_group_status_exact_with_overlay` | `cards_p0_s1000` facts: group counts sum to the number of facts; each status group equals the count of rows with that exact status in the fixture (computed in the test, not hard-coded); PENDING_VERIFICATION and AWAITING_CLIENT_RESPONSE are separate groups, not folded into IN_PROGRESS; overdue per group equals the rows with `overdue: true` |
| `test_group_assignee_multi` | a 3-assignee task appears in 3 groups; `share_pct` uses the distinct total |
| `test_group_order_natural` | status order and priority order as specified |
| `test_rows_sort_limit` | sort `days_overdue` desc, limit 5 → `row_count_total` keeps the full count |
| `test_yes_no` | 0 matching → False; > 0 → True |
| `test_counts_r3a` | `by_status_all` counts → `task_count 269`, `overdue_count 123`, `completion_rate 53.9` |
| `test_counts_r3b_site_share` | `by_site_all` + `by_site_over_due` → per-site `task_count` and `overdue_count`; shares sum to ~100 |
| `test_detail_result` | `details_1` → 3 subtasks, all ON_HOLD; `status_since` = last STATUS_CHANGED |
| `test_pipeline_enrichment_order_and_cap` | 200 candidates, cap 150 → the 150 earliest-due are enriched; caveats `enrichment_capped` and `stale_unknown` |
| `test_pipeline_completed_window` | completed_date window deferred until after enrichment; `completed_count` counts only in-window completions |
| `test_interpretation_en_ar` | FS11-like resolved query → the exact EN and AR sentences |
| `test_definitions_used` | status breakdown → includes `exact_statuses`; stale query → `stale_14d` |

## Done checklist

- [x] No formula is duplicated from P02; all are imported.
- [x] Re-applying all filters is covered by tests.
- [x] Status line set to ✅ and the PLAN.md index updated.

## Implementation notes (2026-10-03)

**Decisions taken with the author:**
- **Interpretation order:** the numbered list (priority before flags) contradicted the spec's own EN and AR examples and the test. The examples win: scope, status, **flags, priority**, numbers, assignee, lead, site, title, window.
- **Subtask `title`** means the subtask's title: not pushed to the parent call (P05) and not used to pre-filter parents here.

**Where the code clarifies or extends the spec text (all additive; the listed signatures are unchanged):**
- `DerivedSubtask` (used by the spec but never defined) is `fact`, `is_overdue`, `days_overdue`.
- `build_result`, `build_subtask_result`, `build_result_from_counts` and `build_detail_result` take optional keyword arguments `scope` and `as_of`. They fill `interpretation` (which needs the scope) and `data_as_of`; without them those fields are empty. The pipeline always passes them.
- **`build_subtask_result`** is a new function: subtask questions (R2) have their own metrics (`task_count`, `share_pct`, `overdue_count`), dimensions (`subtask_status`, `parent_task`, `assignee`) and rows.
- **Subtask queries, filters:** `subtask_status`, `is_overdue`, `days_overdue`, `assignee`, `title` describe the subtask; every other filter (`site`, `priority`, and the defaults `status_category` / `is_draft`) describes the parent task and pre-filters the parents. With a **named** task the parent-level defaults are ignored (asking about a task by name overrides "open only"). A `due_date` window on a subtask query is about the subtask's due date; other windows apply to the parents.
- **`stale_unknown` / `completion_time_unknown`** are computed in the pipeline from the candidates still unknown after enrichment, before the enrichment filters and the completion window drop them (otherwise they could never appear). Only open candidates count for `stale_unknown`. `completion_time_unknown` is raised for completion-time questions (completed-late metrics, `completed_late` filter, a `completed_date` window), not for a plain `completed_count`.
- Interpretation wording: weekday names are dropped from window labels ("scheduled this week (27 Sep – 3 Oct)"); a single status next to a "days in the status" number is said once ("on hold for more than 5 days"); rolling windows read "due in the next 2 days" / «خلال آخر 7 أيام»; `@me` reads "you" / «أنت».
- Unknown site / priority / assignment type / due date show as "unknown" / «غير معروف»; unassigned tasks as "unassigned" / «غير مسند».

**Data finding and a consistency caveat (P08 / P12):** the capture from U1 contains **2 draft tasks**. Row-based answers exclude them (D-25): 267 tasks, 72 not started. Board-count answers (R3a / R3b) include them: 269. So the same question can differ by the number of drafts depending on the strategy. R3 results therefore **do not claim `drafts_excluded`** (it is removed from `defaults_applied` and `definitions_used`) and carry the definition `aggregate_counts`. **P08 has no `ta.def.aggregate_counts` text** in its definitions table: add one ("Totals come from the Task Board's own counts, which include draft tasks."). P12 decides whether to set `TASKS_USE_AGGREGATES=false` for consistency.

**For P08 / P09:** `ResultSet.id` fields are for structured results only (D-22). Caveat codes produced here: `rows_incomplete`, `rows_capped`, `enrichment_capped`, `enrichment_partial`, `slow_site_lookup` (executor), `site_name_duplicated`, `employee_name_duplicated` (resolution), `stale_unknown`, `completion_time_unknown` (compute); each code at most once per result.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P07_compute.md`. Implement derive, filters, aggregation, describe and the pipeline exactly as specified. Use synthetic facts for unit tests, plus the listed fixtures. Stop and ask before changing a contract. Run `python -m pytest tests -q`, paste the summary and update the status line. Don't commit.
