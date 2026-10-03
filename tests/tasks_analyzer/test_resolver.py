from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from app.core.i18n import t
from app.modules.tasks_analyzer.clock import FIXTURE_NOW
from app.modules.tasks_analyzer.models.request import (
    AnalyticsQuery,
    AnalyticsRequest,
    CanonicalRequest,
    Filter,
    TimeWindow,
    UnderstandContext,
)
from app.modules.tasks_analyzer.models.resolved import EntityRef
from app.modules.tasks_analyzer.resolution.directory import EntityDirectory
from app.modules.tasks_analyzer.resolution.resolver import ResolveContext, resolve
from app.modules.tasks_analyzer.semantic.definitions import Thresholds
from app.modules.tasks_analyzer.semantic.roles import scope_for
from app.modules.tasks_analyzer.understanding.canonicalizer import canonicalize
from tests.helpers.fixtures import load_fixture

CAIRO = ZoneInfo("Africa/Cairo")
BY_SITE = ("POST", "/api/v1/tasks/board/by-site")
BY_EMPLOYEE = ("POST", "/api/v1/tasks/board/by-employee")
SITE_EMPLOYEES = ("GET", "/api/v1/lookups/sites/employees")
CARDS = ("POST", "/api/v1/tasks/board/cards")
EMPTY_CARDS = (200, {"content": {"data": []}, "totalElements": 0, "totalPages": 0, "firstPage": True, "lastPage": True})
USER_ID = "user-employee-1"


# ------------------------------------------------------------------ helpers


def flt(field: str, op: str, *values: str) -> Filter:
    return Filter(field=field, op=op, values=list(values))


def tw(preset: str, on: str = "scheduled", n_days=None) -> TimeWindow:
    return TimeWindow(on=on, preset=preset, n_days=n_days, from_date=None, to_date=None)


def query(**overrides) -> AnalyticsQuery:
    base = dict(topic="status_progress", shape="list", subject="task", metrics=[], filters=[], time_window=None,
                group_by=[], sort=None, limit=None, target_task=None, stale_after_days=None, yes_no=False)
    base.update(overrides)
    return AnalyticsQuery(**base)


def canonical(*queries: AnalyticsQuery, role: str = "EMPLOYER", language: str = "en") -> CanonicalRequest:
    req = AnalyticsRequest(queries=list(queries), is_follow_up=False, needs_clarification=False,
                           clarification_question=None, out_of_scope=False, out_of_scope_reason=None, confidence=0.9)
    ctx = UnderstandContext(now=FIXTURE_NOW, timezone="Africa/Cairo", locale="en-US",
                            role_scope=scope_for(role), week_start="sunday")
    return canonicalize(req, ctx, language=language, source_text="q")


def rctx(role: str = "EMPLOYER", **overrides) -> ResolveContext:
    base = dict(now=FIXTURE_NOW, timezone="Africa/Cairo", user_id=USER_ID, employer_id="employer-1",
                role_scope=scope_for(role), week_start="sunday", thresholds=Thresholds(), entity_min_score=0.72)
    base.update(overrides)
    return ResolveContext(**base)


def wire(fake_transport) -> None:
    """Fresh routes and an empty call log for every run (queued pages are consumed as they are served)."""
    fake_transport._routes.clear()
    fake_transport.calls.clear()
    fake_transport.add(*BY_SITE, "by_site_all")
    fake_transport.add(*BY_EMPLOYEE, "by_employee_all")
    fake_transport.add(*BY_EMPLOYEE, "by_employee_all_p1")
    fake_transport.add(*SITE_EMPLOYEES, "lookup_site_employees")
    fake_transport.add(*CARDS, "cards_search")


def run(client, fake_transport, *queries: AnalyticsQuery, role: str = "EMPLOYER", language: str = "en", **ctx_overrides):
    wire(fake_transport)
    directory = EntityDirectory(client, max_site_calls=30)
    return resolve(canonical(*queries, role=role, language=language), rctx(role, **ctx_overrides), directory)


def site_id(name: str, nth: int = 0) -> str:
    rows = load_fixture("by_site_all")["response"]["content"]["data"]
    return [r["groupData"]["id"] for r in rows if r["groupData"]["name"] == name][nth]


