# P11: Orchestrator polish

**Phase B.** **Do not start before P09 is done.**
**Status:** ⬜ not started

## Goal

Small changes outside the analyzer that make routing and transport more reliable:
- a better router description of the two topics, with Arabic examples;
- WebSocket / HTTP parity of integration args;
- an optional, safe no-LLM behavior in other modules.

## Prerequisites

- P09 done (P10 is recommended first).

## Files

**Modify:**
- `app/orchestrator/nodes/routing.py`: in `ROUTER_SYSTEM_PROMPT`, replace the `tasks_analyzer` bullet.
- `app/api/ws.py`: pass the same integration args as `routes.py`: `employee_api_base_url`, `shift_api_base_url`, `taskmgmt_api_base_url`, `workplan_*`.
- *(optional)* `app/llm/service.py` + callers: no-key path. See rule 3.

**Create:** `tests/orchestrator/test_routing_prompt.py`, `tests/api/test_ws_args.py`.

## Behavior rules

1. **The router bullet** (verbatim):
   > `- tasks_analyzer: questions that ANALYZE existing tasks (read-only): status breakdowns, progress/completion, counts per site/employee/priority, overdue/late tasks, due soon, not started on time, stale/no activity, stuck in a status, completed late, task/subtask progress. Examples: "how many tasks are overdue?", "status of tasks at Maadi", "who has the most tasks in progress?", «كم مهمة متأخرة؟», «ما المهام التي لم يتم تحديثها منذ أسبوع؟», «نسبة إنجاز مهام موقع المعادي». NOT for creating/updating tasks, attendance, shifts or workplans.`
2. **`ws.py`:** build `initial_state` with exactly the same keyword args as `routes.py` (a test compares the two call sites through a small shared helper `_initial_state_kwargs(settings, req, authorization)` in a new `app/api/common.py`; both routes use it).
3. *(Optional, decide with the user)* `LLMService.infer_structured` without a client currently returns router JSON for every model. Change it to return `(LLMResult(parse_ok=False, error="llm_not_configured"), None)` for any `output_model` other than `Intent`, keeping the current `Intent` behavior. Then confirm each caller handles `None` (knowledge assistant, workstyle extractors). Skip this rule if the user prefers not to touch shared code.

## Tests

| Test | Assertion |
|---|---|
| `test_router_prompt_mentions_both_topics` | the prompt contains "overdue", "stale" and «متأخرة» |
| `test_ws_and_http_same_kwargs` | the helper is used by both; it includes `taskmgmt_api_base_url` |
| `test_llm_no_key_non_intent_returns_none` *(if rule 3 is done)* | `infer_structured(..., output_model=AnalyticsRequest)` without a key → None |

## Done checklist

- [ ] Tests pass; manual check: an Arabic overdue question routes to `tasks_analyzer`.
- [ ] Status line and the PLAN.md index updated.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P11_orchestrator_polish.md`. Confirm P09 is ✅ first. Implement rules 1–2, and ask me before doing rule 3. Run `python -m pytest tests -q`, paste the summary and update the status line. Don't commit.
