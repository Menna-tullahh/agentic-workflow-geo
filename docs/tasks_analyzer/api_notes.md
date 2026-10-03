# Task Management API: verified behavior

**Sources:** captures `20261003_073428` and `20261003_080211` (staging, token authority `EMPLOYER`, employer with 269 tasks / 17 sites / 70 employees).
**Fixtures:** `tests/fixtures/taskmgmt/*.json` come from the second capture (see `_source.json`) and are sanitized by `scripts/taskmgmt_sanitize.py`. Each file is `{name, request, status, elapsed_ms, response}`; `manifest.json` adds pagination notes.

---

## 1. Access

| Item | Verified |
|---|---|
| Base URL (staging) | `https://stagingdev.geointime.com/taskmgmt` |
| Auth header | `Authorization: <wrapped token>`, **without** `Bearer` (`Bearer …` → 401) |
| Extra headers | none required (`clientid` not needed); `language: en\|ar` optional |
| Token lifetime | 5 minutes (staging) |
| 401 for `EMPLOYER` | `GET board/statistics`, `GET home-summary`, `POST board/subtasks` (with or without filters), `POST status-counts-by-site`, `GET active-count`, `GET tasks/summary` |
| 401 body | `{"error":{"errorMessage":"Access denied, Unauthorized request!"}}` |

### Latency (staging)

| Call | Time |
|---|---|
| `board/*` aggregates, `details`, `activity-log` | 80–300 ms |
| `board/cards`, all 269 rows in one page | **250–270 ms** |
| `GET /api/v1/tasks`, 100 rows | 1.5–2.6 s |
| `GET /api/v1/tasks`, all 269 rows | **6–7 s** |

## 2. Envelopes

| Endpoint family | Shape |
|---|---|
| `POST board/cards` | `{date, content:{data:[TaskCard]}, totalElements, totalPages, firstPage, lastPage}` |
| `POST board/by-status` | `{date, content:{total, data:[{groupData:"<STATUS>", count}]}}` |
| `POST board/by-priority` | `{date, content:{data:[{groupData:"<PRIORITY>", count}]}}` (no `total`) |
| `POST board/by-site` | `{date, content:{data:[{groupData:{id,name}, count}]}, totalElements, totalPages, firstPage, lastPage}` |
| `POST board/by-employee` | same as by-site; `groupData:{id, name, image, lead}` |
| `GET tasks/details`, `GET tasks/activity-log`, `GET lookups/enums` | `{date, content:{data: …}}` |
| `GET lookups/sites/employees?siteId` | `{date, content:{data:[{id, name, image, imagePresignedUrl, workStyle}]}}` (e.g. `workStyle: "WORK_PLAN"`) |
| `GET /api/v1/tasks` | `{date, content:{data: <Spring Page>}}`, i.e. `content.data.{content[], totalElements, totalPages, number, size, first, last, numberOfElements, empty}` |

`date` in envelopes is UTC server time.

## 3. Status semantics

**Exact stored statuses (all 269 rows):** `COMPLETED 145, NOT_STARTED 74, IN_PROGRESS 35, ON_HOLD 6, PENDING_VERIFICATION 6, AWAITING_CLIENT_RESPONSE 2, PENDING_APPROVAL 1`. No `DONE_PENDING` and no drafts in this data set.

**`OVER_DUE` is not stored.** `status: OVER_DUE` (filter or bucket) selects tasks with `overdue: true`: 123 tasks, all keeping their real status (`NOT_STARTED 74, IN_PROGRESS 35, ON_HOLD 6, PENDING_VERIFICATION 6, AWAITING_CLIENT_RESPONSE 2`).

