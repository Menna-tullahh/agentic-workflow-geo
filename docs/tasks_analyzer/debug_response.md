# The debug view of the response (`result.data.debug`)

When something looks wrong, you should not have to read logs. Switch the debug view on and **the response itself tells you
what happened at every step**: what the LLM understood, which names were resolved to which IDs, the plan, every HTTP request
that was sent to the Task Management API (with its status and timing), how many rows survived each filter, and what the
answering LLM saw and said.

## 1. Turning it on

| Setting | Default | Effect |
|---|---|---|
| `TASKS_ANALYZER_DEBUG` | `false` | `true` → `result.data.debug` is filled for **every** outcome (answer, clarification, limitation, out of scope, error). `false` → `debug` is `null` and nothing is collected. |
| `TASKS_ANALYZER_DEBUG_PROMPTS` | `false` | `true` → also include the full **system prompt** of the understanding step (about 24,000 characters). Without it you get its size, hash and the size of each section. It is a debug option too: **setting only this one also switches the view on.** |

Put the main switch in `.env` (`TASKS_ANALYZER_DEBUG=true`) and **restart the API** (the settings are read once, at start-up).
The view is in `result.data.debug` of both `POST /v1/orchestrate` and the WebSocket, because both return the same `result`.

**`debug` is `null`? Check, in this order:**
1. The start-up log (`logs/app.log`) has one line per start: `tasks_analyzer: debug view ON …` or
   `tasks_analyzer: debug view OFF (result.data.debug is null); set TASKS_ANALYZER_DEBUG=true …`. It tells you what the
   running process actually read.
2. The line in `.env` is exactly `TASKS_ANALYZER_DEBUG=true` (not only `…_DEBUG_PROMPTS`, not `…_DEBUG = true` in another
   file). The `.env` that counts is the one in the folder the API is started from.
3. The API was restarted after the change (a `--reload` server restarts when code changes, but it does not notice a
   change of `.env` by itself in every setup).
4. An environment variable of the same name wins over `.env`. Run `echo %TASKS_ANALYZER_DEBUG%` (cmd) or
   `$env:TASKS_ANALYZER_DEBUG` (PowerShell) in the shell that starts the API.

> **Do not switch it on for end users.** It shows IDs, the exact API requests and the model's prompts. It is meant for
> developers and for staging. It never contains a token, a header or a raw API response (see §6).

## 2. Which question → which section

| You wonder… | Look at |
|---|---|
| Did it fail, and where did it stop? | `overview.kind`, `pipeline[].status`, `error` |
| How long did each step take? | `pipeline[].elapsed_ms`, `timeline`, `compute.queries[].timings_ms` |
| What did the LLM turn my question into? | `understanding.attempts[].llm_request`, then `understanding.canonical_request` |
| Why did it ask me to repeat or clarify? | `understanding.attempts[].validation.issues`, `understanding.outcome`; or `resolution.status` / `options` |
| Which language / role / "today" did it use? | `request` |
| Which site or employee did «Maadi» / «Ahmed» become? | `resolution.entities`, `resolution.queries[].filters` (IDs and labels) |
| Which strategy answers it and which API calls are planned? | `plan.queries[]`, `plan.preview` |
| **Which backend APIs were called, with what, and what came back?** | **`api_calls.lines`** (one readable line per call, both stages together). Full detail: `execution.http.requests` and `resolution.lookups.http.requests`; the logical calls: `execution.calls` |
| Was a call retried, cached or slow? | `execution.http.summary`, `requests[].will_retry`, `calls[].cache` |
| Why is the list empty / the number smaller than the board? | `compute.queries[].funnel` (rows left after each filter), `compute.queries[].counts` |
| Did the activity log get checked for all candidates? | `execution.enrichment`, `compute.queries[].enrichment`, caveats in `compute…result.caveats` |
| What did the answering LLM see, and was its text refused? | `answer.payload`, `answer.attempts[]` |
| Which settings and models were in effect? | `settings` |
| What happened in the orchestrator around it? | `audit` |

## 3. Layout

