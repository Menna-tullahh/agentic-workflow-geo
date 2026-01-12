from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Tuple

from docx import Document  # python-docx


@dataclass(frozen=True)
class DocxDoc:
    source_name: str  # filename
    text: str         # extracted plain text


def _extract_docx_text(path: Path) -> str:
    doc = Document(str(path))

    parts: List[str] = []

    # Paragraphs
    for p in doc.paragraphs:
        t = (p.text or "").strip()
        if t:
            parts.append(t)

    # Tables (optional but useful for help centers)
    for table in doc.tables:
        for row in table.rows:
            row_text = " | ".join((cell.text or "").strip() for cell in row.cells)
            row_text = row_text.strip()
            if row_text:
                parts.append(row_text)

    return "\n".join(parts).strip()


def load_docx_folder(folder: str) -> List[DocxDoc]:
    base = Path(folder)
    if not base.exists():
        raise FileNotFoundError(f"Help center folder not found: {base.resolve()}")

    docs: List[DocxDoc] = []
    for p in sorted(base.rglob("*.docx")):
        text = _extract_docx_text(p)
        if text:
            docs.append(DocxDoc(source_name=p.name, text=text))
    return docs
