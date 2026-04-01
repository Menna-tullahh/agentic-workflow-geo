from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests


class WorkplanApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class Office:
    """Minimal office record used by the wizard."""
    id: str
    name: str


class WorkplanApiClient:
    def __init__(
        self,
        *,
        base_url: str,
        client_id: str,
        timeout_seconds: int = 10,
        max_retries: int = 3,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._client_id = client_id
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._backoff = backoff_seconds

    def create_workplan(
        self,
        *,
        payload: Dict[str, Any],
        bearer_token: Optional[str],
    ) -> Dict[str, Any]:
        url = f"{self._base_url}/employer/api/v1/work-plan"

        headers = {
            "Content-Type": "application/json",
            "clientid": self._client_id,
            "accept-language": "en",
        }

        if bearer_token:
            headers["Authorization"] = f"{bearer_token}"

        last_exc: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                resp = requests.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                )

                if 500 <= resp.status_code < 600:
                    raise WorkplanApiError(
                        f"Workplan API 5xx error ({resp.status_code}): {resp.text}"
                    )

                if resp.status_code >= 400:
                    raise WorkplanApiError(
                        f"Workplan API error ({resp.status_code}): {resp.text}"
                    )

                return resp.json()

            except (requests.RequestException, WorkplanApiError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(self._backoff * attempt)

        raise WorkplanApiError(f"Failed to create workplan after retries: {last_exc}")

    def create_office(
        self,
        *,
        payload: Dict[str, Any],
        bearer_token: Optional[str],
    ) -> Dict[str, Any]:
        url = f"{self._base_url}/employer/api/v1/employer/office"

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "clientid": self._client_id,
            "accept-language": "en",
        }

        if bearer_token:
            headers["Authorization"] = f"{bearer_token}"

        last_exc: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                resp = requests.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                )

                if 500 <= resp.status_code < 600:
                    raise WorkplanApiError(
                        f"Office API 5xx error ({resp.status_code}): {resp.text}"
                    )

                if resp.status_code >= 400:
                    raise WorkplanApiError(
                        f"Office API error ({resp.status_code}): {resp.text}"
                    )

                return resp.json()

            except (requests.RequestException, WorkplanApiError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(self._backoff * attempt)

        raise WorkplanApiError(f"Failed to create office after retries: {last_exc}")

    def create_team(
        self,
        *,
        payload: Dict[str, Any],
        bearer_token: Optional[str],
    ) -> Dict[str, Any]:
        url = f"{self._base_url}/employee/api/v1/teams"

        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
            "clientid": self._client_id,
            "accept-language": "en",
        }

        if bearer_token:
            headers["Authorization"] = f"{bearer_token}"

        last_exc: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                resp = requests.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                )

                if 500 <= resp.status_code < 600:
                    raise WorkplanApiError(
                        f"Team API 5xx error ({resp.status_code}): {resp.text}"
                    )

                if resp.status_code >= 400:
                    raise WorkplanApiError(
                        f"Team API error ({resp.status_code}): {resp.text}"
                    )

                return resp.json()

            except (requests.RequestException, WorkplanApiError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(self._backoff * attempt)

        raise WorkplanApiError(f"Failed to create team after retries: {last_exc}")

    def list_offices(
        self,
        *,
        bearer_token: Optional[str],
    ) -> List[Office]:
        """Retrieve employer offices.

        Expected shape (example you provided):
            {"content": {"data": [{"id": "...", "name": "..."}, ...]}}
        """
        url = f"{self._base_url}/employer/api/v1/employer/office/abstracted"
    
        headers = {
            "accept": "application/json",
            "clientid": self._client_id,
            "accept-language": "en",
        }
        if bearer_token:
            headers["Authorization"] = f"{bearer_token}"

        last_exc: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                resp = requests.get(url, headers=headers, timeout=self._timeout)

                if 500 <= resp.status_code < 600:
                    raise WorkplanApiError(
                        f"Workplan API 5xx error ({resp.status_code}): {resp.text}"
                    )
                if resp.status_code >= 400:
                    raise WorkplanApiError(
                        f"Workplan API error ({resp.status_code}): {resp.text}"
                    )

                payload = resp.json() if resp.content else {}
                raw_list = (
                    (payload.get("content") or {}).get("data")
                    or payload.get("data")
                    or payload.get("offices")
                    or []
                )

                offices: List[Office] = []
                for item in raw_list:
                    if not isinstance(item, dict):
                        continue
                    oid = str(item.get("id") or "").strip()
                    name = str(item.get("name") or "").strip()
                    if oid and name:
                        offices.append(Office(id=oid, name=name))
                return offices

            except (requests.RequestException, WorkplanApiError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(self._backoff * attempt)

        raise WorkplanApiError(f"Failed to list offices after retries: {last_exc}")
