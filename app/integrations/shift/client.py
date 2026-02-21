from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import requests


class ShiftApiError(RuntimeError):
    pass


@dataclass(frozen=True)
class Team:
    id: str
    name: str


@dataclass(frozen=True)
class Employee:
    id: str
    name: str

@dataclass(frozen=True)
class EmployeeShiftRaw:
    raw: Dict[str, Any]


class ShiftApiClient:
    def __init__(
        self,
        *,
        employee_base_url: str,
        shift_base_url: str,
        client_id: str,
        timeout_seconds: int = 10,
        max_retries: int = 3,
        backoff_seconds: float = 0.5,
    ) -> None:
        self._employee_base_url = employee_base_url.rstrip("/")
        self._shift_base_url = shift_base_url.rstrip("/")
        self._client_id = client_id
        self._timeout = timeout_seconds
        self._max_retries = max_retries
        self._backoff = backoff_seconds

    def list_teams(self, *, bearer_token: Optional[str]) -> List[Team]:
        url = f"{self._employee_base_url}/employee/api/v1/teams/abstracted"
        payload = self._get_json(url=url, bearer_token=bearer_token)

        raw_list = ((payload.get("content") or {}).get("data")) or []
        out: List[Team] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            tid = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            if tid and name:
                out.append(Team(id=tid, name=name))
        return out

    def list_employees(self, *, bearer_token: Optional[str], team_id: str) -> List[Employee]:
        url = f"{self._employee_base_url}/employee/api/v1/employee/abstracted"
        payload = self._get_json(url=url, bearer_token=bearer_token, params={"teamId": team_id})

        raw_list = ((payload.get("content") or {}).get("data")) or []
        out: List[Employee] = []
        for item in raw_list:
            if not isinstance(item, dict):
                continue
            eid = str(item.get("id") or "").strip()
            name = str(item.get("name") or "").strip()
            if eid and name:
                out.append(Employee(id=eid, name=name))
        return out
    
    def list_employee_shifts(self, *, bearer_token: Optional[str], employee_id: str) -> List[EmployeeShiftRaw]:
        url = f"{self._shift_base_url}/shift/api/v1/shift/get-employee-shifts"
        payload = self._get_json(url=url, bearer_token=bearer_token, params={"employeeId": employee_id})

        raw_list = ((payload.get("content") or {}).get("data")) or []
        if not isinstance(raw_list, list):
            return []
        return [EmployeeShiftRaw(raw=x) for x in raw_list if isinstance(x, dict)]



    def create_shift(self, *, payload: Dict[str, Any], bearer_token: Optional[str]) -> Dict[str, Any]:
        url = f"{self._shift_base_url}/shift/api/v1/shift"
        return self._post_json(url=url, bearer_token=bearer_token, payload=payload)

    # -----------------
    # internal helpers
    # -----------------

    def _headers(self, *, bearer_token: Optional[str]) -> Dict[str, str]:
        headers = {
            "accept": "application/json",
            "Content-Type": "application/json",
            "clientid": self._client_id,
            "accept-language": "en",
        }
        if bearer_token:
            headers["Authorization"] = f"{bearer_token}"
        return headers

    def _get_json(
        self,
        *,
        url: str,
        bearer_token: Optional[str],
        params: Optional[Dict[str, Any]] = None,
    ) -> Dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                resp = requests.get(
                    url,
                    headers=self._headers(bearer_token=bearer_token),
                    params=params,
                    timeout=self._timeout,
                )
                if 500 <= resp.status_code < 600:
                    raise ShiftApiError(f"Employee API 5xx error ({resp.status_code}): {resp.text}")
                if resp.status_code >= 400:
                    raise ShiftApiError(f"Employee API error ({resp.status_code}): {resp.text}")
                return resp.json() if resp.content else {}
            except (requests.RequestException, ShiftApiError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(self._backoff * attempt)

        raise ShiftApiError(f"Failed GET after retries: {last_exc}")

    def _post_json(
        self,
        *,
        url: str,
        bearer_token: Optional[str],
        payload: Dict[str, Any],
    ) -> Dict[str, Any]:
        last_exc: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                resp = requests.post(
                    url,
                    json=payload,
                    headers=self._headers(bearer_token=bearer_token),
                    timeout=self._timeout,
                )
                if 500 <= resp.status_code < 600:
                    raise ShiftApiError(f"Shift API 5xx error ({resp.status_code}): {resp.text}")
                if resp.status_code >= 400:
                    raise ShiftApiError(f"Shift API error ({resp.status_code}): {resp.text}")
                return resp.json() if resp.content else {}
            except (requests.RequestException, ShiftApiError) as exc:
                last_exc = exc
                if attempt >= self._max_retries:
                    break
                time.sleep(self._backoff * attempt)

        raise ShiftApiError(f"Failed POST after retries: {last_exc}")
