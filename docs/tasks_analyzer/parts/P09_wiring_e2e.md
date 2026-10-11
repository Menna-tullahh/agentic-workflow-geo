# P09: Module wiring + end-to-end (finish Phase A)

**Phase A, part 9 of 9.**
**Status:** ✅ code done (2026-10-03). User action **U3** (the manual staging run) is still open; **Phase A is complete only after U3.**

## Goal

Replace the legacy `tasks_analyzer` module with the new pipeline:

```
understand (P03) → resolve (P04) → run = plan (P05) + execute (P06) + compute (P07) → answer (P08)
```

The result must be reachable through the existing orchestrator (`/v1/orchestrate` and the WebSocket). When this part is done, a user can ask any single-turn Status & Progress or Overdue & Stale question and get a grounded plain-text answer plus structured results.

## Prerequisites

- P01–P08 done; user action U1 done (`cards_p0_s1000.json`).
- Decisions: D-2, D-5, D-11, D-21, D-22, D-23.
- **No router change in Phase A:** `app/orchestrator/nodes/routing.py` already routes analytics questions to `tasks_analyzer` (router improvements are P11).

## Files

**Rewrite:**
- `app/modules/tasks_analyzer/graph.py`
- `app/modules/tasks_analyzer/service.py`
- `app/modules/tasks_analyzer/__init__.py` (exports `build_runner` and `build_graph`)

**Delete** (legacy, replaced):
- `app/modules/tasks_analyzer/contracts.py`, `queries.py`, `registry.py`, `facts.py`, `debug.py`, `scope.py`, `prompts.py`;
- `app/integrations/employee_tasks/` (whole folder).

Search the repo for imports of these before deleting; only the legacy tasks_analyzer files should use them.

**Modify:**
- `app/orchestrator/state.py`: in `OrchestratorState`, replace `tasks_analysis_decision` with `tasks_analysis: Dict[str, Any]` (keep `next_tasks_analyzer_node`).
- `app/core/config.py`: `tasks_analyzer_debug`.
- `app/core/i18n.py`: the error keys below.

**Create:**
```
tests/helpers/e2e.py                        builders for the graph with fakes
tests/tasks_analyzer/test_graph_e2e.py
tests/tasks_analyzer/test_orchestrator_smoke.py
```

## Settings

```python
tasks_analyzer_debug: bool = Field(default=False, alias="TASKS_ANALYZER_DEBUG")
tasks_analyzer_debug_prompts: bool = Field(default=False, alias="TASKS_ANALYZER_DEBUG_PROMPTS")   # added after P09: + full system prompt
```

## Contracts

```python
# graph.py
ClientFactory = Callable[[Mapping[str, Any]], TaskMgmtClient]     # receives state["context"]

def build_graph(*, llm_understand, llm_answer, settings, client_factory: ClientFactory, clock: Clock):
    """Compiled LangGraph over OrchestratorState with nodes:
       tasks_analyzer.understand → tasks_analyzer.resolve → tasks_analyzer.run → tasks_analyzer.answer.
       Each node can end the graph early with a final message."""

# service.py
def build_runner(settings) -> Callable[[OrchestratorState], dict]:
    """Real wiring:
       llm_understand = LLMService(api_key, model=settings.tasks_analyzer_understand_model or settings.openai_model, ...)
       llm_answer     = LLMService(api_key, model=settings.tasks_analyzer_answer_model or settings.openai_model, ...)
       client_factory = lambda ctx: TaskMgmtClient(
           base_url=(ctx["integrations"].get("taskmgmt_api_base_url") or settings.taskmgmt_api_base_url),
           token=ctx["auth"].get("authorization"),          # the client strips "Bearer "
           language="ar" if is_arabic_locale(ctx.get("locale")) else "en",
           timeout_s=settings.taskmgmt_timeout_s, list_timeout_s=settings.taskmgmt_list_timeout_s,
           page_size=settings.taskmgmt_page_size)
       clock = SystemClock()"""
```

### State usage