**The overdue flag excludes `PENDING_APPROVAL`.** The only `PENDING_APPROVAL` task is due 2026-09-29, yet `overdue: false` on 2026-10-03. `PENDING_VERIFICATION` tasks past their due date *are* overdue. Completed tasks are never overdue. (`DONE_PENDING` is unknown: there's no data.)

**`by-status` buckets:** `IN_PROGRESS 43, OVER_DUE 123, ON_HOLD 6, NOT_STARTED 74, PENDING_APPROVAL 1, COMPLETED 145` (sum 392, `total` 269).
- `OVER_DUE` is an overlay counted on top of each task's own bucket.
- The **`IN_PROGRESS` bucket folds in `PENDING_VERIFICATION` and `AWAITING_CLIENT_RESPONSE`**: 35 + 6 + 2 = 43. `DONE_PENDING` is presumably folded too (no data).
- **Decision D-9:** status breakdowns count rows. `by-status` is trusted only for `OVER_DUE`, `COMPLETED` and `content.total`.

## 4. Filters (`TaskFilterRequest`)

| Filter | `board/cards` | `board/by-*` | `GET /tasks` |
|---|---|---|---|
| `status` (incl. `OVER_DUE`) | ✅ | ✅ | ❌ broken |
| `excludeStatuses` | ✅ (`[COMPLETED]` → 124 = 269 − 145) | not tested | not tested |
| `priority` | ✅ | ✅ (`by-status` HIGH → total 45) | not tested |
| `siteIds` (one or many) | ✅ 101 = the site's count; every returned row is at that site | ✅ `by-status` one site → 101; two sites → 191 = 101 + 90; `by-employee` → 30 employees | ❌ broken (page of 5 → 1 row; `totalElements` stays 269) |
| `assigneeEmployeeId` | ✅ 46 = the employee's `by-employee` count; every row has that assignee | ✅ `by-status` → total 46 | — |
| combined (`assigneeEmployeeId` + `status: OVER_DUE`) | ✅ 14 = `by-employee {status: OVER_DUE}` count | — | — |
| `employeeName` | ⚠️ case-insensitive substring on the **assignee name stored on each task** (Arabic works: «محمد» → 51). Those stored names can be stale: the employee whose ID filter gives 46 tasks gets only 41 by name, because 5 tasks store her ID under the name "Omar". | — | — |
| `search` | ✅ case-insensitive substring on title, Arabic works («لا» → "لا", "هلا") | — | — |
| `groupBy` | changes order, not a clean sort | — | — |
| `cascade` | unknown (ask the backend) | | |

**Rule:** filter by IDs (`assigneeEmployeeId`, `siteIds`), never by `employeeName`.

## 5. Pagination (important)

| Row source | Paging at size 100 | Single page (`size=300` and `size=1000`) |
|---|---|---|
| `board/cards` | 269 rows but only **216 unique: 53 duplicates and 53 tasks never returned** | **269 / 269 unique, ~250 ms** |
| `GET /api/v1/tasks` | 269 / 269 unique (stable) | 269 / 269 unique, 6–7 s |

- `page` is 0-based. A page size of at least 1000 is accepted.
- **Client rule:** always fetch `board/cards` as one page: request `size = TASKMGMT_PAGE_SIZE` (≥ 1000). If `totalElements > rows returned`, re-request once with `size = totalElements`. Still short → dedupe and add a `rows_incomplete` caveat. Never page `board/cards`.
- `by-site` / `by-employee` are paginated aggregates (`by-employee`: 70 employees over 2 pages of 50, no overlap seen). Fetch with a large `size` too.

## 6. Row payloads

**`TaskCard`** (`board/cards`): `id, title, priority, status, overdue, draftFlag, assignees[{id,name,lead}], subLocation, startDateTime, dueDateTime, subtaskDoneCount, subtaskTotalCount, hasSubtaskInProgress, checklistDoneCount, checklistTotalCount`. **No site and no `assignmentType`.** The lead is identifiable via `assignees[].lead`.

**`GET /api/v1/tasks` row:** adds `site{id,name}`, `shift`, `assignmentType` (`INDIVIDUAL 214, TEAM 55`), `lead{…}`, `leadEmployeeId`, `recurringIndicator`; dates are arrays.
```json
{"id": "…69ed8", "title": "prestart and complete check", "priority": "HIGH", "status": "AWAITING_CLIENT_RESPONSE",
 "overdue": true, "site": {"id": "…", "name": "maadi"}, "startDateTime": [2026, 6, 30, 15, 21, 12],
 "dueDateTime": [2026, 7, 2, 15, 21, 18], "assignmentType": "INDIVIDUAL", "leadEmployeeId": "…"}
```
Every task has a site, a start and a due date in this data set.

**`details`:** `site`, `subtasks[]` (status, `dueDateTime` (optional, may be null), assignee), `activityLog[]` (identical to the activity-log endpoint), `approval{approvedByEmployeeId, approvedByName, approvedAt[array]}`, `createdBy.role`, `execution{…}`, `subtaskDoneCount/TotalCount`.

**Activity log row:** `{id, taskId, subtaskId, actionType, actor{id,name,role}, timestamp, payload, latitude, longitude}`, ordered oldest → newest.
- `STATUS_CHANGED.payload`: `{"to": "<STATUS>", …}` (extras: `subtasksPaused`, `reason`, `awaitingClientVerification`). **No `from`.**
- `SUBTASK_STATUS_CHANGED.payload`: `{"from", "to", "subtaskId"}`.
- **Completion events:** `APPROVED` (supervisor approval) and `COMPLETED_BY_OVERRIDE` (`payload.missingRequirements[]`). Both coincide with `details.approval.approvedAt` (shifted by 3 h, see §7).
- Action types seen: `TASK_CREATED, TASK_UPDATED, STATUS_CHANGED, SUBTASK_ADDED, SUBTASK_STATUS_CHANGED, CHECKLIST_ITEM_CHECKED, PHOTO_UPLOADED, PHOTO_DELETED, COMMENT_ADDED, CHECKPOINT_CONFIRMED, ASSIGNEE_CHANGED, CLIENT_PIN_SENT, CLIENT_PIN_FAILED, CLIENT_PIN_VERIFIED, APPROVED, COMPLETED_BY_OVERRIDE`.

## 7. Dates and time zones (`Q-B4`, user checking the DB)

| Where | Format |
|---|---|
| cards, details, subtasks, activity log | `"YYYY-MM-DD HH:mm:ss"` |
| `GET /tasks` dates, `approval.approvedAt` | array `[y, m, d, h, mi, s(, ns)]` |

**Evidence:**
- `dueDateTime` / `startDateTime` have identical values in cards (string) and `GET /tasks` (array).
- In 4 of 5 tasks, the activity-log `TASK_CREATED` time is within 1–2 minutes of the task's start/due time-of-day (forms default to "now"). So **due/start values and activity-log timestamps share one basis.**
- `approval.approvedAt` is consistently **3 h earlier** than the matching `APPROVED` / `COMPLETED_BY_OVERRIDE` activity entry (`10:44:48` vs `13:44:48`; `19:55:54` vs `22:55:55`). 3 h = Africa/Cairo summer offset.
- **Working hypothesis:** due/start/activity values are in the employer's local TZ (Cairo); `approvedAt` is UTC. One outlier task (created 3 h after its due time) is consistent with a task whose due date was set in the past.

All parsing goes through one `parse_api_datetime(value, tz, *, field)` helper, so confirming or correcting this is a one-place change.

## 8. Lookups and resolution data

- `lookups/enums`: `taskStatus` (9), `subtaskStatus` (4), `taskPriority` (4), `assignmentType`, `photoEvidenceType`, `clientVerificationStatus`, `clientVerificationMethod`, `clientPinFallbackReason`, `noteType`, `commentType`.
- **Site names aren't unique** ("another site" ×2, "internet plus" ×2). Arabic site names exist (`مسجد محمد محجوب`).
- **Employee names differ between sources:**
  - `by-employee` / `employeeName` use the **task-stored** assignee names.
  - `lookups/sites/employees` returns the **current profile** name. For the same ID: "Omar abdelhady" vs "Omaaaar abdelhady".
  - Resolution should index every name seen per ID (task snapshot names + profile names) and then filter by ID.
- `by-employee`: 70 employees; counts sum past the total (multi-assignee). `lookups/sites/employees` for one site: 38 employees (includes employees without tasks).

## 9. Internal endpoints

`status-counts-by-site`, `active-count` and `tasks/summary` all return 401 with a user token, so they aren't used (D-12).