def employee_id(name: str) -> str:
    rows = load_fixture("by_employee_all")["response"]["content"]["data"] + \
        load_fixture("by_employee_all_p1")["response"]["content"]["data"]
    return next(r["groupData"]["id"] for r in rows if r["groupData"]["name"] == name)


class StubDirectory:
    """A directory with canned lists (for cases the fixtures can't produce)."""

    def __init__(self, *, sites=(), employees=(), profiles=(), tasks=()):
        self._sites, self._employees, self._profiles, self._tasks = list(sites), list(employees), list(profiles), list(tasks)
        self.site_calls = 0

    def sites(self):
        self.site_calls += 1
        return self._sites

    def employees(self):
        return self._employees

    def profile_employees(self):
        return self._profiles

    def search_tasks(self, text):
        return self._tasks


def ref(kind: str, name: str, id_: str | None = None) -> EntityRef:
    return EntityRef(kind=kind, id=id_ or name, name=name)  # type: ignore[arg-type]


# ------------------------------------------------------------------ the spec's tests


def test_resolve_role_no_access(client, fake_transport):
    outcome = run(client, fake_transport, query(shape="metric"), role="HR_ADMIN")
    assert (outcome.status, outcome.message_key, outcome.request) == ("limitation", "ta.limit.role_no_access", None)
    assert fake_transport.calls == []  # no HTTP call before the role check


def test_resolve_site_and_window(client, fake_transport):
    fs06_like = query(shape="breakdown", metrics=["task_count", "share_pct"], group_by=["status"],
                      time_window=tw("this_week"), filters=[flt("site", "in", "maadi")])
    outcome = run(client, fake_transport, fs06_like)
    assert outcome.status == "ok"
    q = outcome.request.queries[0]
    site_filter = next(f for f in q.filters if f.field == "site")
    assert site_filter.values == [site_id("maadi")] and site_filter.labels == ["maadi"] and site_filter.origin == "llm"
    assert q.window.start == datetime(2026, 9, 27, tzinfo=CAIRO) and q.window.end == datetime(2026, 10, 4, tzinfo=CAIRO)
    assert q.window.start.utcoffset().total_seconds() == 0  # aware UTC
    assert (q.window.on, q.window.preset) == ("scheduled", "this_week")
    assert q.window.label_en == "this week (Sun 27 Sep – Sat 3 Oct)" and q.window.label_ar


def test_resolve_duplicate_site_caveat(client, fake_transport):
    outcome = run(client, fake_transport, query(filters=[flt("site", "in", "another site")]))
    assert outcome.status == "ok"
    q = outcome.request.queries[0]
    site_filter = next(f for f in q.filters if f.field == "site")
    assert site_filter.values == [site_id("another site", 0), site_id("another site", 1)]
    assert [(c.code, c.params) for c in q.caveats] == [("site_name_duplicated", {"name": "another site", "count": 2})]


def test_resolve_site_clarify(client, fake_transport):
    outcome = run(client, fake_transport, query(filters=[flt("site", "in", "internet")]))
    assert (outcome.status, outcome.message_key, outcome.field) == ("clarify", "ta.clarify.which_site", "site")
    assert outcome.message_params == {"name": "internet"} and outcome.request is None
    assert 2 <= len(outcome.options) <= 5 and all(o.kind == "site" for o in outcome.options)
    assert {"internet plus", "internet plus 1"} <= {o.name for o in outcome.options}


def test_resolve_employee_profile_fallback(client, fake_transport):
    # "Hagar Ali" exists only as a current profile name (an employee without tasks): not in the by-employee list.
    stored = {r["groupData"]["name"] for r in load_fixture("by_employee_all")["response"]["content"]["data"]}
    assert "Hagar Ali" not in stored
    outcome = run(client, fake_transport, query(filters=[flt("assignee", "in", "Hagar Ali")]))
    assert outcome.status == "ok"
    f = outcome.request.queries[0].filters[0]
    profile = next(p for p in load_fixture("lookup_site_employees")["response"]["content"]["data"] if p["name"] == "Hagar Ali")
    assert f.values == [profile["id"]] and f.labels == ["Hagar Ali"]
    assert any(c.path == "/api/v1/lookups/sites/employees" for c in fake_transport.calls)  # the fallback ran


