from datetime import timedelta

import pytest

from app.reporting.exporter import EXPORT_ID, create_export, filename_for, parse_scope
from app.reporting.store import InMemoryExportStore
from tests.reporting.helpers import NOW, entry, record


@pytest.mark.parametrize("text, expected", [
    ("export this as pdf", 10),
    ("export the last 3 as pdf", 3),
    ("pdf of the latest 2 please", 2),
    ("صدّر آخر ٣ أسئلة PDF", 3),
    ("export the last 50", 10),           # clamped to what is available
    ("export the last 0", 1),
])
def test_parse_scope(text, expected):
    assert parse_scope(text, 10) == expected


def test_create_export_snapshots_the_entries():
    store = InMemoryExportStore()
    entries = [entry(1), entry(2)]
    info = create_export(store, entries, employer_id="employer-1", user_id="u-1", language="en",
                         timezone="Africa/Cairo", now=NOW, ttl_hours=24)
    assert EXPORT_ID.match(info.export_id) and info.download_url == f"/v1/exports/{info.export_id}"
    assert info.questions == 2 and info.filename == "analytics-report-20261003-0800.pdf"   # Cairo local time
    stored = store.get(info.export_id)
    assert stored is not None and [e.id for e in stored.entries] == ["e1", "e2"]
    assert (stored.employer_id, stored.user_id) == ("employer-1", "u-1")
    assert stored.expires_at - stored.created_at == timedelta(hours=24)
    assert not stored.is_expired(NOW) and stored.is_expired(NOW + timedelta(hours=24))


def test_in_memory_store_drops_expired_records():
    store = InMemoryExportStore()
    store.put(record([entry(1)], export_id="a" * 32, ttl_hours=1))
    later = record([entry(1)], export_id="b" * 32).model_copy(update={"created_at": NOW + timedelta(hours=2)})
    store.put(later)
    assert store.get("a" * 32) is None and store.get("b" * 32) is not None


def test_filename_falls_back_to_utc_for_an_unknown_zone():
    assert filename_for(NOW, "Not/AZone") == "analytics-report-20261003-0500.pdf"
