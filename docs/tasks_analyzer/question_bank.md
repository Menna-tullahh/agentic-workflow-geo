# Question bank and coverage matrix

The question families the analyzer must answer in this phase (*Status & Progress* and *Overdue & Stale*). It's used by:
- P03 (golden set: every family needs items);
- P05 (planner strategy per family);
- P12 (final support marks).

**Legend:**
- ✅ supported with current APIs (cheap);
- 🟡 supported with extra cost or caveats (activity-log enrichment N+1, details per task, or the slow list endpoint);
- ⛔ needs an API change (§8 of PLAN.md). The analyzer answers with a clear limitation.

**Strategies** (P05):
- **R1** detail;
- **R2** subtasks;
- **R3a / R3b** board aggregates;
- **R5** rows from one `board/cards` page;
- **+R6** activity enrichment.

**Rules** = rulebook ids in P03 (U01–U35).

**Every family accepts these modifiers:**
- who: "my" (D-19), "assigned to me", "I lead", or a named employee;
- where: site;
- priority; status;
- time window: `scheduled` by default (D-17), or due / start / completed / updated;
- sort / limit;
- language: EN / AR.

## A. Status & Progress (`topic = status_progress`)

| ID | Example questions | Mapping (shape · metrics · filters · group_by) | Plan | Rules | Support |
|---|---|---|---|---|---|
| SP-01 | "What's the status of my tasks?" · "Breakdown of tasks by status" · «كم مهمة عندي في كل حالة؟» | breakdown · task_count, share_pct, overdue_count (overlay) · — · status | R5 (D-9) | U13 U17 | ✅ |
| SP-02 | "How many tasks are in progress / on hold / not started?" | metric · task_count · status = X | R5 | U10 U19 | ✅ |
| SP-03 | "Which tasks are awaiting client response?" · "Show my on-hold tasks" | list · status = X | R5 | U10 U21 | ✅ |
| SP-04 | "How many tasks are waiting for approval / verification?" · "What's pending review?" | metric/list · status_category = in_review (or the exact status) | R5 | U08 | ✅ |
| SP-05 | "What % of my tasks are completed?" · "Completion rate at site X" | metric · completion_rate · (site) | R3a | U15 U19 | ✅ |
| SP-06 | "How many of this week's tasks are done?" · "Completion rate of tasks due this month" | metric · completion_rate · window scheduled / due_date | R5 (client-side window) | U23 | ✅ |
| SP-07 | "How many tasks did we complete today / this week?" | metric · completed_count · window completed_date | R5 + R6 | U09 | 🟡 |
| SP-08 | "How far along is 'HVAC Zone 2'?" · "What's left on task X?" | detail · target_task | R1 | U11 | ✅ |
| SP-09 | "How are my in-progress tasks progressing?" · "Which tasks are under 50% done?" | list · status / category · progress_pct lt 50 | R5 | U10 U21 | ✅ |
| SP-10 | "What's the average progress of open tasks?" | metric · avg_progress_pct · open | R5 | U07 | ✅ |
| SP-11 | "How many urgent tasks are open?" · "Status of the high-priority tasks" | metric · task_count · priority + open / breakdown status · priority | R3a / R5 | U07 U10 | ✅ |
| SP-12 | "Status at <site>?" · "Tasks per site" · "Which site completed the most?" | breakdown · site filter or group_by site · sort / limit | R3b (counts) / R5 (statuses, per-site) | U15 U17 | ✅ |
| SP-13 | "How is Ahmed doing on his tasks?" · "Who has the most tasks in progress?" · "Tasks per employee" | breakdown · group_by assignee or an assignee filter | R3b / R5 | U15 U16 | ✅ |
| SP-14 | "Status breakdown per site" · "Done vs open per employee" | breakdown · group_by [site, status] / [assignee, status_category] | R5 (per-site calls) | U17 | ✅ |
| SP-15 | "What's scheduled today and what state is it in?" · "This week's tasks by status" | breakdown/list · window scheduled | R5 | U23 | ✅ |
| SP-16 | "How many subtasks are done in X?" · "Which subtasks are still open?" · "My subtasks" | subject subtask · subtask_status · target_task | R2 | U25 | ✅ one task / 🟡 many |
| SP-17 | "How much of the checklist is done for X?" | detail | R1 | U11 | ✅ |
| SP-18 | "Do I have any tasks on hold?" · "Is anything pending approval?" | metric · yes_no | R5 | U20 | ✅ |
| SP-19 | "Give me an overview of my tasks" · "Daily briefing" · «ملخص مهامي» | summary (status_progress preset: status · headline · today · in_review) | R5 + R3a | U12 U27 U28 | ✅ |
| SP-20 | "Compare Maadi and Fayoum" · "Ahmed vs Sara completion" | breakdown · site / assignee in [A, B] · group_by that dimension | R3b / R5 | U22 | ✅ |
| SP-21 | "Are we completing more than last week?" · "Completion trend" | out_of_scope · trend_history | limitation | U32 | ⛔ |
| SP-22 | "Tasks I lead" · "Team vs individual tasks" | lead = @me / group_by assignment_type | R5 (lead) / R5 list endpoint (assignment type) | U13 | ✅ lead / 🟡 assignment type (slow endpoint) |
| SP-23 | "How many draft tasks?" | metric · is_draft is_true | R5 | U19 | ✅ (D-25) |
| SP-24 | "What's the status of task X?" · "Who's working on X?" | detail | R1 | U11 U15 | ✅ |

