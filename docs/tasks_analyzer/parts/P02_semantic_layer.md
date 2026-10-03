# P02: Semantic layer (vocabulary, definitions, time windows, roles)

**Phase A, part 2 of 9.**
**Status:** ✅ done (2026-10-03).

## Goal

One place that defines **what every word means**: the catalog (fields, metrics, dimensions, statuses, priorities, time presets, with EN/AR synonyms), status groups, exact formulas (overdue, stale, progress, …), time-window resolution, and role scope.

- P03 renders this into the LLM prompt.
- P04, P05 and P07 use it to execute.
- Pure Python, no I/O.

## Prerequisites

- **P01 done:** the tests use `tests/helpers/fixtures.py` and `app/integrations/taskmgmt/dates.py`.
- Decisions: D-6, D-7, D-8, D-9, D-10, D-16, D-17, D-18, D-19, D-20, D-24, D-25.

## Files

**Create:**
```
app/modules/tasks_analyzer/clock.py
app/modules/tasks_analyzer/semantic/__init__.py
app/modules/tasks_analyzer/semantic/statuses.py
app/modules/tasks_analyzer/semantic/catalog.py
app/modules/tasks_analyzer/semantic/definitions.py
app/modules/tasks_analyzer/semantic/time_windows.py
app/modules/tasks_analyzer/semantic/roles.py
tests/tasks_analyzer/__init__.py           (empty)
tests/tasks_analyzer/test_statuses.py
tests/tasks_analyzer/test_catalog.py
tests/tasks_analyzer/test_definitions.py
tests/tasks_analyzer/test_time_windows.py
tests/tasks_analyzer/test_roles.py
```

**Modify:** `app/core/config.py` (settings below).

**Don't touch:** the existing `tasks_analyzer/*.py` files (they're replaced in P09).

## Settings

```python
tasks_week_start: str = Field(default="sunday", alias="TASKS_WEEK_START")          # sunday|monday|saturday
tasks_due_soon_hours: int = Field(default=48, alias="TASKS_DUE_SOON_HOURS")
# exists already: tasks_stale_default_days: int = 14 (TASKS_STALE_DEFAULT_DAYS)
```

## Contracts

### `clock.py`

```python
class Clock(Protocol):
    def now(self) -> datetime: ...                 # aware UTC
class SystemClock:
    def now(self) -> datetime: return datetime.now(timezone.utc)
class FixedClock:
    def __init__(self, at: datetime) -> None: ... # `at` must be aware
    def now(self) -> datetime: ...
# Test default instant used across the suite (fixture capture time):
FIXTURE_NOW = datetime(2026, 10, 3, 5, 0, 0, tzinfo=timezone.utc)   # = 08:00 Africa/Cairo (UTC+3, DST)
```

### `statuses.py`

```python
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

def statuses_for_category(category: str) -> frozenset[str]: ...   # "open" → OPEN_STATUSES
def is_open(status: str) -> bool: ...
```

### `catalog.py` (the vocabulary)

