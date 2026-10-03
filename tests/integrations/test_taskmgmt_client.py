from __future__ import annotations

import pytest

from app.integrations.taskmgmt import (
    TaskFilter,
    TaskMgmtAuthError,
    TaskMgmtBadRequest,
    TaskMgmtClient,
    TaskMgmtNotFound,
    TaskMgmtUnavailable,
)
from app.integrations.taskmgmt.client import READ_ONLY_ROUTES, strip_bearer
from app.integrations.taskmgmt.transport import TransportError
from app.orchestrator.state import build_initial_state
from tests.helpers.fake_transport import FakeTransport
from tests.helpers.fixtures import load_fixture, merged_card_pages

CARDS = ("POST", "/api/v1/tasks/board/cards")
BY_STATUS = ("POST", "/api/v1/tasks/board/by-status")
BY_PRIORITY = ("POST", "/api/v1/tasks/board/by-priority")
BY_SITE = ("POST", "/api/v1/tasks/board/by-site")
BY_EMPLOYEE = ("POST", "/api/v1/tasks/board/by-employee")
TASKS = ("GET", "/api/v1/tasks")
DETAILS = ("GET", "/api/v1/tasks/details")
ACTIVITY = ("GET", "/api/v1/tasks/activity-log")
SITE_EMPLOYEES = ("GET", "/api/v1/lookups/sites/employees")
ENUMS = ("GET", "/api/v1/lookups/enums")
STATISTICS = ("GET", "/api/v1/tasks/board/statistics")


def test_strip_bearer():
    assert strip_bearer("Bearer x") == "x"
    assert strip_bearer("bearer   x") == "x"
    assert strip_bearer("x") == "x"
    assert strip_bearer(None) is None
    assert strip_bearer("") is None


