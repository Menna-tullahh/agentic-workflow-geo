# P12: Evaluation + hardening

**Phase B.** **Do not start before P09 is done** (P10 recommended first).
**Status:** ⬜ not started

## Goal

Measure the analyzer on real staging data at scale, tune caps and settings with evidence, verify role scoping, and close the remaining risks.

## Prerequisites

- P09 done (P10 for the follow-up items).
- A fresh staging token per role when possible (EMPLOYER required; HEAD_OF_OPERATION, SITE_SUPERVISOR and USER recommended, D-13).

## Files

**Create:**
```
scripts/eval_end_to_end.py             runs golden questions through the real graph against staging (read-only)
docs/tasks_analyzer/eval_report.md     results, latency, decisions taken
```

**Modify:**
- `tests/tasks_analyzer/golden/questions.yaml`: extend to ≥ 150 items (≥ 30 AR, ≥ 20 follow-ups, ≥ 10 out-of-scope / ambiguous, every rule U01–U35, every family ≥ 2).
- `docs/tasks_analyzer/question_bank.md`: final support marks.
- Settings defaults, where the evidence says so.

## Tasks

1. **Understanding eval:** run `scripts/eval_understanding.py` on the full golden set. Fix the prompt, rulebook or few-shots (never the contracts) until it reaches ≥ 90 % overall, ≥ 85 % per family and ≥ 85 % on Arabic. Record before/after in `eval_report.md`.
2. **End-to-end eval** (`eval_end_to_end.py`, read-only, uses `TaskMgmtClient`):
   - For each golden analytics item, run the full graph with the real LLMs and the staging token.
   - Record: kind, strategy per query, HTTP calls, enrichment counts, caveats, latency (understand / resolve / run / answer), grounding outcome, and the answer text.
   - Compare against an "oracle": numbers computed directly from a single `board/cards` page with the same definitions.
   - Report mismatches.
3. **Latency budget:** target p95 ≤ 8 s per question without enrichment and ≤ 15 s with enrichment. Tune `TASKS_CONCURRENCY`, `TASKS_MAX_ENRICH` and `TASKS_TIME_BUDGET_S`.
4. **Volume (D-26):** record the largest employer's task and site counts (ask the user for production numbers). Set `TASKS_MAX_ROWS` and `TASKS_MAX_ENRICH` defaults accordingly.
5. **Drafts on aggregates:** check whether board aggregates include drafts on an employer that has drafts. If they do and it matters, set `TASKS_USE_AGGREGATES=false` or exclude those cases.
6. **Per-role captures (D-13):** run `scripts/taskmgmt_capture.py` with each role token. Verify:
   - (a) `board/cards` works for `USER` (if not, document it and plan an employee path);
   - (b) `by-site` for SITE_SUPERVISOR returns only their sites;
   - (c) HEAD_OF_OPERATION sees all.

   Update `api_notes.md` and, if needed, the resolver scope rules.
7. **TZ check (Q-B4):** with the user's DB answer, confirm or fix `dates.py` `LOCAL_FIELDS` / `UTC_FIELDS`. Add a regression test using one task whose DB values are known.
8. **Log and PII review:** read `logs/app.log` and `logs/audit.jsonl` after the eval. There must be no tokens, no full payloads, and no answer texts beyond the configured preview.

## Done checklist

- [ ] `eval_report.md` has: eval scores, latency table, caps chosen, role findings, TZ outcome.
- [ ] `question_bank.md` support marks are final.
- [ ] Status line and the PLAN.md index updated.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P12_evaluation.md`. Confirm P09 is ✅ first. Start with task 1 (extend the golden set, then run the eval). For anything that needs a token, the DB or production numbers, stop and ask me. Never call non-read endpoints. Write the results to `docs/tasks_analyzer/eval_report.md`. Don't commit.