```python
FieldType = Literal["enum", "entity", "text", "bool", "number"]
Subject = Literal["task", "subtask", "both"]
Source = Literal["api", "derived", "enriched"]

OPS_BY_TYPE: dict[str, tuple[str, ...]] = {
    "enum": ("in", "not_in"), "entity": ("in",), "text": ("contains",),
    "bool": ("is_true", "is_false"), "number": ("gt", "gte", "lt", "lte", "between", "eq"),
}

@dataclass(frozen=True)
class FieldSpec:
    name: str; type: FieldType; subject: Subject; source: Source
    description: str; synonyms_en: tuple[str, ...] = (); synonyms_ar: tuple[str, ...] = ()
    values: tuple[str, ...] = ()          # enums only
    allows_me: bool = False               # "@me" allowed (assignee, lead)
    @property
    def ops(self) -> tuple[str, ...]: return OPS_BY_TYPE[self.type]

@dataclass(frozen=True)
class MetricSpec:
    name: str; unit: Literal["count", "pct", "days"]; subject: Subject; description: str
    needs_activity: bool = False          # requires activity-log enrichment (P06)
    synonyms_en: tuple[str, ...] = (); synonyms_ar: tuple[str, ...] = ()

@dataclass(frozen=True)
class DimensionSpec:
    name: str; subject: Subject; description: str
    synonyms_en: tuple[str, ...] = (); synonyms_ar: tuple[str, ...] = ()

@dataclass(frozen=True)
class ValueSpec:          # one enum value with display labels and synonyms
    value: str; label_en: str; label_ar: str
    synonyms_en: tuple[str, ...] = (); synonyms_ar: tuple[str, ...] = ()

FIELDS: dict[str, FieldSpec]
METRICS: dict[str, MetricSpec]
DIMENSIONS: dict[str, DimensionSpec]
STATUS_VALUES: dict[str, ValueSpec]; CATEGORY_LABELS: dict[str, ValueSpec]
PRIORITY_VALUES: dict[str, ValueSpec]; SUBTASK_STATUS_VALUES: dict[str, ValueSpec]
ASSIGNMENT_TYPE_VALUES: dict[str, ValueSpec]
TIME_PRESETS: dict[str, ValueSpec]     # value = preset name
TIME_ANCHORS: dict[str, ValueSpec]     # value = anchor name
LIST_SORT_FIELDS: tuple[str, ...] = ("due_at", "start_at", "days_overdue", "due_in_days", "idle_days",
                                     "days_in_status", "progress_pct", "priority", "title", "completed_at")

def label(kind: Literal["status", "category", "priority", "subtask_status", "assignment_type"], value: str, lang: str) -> str
def lookup_enum_synonym(kind: str, text: str) -> str | None
    """Case/space-insensitive: an exact code, an EN synonym or an AR synonym → code; else None.
    Used by P03 to repair near-miss values ('in progress' → IN_PROGRESS)."""
```

#### FIELDS (exact content)

| name | type | subject | source | values / notes | description (prompt text) | synonyms EN | synonyms AR |
|---|---|---|---|---|---|---|---|
| `status` | enum | task | api | `STORED_STATUSES` | Exact task status. | status, state | حالة |
| `status_category` | enum | task | derived | `CATEGORY_VALUES` | Status group; `open` = every status except COMPLETED. | open, remaining, outstanding, unfinished, not done, pending (alone), in review | مفتوحة، متبقية، غير منتهية، لم تكتمل، قيد المراجعة |
| `priority` | enum | task | api | `PRIORITIES` | Task priority. | priority, urgent, critical, high, important, medium, normal, low | أولوية، عاجلة، طارئة، عالية، مهمة، متوسطة، منخفضة |
| `site` | entity | task | api | name as typed | Work site / location / branch. | site, location, branch, at <name>, in <name> | موقع، فرع، في <اسم> |
| `assignee` | entity | both | api | name as typed or `@me`; `allows_me` | Employee assigned to the task (or subtask). | assigned to, <name>'s tasks, for <name>, mine | مسندة إلى، مهام <اسم>، الخاصة بـ |
| `lead` | entity | task | api | name or `@me`; `allows_me` | Lead of a team task. | lead, led by, I lead | قائد، يقودها، مسؤول الفريق |
| `title` | text | both | api | words from the title | Words that appear in the task title. | called, titled, named, about | بعنوان، اسمها، عن |
| `assignment_type` | enum | task | api | `ASSIGNMENT_TYPES` | Individual or team task. | individual, single, team, group | فردية، جماعية، فريق |
| `is_overdue` | bool | both | api / derived | tasks: the API flag; subtasks: due < now and status ≠ DONE | Past due and not finished. | overdue, late, past due, behind, missed deadline | متأخرة، فات موعدها، متجاوزة الموعد |
| `is_due_soon` | bool | task | derived | open and due within `TASKS_DUE_SOON_HOURS` | Due soon (next 48 hours by default). | due soon, about to be due, at risk, coming up | قرب موعدها، على وشك الاستحقاق |
| `is_late_start` | bool | task | derived | NOT_STARTED and start < now | Not started although its start time has passed. | should have started, late start, not started yet | لم تبدأ رغم حلول موعدها |
| `is_stale` | bool | task | enriched | D-7 | Open with no human activity, or no status change, for N days (default 14). | stale, no updates, no activity, untouched, stuck, idle | راكدة، بدون تحديث، بدون نشاط، متوقفة منذ مدة |
| `is_draft` | bool | task | api | draftFlag | Saved as a draft (excluded unless asked, D-25). | draft | مسودة |
| `has_subtasks` | bool | task | api | subtaskTotalCount > 0 | Has at least one subtask. | with subtasks | لها مهام فرعية |
| `completed_late` | bool | task | enriched | completed_at > due_at | Completed after its due time. | completed late, finished late, done late | اكتملت متأخرة، خلصت بعد موعدها |
| `days_overdue` | number | both | derived | calendar days | Days past the due date. | days late, overdue by, more than N days late | متأخرة بأكثر من … أيام |
| `due_in_days` | number | task | derived | calendar days (negative = past) | Days until the due date. | due in N days, due within | تستحق خلال … أيام |
| `idle_days` | number | task | enriched | calendar days | Days since the last human activity. | not updated for N days, idle for | بدون تحديث منذ … أيام |
| `days_in_status` | number | task | enriched | calendar days | Days in the current status. | for N days, stuck for, on hold for | منذ … أيام في نفس الحالة |
| `progress_pct` | number | task | derived | D-18 | Progress percentage (subtasks, else checklist). | % done, progress, half done, almost done | نسبة الإنجاز، نصف منجزة |
| `subtask_status` | enum | subtask | api | `SUBTASK_STATUSES` | Status of a subtask. | subtask status, subtask done/open | حالة المهمة الفرعية |

