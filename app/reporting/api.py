"""GET /v1/exports/{export_id}: the PDF of an export snapshot (or its HTML preview with ?format=html)."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import HTMLResponse, Response

from app.reporting.exporter import EXPORT_ID
from app.reporting.render.html import render_html
from app.reporting.render.pdf import PdfUnavailable, render_pdf
from app.reporting.store import ExportRecord
from app.security.jwt_auth import require_jwt

router = APIRouter(prefix="/v1/exports", tags=["exports"])


def _owns(record: ExportRecord, claims: Dict[str, Any]) -> bool:
    """Same matching as the orchestrate endpoint: a claim that is present must match the export's owner. With auth
    off there are no claims, and the unguessable export id is the only key."""
    claim_org = claims.get("employer_id") or claims.get("org") or claims.get("tenant_id")
    claim_user = claims.get("sub") or claims.get("user_id")
    if claim_org is not None and str(claim_org) != record.employer_id:
        return False
    if claim_user is not None and str(claim_user) != record.user_id:
        return False
    return True


@router.get("/{export_id}")
def download_export(export_id: str, request: Request, format: Literal["pdf", "html"] = "pdf",
                    claims: Dict[str, Any] = Depends(require_jwt)) -> Response:
    if not EXPORT_ID.match(export_id):
        raise HTTPException(status_code=404, detail="Export not found")
    record = request.app.state.export_store.get(export_id)
    if record is None or record.is_expired(datetime.now(timezone.utc)):
        raise HTTPException(status_code=404, detail="Export not found or expired")
    if request.app.state.settings.export_check_owner and claims and not _owns(record, claims):
        raise HTTPException(status_code=403, detail="This export belongs to another user")

    html = render_html(record)
    if format == "html":
        return HTMLResponse(html, headers={"Cache-Control": "private, no-store"})
    try:
        pdf = render_pdf(html, max_pages=request.app.state.settings.export_max_pdf_pages)
    except PdfUnavailable:
        raise HTTPException(status_code=503, detail="PDF rendering is not available on this server")
    return Response(pdf, media_type="application/pdf", headers={
        "Content-Disposition": f'attachment; filename="{record.filename}"',
        "Cache-Control": "private, no-store",
    })
