"""HTML → PDF with WeasyPrint. Imported lazily: WeasyPrint needs the Pango system libraries (in the Docker image;
on Windows only with the GTK runtime), and nothing else in the app should depend on them."""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)


class PdfUnavailable(RuntimeError):
    """WeasyPrint (or its system libraries) is not installed."""


def _html_class():
    try:
        from weasyprint import HTML
    except Exception as exc:  # noqa: BLE001 - ImportError, or OSError when the Pango DLLs are missing
        raise PdfUnavailable(f"PDF engine unavailable: {type(exc).__name__}") from exc
    return HTML


def pdf_available() -> bool:
    try:
        _html_class()
    except PdfUnavailable:
        return False
    return True


def render_pdf(html: str, *, max_pages: int) -> bytes:
    """The PDF bytes; a document longer than `max_pages` is cut to that many pages (logged)."""
    document = _html_class()(string=html).render()
    if max_pages > 0 and len(document.pages) > max_pages:
        logger.warning("export: PDF cut from %d to %d pages", len(document.pages), max_pages)
        document = document.copy(document.pages[:max_pages])
    return document.write_pdf()