#### METRICS (exact content)

| name | unit | subject | needs_activity | description | synonyms EN | synonyms AR |
|---|---|---|---|---|---|---|
| `task_count` | count | both | no | Number of tasks (or subtasks). | how many, number of, count | كم، عدد |
| `share_pct` | pct | both | no | Each group's share of the total. | share, percentage of, distribution | نسبة، توزيع |
| `open_count` | count | task | no | Tasks not completed. | open, remaining | المفتوحة، المتبقية |
| `completion_rate` | pct | task | no | Completed ÷ all tasks × 100. | completion rate, % completed, % done | نسبة الإنجاز، نسبة الإكمال |
| `overdue_count` | count | both | no | Overdue tasks. | how many overdue/late | عدد المتأخرة |
| `overdue_rate` | pct | task | no | Overdue ÷ open × 100. | share overdue, % late | نسبة المتأخرة |
| `avg_days_overdue` | days | task | no | Average days overdue (overdue tasks). | how late on average | متوسط أيام التأخير |
| `max_days_overdue` | days | task | no | Longest delay. | most late, oldest overdue | أطول تأخير |
| `avg_progress_pct` | pct | task | no | Average progress % (tasks with known progress). | average progress, overall progress | متوسط نسبة الإنجاز |
| `subtask_completion_rate` | pct | task | no | Done subtasks ÷ all subtasks × 100 (from card counts). | subtasks done % | نسبة إنجاز المهام الفرعية |
| `due_soon_count` | count | task | no | Open tasks due soon. | due soon | التي قرب موعدها |
| `late_start_count` | count | task | no | Not-started tasks past their start. | late starts | التي لم تبدأ في موعدها |
| `stale_count` | count | task | **yes** | Stale tasks. | stale, no updates | الراكدة |
| `avg_idle_days` | days | task | **yes** | Average days since last activity. | | متوسط أيام عدم التحديث |
| `max_idle_days` | days | task | **yes** | Longest time without activity. | | أطول مدة بدون تحديث |
| `avg_days_in_status` | days | task | **yes** | Average days in the current status. | | متوسط المدة في الحالة الحالية |
| `completed_count` | count | task | yes, only with a `completed_date` window | Completed tasks (in the period, if given). | completed, finished, done | المكتملة، اللي خلصت |
| `completed_late_count` | count | task | **yes** | Completed after the due time. | completed late | اكتملت متأخرة |
| `on_time_rate` | pct | task | **yes** | (completed − late) ÷ completed × 100. | on-time rate | نسبة الإنجاز في الموعد |

#### DIMENSIONS

| name | subject | description | synonyms EN | synonyms AR |
|---|---|---|---|---|
| `status` | task | Exact status (D-9). | by status, per status | حسب الحالة |
| `status_category` | task | Status group. | by stage, by group | حسب المرحلة |
| `priority` | task | Priority. | by priority | حسب الأولوية |
| `site` | task | Site. | by site, per site, which site | حسب الموقع، أي موقع |
| `assignee` | both | Employee; multi-assignee tasks count under each assignee. | by employee, per person, who | حسب الموظف، مين |
| `assignment_type` | task | Individual vs team. | team vs individual | فردية مقابل جماعية |
| `overdue_bucket` | task | Delay bands: `0-1d`, `2-3d`, `4-7d`, `>7d`. | by how late | حسب مدة التأخير |
| `due_date` | task | Due day (local `YYYY-MM-DD`). | by due date, per day | حسب تاريخ الاستحقاق |
| `subtask_status` | subtask | Subtask status. | | حسب حالة المهمة الفرعية |
| `parent_task` | subtask | The task a subtask belongs to. | per task | حسب المهمة |

