# Tasks Analyzer: Build Plan (v2)

- **Scope of this phase:** *Status & Progress* and *Overdue & Stale* task analytics. Nothing else.
- **Data source:** GeoInTime Task Management service (read-only).
- **Version:** v2, 2026-10-03. This file is the **single source of truth**. Any earlier session plan is retired.

| Document | What it holds |
|---|---|
| `PLAN.md` (this file) | overview, conventions, settings, part index, decisions, risks |
| [`api_notes.md`](api_notes.md) | verified API behavior (two staging captures) |
| [`question_bank.md`](question_bank.md) | every supported question family and how it's answered |
| [`debug_response.md`](debug_response.md) | the debug view in `result.data.debug`: layout, every field, how to read it |
| [`parts/`](parts/) | one self-contained spec per build part (contracts, rules, tests, done-checklist, kickoff prompt) |

---

## 1. How to work with these docs (instructions for Sonnet)

1. **One part per session, in index order (§7).** **Phase A (P01–P09)** builds the analyzer from user question to final answer. **Phase B (P10–P13)** is only started after P09 is ✅.
2. **At the start of a session:**
   - read this file and the part file;
   - check every prerequisite is ✅ in §7;
   - check every *user action* the part needs is done;
   - if a §8.2 open question is tagged for this part, ask the user before coding.
3. **Follow the part's Contracts exactly** (names, signatures, fields, i18n texts). If a contract can't be implemented as written, **stop, explain, and propose** a change. Never silently deviate.
4. **Don't modify files outside the part's "Files" list.** The legacy `tasks_analyzer` files stay untouched until P09 deletes them.
5. **When done:**
   - run `python -m pytest tests -q` and paste the summary;
   - tick the part's done-checklist;
   - set its status line to ✅;
   - update the §7 index.
   - **Don't commit** unless the user asks.

**Kickoff prompt template** (each part file has its own, ready to paste):
> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/<PART>.md`. Implement that part only, exactly as specified. Check prerequisites and open questions first, and stop and ask if anything blocks you or a contract can't be met. Run `python -m pytest tests -q`, paste the summary, and update the status lines. Don't commit.

---

## 2. Methodology

**Core idea:** the LLM never talks to the API. It only fills a strict, API-agnostic schema written in the vocabulary of a **semantic catalog**. Deterministic code does everything else until the final wording, and a groundedness check guards that wording.

```
 user question
   │
 ① UNDERSTAND (P03)  normalize · detect language · LLM #1 → AnalyticsRequest → validate → repair once → canonicalize
   │                  └─ out of scope / clarification / LLM unavailable ──► message (END)
 ② RESOLVE (P04)     role scope · time windows → absolute periods · site/employee/task names → IDs
   │                  └─ ambiguous / not found / not allowed ──► clarification or limitation (END)
 ③ PLAN (P05)        strategy R1/R2/R3a/R3b/R5(+R6) · pushdown to server filters · enrichment needs
 ④ EXECUTE (P06)     read-only calls (parallel, cached, time budget) · normalize → TaskFact / SubtaskFact
 ⑤ COMPUTE (P07)     derive · re-apply all filters + window · enrich candidates · group/aggregate/sort/limit → ResultSet
 ⑥ ANSWER (P08)      LLM #2 plain text from a trimmed, ID-free payload → grounding check → retry once → template
   │
 response_text (plain text) + result.data.results[] (structured, D-22)
```

**Design rules:**
1. The LLM outputs catalog vocabulary only: names (never IDs), relative presets (explicit dates only if typed), and no numbers it wasn't given.
2. Every number in the answer exists in the computed results (grounding check).
3. Definitions live in one place (P02 `semantic/definitions.py`) and are echoed as `definitions_used`.
4. Use server aggregation when it's exact (R3); otherwise rows plus client computation (R5). **Every filter is re-applied client-side.**
5. Every cap or approximation produces a caveat, and the answer mentions it.
6. Clarify only when a needed target is missing or ambiguous. Otherwise apply a documented default and state it as an assumption.

**Extending later (new scopes):**

| Change | Where |
|---|---|
| New phrasing | rulebook / few-shots (P03) |
| New field, metric or dimension | catalog (P02) + derive/aggregate (P07) + pushdown if the API supports it (P05) |
| New topic | a topic pack in `topics/` (summary preset, guidance, few-shots) + catalog entries |
| API gains a filter | P05 pushdown table only |
| New data domain | new catalog + client + normalizer; reuse ①–⑥ |

---

## 3. Architecture (final layout)

```
app/integrations/taskmgmt/                P01  read-only client
  __init__.py  errors.py  transport.py  dates.py  dto.py  client.py
