# P05: Planner (`ResolvedRequest` → `ExecutionPlan`)

**Phase A, part 5 of 9.**
**Status:** ⬜ not started

## Goal

Decide, deterministically and without I/O, **which API calls** answer each resolved query, which filters are pushed to the server, which stay client-side, and whether activity/details enrichment is needed.

## Prerequisites

- P01–P04 done.
- `../api_notes.md` §3–§5 (filters, pagination, OVER_DUE overlay, by-status folding).
- Decisions: D-6, D-9, D-12, D-17, D-20, D-25.

## Files

**Create:**
```
app/modules/tasks_analyzer/models/plan.py
app/modules/tasks_analyzer/planning/__init__.py
app/modules/tasks_analyzer/planning/pushdown.py
app/modules/tasks_analyzer/planning/planner.py
app/modules/tasks_analyzer/planning/preview.py
tests/tasks_analyzer/test_pushdown.py
tests/tasks_analyzer/test_planner.py
tests/tasks_analyzer/snapshots/plans_phase_a.json     generated once, then reviewed (see Tests)
```

**Modify:** `app/core/config.py`.

## Settings

```python
tasks_use_aggregates: bool = Field(default=True, alias="TASKS_USE_AGGREGATES")      # R3 on/off
tasks_use_employee_stats: bool = Field(default=False, alias="TASKS_USE_EMPLOYEE_STATS")  # R4 (unverified for USER tokens)
tasks_max_enrich: int = Field(default=150, alias="TASKS_MAX_ENRICH")
tasks_max_rows: int = Field(default=5000, alias="TASKS_MAX_ROWS")
```

## Contracts (`models/plan.py`)

```python
ApiOp = Literal["cards", "task_list", "counts_status", "counts_priority", "counts_site", "counts_employee",
                "details", "activity_log"]

class ApiCall(BaseModel):
    op: ApiOp
    filter: dict[str, Any] = {}       # TaskFilter.to_body() for cards / counts_*
    task_id: str | None = None        # details / activity_log
    tag: str                          # "base" | "assignee:<id>" | "overdue" | "total" | "detail"
    @property
    def cache_key(self) -> str:       # f"{op}|{json.dumps(filter, sort_keys=True)}|{task_id or ''}"

class Enrichment(BaseModel):
    kind: Literal["activity", "details"]
    reasons: list[str]                # catalog names that triggered it, e.g. ["is_stale", "completed_count"]
    max_tasks: int                    # settings.tasks_max_enrich
    order_by: Literal["due_at_asc"] = "due_at_asc"

class QueryPlan(BaseModel):
    query_index: int
    strategy: Literal["R1", "R2", "R3a", "R3b", "R4", "R5"]
    calls: list[ApiCall]
    site_tagging: Literal["none", "per_site", "list_endpoint"]
    pushed_fields: list[str]          # catalog fields fully applied server-side
    residual_fields: list[str]        # catalog fields applied client-side (P07 re-applies everything anyway)
    enrichment: Enrichment | None
    notes: list[str]                  # short reasons (audit + preview)

class ExecutionPlan(BaseModel):
    queries: list[QueryPlan]
```

```python
# planning/pushdown.py
@dataclass(frozen=True)
class Pushdown:
    filter: TaskFilter                # from app.integrations.taskmgmt.client
    assignee_ids: list[str]           # > 1 → one cards call per assignee (union)
    pushed_fields: list[str]
    residual_fields: list[str]

def push_filters(q: ResolvedQuery, scope: Scope) -> Pushdown

# planning/planner.py
def plan(req: ResolvedRequest, *, settings) -> ExecutionPlan

# planning/preview.py
def plan_preview(plan: ExecutionPlan) -> list[str]   # one readable line per call + one per query summary
```

## Pushdown rules (`push_filters`)

Applied in this order. `STORED` = `STORED_STATUSES`, `OPEN` = `OPEN_STATUSES` (P02).

