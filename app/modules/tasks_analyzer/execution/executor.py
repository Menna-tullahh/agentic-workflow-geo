"""Runs query plans against the Task Management client and returns facts (never raw DTOs).

- Calls run concurrently through ONE request-scoped cache, so the same call is made once even when two queries
  (or two threads at the same moment) ask for it.
- Fetch errors become `ExecutionError`; enrichment is best effort and never raises.
"""
from __future__ import annotations

import threading
from concurrent.futures import Future, ThreadPoolExecutor
from dataclasses import replace
from datetime import timedelta
from typing import Any, Callable, Literal, Sequence, TypeVar

from app.integrations.taskmgmt import (
    TaskFilter,
    TaskMgmtAuthError,
    TaskMgmtBadRequest,
    TaskMgmtClient,
    TaskMgmtError,
    TaskMgmtNotFound,
)
from app.integrations.taskmgmt.client import RowsResult
from app.modules.tasks_analyzer.clock import Clock
from app.modules.tasks_analyzer.execution.normalize import (
    detail_from_details,
    enrich_fact,
    events_from_activity,
    fact_from_card,
    fact_from_list_row,
    with_site,
)
from app.modules.tasks_analyzer.models.facts import FetchResult, SubtaskFact, TaskFact
from app.modules.tasks_analyzer.models.plan import ApiCall, QueryPlan
from app.modules.tasks_analyzer.models.resolved import Caveat
from app.modules.tasks_analyzer.tracing import CallLog, summarize_result

T = TypeVar("T")
R = TypeVar("R")


class ExecutionError(RuntimeError):
    def __init__(self, kind: Literal["no_access", "unavailable", "bad_request"], message: str = "") -> None:
        super().__init__(message or kind)
        self.kind = kind


def _to_execution_error(exc: TaskMgmtError) -> ExecutionError:
    if isinstance(exc, TaskMgmtAuthError):
        return ExecutionError("no_access", str(exc))
    if isinstance(exc, TaskMgmtNotFound):
        return ExecutionError("bad_request", "task_not_found" if (exc.path or "").endswith("/details") else "not_found")
    if isinstance(exc, TaskMgmtBadRequest):
        return ExecutionError("bad_request", str(exc))
    return ExecutionError("unavailable", str(exc))  # TaskMgmtUnavailable and anything else the client raises


