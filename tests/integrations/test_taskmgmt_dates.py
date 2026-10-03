from __future__ import annotations

from datetime import datetime, timezone

from app.integrations.taskmgmt.dates import LOCAL_FIELDS, UTC_FIELDS, parse_api_datetime
from tests.helpers.fixtures import load_fixture


def _utc(*args: int) -> datetime:
    return datetime(*args, tzinfo=timezone.utc)


def test_dates_local_string():
    got = parse_api_datetime("2026-08-11 13:44:48", field="activity", employer_tz="Africa/Cairo")
    assert got == _utc(2026, 8, 11, 10, 44, 48)
    assert got.utcoffset().total_seconds() == 0


def test_dates_array_utc():
    got = parse_api_datetime([2026, 8, 11, 10, 44, 48, 777000000], field="approved_at", employer_tz="Africa/Cairo")
    assert got == datetime(2026, 8, 11, 10, 44, 48, 777000, tzinfo=timezone.utc)


def test_dates_offset_wins():
    expected = _utc(2026, 8, 11, 10, 44, 48)
    for field in ("due", "start", "subtask_due", "activity", "approved_at"):
        assert parse_api_datetime("2026-08-11T13:44:48+03:00", field=field, employer_tz="Africa/Cairo") == expected
    assert parse_api_datetime("2026-08-11T10:44:48Z", field="due", employer_tz="Africa/Cairo") == expected


def test_dates_bad_input():
    for bad in (None, "", "garbage", [2026], "2026-13-45 99:99:99", [2026, 13, 1], 12345, {}):
        assert parse_api_datetime(bad, field="due", employer_tz="Africa/Cairo") is None


def test_dates_hypothesis_on_fixture():
    details = load_fixture("details_5")["response"]["content"]["data"]
    override = next(a for a in details["activityLog"] if a["actionType"] == "COMPLETED_BY_OVERRIDE")
    activity_time = parse_api_datetime(override["timestamp"], field="activity", employer_tz="Africa/Cairo")
    approved_at = parse_api_datetime(details["approval"]["approvedAt"], field="approved_at", employer_tz="Africa/Cairo")
    assert activity_time is not None and approved_at is not None
    assert abs((activity_time - approved_at).total_seconds()) < 2


# ---- extras (not in the P01 test table): rules stated in the dates.py contract ----


def test_dates_string_variants():
    assert parse_api_datetime("2026-08-11T13:44:48.5", field="due", employer_tz="Africa/Cairo") == datetime(
        2026, 8, 11, 10, 44, 48, 500000, tzinfo=timezone.utc
    )
    # approved_at is UTC: no shift
    assert parse_api_datetime("2026-08-11 10:44:48", field="approved_at", employer_tz="Africa/Cairo") == _utc(
        2026, 8, 11, 10, 44, 48
    )
    # 3-element array is midnight
    assert parse_api_datetime([2026, 8, 11], field="approved_at", employer_tz="Africa/Cairo") == _utc(2026, 8, 11)


def test_dates_unknown_timezone_never_raises():
    assert parse_api_datetime("2026-08-11 13:44:48", field="due", employer_tz="Not/AZone") == _utc(2026, 8, 11, 13, 44, 48)


def test_field_sets_are_disjoint_and_cover_all_fields():
    assert LOCAL_FIELDS.isdisjoint(UTC_FIELDS)
    assert LOCAL_FIELDS | UTC_FIELDS == {"due", "start", "subtask_due", "activity", "approved_at"}