- **Input:** `state["command"]["payload"]` validated as `TasksAnalyzerCommand` (`user_text`), and `state["context"]` (`user_id`, `employer_id`, `role`, `timezone`, `locale`, `auth.authorization`, `integrations.taskmgmt_api_base_url`).
- **Working state:** `state["tasks_analysis"]`, a JSON-serializable dict: `{"language", "understand": UnderstandOutcome, "resolved": ResolvedRequest, "results": [ResultSet], "plan_preview": [...], "calls_made": n}`. Each node returns the merged dict.
- **Routing:** `state["next_tasks_analyzer_node"]` ∈ {"tasks_analyzer.resolve", "tasks_analyzer.run", "tasks_analyzer.answer", "__end__"}.
- **Output:** `state["response_text"]` (plain text) and `state["result"]` = `ResultEnvelope(...).model_dump()`.
- **Audit:** every node appends `audit_event(node, event_type, payload, severity)` items to `state["audit_log"]`. Use the events returned by `understand()`, plus `resolve.outcome`, `run.plan` (plan_preview), `run.done` (`calls_made`, `elapsed_ms`, caveat codes), and `answer.done` (source, grounding, llm_calls). **Never** log tokens or full payloads.

### Result envelope (D-22)

```python
ResultEnvelope(ok=True, message="tasks_analyzer.<kind>", data={
    "kind": "analytics" | "clarification" | "limitation" | "out_of_scope" | "unavailable" | "error",
    "language": "en" | "ar",
    "reason": "<i18n key>" | None,                 # non-analytics kinds
    "options": [EntityRef dict, ...],               # clarification choices (may be empty)
    "request": CanonicalRequest dict | None,        # analytics only
    "results": [ResultSet dict, ...],               # analytics only (row ids included here, never in the text)
    "entities": [EntityRef dict, ...],
    "answer": {"source": "llm" | "template", "grounding": "...", "follow_ups": [...]} | None,
    "debug": {...} | None,       # only if settings.tasks_analyzer_debug: the full, organized debug view
                                 # (layout and every field: ../debug_response.md)
})
```

For `kind == "error"`, `ok` is False.

## Behavior rules

1. **understand node:**
   - Build `UnderstandContext`:
     - `now = clock.now()`;
     - `timezone = context.timezone or "Africa/Cairo"`;
     - `role_scope = scope_for(context.role)` (D-11);
     - `week_start = settings.tasks_week_start`.
   - Call `understand(user_text, ctx, llm_understand)`.
   - A non-analytics outcome → final message: `message_text`, or `render_message(message_key, language)`. Kind is `clarification`, `out_of_scope` or `unavailable`. Then END.
   - **Role check first:** if `role_scope.scope == "none"`, end with `limitation` `ta.limit.role_no_access` **before** calling the LLM.
2. **resolve node:**
   - `client = client_factory(context)`; `directory = EntityDirectory(client, max_site_calls=settings.tasks_max_site_calls)`;
   - `ResolveContext` from context + settings + `clock.now()`;
   - `resolve(...)`.
   - `clarify` / `limitation` → `render_message(key, language, **params, options=outcome.options)` → END, with `data.options` filled.
   - `TaskMgmtAuthError` / `Unavailable` raised by directory calls → kind `error`, `ta.error.no_access` / `ta.error.unavailable` → END.
3. **run node:**
   - `plan(resolved, settings=settings)`;
   - `Executor(client_factory(context), settings=settings, clock=clock, timezone=resolved.timezone)`;
   - `run_all(...)`;
   - store results, `plan_preview` and `calls_made`.
   - `ExecutionError(kind)` → kind `error` with `ta.error.<kind>` → END.
4. **answer node:**
   - `compose_answer(question=source_text, language, scope_sentence=scope_sentence(role_scope, language), results, topic_guidance=…, llm=llm_answer)`;
   - set `response_text` and the envelope.
5. **The runner never raises.** Any unexpected exception in a node → kind `error`, `ta.error.unexpected`, `ok=False`, plus an audit event (severity `error`) with the exception type only.
6. **The analyzer stays read-only:** the only network access is through `TaskMgmtClient` (`READ_ONLY_ROUTES`).

## i18n keys added in this part

| key | EN | AR |
|---|---|---|
| `ta.error.no_access` | I can't read tasks with your current session. Please sign in again and retry. | لا يمكنني قراءة المهام بالجلسة الحالية. من فضلك سجّل الدخول مرة أخرى وحاول مجددًا. |
| `ta.error.unavailable` | The task service isn't responding right now. Please try again in a moment. | خدمة المهام لا تستجيب حاليًا. من فضلك حاول مرة أخرى بعد قليل. |
| `ta.error.bad_request` | Something went wrong while reading tasks. Please rephrase or try again. | حدث خطأ أثناء قراءة المهام. من فضلك أعد صياغة السؤال أو حاول مجددًا. |
| `ta.error.unexpected` | Something went wrong on my side while analyzing tasks. Please try again. | حدث خطأ لدي أثناء تحليل المهام. من فضلك حاول مرة أخرى. |