class Executor:
    def __init__(self, client: TaskMgmtClient, *, settings: Any, clock: Clock, timezone: str,
                 log: CallLog | None = None) -> None:
        self._client = client
        self._log = log           # debug tracing only (TASKS_ANALYZER_DEBUG); never changes behavior
        self._settings = settings
        self._clock = clock
        self._tz = timezone
        self._started = clock.now()
        self._lock = threading.Lock()
        self._cache: dict[str, Future] = {}
        self._calls = 0
        self._max_enrich: dict[int, int] = {}  # per query: the cap its plan asked for

    @property
    def calls_made(self) -> int:
        """Client calls actually made (cache hits are not counted)."""
        return self._calls

    @property
    def elapsed_ms(self) -> int:
        return int((self._clock.now() - self._started).total_seconds() * 1000)

    # ------------------------------------------------------------------ cache and concurrency

    def _run(self, call: ApiCall) -> Any:
        """The cached client call. The first caller makes it; any other caller (even a concurrent one) waits for it."""
        key = call.cache_key
        with self._lock:
            future = self._cache.get(key)
            owner = future is None
            if owner:
                future = Future()
                self._cache[key] = future
                self._calls += 1
        if owner:
            record = self._log.begin(call) if self._log is not None else None
            try:
                result = self._dispatch_logged(call, record)
                future.set_result(result)
                if record is not None:
                    record.update(outcome="ok", result=summarize_result(result))
            except BaseException as exc:  # noqa: BLE001 - every waiter gets the same outcome
                future.set_exception(exc)
                if record is not None:
                    record.update(outcome="error", error={"type": type(exc).__name__, "status": getattr(exc, "status", None),
                                                          "message": str(exc)[:200]})
        elif self._log is not None:
            self._log.hit(call)
        return future.result()

    def _dispatch_logged(self, call: ApiCall, record: dict | None) -> Any:
        if record is None or self._log is None:
            return self._dispatch(call)
        with self._log.running(record):
            return self._dispatch(call)

    def _dispatch(self, call: ApiCall) -> Any:
        flt = TaskFilter(**call.filter)
        match call.op:
            case "cards":
                return self._client.task_cards(flt)
            case "task_list":
                return self._client.task_list_all()
            case "counts_status":
                return self._client.counts_by_status(flt)
            case "counts_priority":
                return self._client.counts_by_priority(flt)
            case "counts_site":
                return self._client.counts_by_site(flt)
            case "counts_employee":
                return self._client.counts_by_employee(flt)
            case "details":
                return self._client.task_details(call.task_id or "")
            case "activity_log":
                return self._client.activity_log(call.task_id or "")
        raise ValueError(f"unknown op: {call.op}")

    def _map(self, fn: Callable[[T], R], items: Sequence[T]) -> list[R]:
        """`fn` over `items` concurrently, results in input order; the first failure (in input order) is raised."""
        if len(items) <= 1:
            return [fn(item) for item in items]
        workers = max(1, int(self._settings.tasks_concurrency))
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(fn, item) for item in items]
            return [future.result() for future in futures]

    # ------------------------------------------------------------------ fetch

    def fetch(self, qp: QueryPlan) -> FetchResult:
        if qp.enrichment is not None:
            self._max_enrich[qp.query_index] = qp.enrichment.max_tasks
        try:
            return self._fetch(qp)
        except TaskMgmtError as exc:
            raise _to_execution_error(exc) from exc

    def _fetch(self, qp: QueryPlan) -> FetchResult:
        ops = [call.op for call in qp.calls]
        if ops and all(op == "details" for op in ops):  # R1, or R2 with a target
            detail = detail_from_details(self._run(qp.calls[0]), tz=self._tz)
            subtasks = detail.subtasks if qp.strategy == "R2" else ()
            return FetchResult(query_index=qp.query_index, facts=(detail.task,), subtasks=subtasks, detail=detail)
        if ops and all(op.startswith("counts_") for op in ops):  # R3a / R3b
            results = self._map(self._run, list(qp.calls))
            return FetchResult(query_index=qp.query_index, facts=(),
                               counts={call.tag: result for call, result in zip(qp.calls, results)})
        return self._fetch_rows(qp)

    def _cards(self, call: ApiCall) -> RowsResult:
        return self._run(call)

    def _fetch_rows(self, qp: QueryPlan) -> FetchResult:
        caveats: list[Caveat] = []
        base_total: int | None = None
        facts: list[TaskFact]

        if qp.site_tagging == "list_endpoint" or any(call.op == "task_list" for call in qp.calls):
            facts, found = self._list_facts()
            caveats += found
        elif qp.site_tagging == "per_site":
            facts, found, fell_back = self._per_site_facts(qp)
            caveats += found
            if fell_back:
                caveats.append(Caveat(code="slow_site_lookup"))
        else:
            cards_calls = [call for call in qp.calls if call.op == "cards"]
            results = self._map(self._cards, cards_calls)
            facts, seen = [], set()
            for call, result in zip(cards_calls, results):
                caveats += self._incomplete(result)
                if call.tag == "base":
                    base_total = result.total  # exact count for the base call's server filter
                for row in result.rows:
                    if row.id not in seen:
                        seen.add(row.id)
                        facts.append(fact_from_card(row, tz=self._tz))

        max_rows = int(self._settings.tasks_max_rows)
        if len(facts) > max_rows:
            caveats.append(Caveat(code="rows_capped", params={"kept": max_rows, "total": len(facts)}))
            facts = facts[:max_rows]
        return FetchResult(query_index=qp.query_index, facts=tuple(facts), caveats=_dedupe(caveats), base_total=base_total)

    @staticmethod
    def _incomplete(result: RowsResult) -> list[Caveat]:
        if result.incomplete:
            return [Caveat(code="rows_incomplete", params={"got": len(result.rows), "total": result.total})]
        return []

    def _list_facts(self) -> tuple[list[TaskFact], list[Caveat]]:
        """Every task from the slow list endpoint (it knows sites). Its server filters are broken: nothing is pushed."""
        result = self._run(ApiCall(op="task_list", tag="base"))
        return [fact_from_list_row(row, tz=self._tz) for row in result.rows], self._incomplete(result)

    def _per_site_facts(self, qp: QueryPlan) -> tuple[list[TaskFact], list[Caveat], bool]:
        """Cards have no site, so ask once per site (each call filtered to that site) and tag the rows."""
        limit = int(self._settings.tasks_max_site_calls)
        cards_calls = [call for call in qp.calls if call.op == "cards"]
        plans: list[tuple[ApiCall, list[Any]]] = []
        for call in cards_calls:
            counts = self._run(ApiCall(op="counts_site", filter=call.filter, tag="sites"))
            sites = [item for item in counts.items if item.count > 0]
            if len(sites) > limit:  # too many calls: one slow list call is cheaper
                facts, caveats = self._list_facts()
                return facts, caveats, True
            plans.append((call, sites))

        site_calls = [(ApiCall(op="cards", filter={**call.filter, "siteIds": [site.key]}, tag=f"site:{site.key}"), site)
                      for call, sites in plans for site in sites]
        results = self._map(lambda pair: self._run(pair[0]), site_calls)
        facts: list[TaskFact] = []
        caveats: list[Caveat] = []
        seen: set[str] = set()
        for (_, site), result in zip(site_calls, results):
            caveats += self._incomplete(result)
            for row in result.rows:
                if row.id not in seen:  # a task seen at two sites keeps the first
                    seen.add(row.id)
                    facts.append(with_site(fact_from_card(row, tz=self._tz), site.key, site.label))
        return facts, caveats, False

    # ------------------------------------------------------------------ enrich

    def enrich(self, fr: FetchResult, task_ids: Sequence[str], kind: Literal["activity", "details"]) -> FetchResult:
        """Looks up the given tasks (already chosen and ordered by the caller) and returns a NEW result with their
        facts enriched. Best effort: a failed or too-late call is skipped and reported, never raised."""
        cap = self._max_enrich.get(fr.query_index, int(self._settings.tasks_max_enrich))
        ids = list(dict.fromkeys(task_ids))
        caveats: list[Caveat] = []
        candidates = len(ids)
        if len(ids) > cap:
            caveats.append(Caveat(code="enrichment_capped", params={"checked": cap, "candidates": len(ids)}))
            ids = ids[:cap]

        deadline = self._started + timedelta(seconds=float(self._settings.tasks_time_budget_s))
        op = "activity_log" if kind == "activity" else "details"
        workers = max(1, int(self._settings.tasks_concurrency))
        skipped = failed = 0
        results: dict[str, Any] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            submitted: list[tuple[str, Future]] = []
            for task_id in ids:
                if self._clock.now() >= deadline:  # not started in time: skipped
                    skipped += 1
                    continue
                submitted.append((task_id, pool.submit(self._run, ApiCall(op=op, task_id=task_id, tag="enrich"))))
            for task_id, future in submitted:
                try:
                    results[task_id] = future.result()
                except TaskMgmtError:
                    failed += 1
        if failed or skipped:
            caveats.append(Caveat(code="enrichment_partial", params={"failed": failed + skipped}))
        if self._log is not None:
            self._log.enrichment({
                "query_index": fr.query_index, "kind": kind, "candidates": candidates, "cap": cap, "checked": len(ids),
                "looked_up": len(submitted), "skipped_time_budget": skipped, "failed": failed, "task_ids": ids})

        facts: list[TaskFact] = []
        subtasks: list[SubtaskFact] = list(fr.subtasks)
        known = {s.id for s in subtasks}
        for fact in fr.facts:
            payload = results.get(fact.id)
            if payload is None:
                facts.append(fact)
            elif kind == "activity":
                facts.append(enrich_fact(fact, events_from_activity(payload, tz=self._tz), approved_at=None))
            else:
                detail = detail_from_details(payload, tz=self._tz)
                enriched = enrich_fact(fact, detail.events, approved_at=detail.approved_at)
                if enriched.site_id is None and detail.task.site_id is not None:
                    enriched = with_site(enriched, detail.task.site_id, detail.task.site_name or "")
                facts.append(enriched)
                subtasks += [s for s in detail.subtasks if s.id not in known]
                known.update(s.id for s in detail.subtasks)
        return replace(fr, facts=tuple(facts), subtasks=tuple(subtasks), caveats=_dedupe([*fr.caveats, *caveats]))


def _dedupe(caveats: Sequence[Caveat]) -> tuple[Caveat, ...]:
    out: list[Caveat] = []
    for caveat in caveats:
        if caveat not in out:
            out.append(caveat)
    return tuple(out)