def test_resolve_me_user_role(client, fake_transport):
    outcome = run(client, fake_transport, query(filters=[flt("assignee", "in", "@me")]), role="USER")
    assert outcome.status == "ok"
    assert outcome.request.queries[0].filters[0].values == [USER_ID]
    assert outcome.request.scope.kind == "own" and outcome.request.scope.assignee_id == USER_ID
    assert outcome.request.scope.role == "USER" and outcome.request.scope.site_ids is None


def test_resolve_user_other_employee(client, fake_transport):
    outcome = run(client, fake_transport, query(filters=[flt("assignee", "in", "Lara")]), role="USER")
    assert (outcome.status, outcome.message_key) == ("limitation", "ta.limit.own_tasks_only")


def test_resolve_user_team_breakdown(client, fake_transport):
    outcome = run(client, fake_transport, query(shape="breakdown", group_by=["assignee"]), role="USER")
    assert (outcome.status, outcome.message_key) == ("limitation", "ta.limit.no_team_view")


def test_resolve_supervisor_scope(client, fake_transport):
    outcome = run(client, fake_transport, query(shape="metric"), role="SITE_SUPERVISOR")
    assert outcome.status == "ok"
    scope = outcome.request.scope
    assert scope.kind == "sites" and scope.role == "SITE_SUPERVISOR" and scope.assignee_id is None
    expected = [r["groupData"]["id"] for r in load_fixture("by_site_all")["response"]["content"]["data"]]
    assert scope.site_ids == expected and len(expected) == 17


def test_resolve_target_task_ambiguous(client, fake_transport):
    outcome = run(client, fake_transport, query(shape="detail", target_task="subtask"))
    assert (outcome.status, outcome.message_key, outcome.field) == ("clarify", "ta.clarify.which_task", "task")
    assert outcome.message_params == {"name": "subtask"}
    assert 2 <= len(outcome.options) <= 5 and all(o.kind == "task" for o in outcome.options)
    assert all("subtask" in o.name.casefold() for o in outcome.options)


def test_resolve_target_task_match(client, fake_transport):
    outcome = run(client, fake_transport, query(shape="detail", target_task="Task has 4 subtasks"))
    assert outcome.status == "ok"
    card = next(c for c in load_fixture("cards_search")["response"]["content"]["data"] if c["title"] == "Task has 4 subtasks")
    target = outcome.request.queries[0].target_task
    assert target.id == card["id"] and target.kind == "task" and target.name == "Task has 4 subtasks"
    assert target in outcome.request.entities


def test_resolve_stale_default(client, fake_transport):
    outcome = run(client, fake_transport, query(topic="overdue_stale", filters=[flt("is_stale", "is_true")]))
    assert outcome.request.queries[0].stale_after_days == 14
    explicit = run(client, fake_transport, query(topic="overdue_stale", stale_after_days=7))
    assert explicit.request.queries[0].stale_after_days == 7
    custom = run(client, fake_transport, query(topic="overdue_stale"), thresholds=Thresholds(stale_after_days=30))
    assert custom.request.queries[0].stale_after_days == 30


def test_resolve_deterministic(client, fake_transport):
    q = query(shape="breakdown", group_by=["site"], time_window=tw("this_month"),
              filters=[flt("site", "in", "maadi", "another site"), flt("priority", "in", "URGENT")])
    first = run(client, fake_transport, q)
    second = run(client, fake_transport, q)
    assert first.status == "ok" and first.model_dump() == second.model_dump()


# ------------------------------------------------------------------ extras (not in the P04 test table)


def test_resolve_profile_name_with_a_stale_stored_name_resolves_to_the_same_id(client, fake_transport):
    # "Omaaaar abdelhady" is the profile name; the tasks store "Omar abdelhady" under the same id.
    outcome = run(client, fake_transport, query(filters=[flt("assignee", "in", "Omaaaar abdelhady")]))
    assert outcome.status == "ok"
    assert outcome.request.queries[0].filters[0].values == [employee_id("Omar abdelhady")]