```
debug
├─ schema_version        1
├─ overview              one glance: question, outcome, timings, LLM / HTTP counts, warnings
├─ pipeline              the road the question took, P03 → P08, with a status per step
├─ api_calls             EVERY call made to the backend (Task Management API), one readable line each
├─ timeline              per graph node: when it started, how long, how it ended
├─ request               P02/P09  what came in, role scope, clock, thresholds
├─ understanding         P03      language, model, every LLM attempt, the canonical request
├─ resolution            P04      scope, entities (IDs), resolved queries, look-up requests
├─ plan                  P05      strategy and planned calls per query
├─ execution             P06+P01  logical calls, enrichment, and every HTTP request
├─ compute               P07      rows fetched, the funnel of filters, timings, result summary
├─ answer                P08      what the LLM saw, every attempt, the final text
├─ error                 only when the graph ended with an error
├─ settings              effective non-secret settings and the models used
└─ audit                 the audit events of this request
```

A section is **absent** when its step was not reached (a clarification from the resolver has no `plan`, `execution`,
`compute` or `answer`). `pipeline` says so explicitly.

### `overview`
`question`, `language`, `kind` (`analytics` / `clarification` / `limitation` / `out_of_scope` / `unavailable` / `error`),
`ok`, `reason` (i18n key), `finished_in` (the graph node that produced the final message), `total_ms`,
`llm_calls {understand, answer}`, `http {requests, retried, errors, total_ms}` (name look-ups + data calls),
`logical_calls {made, cache_hits}`, `queries`, `strategies` (e.g. `["R5"]`),
`results [{query, strategy, shape, interpretation, totals, matching_rows, groups}]`, and `warnings`: plain sentences about
anything unusual (more than one LLM call, validation issues, HTTP retries or errors, the template replacing the LLM text,
caveats such as `rows_capped`).

### `api_calls` — "which backend API was called?"
The one place to look. It merges the two stages that talk to the Task Management API: the **name look-ups** of the resolve
step (`[resolve]`) and the **data calls** of the run step (`[execute]`).

```json
"api_calls": {
  "base_url": "https://stagingdev.geointime.com/taskmgmt",
  "requests": 2, "retried": 0, "errors": 0, "total_ms": 21,
  "lines": [
    "[resolve] #1 POST /api/v1/tasks/board/by-site?page=0&size=1000 → 200 · 17 rows · 12 ms",
    "[execute] #1 POST /api/v1/tasks/board/by-status {\"siteIds\":[\"68309059…\"]} → 200 · 6 rows · 9 ms"
  ],
  "by_route": { "POST /api/v1/tasks/board/by-site": { "requests": 1, "statuses": {"200": 1}, "…": "…" } },
  "full_detail_in": ["resolution.lookups.http.requests", "execution.http.requests"]
}
```

A line reads `#<n> <METHOD> <path>?<query> <body> → <status> · <rows> rows · <ms> ms`; a retried attempt adds
`attempt 1/3, retrying`; the per-task activity-log look-ups are collapsed into one line
(`#2-#123 GET …/activity-log?id=<task id> ×122 → 200 ×122 · 40 ms in total`). The numbering restarts in each stage.
Full URL = `base_url` + the path in the line. When no backend call was made (a clarification from the understanding step,
a role block) `lines` is empty.

### `pipeline`
Always six entries: `understand` (P03), `resolve` (P04), `plan` (P05), `execute` (P06), `compute` (P07), `answer` (P08).
Each has `status`, `elapsed_ms` and a one-line `summary`.

| status | meaning |
|---|---|
| `ok` | the step ran and handed over |
| `stopped` | the step ended the request with a message (clarification, limitation, out of scope) |
| `error` | the step failed (see `error`) |
| `not_reached` | an earlier step ended the request |

`plan`, `execute` and `compute` all run inside the `tasks_analyzer.run` node; their times are measured separately.

### `understanding` (P03)
- `language {detected, locale, rule}`, `model`, `llm_calls`.
- `outcome {kind, message_key, message_text, out_of_scope_reason}`.
- `attempts[]`: one per LLM call (at most 3):
  `attempt`, `purpose` (`extract`, `retry` for an identical second try after a failed parse, `repair` after validation issues),
  `user_prompt`, `llm_output {sha256, preview, parse_ok, error}`,
  `llm_request` (**the AnalyticsRequest the LLM filled in**, before any fix; `null` if it could not be parsed),
  `validation {issues, coercions}` (what the checker found and what it silently corrected).
- `canonical_request`: the request after canonicalization: defaults added (`origin: "default"`), summary expanded, filters
  normalized. This is what the rest of the pipeline works with.
