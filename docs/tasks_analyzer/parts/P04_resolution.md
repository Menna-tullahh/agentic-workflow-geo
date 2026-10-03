# P04: Resolution (canonical request → executable `ResolvedRequest`)

**Phase A, part 4 of 9.**
**Status:** ✅ done (2026-10-03).

## Goal

Make a `CanonicalRequest` executable:
- relative dates become absolute periods;
- site, employee and task **names** become **IDs**;
- the role's scope is applied (D-13, D-19);
- defaults that need settings are filled in.

If anything is ambiguous, missing or not allowed, return a **clarification** or **limitation** message instead. That text is final in Phase A; P10 adds the "reply with a number" fast path.

## Prerequisites

- P01, P02 and P03 done.
- Fixtures: `by_site_all`, `by_employee_all`, `by_employee_all_p1`, `lookup_site_employees`, `cards_search`, `cards_employee`.
- Decisions: D-4, D-5, D-10, D-11, D-13, D-16, D-17, D-19.

## Files

**Create:**
```
app/modules/tasks_analyzer/models/resolved.py
app/modules/tasks_analyzer/resolution/__init__.py
app/modules/tasks_analyzer/resolution/text_match.py
app/modules/tasks_analyzer/resolution/directory.py
app/modules/tasks_analyzer/resolution/messages.py
app/modules/tasks_analyzer/resolution/resolver.py
tests/tasks_analyzer/test_text_match.py
tests/tasks_analyzer/test_directory.py
tests/tasks_analyzer/test_resolver.py
```

**Modify:** `app/core/config.py` (settings), `app/core/i18n.py` (keys below).

## Settings

```python
tasks_entity_match_min_score: float = Field(default=0.72, alias="TASKS_ENTITY_MATCH_MIN_SCORE")   # same default as best_name_match
tasks_max_site_calls: int = Field(default=30, alias="TASKS_MAX_SITE_CALLS")                       # also used by P06
```

## Contracts

### `models/resolved.py`

```python
class EntityRef(BaseModel):
    kind: Literal["site", "employee", "task"]
    id: str
    name: str
    count: int | None = None          # task count (sites/employees from the board aggregates)

class Caveat(BaseModel):              # shared by P04–P08
    code: str                         # e.g. "site_name_duplicated", "rows_incomplete"
    params: dict[str, Any] = {}

class ResolvedFilter(BaseModel):
    field: str; op: str
    values: list[str]                 # IDs for site/assignee/lead; codes for enums; numbers as strings; text for title
    labels: list[str]                 # display text, same order as values (names / localized labels / numbers)
    origin: Literal["llm", "default"]

class ResolvedWindow(BaseModel):
    on: str; preset: str
    start: datetime | None; end: datetime | None        # aware UTC; end exclusive
    label_en: str; label_ar: str

class ResolvedQuery(BaseModel):
    index: int; section: str | None; topic: str
    shape: Literal["metric", "breakdown", "list", "detail"]; subject: Literal["task", "subtask"]
    metrics: list[str]; filters: list[ResolvedFilter]; window: ResolvedWindow | None
    group_by: list[str]; sort: Sort | None; limit: int | None; yes_no: bool
    target_task: EntityRef | None     # resolved task (detail, or the subtask parent)
    stale_after_days: int             # default filled from settings
    defaults_applied: list[str]
    caveats: list[Caveat]             # e.g. site_name_duplicated

class Scope(BaseModel):
    role: str                         # canonical role (P02)
    kind: Literal["all", "sites", "own"]
    user_id: str; employer_id: str
    site_ids: list[str] | None        # kind == "sites": the site IDs the server returns for this token
    assignee_id: str | None           # kind == "own": = user_id

class ResolvedRequest(BaseModel):
    language: Literal["en", "ar"]; timezone: str; now: datetime
    scope: Scope
    summary_topic: str | None
    queries: list[ResolvedQuery]
    entities: list[EntityRef]         # every entity resolved in this request (answer + P10 memory)

class ResolutionOutcome(BaseModel):
    status: Literal["ok", "clarify", "limitation"]
    request: ResolvedRequest | None              # status == "ok"
    message_key: str | None                      # i18n key (clarify / limitation)
    message_params: dict[str, str] = {}
    field: str | None = None                     # the slot that needs clarification (site / assignee / lead / task)
    options: list[EntityRef] = []                # clarification choices (max 5)
```

### `resolution/text_match.py`