def test_resolve_employee_names_ids_and_entities(client, fake_transport):
    outcome = run(client, fake_transport, query(filters=[flt("assignee", "in", "lara"), flt("lead", "in", "Mo Tarek")]))
    q = outcome.request.queries[0]
    assert q.filters[0].values == [employee_id("Lara Mohamed")] and q.filters[0].labels == ["Lara Mohamed"]
    assert q.filters[1].values == [employee_id("Mo Tarek")] and q.filters[1].field == "lead"
    assert [(e.kind, e.name) for e in outcome.request.entities] == [("employee", "Lara Mohamed"), ("employee", "Mo Tarek")]
    assert outcome.request.entities[0].count is not None  # counts come from the board aggregates


def test_resolve_employee_clarify_and_not_found(client, fake_transport):
    ambiguous = run(client, fake_transport, query(filters=[flt("assignee", "in", "Ahmed")]))
    assert (ambiguous.status, ambiguous.message_key, ambiguous.field) == ("clarify", "ta.clarify.which_employee", "assignee")
    assert "Ahmed HR" in {o.name for o in ambiguous.options} and len(ambiguous.options) <= 5
    lead = run(client, fake_transport, query(filters=[flt("lead", "in", "Ahmed")]))
    assert lead.field == "lead"
    missing = run(client, fake_transport, query(filters=[flt("assignee", "in", "Zzzyx Qwv")]))
    assert (missing.status, missing.message_key) == ("clarify", "ta.clarify.employee_not_found")
    assert missing.message_params["name"] == "Zzzyx Qwv" and missing.message_params["suggestions"] == ""


def test_resolve_site_not_found_with_suggestions(client, fake_transport):
    outcome = run(client, fake_transport, query(filters=[flt("site", "in", "fayoum city")]))
    assert (outcome.status, outcome.message_key, outcome.field) == ("clarify", "ta.clarify.site_not_found", "site")
    assert outcome.message_params == {"name": "fayoum city", "suggestions": " Did you mean: fayoum?"}
    arabic = run(client, fake_transport, query(filters=[flt("site", "in", "fayoum city")]), language="ar")
    assert arabic.message_params["suggestions"] == " هل تقصد: fayoum؟"


def test_resolve_at_me_for_non_employer_roles(client, fake_transport):
    for role in ("SITE_SUPERVISOR", "HEAD_OF_OPERATION", "SUPER_ADMIN"):
        outcome = run(client, fake_transport, query(filters=[flt("lead", "in", "@me")]), role=role)
        f = outcome.request.queries[0].filters[0]
        assert (f.values, f.labels) == ([USER_ID], ["@me"]), role


def test_resolve_employer_me_is_dropped_before_resolution(client, fake_transport):
    outcome = run(client, fake_transport, query(filters=[flt("assignee", "in", "@me")]), role="EMPLOYER")
    q = outcome.request.queries[0]
    assert not any(f.field == "assignee" for f in q.filters) and "me_is_all" in q.defaults_applied
    assert outcome.request.scope.kind == "all" and outcome.request.scope.site_ids is None


def test_resolve_user_never_sees_colleagues_names(client, fake_transport):
    ambiguous = run(client, fake_transport, query(filters=[flt("assignee", "in", "Ahmed")]), role="USER")
    assert (ambiguous.status, ambiguous.message_key, ambiguous.options) == ("limitation", "ta.limit.own_tasks_only", [])
    unknown = run(client, fake_transport, query(filters=[flt("assignee", "in", "fatma hrr")]), role="USER")
    assert (unknown.status, unknown.message_key, unknown.message_params) == ("limitation", "ta.limit.own_tasks_only", {})


def test_resolve_user_own_name_is_allowed():
    me = ref("employee", "Sara Ali", USER_ID)
    directory = StubDirectory(employees=[me, ref("employee", "Lara Mohamed", "other")])
    outcome = resolve(canonical(query(filters=[flt("assignee", "in", "Sara Ali")]), role="USER"), rctx("USER"), directory)
    assert outcome.status == "ok" and outcome.request.queries[0].filters[0].values == [USER_ID]


def test_resolve_duplicate_employee_caveat():
    directory = StubDirectory(employees=[ref("employee", "Sara Ali", "1"), ref("employee", "Sara Ali", "2")])
    outcome = resolve(canonical(query(filters=[flt("assignee", "in", "sara ali")])), rctx(), directory)
    q = outcome.request.queries[0]
    assert q.filters[0].values == ["1", "2"]
    assert [(c.code, c.params) for c in q.caveats] == [("employee_name_duplicated", {"name": "sara ali", "count": 2})]