def test_headers(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    client.task_cards(TaskFilter())
    headers = fake_transport.calls[0].headers
    assert headers["Authorization"] == "TESTTOKEN"
    assert "clientid" not in {h.lower() for h in headers}
    assert headers["language"] == "en"
    assert headers["accept"] == "application/json"
    assert headers["Content-Type"] == "application/json"


def test_cards_single_page_complete(client, fake_transport):
    fake_transport.add(*CARDS, "cards_search")
    result = client.task_cards(TaskFilter(search="subtask"))
    assert len(fake_transport.calls) == 1
    assert fake_transport.calls[0].params == {"page": 0, "size": 1000}
    assert len(result.rows) == 12
    assert result.total == 12
    assert result.incomplete is False
    assert result.duplicates == 0
    assert result.requests_made == 1


def test_cards_rerequests_once_with_total(client, fake_transport):
    fake_transport.add(*CARDS, "cards_p0_s100")
    fake_transport.add(*CARDS, (200, merged_card_pages("cards_p0_s100", "cards_p1_s100", "cards_p2_s100")))
    result = client.task_cards(TaskFilter())
    assert len(fake_transport.calls) == 2
    assert fake_transport.calls[1].params == {"page": 0, "size": 269}
    assert len(result.rows) == 216
    assert result.total == 269
    assert result.duplicates == 53
    assert result.incomplete is True
    assert result.requests_made == 2
    assert client.requests_made == 2
    assert len({r.id for r in result.rows}) == 216


def test_cards_body_from_filter(client, fake_transport):
    site_id = load_fixture("cards_site")["request"]["body"]["siteIds"][0]
    fake_transport.add(*CARDS, "cards_site")
    client.task_cards(TaskFilter(siteIds=[site_id]))
    assert fake_transport.calls[0].json_body == {"siteIds": [site_id]}

    long_search = "x" * 150
    assert TaskFilter(search=long_search).to_body() == {"search": "x" * 100}
    fake_transport.calls.clear()
    fake_transport.add(*CARDS, "cards_search")
    client.task_cards(TaskFilter(search=long_search))
    assert fake_transport.calls[0].json_body == {"search": "x" * 100}


def test_counts_by_status(client, fake_transport):
    fake_transport.add(*BY_STATUS, "by_status_all")
    result = client.counts_by_status(TaskFilter())
    counts = {i.key: i.count for i in result.items}
    assert len(result.items) == 6
    assert result.total == 269
    assert counts["OVER_DUE"] == 123
    assert counts["COMPLETED"] == 145
    assert all(i.label == i.key for i in result.items)
    assert len(fake_transport.calls) == 1


def test_counts_by_employee_pages(client, fake_transport):
    fake_transport.add(*BY_EMPLOYEE, "by_employee_all")
    fake_transport.add(*BY_EMPLOYEE, "by_employee_all_p1")
    result = client.counts_by_employee(TaskFilter())
    assert len(result.items) == 70
    assert len(fake_transport.calls) == 2
    assert [c.params["page"] for c in fake_transport.calls] == [0, 1]
    assert result.total is None
    first = load_fixture("by_employee_all")["response"]["content"]["data"][0]
    assert result.items[0].key == first["groupData"]["id"]
    assert result.items[0].label == first["groupData"]["name"]
    assert all(i.label and i.label != i.key for i in result.items)


def test_counts_by_site_single_page(client, fake_transport):
    fake_transport.add(*BY_SITE, "by_site_all")
    result = client.counts_by_site(TaskFilter())
    assert len(result.items) == 17
    assert len(fake_transport.calls) == 1
    assert result.total is None


def test_task_list_all(client, fake_transport):
    for name in ("tasks_list_p0_s100", "tasks_list_p1_s100", "tasks_list_p2_s100", "tasks_list_p3_s100"):
        fake_transport.add(*TASKS, name)
    result = client.task_list_all()
    assert len(result.rows) == 269
    assert len({r.id for r in result.rows}) == 269
    assert result.incomplete is False
    assert all(r.site is not None and r.site.id and r.assignment_type for r in result.rows)


def test_task_details_dto(client, fake_transport):
    fake_transport.add(*DETAILS, "details_5")
    details = client.task_details("anything")
    assert fake_transport.calls[0].params == {"id": "anything"}
    assert details.status == "COMPLETED"
    assert isinstance(details.approval.approved_at, list)
    assert len(details.subtasks) == 1
    assert "COMPLETED_BY_OVERRIDE" in {a.action_type for a in details.activity_log}


def test_activity_log_dto(client, fake_transport):
    fake_transport.add(*ACTIVITY, "activity_log_1")
    rows = client.activity_log("anything")
    assert len(rows) == 18
    assert all(r.action_type for r in rows)
    changes = [r for r in rows if r.action_type == "STATUS_CHANGED"]
    assert changes and all("to" in r.payload for r in changes)


def test_site_employees_dto(client, fake_transport):
    fake_transport.add(*SITE_EMPLOYEES, "lookup_site_employees")
    employees = client.site_employees("site-1")
    assert fake_transport.calls[0].params == {"siteId": "site-1"}
    assert len(employees) == 38
    assert all(e.id and e.name and e.work_style for e in employees)


def test_enums_dto(client, fake_transport):
    fake_transport.add(*ENUMS, "lookups_enums")
    enums = client.enums()
    assert len(enums.task_status) == 9
    assert "OVER_DUE" in enums.task_status


def test_auth_error(client, fake_transport):
    fake_transport.add(*STATISTICS, "board_statistics")
    with pytest.raises(TaskMgmtAuthError) as exc:
        client._call(*STATISTICS)
    assert exc.value.status == 401
    assert len(fake_transport.calls) == 1


def test_5xx_retries_then_unavailable(client, fake_transport):
    fake_transport.add(*ENUMS, (500, {}))
    with pytest.raises(TaskMgmtUnavailable):
        client.enums()
    assert len(fake_transport.calls) == 3
    assert client.requests_made == 3


def test_404_not_found(client, fake_transport):
    fake_transport.add(*DETAILS, (404, {}))
    with pytest.raises(TaskMgmtNotFound):
        client.task_details("missing")
    assert len(fake_transport.calls) == 1


def test_only_read_only_routes(client, fake_transport):
    for method, path in READ_ONLY_ROUTES:
        assert method == "GET" or (method == "POST" and "/board/" in path), (method, path)
    with pytest.raises(RuntimeError):
        client._call("DELETE", "/api/v1/tasks")
    with pytest.raises(RuntimeError):
        client._call("POST", "/api/v1/tasks")  # not an allowed (method, path) pair
    assert fake_transport.calls == []  # refused before any network call


def test_initial_state_has_taskmgmt_url():
    state = build_initial_state(
        message="hello",
        employer_id="e1",
        user_id="u1",
        role="EMPLOYER",
        timezone="Africa/Cairo",
        locale="en-US",
        taskmgmt_api_base_url="u",
    )
    assert state["context"]["integrations"]["taskmgmt_api_base_url"] == "u"


# ---- extras (not in the P01 test table): behavior rules 1, 3, 4 and 8 ----


def test_no_authorization_header_when_token_is_none(fake_transport):
    anonymous = TaskMgmtClient(base_url="https://x/taskmgmt", token=None, backoff_s=0, transport=fake_transport)
    fake_transport.add(*ENUMS, "lookups_enums")
    anonymous.enums()
    assert "Authorization" not in fake_transport.calls[0].headers
    assert "Content-Type" not in fake_transport.calls[0].headers  # GET


def test_other_4xx_is_bad_request_without_retry(client, fake_transport):
    fake_transport.add(*DETAILS, (400, {"error": {"errorMessage": "bad id"}}))
    with pytest.raises(TaskMgmtBadRequest, match="bad id"):
        client.task_details("x")
    assert len(fake_transport.calls) == 1


def test_200_with_error_map_is_bad_request(client, fake_transport):
    fake_transport.add(*ENUMS, (200, {"error": {"errorMessage": "nope"}}))
    with pytest.raises(TaskMgmtBadRequest):
        client.enums()


def test_invalid_json_is_unavailable(client, fake_transport):
    fake_transport.add(*ENUMS, (200, "<html>gateway page</html>"))
    with pytest.raises(TaskMgmtUnavailable, match="invalid_json"):
        client.enums()


def test_5xx_then_success_recovers(client, fake_transport):
    fake_transport.add(*ENUMS, (503, {}))
    fake_transport.add(*ENUMS, "lookups_enums")
    assert "OVER_DUE" in client.enums().task_status
    assert len(fake_transport.calls) == 2


def test_transport_errors_are_retried_then_unavailable():
    class Flaky:
        calls = 0

        def request(self, method, url, **kwargs):
            Flaky.calls += 1
            raise TransportError("boom")

    flaky_client = TaskMgmtClient(base_url="https://x/taskmgmt", token="t", backoff_s=0, transport=Flaky())
    with pytest.raises(TaskMgmtUnavailable):
        flaky_client.enums()
    assert Flaky.calls == 3


def test_counts_by_priority(client, fake_transport):
    fake_transport.add(*BY_PRIORITY, "by_priority_all")
    result = client.counts_by_priority(TaskFilter())
    assert {i.key for i in result.items} == {"URGENT", "HIGH", "MEDIUM", "LOW"}
    assert result.total is None