```python
def normalize_name(s: str) -> str:
    """casefold; remove Arabic diacritics (U+064B–U+065F, U+0670) and tatweel (U+0640);
    أ إ آ ٱ → ا ; ى → ي ; ة → ه ; ؤ → و ; ئ → ي ; punctuation → space; collapse spaces; strip."""
def name_tokens(s: str) -> list[str]

@dataclass(frozen=True)
class Candidate:
    ref: EntityRef; score: float; reason: Literal["exact", "prefix", "tokens", "token_prefix", "fuzzy"]

def rank(query: str, items: Sequence[EntityRef]) -> list[Candidate]:
    """Score each item (highest first, stable):
       exact normalized equality                                  → 1.00 "exact"
       query tokens are a leading prefix of the name tokens       → 0.95 "prefix"   ("lara" → "Lara Mohamed")
       every query token is a whole token of the name             → 0.90 "tokens"   ("mohamed" → "Lara Mohamed")
       every query token is a prefix of some name token           → 0.85 "token_prefix"
       otherwise difflib.SequenceMatcher(None, q, name).ratio()   → "fuzzy"   (same algorithm as shift/matching.py)"""

@dataclass(frozen=True)
class MatchResult:
    status: Literal["match", "duplicates", "ambiguous", "none"]
    chosen: list[EntityRef]           # match → 1; duplicates → all refs with the same normalized name
    options: list[EntityRef]          # ambiguous → choices; none → suggestions (score ≥ 0.5, max 3)

def pick(query: str, items: Sequence[EntityRef], *, min_score: float, margin: float = 0.05, max_options: int = 5) -> MatchResult:
    """1. ≥ 2 exact matches → 'duplicates' (all of them).
       2. exactly 1 exact → 'match'.
       3. candidates with score ≥ min_score: none → 'none' (with suggestions);
          if the top two are within `margin` (≤) → 'ambiguous' (everything within margin of the top, max 5).
          If all of those share one normalized name → 'duplicates' instead;
          otherwise → 'match' (top).
       Items with the same id are collapsed (an employee can appear under two names)."""
```

### `resolution/directory.py`

```python
class EntityDirectory:
    """Per-request, lazy, memoized lookups. Each underlying client call happens at most once."""
    def __init__(self, client: TaskMgmtClient, *, max_site_calls: int) -> None: ...
    def sites(self) -> list[EntityRef]:              # counts_by_site(TaskFilter()) → kind "site", count
    def employees(self) -> list[EntityRef]:          # counts_by_employee(TaskFilter()) → kind "employee" (task-stored names)
    def profile_employees(self) -> list[EntityRef]:  # site_employees(s) for each of sites()[:max_site_calls] (current profile names)
    def search_tasks(self, text: str) -> list[EntityRef]:   # task_cards(TaskFilter(search=text)) → kind "task", name=title
    @property
    def calls_made(self) -> int: ...
```

### `resolution/messages.py`

```python
def format_options(options: Sequence[EntityRef], lang: str) -> str:
    """Numbered plain-text lines: '1. acuanix-el higaz (101 tasks)' / '1. acuanix-el higaz (101 مهمة)'.
    The count is shown only when known."""
def format_suggestions(options: Sequence[EntityRef], lang: str) -> str   # ' Did you mean: A, B?' or '' if none
```

### `resolution/resolver.py`

```python
@dataclass(frozen=True)
class ResolveContext:
    now: datetime; timezone: str; user_id: str; employer_id: str
    role_scope: RoleScope; week_start: str
    thresholds: Thresholds; entity_min_score: float

def resolve(canonical: CanonicalRequest, ctx: ResolveContext, directory: EntityDirectory) -> ResolutionOutcome
```

## Behavior rules

1. **Role first.** `role_scope.scope == "none"` → `limitation`, `ta.limit.role_no_access`. **No HTTP calls.**
2. **Scope:**
   - `all` → `Scope(kind="all")`.
   - `sites` → `site_ids = [s.id for s in directory.sites()]`. The server is assumed to return only the supervisor's sites for their token (verified in P12).
   - `own` → `assignee_id = user_id`.
3. **Time window:** `resolve_period(...)` from P02 with `ctx.now`, `ZoneInfo(ctx.timezone)`, `ctx.week_start` → `ResolvedWindow` (labels from `Period`).
4. **Filters,** processed in order; the first problem stops resolution (one clarification per turn):
   - **`site`:** each value → `pick(value, directory.sites())`.
     - `match` → its id.
     - `duplicates` → **all** their ids, plus `Caveat("site_name_duplicated", {"name": value, "count": n})`.
     - `ambiguous` → `clarify` `ta.clarify.which_site`, field `site`, options.
     - `none` → `clarify` `ta.clarify.site_not_found` with params `{name, suggestions}`.
     - `SITE_SUPERVISOR` matching a site outside `scope.site_ids` → `limitation` `ta.limit.site_not_in_scope`.
   - **`assignee` / `lead`:**
     - `@me` → `ctx.user_id`.
     - Names → `pick` against `directory.employees()`. If the result is `none`, try `directory.profile_employees()` before giving up.
     - Same outcomes as sites (keys `ta.clarify.which_employee` / `ta.clarify.employee_not_found`; duplicates caveat `employee_name_duplicated`).
     - **`USER` role:** any resolved id ≠ `user_id` → `limitation` `ta.limit.own_tasks_only`.
   - **Enums / bools / numbers / title:** values unchanged. `labels` come from `catalog.label(...)` in the request language; numbers are labelled as themselves.
