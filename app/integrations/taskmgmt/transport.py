"""HTTP transport seam. The client talks to a `Transport`, so tests can swap in a fake with no network."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping, Protocol

import requests


@dataclass(frozen=True)
class HttpResponse:
    status: int
    json: Any  # parsed body, or None if the body isn't JSON
    text: str


class TransportError(RuntimeError):
    """Connection / timeout problems (retryable)."""


class Transport(Protocol):
    def request(
        self,
        method: str,
        url: str,
        *,
        headers: Mapping[str, str],
        params: Mapping[str, Any] | None,
        json_body: Any | None,
        timeout_s: float,
    ) -> HttpResponse: ...


class RequestsTransport:
    """Real transport using one requests.Session. Converts requests exceptions to TransportError."""

    def __init__(self) -> None:
        self._session = requests.Session()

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
        try:
            resp = self._session.request(
                method,
                url,
                headers=dict(headers),
                params=dict(params) if params else None,
                json=json_body,
                timeout=timeout_s,
            )
        except requests.RequestException as exc:
            raise TransportError(type(exc).__name__) from exc
        try:
            parsed: Any = resp.json()
        except ValueError:
            parsed = None
        return HttpResponse(status=resp.status_code, json=parsed, text=resp.text)
