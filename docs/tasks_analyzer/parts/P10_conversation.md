# P10: Conversation (follow-ups + clarification replies)

**Phase B.** **Do not start before P09 is done.**
**Status:** ⬜ not started

## Goal

Make the analyzer multi-turn:
- **follow-ups** like "and the urgent ones?" or «وفي الفيوم؟» refine the previous request;
- **clarification replies** ("2", "the first one", "internet plus 1") finish the pending request without asking again;
- short follow-ups must reach `tasks_analyzer`, not the knowledge assistant.

## Prerequisites

- P01–P09 done.
- The P03 schema already has `is_follow_up`, and the few-shots FS21–FS24 are already written with `phase: "B"`.

## Files

**Create:**
```
app/modules/tasks_analyzer/memory.py
tests/tasks_analyzer/test_memory.py
tests/tasks_analyzer/test_conversation_e2e.py
```

**Modify:**
- `understanding/prompt.py`: `previous` is rendered into CONTEXT; `include_follow_ups=True` when a previous request exists.
- `understanding/extractor.py`: accept `previous` and `pending`.
- `understanding/canonicalizer.py`: drop the `no_follow_up` default when there is a previous request.
- `resolution/resolver.py`: reuse `last_entities`.
- `graph.py`: load and save memory; pending fast path.
- `app/orchestrator/nodes/routing.py`: LAST_MODULE context + forced route.
- `app/core/config.py`.
- `tests/tasks_analyzer/golden/questions.yaml`: add ≥ 20 follow-up items with `previous`.

## Settings

```python
tasks_memory_ttl_min: int = Field(default=30, alias="TASKS_MEMORY_TTL_MIN")
```

## Contracts (`memory.py`)

```python
MEMORY_KEY = "tasks_analyzer"

class PendingClarification(BaseModel):
    kind: Literal["entity", "intent"]
    field: str | None                       # site / assignee / lead / task
    query_index: int | None
    raw_value: str | None                   # the name the user typed
    options: list[EntityRef]                # numbered 1..n as shown to the user
    request: CanonicalRequest               # the request waiting for the answer
    asked_at: str

class TasksMemory(BaseModel):
    last_request: CanonicalRequest | None = None
    last_entities: dict[str, dict[str, list[str]]] = {}   # kind → {normalized name → [ids]}
    pending: PendingClarification | None = None
    updated_at: str | None = None

def load(state_memory: Mapping[str, Any], *, now: datetime, ttl_min: int) -> TasksMemory      # expired → empty
def save_request(state_memory: dict, mem: TasksMemory, request: CanonicalRequest, entities: list[EntityRef], *, now: datetime) -> dict
def set_pending(state_memory: dict, mem: TasksMemory, pending: PendingClarification, *, now: datetime) -> dict
def clear_pending(state_memory: dict, mem: TasksMemory, *, now: datetime) -> dict
def is_fresh(mem: TasksMemory, *, now: datetime, ttl_min: int) -> bool
```

The graph returns the updated `state_memory`; routes already persist it.

## Behavior rules

1. **Load:** the graph loads `TasksMemory` at the start of `tasks_analyzer.understand`. Expired memory (older than the TTL) behaves as empty.
2. **Pending fast path** (before any LLM call): if `mem.pending` exists and the message is a reply, resolve it deterministically:
   - **a number** "1" … "n" (ASCII or Arabic-Indic, optionally "#2", "number 2", «رقم 2»);
   - **an ordinal** "first / second / third / last", «الأول / الثاني / الثالث / الأخير»;
   - **a label** that matches one option via P04 `pick` (min score 0.8).

   On a hit: replace the pending field's value with the chosen id, mark it as already resolved, clear `pending`, and continue at **resolve** with `pending.request`. No LLM #1 call.

   On a miss: clear `pending` and run normal understanding with the pending request as `previous`.
3. **Follow-ups:**
   - With a fresh `last_request`, the user prompt includes `previous request: <compact JSON of last_request>` and the system prompt enables U33 / U34 and the Phase B few-shots.
   - If the LLM sets `is_follow_up=true`, the canonicalizer keeps it.
   - If it sets `is_follow_up=true` but there is no previous request, it's forced to false.
4. **Entity reuse:** when a follow-up keeps a filter value whose normalized name is in `last_entities`, resolution reuses those ids without calling the directory.
5. **Save:** after an `analytics` answer, `save_request` stores the canonical request and its entities. A clarification from P04 stores `pending` (`kind="entity"`) with the options as numbered. A clarification from P03 stores `pending` (`kind="intent"`) with an empty options list.
6. **At most one clarification round:** if a reply to a pending clarification still doesn't resolve, answer with the best default (the first option, if any) and add the assumption `ta.assume.picked_first_option`; otherwise give a limitation. Never ask twice in a row.
7. **Router (`routing.py`):**
   - **Forced route:** if `state_memory.tasks_analyzer.pending` exists and is fresh, force-route to `tasks_analyzer`, like the existing standalone-agent force-route.
   - **Context hint:** else if `tasks_analyzer.updated_at` is within the TTL, add to the router user prompt `LAST_MODULE: tasks_analyzer` and `LAST_QUESTION: <source_text>`, plus the rule: "If the message is a short follow-up about the same tasks (and…, what about…, only…, those…), route to tasks_analyzer."

## i18n keys

| key | EN | AR |
|---|---|---|
| `ta.assume.picked_first_option` | I went with "{name}". | اخترت "{name}". |

Also change the Phase A suffix "Please reply with the full name." in the `ta.clarify.which_*` keys to "Reply with the number or the full name." / «اكتب الرقم أو الاسم كاملًا.»

## Tests

| Test | Assertion |
|---|---|
| `test_memory_ttl` | `updated_at` 31 min ago → empty |
| `test_pending_number_reply` | pending site options [a, b]; reply «٢» → resolves b; 0 LLM #1 calls |
| `test_pending_label_reply` | reply "internet plus 1" → that option |
| `test_pending_miss_runs_llm` | reply "how many are overdue?" → normal understanding, pending cleared |
| `test_followup_urgent` | previous FS10; FakeLLM returns FS21 → list of overdue urgent tasks; `is_follow_up` True |
| `test_followup_entity_reuse` | previous resolved "maadi"; follow-up keeps site → no `counts_by_site` call |
| `test_router_forced_when_pending` | pending present → intent tasks_analyzer without calling the router LLM |
| `test_router_context_hint` | fresh `updated_at` → router prompt contains `LAST_MODULE: tasks_analyzer` |
| `test_no_double_clarification` | a second unresolved reply → answer with `picked_first_option` |
| golden | ≥ 20 follow-up items added; `eval_understanding.py` handles `previous` |

## Done checklist

- [ ] All tests pass; the golden eval re-run with follow-ups is ≥ 90 % overall.
- [ ] Status line and the PLAN.md index updated.

## Kickoff prompt

> Read `docs/tasks_analyzer/PLAN.md` and `docs/tasks_analyzer/parts/P10_conversation.md`. Confirm P09 is ✅ in the index first. Implement memory, the pending fast path, follow-ups and the router hints exactly. Stop and ask before changing a contract. Run `python -m pytest tests -q`, paste the summary and update the status line. Don't commit.
