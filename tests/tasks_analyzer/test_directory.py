from __future__ import annotations

from app.modules.tasks_analyzer.resolution.directory import EntityDirectory
from app.modules.tasks_analyzer.resolution.messages import format_options, format_suggestions
from app.modules.tasks_analyzer.models.resolved import EntityRef

BY_SITE = ("POST", "/api/v1/tasks/board/by-site")
BY_EMPLOYEE = ("POST", "/api/v1/tasks/board/by-employee")
SITE_EMPLOYEES = ("GET", "/api/v1/lookups/sites/employees")
CARDS = ("POST", "/api/v1/tasks/board/cards")


def directory(client, **kwargs) -> EntityDirectory:
    return EntityDirectory(client, max_site_calls=kwargs.pop("max_site_calls", 30))


def test_directory_memoizes(client, fake_transport):
    fake_transport.add(*BY_SITE, "by_site_all")
    d = directory(client)
    first = d.sites()
    assert d.sites() is first
    assert len(fake_transport.calls) == 1 and d.calls_made == 1


# ---- extras (not in the P04 test table) ----


def test_sites_are_entity_refs_with_counts(client, fake_transport):
    fake_transport.add(*BY_SITE, "by_site_all")
    sites = directory(client).sites()
    assert len(sites) == 17 and all(s.kind == "site" for s in sites)
    maadi = next(s for s in sites if s.name == "maadi")
    assert maadi.id.endswith("8d1e0f") and maadi.count == 22


def test_employees_merge_both_pages(client, fake_transport):
    fake_transport.add(*BY_EMPLOYEE, "by_employee_all")
    fake_transport.add(*BY_EMPLOYEE, "by_employee_all_p1")
    d = directory(client)
    employees = d.employees()
    assert len(employees) == 70 and all(e.kind == "employee" and e.count is not None for e in employees)
    assert d.employees() is employees
    assert len(fake_transport.calls) == 2 and d.calls_made == 1  # two HTTP pages, one directory call


def test_profile_employees_one_call_per_site_and_capped(client, fake_transport):
    fake_transport.add(*BY_SITE, "by_site_all")
    fake_transport.add(*SITE_EMPLOYEES, "lookup_site_employees")
    d = directory(client)
    profiles = d.profile_employees()
    assert d.profile_employees() is profiles
    assert len(fake_transport.calls) == 1 + 17 and d.calls_made == 1 + 17  # by-site once, then one call per site
    assert all(p.kind == "employee" and p.count is None for p in profiles)
    assert len(profiles) == 17 * 38  # the same employees repeat per site; pick() collapses them by id
    assert {c.params["siteId"] for c in fake_transport.calls if c.method == "GET"} == {s.id for s in d.sites()}


def test_profile_employees_respects_max_site_calls(client, fake_transport):
    fake_transport.add(*BY_SITE, "by_site_all")
    fake_transport.add(*SITE_EMPLOYEES, "lookup_site_employees")
    d = directory(client, max_site_calls=2)
    d.profile_employees()
    assert len([c for c in fake_transport.calls if c.method == "GET"]) == 2


def test_search_tasks_is_memoized_per_text(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    d = directory(client)
    rows = d.search_tasks("subtask")
    assert len(rows) == 12 and all(r.kind == "task" and r.count is None for r in rows)
    assert rows[-1].name == "Task has 4 subtasks"
    assert d.search_tasks("subtask") is rows and d.calls_made == 1
    d.search_tasks("other")
    assert d.calls_made == 2
    assert [c.json_body for c in fake_transport.calls] == [{"search": "subtask"}, {"search": "other"}]


def test_nothing_is_fetched_until_asked(client, fake_transport):
    d = directory(client)
    assert d.calls_made == 0 and fake_transport.calls == []


def test_format_options():
    options = [EntityRef(kind="site", id="1", name="acuanix-el higaz", count=101),
               EntityRef(kind="site", id="2", name="maadi")]
    assert format_options(options, "en") == "1. acuanix-el higaz (101 tasks)\n2. maadi"
    assert format_options(options, "ar") == "1. acuanix-el higaz (101 مهمة)\n2. maadi"
    assert format_options([], "en") == ""


def test_format_suggestions():
    refs = [EntityRef(kind="site", id="1", name="A"), EntityRef(kind="site", id="2", name="B")]
    assert format_suggestions(refs, "en") == " Did you mean: A, B?"
    assert format_suggestions(refs, "ar") == " هل تقصد: A، B؟"
    assert format_suggestions([], "en") == "" and format_suggestions([], "ar") == ""