| # | Input | Server filter | Notes |
|---|---|---|---|
| 1 | `scope.kind == "sites"` | `siteIds = scope.site_ids`, intersected with the site filter if there is one | an empty intersection can't happen (P04 already returned a limitation) |
| 2 | `scope.kind == "own"` | `assigneeEmployeeId = scope.assignee_id` | |
| 3 | `site in [ids]` | `siteIds = ids` (multi-site is verified) | pushed |
| 4 | `assignee in [one id]`, subject task | `assigneeEmployeeId = id` | pushed |
| 5 | `assignee in [≥2 ids]`, subject task | none; `assignee_ids = ids` → one call per id | union by task id |
| 6 | `assignee`, subject subtask | none | residual (subtask assignee ≠ task assignees) |
| 7 | status constraints: start with `S = STORED`, then intersect with `status in`, subtract `status not_in`, intersect with `statuses_for_category` of `status_category in`, subtract `not_in` | `is_overdue is_true` present → `status = "OVER_DUE"` (and S stays residual); else if `len(S) == 1` → `status = s`; else if `S == OPEN` → `excludeStatuses = ["COMPLETED"]`; else if `S != STORED` → `excludeStatuses = sorted(STORED − S)` | `status` is single-valued; OVER_DUE can't be combined with another status server-side |
| 8 | `priority in [one]` | `priority = p` | 2+ values → residual |
| 9 | `title contains [text]` | `search = text` (truncated to 100) | |
| 10 | completion-time question (metric `completed_count` / `completed_late_count` / `on_time_rate`, or window `on: completed_date`) and no status constraint | `status = "COMPLETED"` | note `"completed_only"` |
| 11 | everything else (`is_draft`, `is_due_soon`, `is_late_start`, number fields, `lead`, `assignment_type`, `is_stale`, `completed_late`, `subtask_status`, windows) | none | residual |

`is_overdue is_false` is residual: there's no server filter for "not overdue".

## Strategy rules (`plan`): first match wins

| Rule | When | Calls | Notes |
|---|---|---|---|
| **R1** detail | `shape == "detail"` | `[details(target.id)]` | `details` already contains the activity log, subtasks and approval |
| **R2** subtasks | `subject == "subtask"` | target present → `[details(target.id)]`; else `[cards(base)]` + `Enrichment(kind="details", reasons=["subtasks"])` over parents with `subtask_total > 0` | `board/subtasks` is **not** used (401 for manager roles); the parent filter pushes only rules 1, 2, 3, 8, 9 |
| **R3a** totals | `settings.tasks_use_aggregates`, shape metric, subject task, no window, `group_by == []`, no `is_overdue` filter, every non-default filter pushed (residual ⊆ {is_draft}), and either: (a) **no** status constraint and metrics ⊆ {task_count, open_count, completion_rate, overdue_count, overdue_rate}; or (b) the status constraint is exactly `S == OPEN` (pushed as `excludeStatuses=[COMPLETED]`, e.g. the `open_only` default) and metrics ⊆ {task_count, open_count, overdue_count, overdue_rate} | `[counts_status(base)]` | `total = content.total`; `completed = bucket COMPLETED` (0 in case b); `overdue = bucket OVER_DUE`; `open = total − completed`; `task_count = total` |
| **R3b** grouped counts | aggregates on, shape breakdown, subject task, no window, `group_by` is exactly `[priority]`, `[site]` or `[assignee]`, metrics ⊆ {task_count, share_pct, overdue_count}, status constraints limited to `is_overdue is_true` or `S == OPEN`, residual ⊆ {is_draft} | `[counts_<dim>(base)]`, plus `counts_<dim>(overdue_filter)` tagged `overdue` when `overdue_count` is asked and base isn't already OVER_DUE, plus `counts_status(base)` tagged `total` when `share_pct` and dim is `assignee`. `overdue_filter` = base with `status="OVER_DUE"` and **without** `excludeStatuses` (that combination is unverified, and OVER_DUE already excludes completed) | multi-assignee: the assignee share uses the distinct task total |
| **R4** caller stats | `settings.tasks_use_employee_stats`, role USER, metric only, … | not implemented in Phase A; reserved | |
| **R5** rows | everything else (**including every status breakdown**, D-9) | `assignment_type` is in group_by or filters → `[task_list]` with `site_tagging = "list_endpoint"`; else `[cards(base)]`, or one `cards(base + assigneeEmployeeId)` per id when `assignee_ids` has ≥ 2 entries (tags `assignee:<id>`) | `site_tagging = "per_site"` when `site` is in group_by (and no task_list) |
| **+R6** enrichment | added to R5 when any of: filters on `is_stale`, `idle_days`, `days_in_status`, `completed_late`; metrics with `needs_activity` (P02), or `completed_count` with a `completed_date` window; window `on` ∈ {completed_date, last_activity}; sort by ∈ {idle_days, days_in_status, completed_at} | `Enrichment(kind="activity", reasons=[…], max_tasks=settings.tasks_max_enrich)` | candidates are chosen in P07 after the non-enrichment filters |