## Test helper `tests/helpers/e2e.py`

```python
def full_cards_transport(*, extra: Sequence[tuple] = ()) -> FakeTransport:
    """Routes:
       POST board/cards        → cards_p0_s1000 rows, narrowed ONLY for these body keys:
                                 siteIds (site of each id from tasks_list_p0_s1000), search (casefolded title
                                 substring), assigneeEmployeeId (any assignee id). Status/priority are not emulated.
       POST board/by-status    → by_status_all          POST board/by-priority → by_priority_all
       POST board/by-site      → by_site_all (or by_site_over_due when body.status == OVER_DUE)
       POST board/by-employee  → by_employee_all + by_employee_all_p1 (or the over_due variant)
       GET  tasks/details      → details_<n> by id;  GET tasks/activity-log → activity_log_<n> by id, else an empty log
       GET  lookups/sites/employees → lookup_site_employees;   GET /api/v1/tasks → tasks_list pages
    The other server-side filters are not emulated. P07 re-applies every filter, so the results
    must equal values computed directly from the fixture rows in the test."""

def build_test_graph(*, understand_outputs: list, answer_outputs: list | None = None, transport: FakeTransport,
                     settings_overrides: dict | None = None):
    """FakeLLM for both steps (answer_outputs=None → llm_answer unconfigured → templates),
    FixedClock(FIXTURE_NOW), client_factory using the transport, Settings(_env_file=None, **overrides)."""

def run_question(graph, text: str, *, role: str = "EMPLOYER", user_id: str = "u-1", locale: str = "en-US") -> dict
    """Builds a minimal OrchestratorState (the context like build_initial_state, command payload) and invokes the graph."""
```

## End-to-end tests (`test_graph_e2e.py`)

Each test feeds the matching few-shot `out` (expanded) as the understanding output. Answers use templates (`llm_answer` unconfigured) unless stated. **Expected numbers are computed in the test from the fixture rows** (the same definitions), never hard-coded, except R3 aggregates, which use the pinned `by_*` fixtures.

| # | Question (few-shot) | Expect |
|---|---|---|
| 1 | FS01 status breakdown | kind analytics; R5; groups = exact statuses from `cards_p0_s1000` (non-draft); per-group overdue counts; text has no markdown |
| 2 | FS02 in progress count | `task_count` = rows with status IN_PROGRESS |
| 3 | FS03 completion at "Maadi" | site resolved (`by_site_all`); R3a; completion_rate from `by_status_all` |
| 4 | FS04 detail "HVAC calibration" | not in the fixtures → clarification `ta.clarify.task_not_found` |
| 5 | FS04 variant with target "Task with everything" (it has the `details_1` fixture) | detail result: status ON_HOLD, 3 subtasks, `status_since` = last STATUS_CHANGED |
| 6 | FS05 most in progress | R5 breakdown by assignee, limit 1, = the top assignee computed from rows |
| 7 | FS06 this week by status | scheduled-overlap window applied; definitions include `scheduled_overlap` and `week_starts_sunday` |
| 8 | FS07 completed this week (AR) | Arabic template text; enrichment requested; `completion_time_unknown` caveat allowed |
| 9 | FS08 any on hold (AR) | yes_no True (the fixture has ON_HOLD rows), text starts with «نعم» |
| 10 | FS09 summary (AR) | 4 sections; section titles in Arabic |
| 11 | FS10 overdue count | R3a; `overdue_count` = OVER_DUE bucket of `by_status_all` |
| 12 | FS11 urgent > 3 days late | every row priority URGENT and `days_overdue > 3`; sorted desc |
| 13 | FS12 due next 2 days | rows due within 48 h of FIXTURE_NOW (possibly empty → `ta.empty.no_tasks`) |
| 14 | FS13 not updated in a week (AR) | enrichment requested; every returned row is open with `idle_days ≥ 7` or `days_in_status ≥ 7`; `stale_7d` definition |
| 15 | FS14 on hold > 5 days | every returned row is ON_HOLD with `days_in_status > 5` (ids without an activity fixture get an empty log, so they fall back to the start date) |
| 16 | FS15 overdue not started | `task_count` = rows overdue AND NOT_STARTED |
| 17 | FS16 «أحمد» overdue | ambiguous employee → clarification `ta.clarify.which_employee` with options |
| 18 | FS17 subtasks overdue in "Task with everything" | R2 detail; subtask rows from `details_1` |
| 19 | FS18 "How far along is it?" | clarification with the LLM's question text |
| 20 | FS19 write action | out_of_scope `ta.oos.write_action` |
| 21 | role HR_ADMIN | limitation `ta.limit.role_no_access`; **0 HTTP calls, 0 LLM calls** |
| 22 | role USER asking about "Lara" | limitation `ta.limit.own_tasks_only` |
| 23 | 401 from board/cards | kind error `ta.error.no_access`, `ok False` |
| 24 | `llm_understand` unconfigured | `unavailable` `ta.error.llm_unavailable` |
| 25 | answer LLM returns an invented number twice | template text, `grounding "fallback"` |
| 26 | `TASKS_ANALYZER_DEBUG=true` | `data.debug` has the plan and the execution stats (the whole view is tested in `test_debug_trace.py`); when false, `debug` is None |