- `defaults_applied`, `system_prompt {chars, sha256, sections, text}` (`text` only with `TASKS_ANALYZER_DEBUG_PROMPTS`).

### `resolution` (P04)
`status` (`ok`, `clarify`, `limitation`, or `failed` when the look-up itself failed), `message_key`, `message_params`,
`field`, `options` (the choices offered), `scope {role, kind, user_id, employer_id, site_ids, assignee_id}`,
`entities` (every site / employee / task found, with ID and task count), `queries` (the resolved queries: filters with
`values` = IDs, `labels` = names, `origin`; absolute time windows in UTC; defaults; caveats) and
`lookups {directory_calls, client, http}` (the requests made only to find names).

### `plan` (P05)
`queries[]`: `strategy` (`R1` detail, `R2` subtasks, `R3a` totals, `R3b` grouped counts, `R5` rows) and `strategy_label`,
`calls[] {op, endpoint, filter, task_id, tag}` (the body that will be sent), `site_tagging`, `pushed_fields` (applied by
the server), `residual_fields` (applied client-side), `enrichment {kind, reasons, max_tasks}`, `notes`.
Also `preview` (the readable lines) and `elapsed_ms`. Enrichment look-ups are decided later, so they are not in `calls`.

### `execution` (P06 + P01)
- `client`: base URL, language, timeouts, page size, retries, and `authorization {present, sent_with_bearer_prefix}`
  (must be `false`: the gateway rejects `Bearer`).
- `limits`: time budget, row cap, enrichment cap, concurrency, site-call cap, aggregate switches.
- `stats {logical_calls_made, cache_hits, http_requests, http_retried, http_errors, executor_ms}`.
- `calls[]`: the **logical** calls, in the order they started. `seq`, `op`, `tag`, `cache` (`miss` / `hit`),
  `filter` / `task_id`, `elapsed_ms`, `outcome`, `result` (rows / total / incomplete, or group counts, or event count),
  `error`, and `http` (the numbers of the HTTP attempts it made). **Per-task look-ups are grouped** into one entry
  (`tag: "enrich"`: `count`, `ok`, `failed`, `failures`, `seq`…`seq_last`).
- `enrichment[]`: per query: `candidates`, `cap`, `checked`, `looked_up`, `skipped_time_budget`, `failed`, `task_ids`.
- `http`: **every request that went out**:
  - `summary {requests, retried, errors, total_ms, by_route}` (per route: counts, `statuses`, total and max ms);
  - `lines[]`: **one readable line per request**, e.g.
    `#1 POST /api/v1/tasks/board/cards?page=0&size=1000 {"excludeStatuses":["COMPLETED"]} → 200 · 269 rows · 12 ms`
    (a retry shows `attempt 1/3, retrying`; the per-task look-ups are collapsed into one line:
    `#2-#123 GET /api/v1/tasks/activity-log?id=<task id> ×122 → 200 ×122 · 40 ms in total`);
  - `requests[]`: `n`, `call` (the `seq` of the logical call), `method`, `path`, `params`, `body`, `attempt` / `max_attempts`,
    `status` (`null` = no response), `error`, `will_retry`, `elapsed_ms`, `response` (a summary: `rows`, `totalElements`,
    `lastPage`, `total`, `error_message`);
  - `omitted`: how many attempts are not listed (only the first 200 are; the summary counts all).

The numbering (`n`, `#…`) restarts for the name look-ups (`resolution.lookups.http`) and for the data calls
(`execution.http`), because they are two stages.

To repeat a call in Postman: base URL (`execution.client.base_url`) + `path`, the `params` as the query string, the
`body` as JSON, and the wrapped token (without `Bearer`) in `Authorization`.