app/modules/tasks_analyzer/
  __init__.py  service.py  graph.py       P09  wiring (DI: build_graph(llm_understand, llm_answer, settings, client_factory, clock))
  clock.py                                P02
  debug_report.py  tracing.py             P09  the debug view of the response (see debug_response.md)
  memory.py                               P10
  models/                                 data models (NOT "contracts/": the legacy contracts.py exists until P09)
    request.py (P03)  resolved.py (P04)  plan.py (P05)  facts.py (P06)  result.py (P07)  answer.py (P08)
  semantic/   statuses.py catalog.py definitions.py time_windows.py roles.py                   P02
  understanding/ preprocess.py rulebook.py fewshots.json fewshots.py prompt.py validator.py
                 canonicalizer.py extractor.py                                                  P03
  topics/     status_progress.py overdue_stale.py                                               P03
  resolution/ text_match.py directory.py messages.py resolver.py                                P04
  planning/   pushdown.py planner.py preview.py                                                 P05
  execution/  normalize.py executor.py                                                          P06
  compute/    derive.py filters.py aggregate.py describe.py pipeline.py                         P07
  answering/  payload.py prompt.py grounding.py templates.py composer.py formatting.py          P08
tests/
  conftest.py  helpers/{fixtures,fake_transport,fake_llm,e2e}.py
  fixtures/taskmgmt/*.json   (sanitized; raw/ is git-ignored)
  integrations/   tasks_analyzer/   tasks_analyzer/golden/questions.yaml   tasks_analyzer/snapshots/
scripts/
  taskmgmt_capture.py  taskmgmt_sanitize.py   (P00/P01)    eval_understanding.py (P03)    eval_end_to_end.py (P12)
```

**Orchestrator touchpoints:**
- `app/orchestrator/state.py`: `build_initial_state(taskmgmt_api_base_url=…)` (P01) and the `tasks_analysis` state key (P09);
- `app/api/routes.py` and `ws.py`: pass the base URL (P01);
- `app/orchestrator/nodes/routing.py`: unchanged in Phase A (already routes to `tasks_analyzer`); improved in P10/P11;
- `app/llm/service.py`: only `is_configured` (P03) and the read-only `model` (debug view, P09) are added.

---

## 4. Implementation conventions

- **Python 3.11** (Dockerfile). Type hints `X | None` are fine.
- **Pydantic v2:**
  - LLM-facing models (`AnalyticsRequest`, `AnswerOutput`) use `extra="forbid"`, **no defaults** and no numeric constraints (OpenAI strict mode);
  - internal models may have defaults;
  - API DTOs use `extra="ignore"`, camelCase aliases.
- **Facts** are frozen dataclasses. Semantic, planning and compute code is **pure** (no I/O). I/O happens only in `integrations/taskmgmt`, `resolution/directory.py` and `execution/executor.py`.
- **Time:**
  - no `datetime.now()` outside `clock.py`;
  - all internal datetimes are aware UTC;
  - local formatting happens only at the edges;
  - day counts are calendar-day differences in the user's TZ.
- **Audit:** `audit_event(node, event_type, payload, severity)` from `app/orchestrator/state.py`, with node names `tasks_analyzer.<stage>`. **Never** log tokens, full API payloads or full answers.
- **User-facing text:** only through `app/core/i18n.t(key, lang=…)`, with keys `ta.*` and **EN + AR always**. Answers are plain text (D-21).
- **Read-only:** network access goes only through `TaskMgmtClient`, whose `READ_ONLY_ROUTES` is enforced and tested.
- **Fuzzy matching:** difflib-based like `app/integrations/shift/matching.py`, with Arabic normalization (P04).
- **Tests:** pytest; no network; no API keys; `Settings(_env_file=None)`; fixtures through `tests/helpers/fixtures.py`; `FixedClock(FIXTURE_NOW)`. Tests that use `cards_p0_s1000.json` compute expected numbers from the fixture.
- **Git hygiene:** never stage `__pycache__/` / `.pyc`, `.env`, `logs/` or `tests/fixtures/taskmgmt/raw/`. Commit only when asked.

---

## 5. Settings (all new; each is added in `app/core/config.py` by the part that first needs it)

| Setting | Default | Part |
|---|---|---|
| `TASKMGMT_API_BASE_URL` | `https://stagingdev.geointime.com/taskmgmt` | P01 |
| `TASKMGMT_PAGE_SIZE` | 1000 | P01 |
| `TASKMGMT_TIMEOUT_S` / `TASKMGMT_LIST_TIMEOUT_S` | 10 / 20 | P01 |
| `TASKS_WEEK_START` | `sunday` | P02 |
| `TASKS_DUE_SOON_HOURS` | 48 | P02 |
| `TASKS_STALE_DEFAULT_DAYS` *(already exists)* | 14 | P02 |
| `TASKS_ANALYZER_UNDERSTAND_MODEL` / `TASKS_ANALYZER_ANSWER_MODEL` | None → `OPENAI_MODEL` | P03 / P08 |
| `TASKS_ENTITY_MATCH_MIN_SCORE` | 0.72 | P04 |
| `TASKS_MAX_SITE_CALLS` | 30 | P04 / P06 |
| `TASKS_USE_AGGREGATES` / `TASKS_USE_EMPLOYEE_STATS` | true / false | P05 |
| `TASKS_MAX_ENRICH` / `TASKS_MAX_ROWS` | 150 / 5000 | P05 / P06 |
| `TASKS_CONCURRENCY` / `TASKS_TIME_BUDGET_S` | 8 / 10 | P06 |
| `TASKS_ANALYZER_DEBUG` / `TASKS_ANALYZER_DEBUG_PROMPTS` | false / false | P09 |
| `TASKS_MEMORY_TTL_MIN` | 30 | P10 |
| `ANALYTICS_HISTORY_LIMIT` / `ANALYTICS_HISTORY_MAX_ROWS` | 10 / 50 | P14 |
| `EXPORT_TTL_HOURS` / `EXPORT_BACKEND` / `EXPORT_ES_INDEX` / `EXPORT_MAX_PDF_PAGES` | 24 / → `MEMORY_BACKEND` / `agentic_analytics_exports` / 60 | P14 |

---

## 6. API facts in brief (details: `api_notes.md`)

- **Auth:** `Authorization: <wrapped token>` **without** `Bearer`; no `clientid`. Staging tokens live 5 minutes. Endpoints that return 401 for manager roles: `board/subtasks`, `board/statistics`, `home-summary`, and the internal `status-counts-by-site` / `active-count` / `tasks/summary`.
- **`OVER_DUE` is not stored.** It's a query-time overlay (filter / bucket) equal to the row `overdue` flag. It excludes `COMPLETED` and `PENDING_APPROVAL`.
- **`board/by-status`** double-counts (OVER_DUE overlay) and folds `PENDING_VERIFICATION` / `AWAITING_CLIENT_RESPONSE` into `IN_PROGRESS`. Status breakdowns are therefore counted from rows (D-9).
- **Paging `board/cards` loses rows** (53 of 269 at size 100). A single page with `size=1000` returns everything in ~250 ms, so the client never pages cards.
- **Cards** have no site and no assignment type. `GET /api/v1/tasks` has them but is slow (6–7 s) and its filters are broken. Site per row comes from per-site `siteIds` calls.
- **Filters verified:** status (incl. OVER_DUE), excludeStatuses, priority, siteIds (multi), assigneeEmployeeId, search (title, Arabic OK). **`employeeName` matches stale task-stored names, so never use it.**
- **Dates** come in two formats (strings, arrays). Working hypothesis: due/start/activity are employer-local and `approvedAt` is UTC (Q-B4). One parser handles both.
- **Completion time** comes from the activity log (`APPROVED` / `COMPLETED_BY_OVERRIDE`) or `details.approval.approvedAt`. `STATUS_CHANGED` payloads have only `to`.

---

## 7. Part index

| Part | Phase | Title | Depends on | User action needed | Status |
|---|---|---|---|---|---|
| P00 | – | API discovery, capture and sanitize scripts, `api_notes.md` | – | – | ✅ |
| [P01](parts/P01_taskmgmt_client.md) | A | Task Management client + test harness | P00 | after merge: **U1** re-capture single-page fixtures | ✅ (U1 open) |
| [P02](parts/P02_semantic_layer.md) | A | Semantic layer (catalog, definitions, time windows, roles) | P01 | – | ✅ |
| [P03](parts/P03_understanding.md) | A | Understanding: question → canonical request | P02 | **U2** run `eval_understanding.py` (OpenAI key) and paste the results | ✅ |
| [P04](parts/P04_resolution.md) | A | Resolution: names → IDs, scope, periods | P03 | – | ✅ |
| [P05](parts/P05_planner.md) | A | Planner: strategies + pushdown | P04 | – | ✅ |
| [P06](parts/P06_executor.md) | A | Executor + normalization | P05 + **U1** | – | ✅ |
| [P07](parts/P07_compute.md) | A | Compute engine + pipeline | P06 | – | ✅ |
| [P08](parts/P08_answering.md) | A | Answering: grounded plain text + templates | P07 | – | ✅ |
| [P09](parts/P09_wiring_e2e.md) | A | Module wiring + end-to-end (**Phase A done**) | P08 | **U3** manual staging run (token) | ✅ (U3 open) |
| [P10](parts/P10_conversation.md) | B | Conversation: follow-ups + clarification replies | P09 | – | ⬜ |
| [P11](parts/P11_orchestrator_polish.md) | B | Orchestrator polish (router, WS parity) | P09 | – | ⬜ |
| [P12](parts/P12_evaluation.md) | B | Evaluation + hardening (≥ 150 golden, latency, roles, TZ) | P09 (P10) | tokens per role, DB TZ answer, prod volume | ⬜ |
| [P13](parts/P13_backend_handoff.md) | B | Backend hand-off note (optional) | P09 (P12) | review | ⬜ |
| [P14](parts/P14_export_pdf.md) | B | Analytics history + PDF export (`app/reporting`) | P09 | **U4** check a real PDF from the Docker image | ✅ (U4 open) |

**User actions:**
- **U1:** fresh EMPLOYER token → `TASKMGMT_TOKEN='…' python scripts/taskmgmt_capture.py`, then `python scripts/taskmgmt_sanitize.py --only cards_p0_s1000,tasks_list_p0_s1000`.
- **U2:** run `python scripts/eval_understanding.py` with `OPENAI_API_KEY` and paste the summary into P03.
- **U3:** manual `/v1/orchestrate` run against staging (recipe in P09).
- **U4:** in the Docker image (WeasyPrint + Pango + Noto fonts), ask a few EN/AR questions, export, download the PDF and check the layout and the Arabic shaping (recipe in P14).

---

## 8. Decisions and open questions

### 8.1 Decisions

| ID | Decision |
|---|---|
| D-1 | Staging base URL `https://stagingdev.geointime.com/taskmgmt`. |
| D-2 | Forward the token the orchestrator receives (stripping `Bearer`). Other info (employerId, timezone, …) comes from the request payload. |
| D-3 | Tokens shared with Claude are used for **read-only** calls only. |
| D-4 | Access follows the GeoInTime Roles & Permissions matrix (Task Management section). The legacy roles (employer/hr/accountant/product_manager) are deprecated. |
| D-5 | For role `EMPLOYER`, `user_id` is the employer (not an assignee). For other roles it's the employee/assignee id. |
| D-6 | Overdue = the API's `OVER_DUE` overlay = the row `overdue` flag. It's a flag, not a status category. |
| D-7 | Stale = open **and** (no human activity for N days **or** no status change for N days); N = 14. |
| D-8 | Done = `COMPLETED` only. Completion rate = COMPLETED ÷ total. |
| D-9 | Status breakdowns use **exact stored statuses counted from rows**, with "of which N overdue" as an overlay. `by-status` is used only for OVER_DUE / COMPLETED / total. |
| D-10 | Role authorities: SUPER_ADMIN, EMPLOYER (= SUPER_ADMIN access), HEAD_OF_OPERATION, SITE_SUPERVISOR, USER (employee), ACCOUNTANT, HR_ADMIN, with aliases (P02 `roles.py`). |
| D-11 | The role is read from the request's `role` field (`JWT_ENFORCE_REQUEST_MATCH=false` today). |
| D-12 | Internal endpoints are allowed, but all of them return 401 with user tokens, so they aren't used. |
| D-13 | Access rules are enforced **in our code**. Per-role server checks are recommended (P12), not blocking. |
| D-14 | Fixtures: URLs, phones and coordinates stripped; names kept. |
| D-15 | Doc structure: this PLAN + `question_bank.md` + `parts/`. |
| D-16 | The week starts **Sunday**. |
| D-17 | Ambiguous "today's / this week's tasks" = **scheduled in the period** (start ≤ end and due ≥ start). "Due…" / "started…" / "completed…" use those dates. |
| D-18 | Progress % = subtasks done/total, else checklist done/total, else 100 if COMPLETED, else unknown. |
| D-19 | For HEAD_OF_OPERATION / SITE_SUPERVISOR, "my tasks" = their whole scope; "assigned to me" / "I lead" narrows. USER = own tasks; EMPLOYER / SUPER_ADMIN = all. |
| D-20 | Stale "activity" = human actions only (list in P02 `COUNTED_ACTIVITY`). Client PIN events, escalations, client rejections and geofence flags don't count. |
| D-21 | `response_text` is plain text: no markdown, no task IDs. |
| D-22 | Structured results are in `result.data.results[]` (P09 contract). |
| D-23 | Separate model settings for understanding and answering, both defaulting to `OPENAI_MODEL`. |
| D-24 | Status groups: not_started · active · paused · waiting_client · in_review (DONE_PENDING, PENDING_VERIFICATION, PENDING_APPROVAL) · done. |
| D-25 | Drafts are excluded unless asked. Exception: board aggregates (R3) count whatever the board counts (P05). |
| D-26 | Production volume is unknown, so the defaults apply (rows 5,000, enrichment 150). Measured in P12. |
| D-27 | `result.data.debug` is the full, organized debug view of a request (every step P03–P08, every HTTP request, the filter funnel, the LLM attempts). It is off by default (`TASKS_ANALYZER_DEBUG`), never holds a token, header or raw API response, and changes no result. See `debug_response.md`. |
| D-28 | An answer must state what the data says. Besides the number check, an answer to data that is not empty must mention some of it (a figure, a group or a task title), and a Yes / No must agree with the data; otherwise it is retried once, then the template answers. The answering payload sends only the fields of each result's shape, and an empty result says `nothing_matched`. (A real answer was "There are no tasks in progress." next to a total of 34.) |

### 8.2 Open questions (none blocks Phase A)

| ID | Question | Needed by |
|---|---|---|
| Q-B4 | Timezone of `dueDateTime` / `startDateTime` / activity timestamps vs `approval.approvedAt` (the user is checking the DB). The hypothesis is encoded in `dates.py`. | P12 (task 7) |
| Q-C7 | The API never flags past-due `PENDING_APPROVAL` tasks as overdue. Is that intended? (We follow the flag.) | P12 |
| Q-D7 | Exact role strings clients will send (HEAD_OF_OPERATION vs HEAD_OF_OPERATIONS; USER vs EMPLOYEE). Aliases cover both. | P11 |
| Q-E4 | Should managers get `board/subtasks`? (Today they get 401, so we read details per task.) | P13 |
| Q-E5 | What does `cascade` do in `TaskFilterRequest`? | P13 |
| Q-E6 | Does `board/cards` work with `USER` (employee) tokens? If not, employees need another path. | P12 (task 6) |
| Q-F1 | Largest employer's task / site counts in production. | P12 (task 4) |

---

## 9. Recommended API changes (full note: P13)

- **P0 (correctness):**
  - a stable sort tiebreaker on paginated board endpoints;
  - fix the `GET /api/v1/tasks` filters and its speed;
  - `by-status` per stored status plus a separate overdue count;
  - one date format and TZ;
  - current employee names instead of stale task-stored names.
- **P1 (coverage):**
  - multi-value + date filters (`statuses[]`, `priorities[]`, `assigneeEmployeeIds[]`, due / start / completed / created ranges, `overdue`, `inactiveForDays`, `includeDrafts`, `leadEmployeeId`);
  - `site`, `lead`, `assignmentType`, `createdAt`, `lastActivityAt`, `statusChangedAt` and `completedAt` on cards;
  - a bulk activity summary;
  - `from` in `STATUS_CHANGED`.
- **P2 (capability):**
  - a generic aggregation endpoint (≤ 2 group-by dimensions, several metrics);
  - a cross-task status-change feed;
  - history snapshots for trends;
  - `board/subtasks` for manager roles.
- **P3 (quality of life):** caller-visible site / employee lookups that tell duplicate names apart; documented response schemas.

---

## 10. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Paging cards drops tasks | Never page cards (single page ≥ total, dedupe, `rows_incomplete` caveat); P13 #P0 |
| `by-status` overlap / folding gives wrong breakdowns | D-9; a planner test ensures status breakdowns never use buckets |
| Stale task-stored employee names | Resolve to IDs (aggregate names + profile names); filter by ID only |
| Mixed date formats / TZ | One parser; Q-B4 check in P12; regression test |
| N+1 enrichment (stale, completion time, subtasks) | Caps + time budget + caveats, ordered by due date; P13 bulk-activity ask |
| The LLM misreads the question | Catalog-rendered prompt, rulebook, verbatim few-shots, validation + one repair, golden eval gate (P03, P12) |
| Hallucinated numbers | Grounding check + template fallback (P08) |
| Data leakage across roles | Code-side scope enforcement (D-13). The request `role` isn't verified against the token today (D-11), so the server's token scoping is the real boundary; verify per role in P12 |
| Employees (USER) may not be able to call `board/cards` | Q-E6 in P12; a clean `ta.error.no_access` message meanwhile |
| Fixture drift after re-captures | Fixtures pinned to `20261003_080211`; only the new single-page files are added (`--only`); tests on them compute their expectations from the data |
