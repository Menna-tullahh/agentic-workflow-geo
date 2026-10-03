"""Record read-only Task Management API responses as fixtures (Part 0 of docs/tasks_analyzer/PLAN.md).

Read-only by construction: every request goes through `Recorder.call`, which refuses any
(method, path) that is not in READ_ONLY_ENDPOINTS. The POST entries there are board/query
endpoints that only read data; no create/update/delete/assign/execution endpoint is reachable.

The token is read from TASKMGMT_TOKEN or --token-file and is never printed or written to disk.
Raw responses go to --out (default: tests/fixtures/taskmgmt/raw, git-ignored); sanitized
fixtures are derived from them later.

Usage (PowerShell):
    $env:TASKMGMT_TOKEN = "<wrapped token>"; python scripts/taskmgmt_capture.py
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT))

DEFAULT_BASE_URL = "https://stagingdev.geointime.com/taskmgmt"
DEFAULT_OUT_DIR = REPO_ROOT / "tests" / "fixtures" / "taskmgmt" / "raw"

# Every call must be one of these. POST entries are board/query endpoints that only read data.
READ_ONLY_ENDPOINTS = {
    ("GET", "/api/v1/lookups/enums"),
    ("GET", "/api/v1/lookups/sites/employees"),
    ("GET", "/api/v1/tasks"),
    ("GET", "/api/v1/tasks/details"),
    ("GET", "/api/v1/tasks/activity-log"),
    ("GET", "/api/v1/tasks/board/statistics"),
    ("GET", "/api/v1/tasks/home-summary"),
    ("GET", "/api/v1/tasks/summary"),
    ("GET", "/api/v1/tasks/active-count"),
    ("POST", "/api/v1/tasks/board/cards"),
    ("POST", "/api/v1/tasks/board/by-status"),
    ("POST", "/api/v1/tasks/board/by-priority"),
    ("POST", "/api/v1/tasks/board/by-site"),
    ("POST", "/api/v1/tasks/board/by-employee"),
    ("POST", "/api/v1/tasks/board/subtasks"),
    ("POST", "/api/v1/tasks/status-counts-by-site"),
}

# Stop issuing calls before the (short-lived) token can expire mid-run.
RUN_BUDGET_SECONDS = 240
VOLUME_PAGE_SIZE = 100
VOLUME_MAX_PAGES = 10


# -----------------
# token helpers
# -----------------


def _load_token(token_file: Optional[str]) -> str:
    if token_file:
        return Path(token_file).read_text(encoding="utf-8").strip()
    token = (os.environ.get("TASKMGMT_TOKEN") or "").strip()
    if not token:
        sys.exit("Set TASKMGMT_TOKEN or pass --token-file.")
    return token


def _decode_claims(wrapped_token: str) -> Dict[str, Any]:
    """Best-effort, unverified claim decode (only to read employerId/timeZone/exp)."""
    try:
        from app.core.config import Settings
        from app.security.token_decrypt import decrypt_bearer_token

        raw_jwt = decrypt_bearer_token(Settings(), wrapped_token)
        payload = raw_jwt.split(".")[1]
        payload += "=" * (-len(payload) % 4)
        return json.loads(base64.urlsafe_b64decode(payload))
    except Exception as exc:  # pragma: no cover - diagnostics only
        print(f"[warn] could not decode token claims: {type(exc).__name__}")
        return {}


# -----------------
# response helpers
# -----------------


def _items(data: Any) -> List[Dict[str, Any]]:
    """Find the list of records inside an unknown envelope."""
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if not isinstance(data, dict):
        return []
    paths = (("content", "data", "content"), ("content", "data"), ("content", "content"), ("content",), ("data",), ("items",))
    for path in paths:
        node: Any = data
        for key in path:
            node = node.get(key) if isinstance(node, dict) else None
        if isinstance(node, list):
            return [x for x in node if isinstance(x, dict)]
    return []


def _shape(data: Any, depth: int = 0) -> Any:
    """Compact structural summary used in the manifest."""
    if depth > 3:
        return "..."
    if isinstance(data, dict):
        return {k: _shape(v, depth + 1) for k, v in list(data.items())[:25]}
    if isinstance(data, list):
        return [f"list[{len(data)}]", _shape(data[0], depth + 1)] if data else "list[0]"
    return type(data).__name__


def _first(items: List[Dict[str, Any]], *keys: str) -> Optional[str]:
    for item in items:
        for key in keys:
            if item.get(key):
                return str(item[key])
    return None


def _total_elements(data: Any) -> Optional[int]:
    """totalElements from a board envelope or from the Spring Page inside GET /tasks."""
    if not isinstance(data, dict):
        return None
    if isinstance(data.get("totalElements"), int):
        return data["totalElements"]
    page = (data.get("content") or {}).get("data") if isinstance(data.get("content"), dict) else None
    if isinstance(page, dict) and isinstance(page.get("totalElements"), int):
        return page["totalElements"]
    return None


def _group_refs(items: List[Dict[str, Any]]) -> List[Tuple[str, str, int]]:
    """(id, name, count) from by-site / by-employee items, largest count first."""
    refs = []
    for item in items:
        group = item.get("groupData")
        if isinstance(group, dict) and group.get("id"):
            refs.append((str(group["id"]), str(group.get("name") or ""), int(item.get("count") or 0)))
    return sorted(refs, key=lambda r: -r[2])


def _has_arabic(text: str) -> bool:
    return any("؀" <= ch <= "ۿ" for ch in text or "")


# -----------------
# recorder
# -----------------


class Recorder:
    def __init__(self, *, base_url: str, token: str, out_dir: Path, language: str) -> None:
        self._base_url = base_url.rstrip("/")
        self._token = token
        self._out_dir = out_dir
        self._language = language
        self._session = requests.Session()
        self._auth_headers: Dict[str, str] = {}
        self._started = time.monotonic()
        self.manifest: List[Dict[str, Any]] = []
        self.notes: Dict[str, Any] = {}

    def out_of_time(self) -> bool:
        return time.monotonic() - self._started > RUN_BUDGET_SECONDS

    def call(
        self,
        name: str,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        body: Optional[Dict[str, Any]] = None,
        auth_headers: Optional[Dict[str, str]] = None,
        save: bool = True,
    ) -> Tuple[int, Any]:
        if (method, path) not in READ_ONLY_ENDPOINTS:
            raise RuntimeError(f"Refusing non-allow-listed call: {method} {path}")
        if self.out_of_time():
            print(f"[skip] {name}: run budget exhausted")
            return 0, None

        headers = {"accept": "application/json", "language": self._language}
        headers.update(auth_headers if auth_headers is not None else self._auth_headers)
        started = time.monotonic()
        try:
            resp = self._session.request(
                method,
                f"{self._base_url}{path}",
                params=params,
                json=body if method == "POST" else None,
                headers=headers,
                timeout=30,
            )
            status = resp.status_code
            try:
                data: Any = resp.json()
            except ValueError:
                data = resp.text
        except requests.RequestException as exc:
            status, data = -1, f"{type(exc).__name__}: {exc}"
        elapsed_ms = int((time.monotonic() - started) * 1000)

        record = {
            "name": name,
            "request": {"method": method, "path": path, "params": params, "body": body},
            "status": status,
            "elapsed_ms": elapsed_ms,
        }
        if save:
            self._out_dir.mkdir(parents=True, exist_ok=True)
            (self._out_dir / f"{name}.json").write_text(
                json.dumps({**record, "response": data}, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        self.manifest.append({**record, "item_count": len(_items(data)), "shape": _shape(data)})
        print(f"[{status}] {name} ({elapsed_ms} ms, items={len(_items(data))})")
        return status, data

    def probe_auth(self) -> bool:
        """Find which Authorization form the gateway accepts (header values are never recorded)."""
        variants = [
            ("auth_probe_raw", {"Authorization": self._token}),
            ("auth_probe_bearer", {"Authorization": f"Bearer {self._token}"}),
            ("auth_probe_bearer_clientid", {"Authorization": f"Bearer {self._token}", "clientid": "GEMPR_ADMIN_WEB_PORTAL"}),
            ("auth_probe_raw_clientid", {"Authorization": self._token, "clientid": "GEMPR_ADMIN_WEB_PORTAL"}),
        ]
        for name, headers in variants:
            status, _ = self.call(name, "GET", "/api/v1/lookups/enums", auth_headers=headers)
            if 200 <= status < 300:
                self._auth_headers = headers
                return True
        return False


# -----------------
# capture plan
# -----------------


def _collect_pages(
    rec: Recorder,
    prefix: str,
    method: str,
    path: str,
    *,
    body: Optional[Dict[str, Any]],
    page_size: int = VOLUME_PAGE_SIZE,
) -> List[Dict[str, Any]]:
    """Page through a row source until an empty page; record duplicate/missing evidence in notes."""
    rows: List[Dict[str, Any]] = []
    total: Optional[int] = None
    pages = 0
    for page in range(VOLUME_MAX_PAGES):
        _, data = rec.call(f"{prefix}_p{page}_s{page_size}", method, path, params={"page": page, "size": page_size}, body=body)
        items = _items(data)
        total = total if total is not None else _total_elements(data)
        if not items:
            break
        pages += 1
        rows.extend(items)
    unique = {str(r.get("id")): r for r in rows if r.get("id")}
    rec.notes[prefix] = {
        "page_size": page_size,
        "pages_with_rows": pages,
        "rows": len(rows),
        "unique_ids": len(unique),
        "duplicates": len(rows) - len(unique),
        "total_elements": total,
        "missing_vs_total": (total - len(unique)) if total is not None else None,
    }
    return list(unique.values())


def _probe_page_size(rec: Recorder, prefix: str, method: str, path: str, *, body: Optional[Dict[str, Any]], size: int) -> None:
    status, data = rec.call(f"{prefix}_p0_s{size}", method, path, params={"page": 0, "size": size}, body=body, save=False)
    items = _items(data)
    rec.notes[f"{prefix}_single_page_s{size}"] = {
        "status": status,
        "rows": len(items),
        "unique_ids": len({str(r.get("id")) for r in items if r.get("id")}),
        "total_elements": _total_elements(data),
    }


def _pick_tasks(cards: List[Dict[str, Any]]) -> List[str]:
    """Up to 6 tasks covering the shapes the analyzer cares about."""
    wanted = [
        lambda c: c.get("status") != "COMPLETED" and (c.get("subtaskTotalCount") or 0) > 0,
        lambda c: c.get("status") == "ON_HOLD",
        lambda c: c.get("status") == "NOT_STARTED" and c.get("overdue"),
        lambda c: c.get("status") == "AWAITING_CLIENT_RESPONSE",
        lambda c: c.get("status") in ("PENDING_APPROVAL", "PENDING_VERIFICATION", "DONE_PENDING"),
        lambda c: c.get("status") == "COMPLETED" and (c.get("subtaskTotalCount") or 0) > 0,
    ]
    picked: List[str] = []
    for predicate in wanted:
        match = next((c for c in cards if c.get("id") and str(c["id"]) not in picked and predicate(c)), None)
        if match:
            picked.append(str(match["id"]))
    return picked


def capture(rec: Recorder, *, employer_id: Optional[str], time_zone: str) -> None:
    board = "/api/v1/tasks/board"
    cards_path = f"{board}/cards"
    page_small = {"page": 0, "size": 5}
    page_20 = {"page": 0, "size": 20}

    # enums (the auth probe response isn't kept as a fixture)
    rec.call("lookups_enums", "GET", "/api/v1/lookups/enums")

    # caller-scoped summaries (employee endpoints; 401 for manager roles)
    rec.call("board_statistics", "GET", f"{board}/statistics")
    rec.call("home_summary", "GET", "/api/v1/tasks/home-summary")

    # aggregates without filters
    rec.call("by_status_all", "POST", f"{board}/by-status", body={})
    rec.call("by_priority_all", "POST", f"{board}/by-priority", body={})
    _, by_site = rec.call("by_site_all", "POST", f"{board}/by-site", params={"page": 0, "size": 50}, body={})
    _, by_emp_p0 = rec.call("by_employee_all", "POST", f"{board}/by-employee", params={"page": 0, "size": 50}, body={})
    _, by_emp_p1 = rec.call("by_employee_all_p1", "POST", f"{board}/by-employee", params={"page": 1, "size": 50}, body={})
    sites = _group_refs(_items(by_site))
    employees = _group_refs(_items(by_emp_p0) + _items(by_emp_p1))

    # rows + pagination evidence (both row sources)
    rec.call("cards_p0_s5", "POST", cards_path, params=page_small, body={})
    rec.call("cards_p1_s5", "POST", cards_path, params={"page": 1, "size": 5}, body={})
    rec.call("cards_groupby_priority", "POST", cards_path, params=page_small, body={"groupBy": "PRIORITY"})
    cards = _collect_pages(rec, "cards", "POST", cards_path, body={})
    _collect_pages(rec, "tasks_list", "GET", "/api/v1/tasks", body=None)
    for size in (300, 1000):
        _probe_page_size(rec, "cards", "POST", cards_path, body={}, size=size)
        _probe_page_size(rec, "tasks_list", "GET", "/api/v1/tasks", body=None, size=size)

    # do the board endpoints honor filters?
    rec.call("by_status_priority_high", "POST", f"{board}/by-status", body={"priority": "HIGH"})
    rec.call("by_employee_over_due", "POST", f"{board}/by-employee", params={"page": 0, "size": 50}, body={"status": "OVER_DUE"})
    rec.call("by_site_over_due", "POST", f"{board}/by-site", params={"page": 0, "size": 50}, body={"status": "OVER_DUE"})
    rec.call("cards_over_due", "POST", cards_path, params=page_20, body={"status": "OVER_DUE"})
    rec.call("cards_open", "POST", cards_path, params=page_20, body={"excludeStatuses": ["COMPLETED"]})
    rec.call("cards_urgent", "POST", cards_path, params=page_20, body={"priority": "URGENT"})
    rec.call("tasks_list_status", "GET", "/api/v1/tasks", params={**page_small, "status": "IN_PROGRESS"})

    # site-scoped
    if sites:
        site_id = sites[0][0]
        rec.call("cards_site", "POST", cards_path, params=page_20, body={"siteIds": [site_id]})
        rec.call("by_status_site", "POST", f"{board}/by-status", body={"siteIds": [site_id]})
        rec.call("by_employee_site", "POST", f"{board}/by-employee", params={"page": 0, "size": 50}, body={"siteIds": [site_id]})
        rec.call("lookup_site_employees", "GET", "/api/v1/lookups/sites/employees", params={"siteId": site_id})
        rec.call("tasks_list_site", "GET", "/api/v1/tasks", params={**page_small, "siteIds": site_id})
        if len(sites) > 1:
            rec.call("by_status_two_sites", "POST", f"{board}/by-status", body={"siteIds": [sites[0][0], sites[1][0]]})

    # employee-scoped
    employee_id = employees[0][0] if employees else None
    if employee_id:
        rec.call("cards_employee", "POST", cards_path, params=page_20, body={"assigneeEmployeeId": employee_id})
        rec.call("by_status_employee", "POST", f"{board}/by-status", body={"assigneeEmployeeId": employee_id})
        rec.call("cards_employee_over_due", "POST", cards_path, params=page_20,
                 body={"assigneeEmployeeId": employee_id, "status": "OVER_DUE"})
        rec.call("subtasks_employee", "POST", f"{board}/subtasks", params=page_20, body={"assigneeEmployeeId": employee_id})
        employee_name = employees[0][1]
        if employee_name:
            rec.call("cards_employee_name_partial", "POST", cards_path, params=page_20,
                     body={"employeeName": employee_name.split()[0][:4]})
            rec.call("cards_employee_name_lower", "POST", cards_path, params=page_20,
                     body={"employeeName": employee_name.lower()})
    arabic_names = [r[1] for r in employees if _has_arabic(r[1])] or [
        a.get("name") for c in cards for a in (c.get("assignees") or []) if _has_arabic(a.get("name") or "")
    ]
    if arabic_names:
        rec.call("cards_employee_name_arabic", "POST", cards_path, params=page_20,
                 body={"employeeName": arabic_names[0].split()[0]})

    # free-text search on titles
    title = _first(cards, "title")
    if title:
        rec.call("cards_search", "POST", cards_path, params=page_20, body={"search": title.split()[0]})
    arabic_title = next((c["title"] for c in cards if _has_arabic(c.get("title") or "")), None)
    if arabic_title:
        rec.call("cards_search_arabic", "POST", cards_path, params=page_20, body={"search": arabic_title.split()[0]})

    # subtasks board (employee endpoint; 401 for manager roles)
    rec.call("subtasks_p0", "POST", f"{board}/subtasks", params=page_20, body={})

    # per-task detail + activity covering the statuses the analyzer cares about
    picked = _pick_tasks(cards)
    for i, task_id in enumerate(picked):
        rec.call(f"details_{i}", "GET", "/api/v1/tasks/details", params={"id": task_id})
        rec.call(f"activity_log_{i}", "GET", "/api/v1/tasks/activity-log", params={"id": task_id})
    if picked:
        rec.call("subtasks_of_task", "POST", f"{board}/subtasks", params=page_20, body={"id": picked[0]})

    # internal-style endpoints that take employerId / timeZone
    if employer_id:
        rec.call(
            "status_counts_by_site", "POST", "/api/v1/tasks/status-counts-by-site",
            params={"employerId": employer_id, "timeZone": time_zone}, body={},
        )
        if employee_id:
            rec.call("active_count", "GET", "/api/v1/tasks/active-count", params={"employerId": employer_id, "employeeId": employee_id})
            rec.call(
                "summary_employee", "GET", "/api/v1/tasks/summary",
                params={"employerId": employer_id, "employeeId": employee_id, "timeZone": time_zone},
            )
            today = date.today()
            rec.call(
                "summary_employee_range", "GET", "/api/v1/tasks/summary",
                params={
                    "employerId": employer_id, "employeeId": employee_id, "timeZone": time_zone,
                    "fromDate": (today - timedelta(days=30)).isoformat(), "toDate": (today + timedelta(days=30)).isoformat(),
                },
            )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base-url", default=DEFAULT_BASE_URL)
    parser.add_argument("--token-file", default=None)
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    parser.add_argument("--language", default="en")
    parser.add_argument("--employer-id", default=None, help="Defaults to the token's employerId claim.")
    parser.add_argument("--time-zone", default=None, help="Defaults to the token's timeZone claim.")
    args = parser.parse_args()

    token = _load_token(args.token_file)
    claims = _decode_claims(token)
    exp = claims.get("exp")
    if exp and datetime.fromtimestamp(exp, timezone.utc) <= datetime.now(timezone.utc):
        sys.exit(f"Token expired at {datetime.fromtimestamp(exp, timezone.utc).isoformat()}; get a fresh one.")

    authorities = [a.get("authority") for a in claims.get("authorities") or [] if isinstance(a, dict)]
    print(f"authorities={authorities} employerId={claims.get('employerId')} timeZone={claims.get('timeZone')}")

    out_dir = Path(args.out) / datetime.now().strftime("%Y%m%d_%H%M%S")
    rec = Recorder(base_url=args.base_url, token=token, out_dir=out_dir, language=args.language)

    if rec.probe_auth():
        capture(
            rec,
            employer_id=args.employer_id or claims.get("employerId"),
            time_zone=args.time_zone or claims.get("timeZone") or "Africa/Cairo",
        )
    else:
        print("No Authorization form was accepted; stopping after the auth probe.")

    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "manifest.json").write_text(
        json.dumps({"authorities": authorities, "notes": rec.notes, "calls": rec.manifest}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    for key, note in rec.notes.items():
        print(f"[note] {key}: {note}")
    print(f"Saved {len(rec.manifest)} calls to {out_dir}")


if __name__ == "__main__":
    main()
