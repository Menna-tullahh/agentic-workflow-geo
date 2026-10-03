"""A transport with no network: canned responses keyed by (method, path)."""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from typing import Any, Callable, Mapping
from urllib.parse import urlsplit

from app.integrations.taskmgmt.transport import HttpResponse

from .fixtures import fixture_response


@dataclass
class RecordedCall:
    method: str
    path: str
    params: dict | None
    json_body: Any
    headers: dict


@dataclass
class _Route:
    method: str
    path: str
    match: Callable[[dict, Any], bool] | None
    queue: list[tuple[int, Any]] = field(default_factory=list)


class FakeTransport:
    """No network. Routes are (method, path) → queue of responses (consumed in order; the last one repeats).
    Optional `match(params, body) -> bool` to pick between routes on the same path.
    Unmatched calls raise AssertionError naming the call."""

    def __init__(self, base_path: str = "/taskmgmt") -> None:
        self._base_path = base_path
        self._routes: list[_Route] = []
        self.calls: list[RecordedCall] = []

    def add(
        self,
        method: str,
        path: str,
        response: str | tuple[int, Any],
        *,
        match: Callable[[dict, Any], bool] | None = None,
    ) -> "FakeTransport":
        # response = fixture name, or (status, json)
        item = fixture_response(response) if isinstance(response, str) else response
        for route in self._routes:
            if route.method == method and route.path == path and route.match is match:
                route.queue.append(item)
                return self
        self._routes.append(_Route(method, path, match, [item]))
        return self

    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Mapping[str, Any] | None,
        json_body: Any | None,
        timeout_s: float,
    ) -> HttpResponse:
        path = urlsplit(url).path
        if self._base_path and path.startswith(self._base_path):
            path = path[len(self._base_path):]
        params_dict = dict(params) if params else None
        self.calls.append(
            RecordedCall(method, path, params_dict, copy.deepcopy(json_body), dict(headers))
        )

        candidates = [r for r in self._routes if r.method == method and r.path == path]
        route = next((r for r in candidates if r.match and r.match(params_dict or {}, json_body)), None)
        if route is None:
            route = next((r for r in candidates if r.match is None), None)
        if route is None:
            raise AssertionError(f"FakeTransport: no route for {method} {path} params={params_dict} body={json_body}")

        status, payload = route.queue.pop(0) if len(route.queue) > 1 else route.queue[0]
        if isinstance(payload, str):  # a body that is not JSON
            return HttpResponse(status=status, json=None, text=payload)
        return HttpResponse(status=status, json=payload, text=json.dumps(payload, ensure_ascii=False))