### `compute` (P07)
`queries[]`: `query_index`, `strategy`, `topic`, `shape`, `subject`, `section`,
`timings_ms {fetch, enrich, compute}`,
`facts {fetched, by_status}` (rows before any filter),
`enrichment {kind, reasons, candidates, enriched_facts}`,
`funnel[]` (**rows left after each step**: `fetched`, then one entry per filter with `field`, `op`, `values`, `origin`
(`llm` or `default`), then the time window with its UTC `start` / `end`),
`counts {tag: {groups, total, counts}}` for aggregate strategies (the server's own numbers),
`detail {subtasks, events}` for a single-task question,
and `result` (the numbers of the ResultSet without rows: `interpretation`, `row_count_total`, `group_count_total`, `shown`,
`totals`, `yes_no`, `caveats`, `definitions_used`, `defaults_applied`, `data_as_of`).

### `answer` (P08)
`source` (`llm` / `template`), `grounding` (`pass`, `retry_pass`, `fallback`, `skipped`), `llm_calls`, `bad_numbers`,
`issues` (why the last answer was refused: `missing_figures` = it ignored data that is not empty, `yes_no_mismatch`,
`empty_answer`),
`model`, `llm_configured`, `final_text`, `follow_ups`, `scope_sentence`, `topic_guidance`,
`payload` (**exactly the ID-free JSON the LLM received**), `system_prompt`, `max_list_position_allowed`, and
`attempts[]`: `retry_note` (the second attempt carries "These numbers are not in the data…"), `user_prompt_chars`,
`returned {response_text, follow_ups}` (what the LLM said, **including text that was refused**), `error`
(`parse_failed`, `exception: <Type>`), `cleaned_text`, `bad_numbers`, `issues`, `accepted`.
When the first answer was refused, `overview.warnings` says so ("the first answer was refused and rewritten (problems:
['missing_figures'])") and the second attempt's prompt ends with the real figures.

### `error`
Only when `kind` is `error`: `node`, `step` (`execute` for a failed API call, otherwise the first step of the node),
`exception`, `kind` (`no_access` / `unavailable` / `bad_request`), `message` and `cause {exception, status, path, message}`
for our own service errors (so a 401 shows its status and path), and `where` (the last four frames: `file:line function`).
For any other exception **only its type and location** are shown, never its message.

## 4. How the pieces point at each other

- `execution.http.requests[].call` → `execution.calls[].seq` (for grouped look-ups: `seq` ≤ call ≤ `seq_last`).
- `execution.calls[].http` → `execution.http.requests[].n`.
- `plan.queries[].calls[]` are the planned calls; `execution.calls[]` are what actually ran (plus enrichment, minus cache hits).
- `compute.queries[].query_index` ↔ `plan.queries[].query_index` ↔ `data.results[].query_index`.
- `compute…funnel[-1].rows` equals `result.row_count_total` for row strategies.

## 5. Size

A typical answer is 15–30 KB. A question that checks the activity log of about 120 tasks is about 60 KB (most of it the
list of HTTP requests). At most 200 HTTP attempts are listed, and per-task look-ups are grouped, so it stays bounded.

## 6. What is never in it

- **No token, no headers.** The client's observer is given the method, path, params, body, status, timing and a small
  summary of the response, never the request headers. `authorization` is shown only as `present` and bearer-prefix flags.
- **No raw API responses**, only counts (rows, totals) and the group counts of aggregate calls.
- **No secrets from settings:** only `tasks_*` and `taskmgmt_*` keys whose names don't contain `token`, `secret`, `password`
  or `key`.
- **No exception messages** for unexpected errors (they could contain data).
- It **does** show IDs (they are also in `data.results`), the user's own question, entity names and the prompts. That is
  why it is off by default.

## 7. How it is built (for developers)

- `debug_report.DebugTrace` is created per node from `state["tasks_analysis"]["debug"]`; each node calls
  `trace.put(section, lambda: …)` (the lambda only runs when debugging is on) and `trace.finish(outcome)`.
  Between nodes the data lives in `tasks_analysis["debug"]` as plain JSON; the final node assembles the view
  (`debug_report.assemble`) and removes it from `tasks_analysis`.
- `tracing.CallLog` (thread-safe, one per stage) collects the HTTP attempts (fed by `TaskMgmtClient.observe`) and the
  executor's logical calls. With debugging off no `CallLog`, no observer and no trace exist.
- Hooks that exist only for this: `TaskMgmtClient.observe()` / `describe()`, `Executor(log=…)`,
  `run_all(trace=…)`, `UnderstandResult.attempts` / `system_prompt`, `AnswerResult.trace`, `LLMService.model`.
  None of them changes a result; tests assert that.
- Adding a section: write a `*_section()` function in `debug_report.py`, `put` it from the node, add it to the list in
  `assemble`, and extend `tests/tasks_analyzer/test_debug_trace.py`.