**Drafts on aggregates:** R3 counts come from the board, so they include drafts if the board does. This is a **documented exception to D-25**. If drafts turn out to matter, set `TASKS_USE_AGGREGATES=false` (P12 decides).

## `plan_preview` format

Example:

```
Q0 R5 rows · site_tagging=none · enrich=activity[is_stale] max 150
  POST board/cards {"excludeStatuses":["COMPLETED"],"siteIds":["6830…"]}  [base]
  client: is_draft, is_stale
```

Long ids are shortened to their first 4 characters plus `…`. The preview is used for audit and `TASKS_ANALYZER_DEBUG`.

## Tests

| Test | Assertion |
|---|---|
| `test_push_single_status` | `status in [ON_HOLD]` → `status = ON_HOLD` |
| `test_push_open_category` | `status_category in [open]` → `excludeStatuses = ["COMPLETED"]` |
| `test_push_in_review_category` | → `excludeStatuses` = STORED − in_review statuses (sorted) |
| `test_push_overdue_with_status` | `is_overdue` + `status NOT_STARTED` → `status = OVER_DUE`; `status` is residual |
| `test_push_multi_site` | 2 site ids → `siteIds` has both |
| `test_push_multi_assignee` | 2 ids → `assignee_ids` has 2, no `assigneeEmployeeId` |
| `test_push_scope_sites_intersection` | supervisor scope [a, b, c] + site filter [b] → `siteIds = [b]` |
| `test_push_scope_own` | USER → `assigneeEmployeeId = user_id` |
| `test_push_completed_only` | metric `completed_count` + window `completed_date` → `status = COMPLETED` |
| `test_strategy_detail` | detail → R1, 1 details call |
| `test_strategy_subtasks_with_target` | subtask + target → R2, 1 details call |
| `test_strategy_r3a` | FS10 canonical (`overdue_count`, defaults `open_only` + `drafts_excluded`) → R3a (case b), 1 `counts_status` call with `excludeStatuses=["COMPLETED"]` |
| `test_strategy_r3a_completion` | FS03 canonical (`completion_rate` at a site) → R3a (case a), `siteIds` pushed |
| `test_strategy_r3b_site` | breakdown `[site]`, `[task_count, overdue_count]` → R3b, 2 calls (`base`, `overdue`) |
| `test_strategy_status_breakdown_is_r5` | group_by status → R5 (D-9) |
| `test_strategy_window_is_r5` | any window → R5 |
| `test_strategy_enrichment` | `is_stale` → R5 with `Enrichment(activity, ["is_stale"])` |
| `test_strategy_assignment_type` | group_by `assignment_type` → R5 with `task_list` and `list_endpoint` |
| `test_strategy_aggregates_off` | `tasks_use_aggregates=False` → never R3 |
| `test_plan_snapshots_phase_a` | for every Phase A few-shot (FS01–FS17), canonicalize, resolve with a stub directory (fixed ids), plan, and compare `plan_preview` to `snapshots/plans_phase_a.json`. When the snapshot is missing and `UPDATE_SNAPSHOTS=1`, write it, then **review it by hand** against this table |

## Done checklist

- [ ] Planner is pure: no client import and no I/O.
- [ ] Every pushdown row and strategy row has a test.
- [ ] The snapshot file is committed together with the code (after review).
- [ ] Status line set to ✅ and the PLAN.md index updated.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P05_planner.md`. Implement the pushdown and strategy tables exactly, plus `plan_preview`. The planner must be pure (no I/O). Generate the snapshot with `UPDATE_SNAPSHOTS=1`, then check every snapshot line against the tables and list anything surprising for me. Run `python -m pytest tests -q`, paste the summary and update the status line. Don't commit.