#### Value labels and synonyms

| kind | value | label EN | label AR | synonyms EN | synonyms AR |
|---|---|---|---|---|---|
| status | NOT_STARTED | Not started | لم تبدأ | not started, to do, todo, new, not begun | لم تبدأ، جديدة، لم يبدأ العمل |
| status | IN_PROGRESS | In progress | قيد التنفيذ | in progress, ongoing, working on, started, active | قيد التنفيذ، جارية، شغالة |
| status | ON_HOLD | On hold | معلقة | on hold, paused, blocked, suspended | معلقة، متوقفة، موقوفة |
| status | AWAITING_CLIENT_RESPONSE | Awaiting client response | بانتظار رد العميل | waiting for client, awaiting client, client confirmation | بانتظار العميل، بانتظار رد العميل |
| status | DONE_PENDING | Done, pending close | منجزة بانتظار الإغلاق | done pending, finished pending | منجزة بانتظار الإغلاق |
| status | PENDING_VERIFICATION | Pending verification | بانتظار التحقق | pending verification, being verified, proof review | بانتظار التحقق، قيد التحقق |
| status | PENDING_APPROVAL | Pending approval | بانتظار الموافقة | pending approval, awaiting approval, waiting for approval | بانتظار الموافقة، بانتظار الاعتماد |
| status | COMPLETED | Completed | مكتملة | completed, done, finished, closed | مكتملة، منتهية، خلصت، تمت |
| category | not_started / active / paused / waiting_client / in_review / done / open | Not started / Active / Paused / Waiting for client / In review / Done / Open | لم تبدأ / جارية / معلقة / بانتظار العميل / قيد المراجعة / مكتملة / مفتوحة | | |
| priority | URGENT / HIGH / MEDIUM / LOW | Urgent / High / Medium / Low | عاجلة / عالية / متوسطة / منخفضة | urgent, critical, asap / high, important / medium, normal / low | عاجل، طارئ / عالية، مهمة / متوسطة، عادية / منخفضة |
| subtask_status | NOT_STARTED / IN_PROGRESS / ON_HOLD / DONE | Not started / In progress / On hold / Done | لم تبدأ / قيد التنفيذ / معلقة / منجزة | | |
| assignment_type | INDIVIDUAL / TEAM | Individual / Team | فردية / جماعية | individual, single / team, group | فردية / جماعية، فريق |

#### TIME_PRESETS and TIME_ANCHORS

| preset | meaning (prompt text) | AR synonyms |
|---|---|---|
| `today` / `yesterday` / `tomorrow` | that calendar day | اليوم / أمس، امبارح / غدًا، بكرة |
| `this_week` / `last_week` / `next_week` | calendar week, **starting Sunday** (D-16) | هذا الأسبوع، الأسبوع ده / الأسبوع الماضي، اللي فات / الأسبوع القادم، الجاي |
| `this_month` / `last_month` / `next_month` | calendar month | هذا الشهر / الشهر الماضي / الشهر القادم |
| `last_n_days` (needs `n_days`) | the last N×24 h until now | آخر N أيام |
| `next_n_days` (needs `n_days`) | from now for the next N×24 h | خلال الـ N أيام القادمة |
| `before_today` | anything before today | قبل اليوم |
| `custom` (needs `from_date` and/or `to_date`) | explicit dates, inclusive | من … إلى … |

| anchor | meaning | when to use (EN / AR cues) |
|---|---|---|
| `scheduled` | the task's start→due span overlaps the period (D-17) | default for "today's tasks", "this week's tasks" / مهام اليوم، مهام الأسبوع |
| `due_date` | due date in the period | due, deadline / تستحق، موعد التسليم |
| `start_date` | start date in the period | start, starting / تبدأ |
| `completed_date` | completion time in the period | completed, finished, closed / اكتملت، خلصت |
| `last_activity` | last human activity in the period | updated, touched / آخر تحديث |

