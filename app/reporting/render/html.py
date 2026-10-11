"""Export snapshot → a self-contained HTML document (the input of the PDF engine; also served as a preview)."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

from jinja2 import Environment, FileSystemLoader, select_autoescape

from app.core.i18n import t
from app.reporting.blocks import BarsBlock
from app.reporting.exporter import zone
from app.reporting.store import ExportRecord

_HERE = Path(__file__).parent
_ENV = Environment(loader=FileSystemLoader(_HERE / "templates"), autoescape=select_autoescape(default=True),
                   trim_blocks=True, lstrip_blocks=True)


def _local(value: str | datetime | None, timezone: str) -> str:
    """ISO / datetime → 'YYYY-MM-DD HH:MM' in the export's timezone; unparseable text comes back unchanged."""
    if value is None or value == "":
        return ""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return value
    if value.tzinfo is None:
        return f"{value:%Y-%m-%d %H:%M}"
    return f"{value.astimezone(zone(timezone)):%Y-%m-%d %H:%M}"


def _bars(block: BarsBlock) -> list[dict[str, Any]]:
    top = max((item.value for item in block.items), default=0.0)
    return [{"label": item.label, "display": item.display,
             "pct": round(100 * item.value / top, 1) if top > 0 and item.value > 0 else 0.0} for item in block.items]


def build_view(record: ExportRecord) -> dict[str, Any]:
    lang = record.language
    entries = []
    for n, entry in enumerate(record.entries, start=1):
        blocks = []
        for block in entry.blocks:
            view = block.model_dump()
            if isinstance(block, BarsBlock):
                view["items"] = _bars(block)
            if block.type == "table" and block.total_rows is not None and block.total_rows > len(block.rows):
                view["showing"] = t("rp.showing", lang=entry.language, shown=len(block.rows), total=block.total_rows)
            blocks.append(view)
        entries.append({
            "n": n, "anchor": f"q{n}", "language": entry.language, "dir": "rtl" if entry.language == "ar" else "ltr",
            "label": t("rp.question", lang=lang, n=n), "question": entry.question,
            "answer_text": entry.answer_text, "blocks": blocks,
            "asked_at": t("rp.asked_at", lang=lang, date=_local(entry.asked_at, record.timezone)),
            "data_as_of": t("rp.data_as_of", lang=lang, date=_local(entry.data_as_of, record.timezone))
            if entry.data_as_of else "",
        })
    return {
        "lang": lang, "dir": "rtl" if lang == "ar" else "ltr",
        "title": t("rp.title", lang=lang),
        "generated": t("rp.generated", lang=lang, date=_local(record.created_at, record.timezone)),
        "count": t("rp.questions", lang=lang, n=len(entries)),
        "contents": t("rp.contents", lang=lang),
        "answer_label": t("rp.answer", lang=lang),
        "page_label": t("rp.page", lang=lang),
        "css": (_HERE / "templates" / "report.css").read_text(encoding="utf-8"),
        "entries": entries,
    }


def render_html(record: ExportRecord) -> str:
    return _ENV.get_template("report.html.j2").render(**build_view(record))
