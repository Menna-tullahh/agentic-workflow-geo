"""Per-request, lazy, memoized lookups of the names the user can mention (sites, employees, tasks)."""
from __future__ import annotations

from app.integrations.taskmgmt import TaskFilter, TaskMgmtClient
from app.modules.tasks_analyzer.models.resolved import EntityRef


class EntityDirectory:
    """Per-request, lazy, memoized lookups. Each underlying client call happens at most once.

    Client errors (`TaskMgmtError`) are not caught here: the caller (P09) turns them into a user message."""

    def __init__(self, client: TaskMgmtClient, *, max_site_calls: int) -> None:
        self._client = client
        self._max_site_calls = max_site_calls
        self._sites: list[EntityRef] | None = None
        self._employees: list[EntityRef] | None = None
        self._profile_employees: list[EntityRef] | None = None
        self._tasks: dict[str, list[EntityRef]] = {}
        self._calls = 0

    @property
    def calls_made(self) -> int:
        """Client method calls made by this directory (a paged aggregate counts as one)."""
        return self._calls

    def sites(self) -> list[EntityRef]:
        """counts_by_site(TaskFilter()) → kind "site", with the task count."""
        if self._sites is None:
            self._calls += 1
            result = self._client.counts_by_site(TaskFilter())
            self._sites = [EntityRef(kind="site", id=i.key, name=i.label, count=i.count) for i in result.items]
        return self._sites

    def employees(self) -> list[EntityRef]:
        """counts_by_employee(TaskFilter()) → kind "employee". These are the names stored ON the tasks."""
        if self._employees is None:
            self._calls += 1
            result = self._client.counts_by_employee(TaskFilter())
            self._employees = [EntityRef(kind="employee", id=i.key, name=i.label, count=i.count) for i in result.items]
        return self._employees

    def profile_employees(self) -> list[EntityRef]:
        """site_employees(s) for each of the first `max_site_calls` sites: the CURRENT profile names. Also lists
        employees who have no task yet, and the same employee may appear once per site (pick() collapses by id)."""
        if self._profile_employees is None:
            refs: list[EntityRef] = []
            for site in self.sites()[: self._max_site_calls]:
                self._calls += 1
                refs += [EntityRef(kind="employee", id=e.id, name=e.name)
                         for e in self._client.site_employees(site.id)]
            self._profile_employees = refs
        return self._profile_employees

    def search_tasks(self, text: str) -> list[EntityRef]:
        """task_cards(TaskFilter(search=text)) → kind "task", name = title."""
        if text not in self._tasks:
            self._calls += 1
            result = self._client.task_cards(TaskFilter(search=text))
            self._tasks[text] = [EntityRef(kind="task", id=row.id, name=row.title) for row in result.rows]
        return self._tasks[text]
