"""Turns a CanonicalRequest into an executable ResolvedRequest, or into a clarification / limitation message.

Order of the rules: role check (no HTTP) → scope → per query: group_by limits, window, filters, target task.
The first problem stops the whole resolution (one clarification per turn). Client errors (`TaskMgmtError`)
from the directory are not caught here: the caller (P09) turns them into a user message.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from zoneinfo import ZoneInfo

from app.modules.tasks_analyzer.models.request import CanonicalFilter, CanonicalQuery, CanonicalRequest
from app.modules.tasks_analyzer.models.resolved import (
    Caveat,
    EntityRef,
    ResolutionOutcome,
    ResolvedFilter,
    ResolvedQuery,
    ResolvedRequest,
    ResolvedWindow,
    Scope,
)
from app.modules.tasks_analyzer.resolution.directory import EntityDirectory
from app.modules.tasks_analyzer.resolution.messages import format_suggestions
from app.modules.tasks_analyzer.resolution.text_match import MatchResult, pick
from app.modules.tasks_analyzer.semantic.catalog import label
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from app.modules.tasks_analyzer.semantic.roles import RoleScope
from app.modules.tasks_analyzer.semantic.time_windows import resolve_period

DEFAULT_TIMEZONE = "Africa/Cairo"
TASK_MIN_SCORE = 0.6
TASK_RETRY_MIN_WORD = 3
MAX_OPTIONS = 5
_LABEL_KIND = {
    "status": "status", "status_category": "category", "priority": "priority",
    "subtask_status": "subtask_status", "assignment_type": "assignment_type",
}


@dataclass(frozen=True)
class ResolveContext:
    now: datetime
    timezone: str
    user_id: str
    employer_id: str
    role_scope: RoleScope
    week_start: str
    thresholds: Thresholds
    entity_min_score: float


class _Stop(Exception):
    """Ends the resolution early with a clarification or limitation outcome."""

    def __init__(self, outcome: ResolutionOutcome) -> None:
        super().__init__(outcome.message_key)
        self.outcome = outcome


def _limitation(key: str, **params: str) -> _Stop:
    return _Stop(ResolutionOutcome(status="limitation", request=None, message_key=key, message_params=params))


def _clarify(key: str, field: str, options: list[EntityRef], **params: str) -> _Stop:
    return _Stop(ResolutionOutcome(status="clarify", request=None, message_key=key, message_params=params,
                                   field=field, options=options[:MAX_OPTIONS]))


def _zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except Exception:  # unknown or empty zone name: fall back to the default
        return ZoneInfo(DEFAULT_TIMEZONE)


class _Resolver:
    def __init__(self, canonical: CanonicalRequest, ctx: ResolveContext, directory: EntityDirectory) -> None:
        self.canonical = canonical
        self.ctx = ctx
        self.directory = directory
        self.lang = canonical.language
        self.entities: dict[tuple[str, str], EntityRef] = {}
        self.scope = self._scope()

    # ------------------------------------------------------------------ scope

    def _scope(self) -> Scope:
        rs = self.ctx.role_scope
        kind = rs.scope
        site_ids = [s.id for s in self.directory.sites()] if kind == "sites" else None
        return Scope(
            role=rs.role, kind=kind,  # type: ignore[arg-type]  ("none" never gets here)
            user_id=self.ctx.user_id, employer_id=self.ctx.employer_id, site_ids=site_ids,
            assignee_id=self.ctx.user_id if kind == "own" else None,
        )

    def _remember(self, *refs: EntityRef) -> None:
        for ref in refs:
            self.entities.setdefault((ref.kind, ref.id), ref)

    # ------------------------------------------------------------------ entities

    def _site_values(self, value: str, caveats: list[Caveat]) -> tuple[list[str], list[str]]:
        result = pick(value, self.directory.sites(), min_score=self.ctx.entity_min_score)
        refs = self._chosen(result, value, "site", "ta.clarify.which_site", "ta.clarify.site_not_found", caveats)
        if self.ctx.role_scope.role == "SITE_SUPERVISOR" and self.scope.site_ids is not None:
            if any(ref.id not in self.scope.site_ids for ref in refs):
                raise _limitation("ta.limit.site_not_in_scope", name=value)
        return [r.id for r in refs], [r.name for r in refs]

    def _employee_values(self, field: str, value: str, caveats: list[Caveat]) -> tuple[list[str], list[str]]:
        if value == "@me":
            return [self.ctx.user_id], ["@me"]
        min_score = self.ctx.entity_min_score
        result = pick(value, self.directory.employees(), min_score=min_score)
        if result.status == "none":  # the name may exist only in the current profile names
            profile = pick(value, self.directory.profile_employees(), min_score=min_score)
            result = profile if profile.status != "none" else MatchResult("none", [], result.options or profile.options)
        if self.ctx.role_scope.role == "USER" and result.status in ("ambiguous", "none"):
            # An employee must not learn colleagues' names from the options / suggestions.
            raise _limitation("ta.limit.own_tasks_only")
        refs = self._chosen(result, value, field, "ta.clarify.which_employee", "ta.clarify.employee_not_found", caveats)
        if self.ctx.role_scope.role == "USER" and any(ref.id != self.ctx.user_id for ref in refs):
            raise _limitation("ta.limit.own_tasks_only")
        return [r.id for r in refs], [r.name for r in refs]

    def _chosen(self, result: MatchResult, value: str, field: str, which_key: str, not_found_key: str,
                caveats: list[Caveat]) -> list[EntityRef]:
        if result.status == "ambiguous":
            raise _clarify(which_key, field, result.options, name=value)
        if result.status == "none":
            raise _clarify(not_found_key, field, [], name=value,
                           suggestions=format_suggestions(result.options, self.lang))
        if result.status == "duplicates":
            kind = "site" if field == "site" else "employee"
            caveats.append(Caveat(code=f"{kind}_name_duplicated", params={"name": value, "count": len(result.chosen)}))
        self._remember(*result.chosen)
        return list(result.chosen)

    # ------------------------------------------------------------------ one query

    def _filter(self, f: CanonicalFilter, caveats: list[Caveat]) -> ResolvedFilter:
        values: list[str] = []
        labels: list[str] = []
        if f.field == "site":
            for value in f.values:
                ids, names = self._site_values(value, caveats)
                values += ids
                labels += names
        elif f.field in ("assignee", "lead"):
            for value in f.values:
                ids, names = self._employee_values(f.field, value, caveats)
                values += ids
                labels += names
        elif f.field in _LABEL_KIND:
            values = list(f.values)
            labels = [label(_LABEL_KIND[f.field], v, self.lang) for v in f.values]  # type: ignore[arg-type]
        else:  # bools, numbers, title: unchanged, labelled as themselves
            values = list(f.values)
            labels = list(f.values)
        return ResolvedFilter(field=f.field, op=f.op, values=values, labels=labels, origin=f.origin)

    def _window(self, q: CanonicalQuery) -> ResolvedWindow | None:
        tw = q.time_window
        if tw is None:
            return None
        period = resolve_period(tw.preset, now=self.ctx.now, tz=_zone(self.ctx.timezone),
                                week_start=self.ctx.week_start, n_days=tw.n_days,
                                from_date=tw.from_date, to_date=tw.to_date)
        return ResolvedWindow(on=tw.on, preset=tw.preset, start=period.start, end=period.end,
                              label_en=period.label_en, label_ar=period.label_ar)

    def _task(self, text: str) -> EntityRef:
        rows = self.directory.search_tasks(text)
        if not rows:  # retry once with the longest word
            words = [w for w in text.split() if len(w) >= TASK_RETRY_MIN_WORD]
            longest = max(words, key=len) if words else None
            if longest and longest != text:
                rows = self.directory.search_tasks(longest)
        result = pick(text, rows, min_score=TASK_MIN_SCORE)
        if result.status == "match":
            self._remember(result.chosen[0])
            return result.chosen[0]
        if result.status in ("ambiguous", "duplicates"):
            options = result.options or result.chosen
            raise _clarify("ta.clarify.which_task", "task", options, name=text)
        raise _clarify("ta.clarify.task_not_found", "task", [], name=text)

    def query(self, q: CanonicalQuery) -> ResolvedQuery:
        if "assignee" in q.group_by and self.ctx.role_scope.role == "USER":
            raise _limitation("ta.limit.no_team_view")
        caveats: list[Caveat] = []
        window = self._window(q)
        filters = [self._filter(f, caveats) for f in q.filters]
        target = self._task(q.target_task) if q.target_task else None
        return ResolvedQuery(
            index=q.index, section=q.section, topic=q.topic, shape=q.shape, subject=q.subject,
            metrics=list(q.metrics), filters=filters, window=window, group_by=list(q.group_by), sort=q.sort,
            limit=q.limit, yes_no=q.yes_no, target_task=target,
            stale_after_days=q.stale_after_days or self.ctx.thresholds.stale_after_days,
            defaults_applied=list(q.defaults_applied), caveats=caveats,
        )


def resolve(canonical: CanonicalRequest, ctx: ResolveContext, directory: EntityDirectory) -> ResolutionOutcome:
    # 1. Role first: no access means no HTTP call at all.
    if ctx.role_scope.scope == "none":
        return ResolutionOutcome(status="limitation", request=None, message_key="ta.limit.role_no_access")
    try:
        resolver = _Resolver(canonical, ctx, directory)
        queries = [resolver.query(q) for q in canonical.queries]
    except _Stop as stop:
        return stop.outcome
    request = ResolvedRequest(
        language=canonical.language, timezone=ctx.timezone, now=ctx.now, scope=resolver.scope,
        summary_topic=canonical.summary_topic, queries=queries, entities=list(resolver.entities.values()),
    )
    return ResolutionOutcome(status="ok", request=request, message_key=None)