5. **`group_by` contains `assignee` for the `USER` role** → `limitation` `ta.limit.no_team_view`.
6. **Target task** (`target_task` text, from detail or the subtask parent):
   1. `directory.search_tasks(text)`.
   2. If that returns no rows, retry once with the longest word of length ≥ 3.
   3. `pick` on titles with min score 0.6 → `match` → `EntityRef`.
   4. `ambiguous` or `duplicates` → `clarify` `ta.clarify.which_task` (options = titles, max 5).
   5. Nothing → `clarify` `ta.clarify.task_not_found`.
7. **`stale_after_days`:** use `canonical.stale_after_days` if set, else `ctx.thresholds.stale_after_days`.
8. **Entities:** every resolved `EntityRef` is appended to `ResolvedRequest.entities` (deduped by kind and id).
9. **Clarification and limitation messages** are rendered by the graph (P09) from `message_key` + `message_params`, with `options` formatted by `format_options`. Phase A text ends with "Please reply with the full name."
10. **Determinism:** same fixtures + same canonical request → identical `ResolvedRequest` (`model_dump`).

## i18n keys added in this part

| key | EN | AR |
|---|---|---|
| `ta.limit.role_no_access` | Task analytics isn't available for your role. | تحليلات المهام غير متاحة لدورك. |
| `ta.limit.own_tasks_only` | I can only show your own tasks, so I can't report on other employees. | يمكنني عرض مهامك أنت فقط، لذلك لا أستطيع عرض بيانات موظفين آخرين. |
| `ta.limit.no_team_view` | I can only show your own tasks, so I can't compare employees. | يمكنني عرض مهامك أنت فقط، لذلك لا أستطيع المقارنة بين الموظفين. |
| `ta.limit.site_not_in_scope` | "{name}" isn't one of your sites, so I can't show its tasks. | "{name}" ليس من مواقعك، لذلك لا أستطيع عرض مهامه. |
| `ta.clarify.which_site` | I found more than one site matching "{name}". Which one do you mean?\n{options}\nPlease reply with the full site name. | وجدت أكثر من موقع يطابق "{name}". أيّها تقصد؟\n{options}\nمن فضلك اكتب اسم الموقع كاملًا. |
| `ta.clarify.site_not_found` | I couldn't find a site called "{name}".{suggestions} | لم أجد موقعًا باسم "{name}".{suggestions} |
| `ta.clarify.which_employee` | I found more than one employee matching "{name}". Who do you mean?\n{options}\nPlease reply with the full name. | وجدت أكثر من موظف يطابق "{name}". من تقصد؟\n{options}\nمن فضلك اكتب الاسم كاملًا. |
| `ta.clarify.employee_not_found` | I couldn't find an employee called "{name}".{suggestions} | لم أجد موظفًا باسم "{name}".{suggestions} |
| `ta.clarify.which_task` | I found more than one task matching "{name}". Which one do you mean?\n{options}\nPlease reply with the full task name. | وجدت أكثر من مهمة تطابق "{name}". أيّها تقصد؟\n{options}\nمن فضلك اكتب اسم المهمة كاملًا. |
| `ta.clarify.task_not_found` | I couldn't find a task called "{name}". | لم أجد مهمة باسم "{name}". |
| `ta.suggest.did_you_mean` | ` Did you mean: {names}?` | ` هل تقصد: {names}؟` |

## Tests (FakeTransport with fixtures, `FixedClock(FIXTURE_NOW)`, `Africa/Cairo`)