### `definitions.py` (exact formulas; all pure)

```python
@dataclass(frozen=True)
class Thresholds:
    stale_after_days: int = 14                       # settings.tasks_stale_default_days
    due_soon_hours: int = 48                         # settings.tasks_due_soon_hours
OVERDUE_BUCKETS: tuple[tuple[int, int | None, str], ...] = ((0, 1, "0-1d"), (2, 3, "2-3d"), (4, 7, "4-7d"), (8, None, ">7d"))

# D-20: human actions only
COUNTED_ACTIVITY: frozenset[str] = frozenset({
    "STATUS_CHANGED", "TASK_UPDATED", "LEAD_CHANGED", "ASSIGNEE_CHANGED", "SUBTASK_ADDED",
    "SUBTASK_STATUS_CHANGED", "CHECKLIST_ITEM_CHECKED", "PHOTO_UPLOADED", "PHOTO_DELETED",
    "DOCUMENT_UPLOADED", "CHECKPOINT_CONFIRMED", "NOTE_TO_EMPLOYEE", "INTERNAL_NOTE", "COMMENT_ADDED",
    "APPROVED", "REJECTED", "COMPLETED_BY_OVERRIDE", "CLIENT_PROOF_APPROVED", "CLIENT_PROOF_REJECTED"})
COMPLETION_ACTIONS: frozenset[str] = frozenset({"APPROVED", "COMPLETED_BY_OVERRIDE"})

@dataclass(frozen=True)
class ActivityEvent:           # what P06 gives P07 (already parsed to UTC)
    action_type: str; at: datetime; payload: Mapping[str, Any]

def day_diff(later: datetime, earlier: datetime, tz: ZoneInfo) -> int:
    """Calendar-day difference in the user's TZ: (later_local.date() - earlier_local.date()).days."""
def days_overdue(due_at: datetime | None, now: datetime, tz: ZoneInfo) -> int | None:     # max(0, day_diff(now, due_at)); None if due_at is None
def due_in_days(due_at: datetime | None, now: datetime, tz: ZoneInfo) -> int | None:      # day_diff(due_at, now); negative if past
def is_due_soon(status: str, due_at: datetime | None, now: datetime, hours: int) -> bool:  # open and now <= due_at <= now + hours
def is_late_start(status: str, start_at: datetime | None, now: datetime) -> bool:           # status == NOT_STARTED and start_at < now
def progress_pct(subtasks_done: int, subtasks_total: int, checklist_done: int, checklist_total: int, status: str) -> float | None:
    """D-18: subtasks if total>0; else checklist if total>0; else 100.0 if COMPLETED; else None. Rounded to 1 decimal."""
def last_activity_at(events: Sequence[ActivityEvent], fallback: datetime | None) -> datetime | None:
    """Max `at` over events whose action_type is in COUNTED_ACTIVITY; else `fallback`
    (the TASK_CREATED time if present, else start_at)."""
def status_since(events: Sequence[ActivityEvent], fallback: datetime | None) -> datetime | None:
    """`at` of the LAST STATUS_CHANGED event; else `fallback` (TASK_CREATED time, else start_at)."""
def completed_at(events: Sequence[ActivityEvent], approved_at: datetime | None) -> datetime | None:
    """Latest event in COMPLETION_ACTIONS, or a STATUS_CHANGED with payload.to == 'COMPLETED'; else approved_at."""
def stale_state(is_open: bool, idle_days: int | None, days_in_status: int | None, threshold: int) -> tuple[bool, str | None]:
    """D-7: (False, None) if not open. Reasons: 'no_activity' (idle ≥ threshold), 'stuck_in_status'
    (days_in_status ≥ threshold), 'both'. Unknown values (None) never count as stale."""
def overdue_bucket(days: int | None) -> str | None
```

### `time_windows.py`