**`test_orchestrator_smoke.py`:** build the real orchestrator (`build_orchestrator`) with a `ModuleRegistry` whose `tasks_analyzer` runner is `build_test_graph(...)`. Monkeypatch `app.orchestrator.graph.LLMService` so routing returns `Intent(module="tasks_analyzer", action="query", sensitivity="read_only", confidence=1, needs_clarification=False)`. Invoke with FS10; assert `response_text` is non-empty and `result.message == "tasks_analyzer.analytics"`.

## Manual run (staging)

1. Make sure `.env` has `OPENAI_API_KEY`. For a local run, override the memory backend: `MEMORY_BACKEND=in_memory`.
2. Start the API: `uvicorn app.main:app --port 8008`.
3. Get a fresh staging token (wrapped; **no** `Bearer` prefix for the HTTP route).
4. Send:
   ```
   POST http://localhost:8008/v1/orchestrate
   Authorization: <wrapped staging token>
   Content-Type: application/json

   {"message": "How many tasks are overdue?", "employer_id": "<employerId claim>", "user_id": "<userId claim>",
    "role": "EMPLOYER", "timezone": "Africa/Cairo", "locale": "en-US", "conversation_id": "ta-manual-1"}
   ```
   `AUTH_ENABLED=true` means the token is verified with `JWT_SECRET`. `JWT_ENFORCE_REQUEST_MATCH=false` means the role is taken from the body (D-11).
5. Check that `response_text` is plain text and `result.data.results[0].totals` has the overdue count. Repeat with 3–4 questions from `../question_bank.md`, including one in Arabic with `locale: ar-EG`.

## Done checklist

- [x] The legacy files are deleted, and nothing in the repo imports them.
- [x] `python -m pytest tests -q` passes, all e2e tests included (no network, no API key).
- [x] App start-up works (`python -c "from app.main import create_app; create_app()"`).
- [ ] The manual staging run was done by the user and noted here.
- [ ] **Phase A is complete:** update the PLAN.md index (P09 ✅, "Phase A done").

## Implementation notes (2026-10-03)