def test_resolve_supervisor_site_outside_scope():
    # sites() answers differently on the second call: the scope was built from the first answer
    class ShiftingDirectory(StubDirectory):
        def sites(self):
            self.site_calls += 1
            return [ref("site", "North", "s1")] if self.site_calls == 1 else [ref("site", "North", "s1"), ref("site", "South", "s2")]

    outcome = resolve(canonical(query(filters=[flt("site", "in", "South")]), role="SITE_SUPERVISOR"),
                      rctx("SITE_SUPERVISOR"), ShiftingDirectory())
    assert (outcome.status, outcome.message_key, outcome.message_params) == ("limitation", "ta.limit.site_not_in_scope", {"name": "South"})
    ok = resolve(canonical(query(filters=[flt("site", "in", "North")]), role="SITE_SUPERVISOR"),
                 rctx("SITE_SUPERVISOR"), ShiftingDirectory())
    assert ok.status == "ok" and ok.request.queries[0].filters[0].values == ["s1"]


def test_resolve_task_retries_with_the_longest_word(client, fake_transport):
    fake_transport.add(*CARDS, EMPTY_CARDS)
    fake_transport.add(*CARDS, "cards_search")
    fake_transport.add(*BY_SITE, "by_site_all")
    directory = EntityDirectory(client, max_site_calls=30)
    outcome = resolve(canonical(query(shape="detail", target_task="Task has 4 subtasks")), rctx(), directory)
    assert outcome.status == "ok" and outcome.request.queries[0].target_task.name == "Task has 4 subtasks"
    assert [c.json_body for c in fake_transport.calls if c.path.endswith("/cards")] == [
        {"search": "Task has 4 subtasks"}, {"search": "subtasks"}]


def test_resolve_task_not_found(client, fake_transport):
    fake_transport.add(*CARDS, EMPTY_CARDS)
    directory = EntityDirectory(client, max_site_calls=30)
    outcome = resolve(canonical(query(shape="detail", target_task="xyz")), rctx(), directory)
    assert (outcome.status, outcome.message_key, outcome.field) == ("clarify", "ta.clarify.task_not_found", "task")
    assert outcome.message_params == {"name": "xyz"} and outcome.options == []
    # a word shorter than 3 letters is not retried: exactly one search
    assert len([c for c in fake_transport.calls if c.path.endswith("/cards")]) == 1


def test_resolve_task_below_the_task_threshold_is_not_found(client, fake_transport):
    outcome = run(client, fake_transport, query(shape="detail", target_task="quarterly audit report"))
    assert (outcome.status, outcome.message_key) == ("clarify", "ta.clarify.task_not_found")


def test_resolve_subtask_query_resolves_its_parent(client, fake_transport):
    outcome = run(client, fake_transport, query(topic="overdue_stale", subject="subtask", target_task="Task has 4 subtasks",
                                                filters=[flt("is_overdue", "is_true")]))
    q = outcome.request.queries[0]
    assert q.subject == "subtask" and q.target_task.name == "Task has 4 subtasks"


def test_resolve_enum_labels_follow_the_language(client, fake_transport):
    q = query(filters=[flt("status", "in", "ON_HOLD"), flt("status_category", "in", "in_review"),
                       flt("priority", "in", "URGENT"), flt("days_overdue", "gt", "3"), flt("is_overdue", "is_true"),
                       flt("title", "contains", "pump")])
    en = {f.field: f for f in run(client, fake_transport, q).request.queries[0].filters}
    ar = {f.field: f for f in run(client, fake_transport, q, language="ar").request.queries[0].filters}
    assert (en["status"].values, en["status"].labels) == (["ON_HOLD"], ["On hold"])
    assert ar["status"].labels == ["معلقة"] and ar["priority"].labels == ["عاجلة"]
    assert en["status_category"].labels == ["In review"] and en["priority"].values == ["URGENT"]
    assert (en["days_overdue"].values, en["days_overdue"].labels) == (["3"], ["3"])
    assert (en["is_overdue"].values, en["is_overdue"].labels) == ([], [])
    assert (en["title"].values, en["title"].labels) == (["pump"], ["pump"])
    assert all(f.origin in ("llm", "default") for f in en.values())
    assert en["is_draft"].origin == "default"  # the canonicalizer's default filter is carried through


