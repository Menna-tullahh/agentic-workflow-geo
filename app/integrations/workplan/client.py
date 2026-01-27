from __future__ import annotations

import time
import requests
from typing import Any, Dict, Optional


class WorkplanApiError(RuntimeError):
    pass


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
        """
        Calls POST /data/api/v1/work-plan

        Retries on:
        - network errors
        - 5xx responses

        Raises:
        - WorkplanApiError on final failure
        """
        url = f"{self._base_url}/employer/api/v1/work-plan"

        headers = {
            "Content-Type": "application/json",
            "clientid": self._client_id,
            "accept-language" : "en",
        }

        if bearer_token:
            headers["Authorization"] = f"{bearer_token}"

        last_exc: Exception | None = None

        for attempt in range(1, self._max_retries + 1):
            try:
                print("payload: ", payload)
                print("url: ", url)
                print("headers: ", headers)
                resp = requests.post(
                    url,
                    json=payload,
                    headers=headers,
                    timeout=self._timeout,
                )

                # Retry only on 5xx
                if 500 <= resp.status_code < 600:
                    raise WorkplanApiError(
                        f"Workplan API 5xx error ({resp.status_code}): {resp.text}"
                    )

                # Hard failure on 4xx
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