```python
Anchor = Literal["scheduled", "due_date", "start_date", "completed_date", "last_activity"]
WEEKDAY_INDEX = {"monday": 0, "tuesday": 1, "wednesday": 2, "thursday": 3, "friday": 4, "saturday": 5, "sunday": 6}

@dataclass(frozen=True)
class Period:
    start: datetime | None        # aware UTC, inclusive; None = open
    end: datetime | None          # aware UTC, exclusive; None = open
    preset: str
    label_en: str                 # e.g. "this week (Sun 27 Sep – Sat 3 Oct)"
    label_ar: str

def resolve_period(preset: str, *, now: datetime, tz: ZoneInfo, week_start: str = "sunday",
                   n_days: int | None = None, from_date: str | None = None, to_date: str | None = None) -> Period
def in_period(value: datetime | None, period: Period) -> bool                               # start <= value < end; None → False
def overlaps(start_at: datetime | None, due_at: datetime | None, period: Period) -> bool:
    """scheduled anchor (D-17): start_at < period.end and due_at >= period.start.
    A missing start uses due_at; a missing due uses start_at; both missing → False."""
```

**Semantics:** "local" means `now.astimezone(tz)`.
- `today`: [local midnight, +1 day). `yesterday` / `tomorrow`: shifted by ±1 day.
- `this_week`: the most recent `week_start` day at local midnight, + 7 days. `last_week` / `next_week`: ∓ 7 days.
- `this_month` / `last_month` / `next_month`: calendar months.
- `last_n_days`: [now − n·24 h, now). `next_n_days`: [now, now + n·24 h). Both raise `ValueError` if `n_days` is missing or < 1.
- `before_today`: (None, local midnight).
- `custom`: `from_date` → local midnight of that date; `to_date` → local midnight of the next day (inclusive end). Either may be missing (open side). Both missing → `ValueError`.

### `roles.py`

```python
CanonicalRole = Literal["SUPER_ADMIN", "EMPLOYER", "HEAD_OF_OPERATION", "SITE_SUPERVISOR", "USER",
                        "ACCOUNTANT", "HR_ADMIN", "UNKNOWN"]
ScopeKind = Literal["all", "sites", "own", "none"]

ROLE_ALIASES: dict[str, str] = {
    "SUPER_ADMIN": "SUPER_ADMIN", "EMPLOYER": "EMPLOYER",
    "HEAD_OF_OPERATION": "HEAD_OF_OPERATION", "HEAD_OF_OPERATIONS": "HEAD_OF_OPERATION",
    "SITE_SUPERVISOR": "SITE_SUPERVISOR", "USER": "USER", "EMPLOYEE": "USER",
    "ACCOUNTANT": "ACCOUNTANT", "HR_ADMIN": "HR_ADMIN", "HR_SUPERVISOR": "HR_ADMIN", "HR": "HR_ADMIN",
}   # legacy lowercase 'employer'/'hr'/'accountant' normalize into these; 'product_manager' → UNKNOWN

@dataclass(frozen=True)
class RoleScope:
    role: CanonicalRole
    scope: ScopeKind
    user_is_assignee: bool        # False only for EMPLOYER (D-5: user_id is the employer)

SCOPE_TABLE: dict[str, RoleScope] = {
    "SUPER_ADMIN": RoleScope("SUPER_ADMIN", "all", True),
    "EMPLOYER": RoleScope("EMPLOYER", "all", False),
    "HEAD_OF_OPERATION": RoleScope("HEAD_OF_OPERATION", "all", True),
    "SITE_SUPERVISOR": RoleScope("SITE_SUPERVISOR", "sites", True),
    "USER": RoleScope("USER", "own", True),
    "ACCOUNTANT": RoleScope("ACCOUNTANT", "none", True),
    "HR_ADMIN": RoleScope("HR_ADMIN", "none", True),
    "UNKNOWN": RoleScope("UNKNOWN", "none", True),
}

def normalize_role(raw: str | None) -> CanonicalRole:    # strip, upper, '-'/' ' → '_', then ROLE_ALIASES; else UNKNOWN
def scope_for(raw_role: str | None) -> RoleScope
def scope_sentence(scope: RoleScope, lang: str) -> str:
    """For the P03 prompt context, e.g. EN 'The user can see all tasks of the employer.' /
    'The user can see only tasks at their own sites.' / 'The user can see only tasks assigned to them.' /
    'The user has no access to task analytics.' (+ AR versions)."""
```

## Behavior rules

1. The catalog is the **only** place where names, synonyms and descriptions live. Other parts import it; nothing is copy-pasted.
2. Every `FIELDS[...].values` entry for an enum equals the matching tuple in `statuses.py`.
3. All formulas take `now` and `tz` as parameters: no `datetime.now()` outside `clock.py`.
4. Day counts are calendar-day differences in the user's TZ (G8). Never use floor or ceil on hours.
5. Unknown inputs (None dates, empty lists) give None or False, never exceptions (except the documented `ValueError` cases in `resolve_period`).