def test_resolve_summary_resolves_every_section_once(client, fake_transport):
    summary = query(shape="summary", topic="overdue_stale", filters=[flt("site", "in", "maadi")])
    outcome = run(client, fake_transport, summary)
    assert outcome.status == "ok" and outcome.request.summary_topic == "overdue_stale"
    assert [q.section for q in outcome.request.queries] == ["headline", "by_priority", "oldest", "due_soon", "stale"]
    assert all(any(f.field == "site" and f.values == [site_id("maadi")] for f in q.filters) for q in outcome.request.queries)
    assert len(outcome.request.entities) == 1  # one site, listed once
    assert len([c for c in fake_transport.calls if c.path.endswith("/by-site")]) == 1  # looked up once, not 5 times


def test_resolve_first_problem_stops(client, fake_transport):
    two = query(filters=[flt("site", "in", "internet"), flt("assignee", "in", "Ahmed")])
    outcome = run(client, fake_transport, two)
    assert outcome.message_key == "ta.clarify.which_site"  # the site comes first; the employee is not looked up
    assert not any(c.path.endswith("/by-employee") for c in fake_transport.calls)


def test_resolve_window_variants(client, fake_transport):
    nxt = run(client, fake_transport, query(time_window=tw("next_n_days", on="due_date", n_days=2)))
    w = nxt.request.queries[0].window
    assert w.start == FIXTURE_NOW and (w.end - w.start).total_seconds() == 48 * 3600 and w.on == "due_date"
    none = run(client, fake_transport, query())
    assert none.request.queries[0].window is None
    ar = run(client, fake_transport, query(time_window=tw("today")), language="ar")
    assert ar.request.language == "ar" and ar.request.timezone == "Africa/Cairo" and ar.request.now == FIXTURE_NOW


def test_resolve_passes_query_fields_through(client, fake_transport):
    q = query(topic="overdue_stale", shape="list", filters=[flt("is_overdue", "is_true")], limit=3, yes_no=False)
    out = run(client, fake_transport, q).request.queries[0]
    assert (out.index, out.section, out.topic, out.shape, out.subject, out.limit) == (0, None, "overdue_stale", "list", "task", 3)
    assert out.sort.by == "days_overdue" and out.metrics == ["task_count"] and "open_only" in out.defaults_applied


def test_resolve_hr_and_unknown_roles_make_no_calls(client, fake_transport):
    for role in ("HR_ADMIN", "ACCOUNTANT", "product_manager", None):
        outcome = run(client, fake_transport, query(shape="metric"), role=role)  # type: ignore[arg-type]
        assert outcome.message_key == "ta.limit.role_no_access", role
    assert fake_transport.calls == []


@pytest.mark.parametrize("key", [
    "ta.limit.role_no_access", "ta.limit.own_tasks_only", "ta.limit.no_team_view", "ta.limit.site_not_in_scope",
    "ta.clarify.which_site", "ta.clarify.site_not_found", "ta.clarify.which_employee",
    "ta.clarify.employee_not_found", "ta.clarify.which_task", "ta.clarify.task_not_found",
    "ta.suggest.did_you_mean", "ta.fmt.task_count",
])
def test_every_message_key_exists_in_both_languages(key):
    en, ar = t(key, lang="en", name="X", options="1. A", suggestions="", names="A", n=3), \
        t(key, lang="ar", name="X", options="1. A", suggestions="", names="A", n=3)
    assert en != key and ar != key and en != ar
    assert "{" not in en and "{" not in ar  # every placeholder was filled


def test_clarification_texts_render_with_the_options():
    from app.modules.tasks_analyzer.resolution.messages import format_options

    options = [ref("site", "internet plus", "a"), ref("site", "internet plus 1", "b")]
    text = t("ta.clarify.which_site", lang="en", name="internet", options=format_options(options, "en"))
    assert text.splitlines() == ['I found more than one site matching "internet". Which one do you mean?',
                                 "1. internet plus", "2. internet plus 1", "Please reply with the full site name."]
