# P13: Backend hand-off note (optional)

**Phase B.** **Do not start before P09 is done.**
**Status:** ⬜ not started

## Goal

A standalone note for the Task Management backend team listing the API changes that would make the analyzer faster, cheaper and more exact. Every item includes the evidence from our captures.

## Prerequisites

- P12 done is recommended, so the note includes latency and volume numbers.

## Files

**Create:** `docs/tasks_analyzer/backend_requests.md`. Docs only; no code.

## Content (from PLAN.md §8, plus evidence)

1. **P0 correctness:**
   - stable sort tiebreaker on paginated board endpoints (53 of 269 tasks lost when paging at size 100);
   - fix the `GET /api/v1/tasks` filters;
   - `by-status` per stored status + a separate overdue count;
   - one date format and timezone;
   - current employee names (stale task-stored names).
2. **P1 coverage:**
   - multi-value and date filters on `TaskFilterRequest`;
   - `site`, `lead`, `assignmentType`, `createdAt`, `lastActivityAt`, `statusChangedAt` and `completedAt` on `TaskCardDto`;
   - a bulk activity summary;
   - `from` in the `STATUS_CHANGED` payload.
3. **P2 capability:**
   - a generic aggregation endpoint;
   - a cross-task status-change feed;
   - status history snapshots;
   - `board/subtasks` for manager roles.
4. **P3 quality:** site / employee lookups visible to the caller (with a field to tell duplicate names apart), and documented response schemas.

For each item: the problem (with a capture fixture reference), what we do today as a workaround, the requested change, and the analyzer benefit (which `question_bank.md` rows become ✅ or cheaper).

## Done checklist

- [ ] `backend_requests.md` is written and reviewed by the user.
- [ ] Status line and the PLAN.md index updated.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` §8, `docs/tasks_analyzer/api_notes.md` and `docs/tasks_analyzer/parts/P13_backend_handoff.md`. Write `docs/tasks_analyzer/backend_requests.md` as specified, citing fixture names as evidence. Don't change any code. Don't commit.