## Tests (`FIXTURE_NOW`, tz `Africa/Cairo`)

| Test | Assertion |
|---|---|
| `test_every_enum_status_mapped` | load the `lookups_enums` fixture: every `taskStatus` except `OVER_DUE` is in `CATEGORY_OF`; `OVER_DUE == OVERDUE_OVERLAY`; `subtaskStatus == SUBTASK_STATUSES`; `taskPriority == PRIORITIES` |
| `test_row_fixture_statuses_covered` | every status in `tasks_list_p0..p2_s100` rows is in `STORED_STATUSES` |
| `test_open_excludes_only_completed` | `OPEN_STATUSES == set(STORED) - {"COMPLETED"}`; `statuses_for_category("open")` equals it |
| `test_catalog_ops_and_values` | every field's ops come from `OPS_BY_TYPE`; enum fields have non-empty values; `allows_me` only on assignee and lead |
| `test_catalog_has_arabic_synonyms` | every status, priority, preset and anchor has a non-empty `label_ar` |
| `test_lookup_enum_synonym` | `"in progress"→IN_PROGRESS`, `"معلقة"→ON_HOLD`, `"urgent"→URGENT`, `"x"→None` |
| `test_day_diff_calendar` | due 2026-10-02 23:30 local, now 2026-10-03 00:10 local → 1 |
| `test_days_overdue_due_in_days` | due 3 days ago → `days_overdue 3`, `due_in_days -3`; no due → None |
| `test_is_due_soon` | open, due in 47 h → True; 49 h → False; COMPLETED → False |
| `test_is_late_start` | NOT_STARTED, start 1 h ago → True; IN_PROGRESS → False |
| `test_progress_pct` | (1,2,·,·) → 50.0; (0,0,3,4) → 75.0; (0,0,0,0,COMPLETED) → 100.0; (0,0,0,0,IN_PROGRESS) → None |
| `test_last_activity_ignores_system_events` | events: COMMENT_ADDED (10 d ago), CLIENT_PIN_SENT (1 d ago) → 10 d ago |
| `test_status_since_and_completed_at` | uses the payloads of `activity_log_1` and `details_5` parsed with `dates.py` (P01) |
| `test_stale_state` | idle 15 / status 3 → (True, no_activity); idle 3 / status 20 → (True, stuck_in_status); both → both; closed → (False, None) |
| `test_overdue_bucket` | 0→0-1d, 1→0-1d, 3→2-3d, 7→4-7d, 8→>7d, None→None |
| `test_resolve_period_week_sunday` | now = Sat 2026-10-03 08:00 Cairo → `this_week` = Sun 27 Sep 00:00 … Sun 4 Oct 00:00 local |
| `test_resolve_period_month_and_custom` | `this_month` = 1 Oct … 1 Nov; custom 2026-09-01 … 2026-09-30 ends 1 Oct 00:00 local |
| `test_resolve_period_n_days` | `next_n_days(2)` = [now, now + 48 h); a missing `n_days` raises `ValueError` |
| `test_overlaps_scheduled` | a task Thu→Mon overlaps `this_week`; a task that ended last week doesn't; missing start uses due |
| `test_normalize_role` | `"employer"→EMPLOYER`, `"Head-Of-Operations"→HEAD_OF_OPERATION`, `"employee"→USER`, `"hr"→HR_ADMIN`, `"product_manager"→UNKNOWN`, `None→UNKNOWN` |
| `test_scope_table` | EMPLOYER → (all, user_is_assignee False); SITE_SUPERVISOR → sites; USER → own; HR_ADMIN → none |

## Done checklist

- [x] All files exist; `python -m pytest tests/tasks_analyzer -q` passes.
- [x] The catalog tables above are implemented verbatim (names, values, synonyms, labels).
- [x] No `datetime.now()` outside `clock.py`.
- [x] Status line set to ✅ and the PLAN.md index updated.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P02_semantic_layer.md`. Implement P02 exactly: the catalog content verbatim, the formulas and the tests. It's pure Python with no I/O except reading fixtures in tests. Stop and ask if something is ambiguous. Run `python -m pytest tests -q`, paste the summary and update the status line. Don't commit.