## B. Overdue & Stale (`topic = overdue_stale`)

| ID | Example questions | Mapping | Plan | Rules | Support |
|---|---|---|---|---|---|
| OS-01 | "How many tasks are overdue?" · «كم مهمة متأخرة؟» | metric · overdue_count | R3a | U01 U19 | ✅ |
| OS-02 | "Which tasks are overdue?" · "Show the late tasks" | list · is_overdue · sort days_overdue desc | R5 | U01 U21 | ✅ |
| OS-03 | "What's the most overdue task?" · "Top 5 late tasks" | list · is_overdue · limit 1 / 5 | R5 | U18 | ✅ |
| OS-04 | "How late are they?" · "Average days overdue" · "Overdue by more than 3 days" | metric/breakdown · avg/max_days_overdue · days_overdue gt 3 · overdue_bucket | R5 | U02 | ✅ |
| OS-05 | "Who has the most overdue tasks?" · "Does Ahmed have overdue tasks?" | breakdown · overdue_count by assignee / metric yes_no | R3b / R5 | U16 U20 | ✅ |
| OS-06 | "Which site has the most overdue tasks?" | breakdown · overdue_count by site | R3b | U17 | ✅ |
| OS-07 | "Overdue urgent tasks" · "Overdue by priority" | list · priority + overdue / breakdown by priority | R5 / R3b | U01 | ✅ |
| OS-08 | "What share of open tasks are overdue?" | metric · overdue_rate | R3a | U01 | ✅ |
| OS-09 | "What's due in the next 2 days?" · "What's about to be late?" | list · window due_date next_n_days / is_due_soon | R5 | U05 | ✅ |
| OS-10 | "Which tasks due today haven't started?" | list · status NOT_STARTED · window due_date today | R5 | U23 | ✅ |
| OS-11 | "Which tasks should have started but haven't?" | list · is_late_start | R5 | U06 | ✅ |
| OS-12 | "Which tasks haven't been updated in a week?" · "What's stale?" · «مهام بدون أي تحديث» | list · is_stale · stale_after_days | R5 + R6 | U03 | 🟡 |
| OS-13 | "Tasks on hold for more than 5 days" · "Pending approval for over 2 days" · "Waiting on the client > 48 h" | list · status + days_in_status gt N | R5 + R6 | U04 | 🟡 |
| OS-14 | "Who has the most stale tasks?" | breakdown · stale_count by assignee | R5 + R6 | U03 U16 | 🟡 |
| OS-15 | "Which subtasks are overdue?" · "Overdue subtasks in task X" | subject subtask · is_overdue · target_task | R2 | U25 | ✅ one task / 🟡 many |
| OS-16 | "Of the overdue tasks, how many haven't started?" | metric/breakdown · is_overdue + status (real stored status) | R5 | U01 U10 | ✅ |
| OS-17 | "Am I late on anything?" · "Is anything overdue at site X?" | metric · overdue_count · yes_no | R3a | U01 U20 | ✅ |
| OS-18 | "How many tasks were completed late this month?" · "My on-time rate" | metric · completed_late_count / on_time_rate · window completed_date | R5 + R6 | U09 | 🟡 |
| OS-19 | "Is the overdue backlog growing?" | out_of_scope · trend_history | limitation | U32 | ⛔ |
| OS-20 | "When is X due / how long until it's overdue?" | detail | R1 | U11 | ✅ |
| OS-21 | "Overdue report" · "What needs my attention?" | summary (overdue_stale preset: headline · by_priority · oldest · due_soon · stale) | R3a + R5 + R6 | U27 | ✅ / 🟡 (stale section) |

## C. Out of scope (polite message + a hint at a supported question)

| Kind | Examples | Outcome | Rules |
|---|---|---|---|
| Write actions | "mark X done", "reassign X to Sara", "create a task" | out_of_scope `write_action` | U30 |
| Other domains | attendance, working hours, payroll, shifts, leaves | out_of_scope `not_tasks` | U31 |
| Trends / history | "more than last week", "is it getting worse" | out_of_scope `trend_history` | U32 |
| Predictions / workload balancing / performance ranking beyond counts | "who will miss the deadline", "rebalance the workload" | out_of_scope `other` (future scopes) | — |
