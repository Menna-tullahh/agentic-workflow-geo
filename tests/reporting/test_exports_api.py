"""GET /v1/exports/{id}: ownership, expiry, formats. The PDF bytes are checked only where WeasyPrint can run."""
from datetime import timedelta

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.reporting.api import router
from app.reporting.render.pdf import pdf_available
from app.reporting.store import InMemoryExportStore
from app.security.jwt_auth import require_jwt
from tests.reporting.helpers import NOW, entry, record

OWNER = {"sub": "u-1", "employer_id": "employer-1"}
EXPORT = "a" * 32


def client(claims: dict, *, expired: bool = False, check_owner: bool = True) -> TestClient:
    app = FastAPI()
    app.include_router(router)
    app.state.settings = Settings(_env_file=None, EXPORT_CHECK_OWNER=check_owner)
    store = InMemoryExportStore()
    rec = record([entry(1, question="How many tasks are overdue?")], export_id=EXPORT)
    # The endpoint checks expiry against the real clock.
    rec = rec.model_copy(update={"expires_at": NOW + timedelta(minutes=1) if expired else NOW + timedelta(days=36500)})
    store.put(rec)
    app.state.export_store = store
    app.dependency_overrides[require_jwt] = lambda: claims
    return TestClient(app)


def test_owner_gets_the_html_preview():
    resp = client(OWNER).get(f"/v1/exports/{EXPORT}?format=html")
    assert resp.status_code == 200 and resp.headers["content-type"].startswith("text/html")
    assert "How many tasks are overdue?" in resp.text


def test_owner_gets_the_pdf_or_a_clear_503():
    resp = client(OWNER).get(f"/v1/exports/{EXPORT}")
    if pdf_available():
        assert resp.status_code == 200 and resp.headers["content-type"] == "application/pdf"
        assert resp.content.startswith(b"%PDF")
        assert 'filename="analytics-report-20261003-0800.pdf"' in resp.headers["content-disposition"]
    else:
        assert resp.status_code == 503


@pytest.mark.parametrize("claims", [{"sub": "someone-else", "employer_id": "employer-1"},
                                    {"sub": "u-1", "employer_id": "other-employer"}])
def test_another_user_is_refused(claims):
    assert client(claims).get(f"/v1/exports/{EXPORT}?format=html").status_code == 403


def test_owner_check_off_by_default_lets_anyone_with_the_id_download():
    assert Settings(_env_file=None).export_check_owner is False
    other = {"sub": "someone-else", "employer_id": "other-employer"}
    assert client(other, check_owner=False).get(f"/v1/exports/{EXPORT}?format=html").status_code == 200


def test_auth_off_uses_the_unguessable_id():
    assert client({}).get(f"/v1/exports/{EXPORT}?format=html").status_code == 200


@pytest.mark.parametrize("export_id", ["b" * 32, "not-an-id", "A" * 32])
def test_unknown_or_malformed_ids_are_404(export_id):
    assert client(OWNER).get(f"/v1/exports/{export_id}?format=html").status_code == 404


def test_expired_export_is_404():
    assert client(OWNER, expired=True).get(f"/v1/exports/{EXPORT}?format=html").status_code == 404