| Test | Setup | Assertion |
|---|---|---|
| `test_normalize_name_arabic` | – | `"أحمد"` == `"احمد"`; `"مكتبة"` → ends with `ه`; diacritics removed |
| `test_rank_scores` | names from `by_employee_all` | "lara" → Lara Mohamed (prefix 0.95); "mohamed" → token matches at 0.90 |
| `test_pick_site_exact_case_space` | `by_site_all` | `"  MAADI "` → match maadi id |
| `test_pick_site_fuzzy` | `by_site_all` | `"madi"` → match maadi |
| `test_pick_site_duplicates` | `by_site_all` | `"another site"` → duplicates, 2 ids |
| `test_pick_site_ambiguous` | `by_site_all` | `"internet"` → ambiguous; options include "internet plus" and "internet plus 1" |
| `test_pick_site_none_suggests` | `by_site_all` | `"Alexandria"` → none |
| `test_pick_employee_ambiguous_ahmed` | `by_employee_all` + `_p1` | `"Ahmed"` → ambiguous; "Ahmed HR" is in the options; ≤ 5 options |
| `test_directory_memoizes` | – | calling `sites()` twice → 1 HTTP call |
| `test_resolve_role_no_access` | role HR_ADMIN | `limitation` `ta.limit.role_no_access`; 0 HTTP calls |
| `test_resolve_site_and_window` | FS06-like canonical + site "maadi" | site id resolved; `this_week` = Sun 27 Sep 00:00 → Sun 4 Oct 00:00 local (as UTC) |
| `test_resolve_duplicate_site_caveat` | site "another site" | `ok`; both ids; caveat `site_name_duplicated` |
| `test_resolve_site_clarify` | site "internet" | `clarify` `ta.clarify.which_site`; options ≤ 5 |
| `test_resolve_employee_profile_fallback` | name only in `lookup_site_employees` ("Omaaaar abdelhady") | resolved via `profile_employees()` |
| `test_resolve_me_user_role` | role USER, assignee `@me` | value = `user_id`; `scope.kind == "own"` |
| `test_resolve_user_other_employee` | role USER, assignee "Lara" | `limitation` `ta.limit.own_tasks_only` |
| `test_resolve_user_team_breakdown` | role USER, group_by assignee | `limitation` `ta.limit.no_team_view` |
| `test_resolve_supervisor_scope` | role SITE_SUPERVISOR | `scope.site_ids` = the 17 ids from `by_site_all` |
| `test_resolve_target_task_ambiguous` | detail "subtask" (`cards_search`, 12 rows) | `clarify` `ta.clarify.which_task`, ≤ 5 options |
| `test_resolve_target_task_match` | detail "Task has 4 subtasks" | `target_task.id` = that card's id |
| `test_resolve_stale_default` | `is_stale` filter, no `stale_after_days` | `stale_after_days == 14` |
| `test_resolve_deterministic` | the same input twice | equal `model_dump()` |

## Done checklist

- [x] All files exist; `python -m pytest tests -q` passes (no network).
- [x] No HTTP call is made before the role check.
- [x] Every clarification and limitation uses an i18n key from the table (EN + AR).
- [x] Status line set to ✅ and the PLAN.md index updated.

## Implementation notes (2026-10-03)

**Where the code differs from, or clarifies, the spec text:**
- `test_resolve_employee_profile_fallback` used the name "Omaaaar abdelhady", but that name fuzzy-matches the stored name "Omar abdelhady" (about 0.90, same id) in the by-employee list, so the profile fallback never runs. The test uses **"Hagar Ali"** (an employee who exists only in the profile list), and a second test checks that "Omaaaar abdelhady" still resolves to the right id.
- **USER role, privacy:** when a name is `ambiguous` or `none`, the result is `limitation ta.limit.own_tasks_only` instead of a clarification. The spec's "same outcomes as sites" would have listed colleagues' names as options or suggestions to an employee who may only see their own tasks. A name that matches exactly is still compared with `user_id` as the spec says.
- **`ta.limit.site_not_in_scope`** is implemented as written but is practically unreachable today: `scope.site_ids` and the site lookup come from the same `directory.sites()` list, so a matched site is always in scope, and a supervisor asking about another site gets "couldn't find a site". It only matters if P12 shows the server does NOT scope the site list by token.
- `stale_after_days` is read from each canonical query (the spec says `canonical.stale_after_days`; the field lives on the query).
- One extra i18n key, `ta.fmt.task_count` ("{n} tasks" / "{n} مهمة"), which `format_options` needs.
- `TaskMgmtError`s raised by the directory (401 for a token without board access, timeouts) are **not** caught in P04; P09 must turn them into a user message (`ta.error.*`).
- `EntityDirectory.calls_made` counts directory-level client calls (a paged aggregate such as by-employee counts as one).
- `@me` for the EMPLOYER role never reaches P04 (P03 drops it, D-5); for other roles it resolves to `user_id` and is labelled "@me".

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P04_resolution.md`. Implement P04 exactly: the matching algorithm and scores, the directory, the resolver rules and the i18n keys. Use FakeTransport with the listed fixtures in tests. Stop and ask before changing a contract. Run `python -m pytest tests -q`, paste the summary and update the status line. Don't commit.