**Where the code clarifies or extends the spec text (the listed signatures are unchanged):**
- `service.py` also exports `wrap_graph(compiled_graph)`: the runner that returns only the new values (`response_text`, `result`, `tasks_analysis`, `next_tasks_analyzer_node` and the NEW audit events). The legacy runner returned the whole graph state, which would have appended the old audit events a second time. `build_runner` is `build_graph(...)` wrapped by it. `wrap_graph` never raises.
- **Every node is guarded** (`safe_node`): `TaskMgmtAuthError` → `ta.error.no_access`, `TaskMgmtUnavailable` → `ta.error.unavailable`, `TaskMgmtBadRequest` → `ta.error.bad_request`, `ExecutionError(kind)` → `ta.error.<kind>`, anything else → `ta.error.unexpected`. The audit event `error` (severity `error`) carries only the reason and the exception **type**.
- The role check (scope `none`) runs inside the understand node before the LLM; the language for that message comes from `detect_language` (deterministic).
- `tasks_analysis` stores plain JSON (`model_dump(mode="json")`) of the understanding outcome, the resolved request and the results; each node re-validates what it needs. The nodes return the whole dict (no reducer).
- Audit events: the P03 events are passed through; then `understand.role_blocked`, `resolve.outcome`, `run.plan`, `run.done`, `answer.done` and `error`. `answer.done` has severity `warning` when grounding fell back to the template.
- `is_arabic_locale` (named in the spec) is a small private helper in `service.py` (`locale.startswith("ar")`).
- `TASKS_ANALYZER_DEBUG` is read through the settings object; in tests, `Settings(_env_file=None, **overrides)` takes the **alias** names (`{"TASKS_ANALYZER_DEBUG": True}`).
- `tests/helpers/e2e.py`: `full_cards_transport` is a `FakeTransport` subclass that answers `board/cards` from the capture (narrowed only by `siteIds` / `search` / `assigneeEmployeeId`; the site of a card comes from `tasks_list_p0_s1000`). An `extra` route replaces the default routes of the same method and path. `build_test_graph` returns an `E2EGraph` (compiled graph + the fakes, with `.invoke()` and `.runner`) so tests can count LLM and HTTP calls.
- Test adjustments to the table: **#17** FS16 «أحمد» matches no employee in the capture, so it is asserted as `employee_not_found`, plus a Latin "Ahmed" variant that gives `which_employee` with 5 options; **#5** uses the FS04 output with the target "Task with everything"; **#13** may be empty (it is, at the fixture time); **#8** the completed-this-week answer is empty because the capture has no completion times in the activity logs that were fetched (the `completion_time_unknown` caveat explains it). Extra tests: a grounded LLM answer, a row-based question at a site (checks `siteIds` is sent), 401 while resolving names, 503/400 mapping, an unexpected exception in a node, the runner contract, no tokens in the audit log, no ids in any text.
- **Start-up check:** `.env` selects the Elasticsearch memory backend, so `create_app()` fails locally when nothing listens on `localhost:9200` (this has nothing to do with the analyzer). Run it with `MEMORY_BACKEND=in_memory`.

**Debug view (added after the first P09 delivery).** `data.debug` was first just `{plan_preview, calls_made, elapsed_ms}`. It is now the full,
organized view of the request (overview, pipeline, request, understanding, resolution, plan, execution with every HTTP request,
compute funnel, answer attempts, settings, audit). Layout, every field, how to read it and what it never contains:
[`../debug_response.md`](../debug_response.md). New files: `app/modules/tasks_analyzer/debug_report.py` (sections + assembly),
`app/modules/tasks_analyzer/tracing.py` (thread-safe call log), `tests/tasks_analyzer/test_debug_trace.py`. Small additive hooks, none of which
changes a result: `TaskMgmtClient.observe()` / `describe()` (P01), `Executor(log=…)` (P06), `run_all(trace=…)` (P07),
`UnderstandResult.attempts` / `.system_prompt` (P03), `AnswerResult.trace` (P08), `LLMService.model`, `TASKS_ANALYZER_DEBUG_PROMPTS`. Setting only `TASKS_ANALYZER_DEBUG_PROMPTS` also turns the view on (a real run showed `debug: null` when only that flag was in `.env`), and `build_runner` logs once at start-up whether the view is ON or OFF.
`graph.py` became a small class of nodes (`_Nodes`) so every node can add its section, including on early stops and errors.

**Findings worth knowing (not blockers):**
- "Show this week's tasks by status" and the other row-based answers cover the capture's date range; the numbers in the e2e tests are the capture's, not today's.
- A `USER` who asks about another employee still triggers the employee lookup (about 2 calls) before the "own tasks only" limitation is returned.
- `app/core/config.py` contains a commented-out line with what looks like a real `OPENAI_API_KEY` value (line 28). It is outside this part's scope and was not touched; rotate the key and delete the line.

## Manual run notes

(user: paste 3–4 question/answer pairs here)

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P09_wiring_e2e.md`. Wire the new pipeline into `tasks_analyzer` (graph, service, state key), delete the legacy files after checking for imports, and implement the e2e helpers and tests exactly. Compute expected values from fixtures in the tests. Stop and ask before changing a contract. Run `python -m pytest tests -q` and the start-up check, paste both, and update the status lines. Don't commit.
