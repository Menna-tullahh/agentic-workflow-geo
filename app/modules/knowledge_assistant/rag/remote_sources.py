from __future__ import annotations

import io
import zipfile
from pathlib import Path
from typing import Tuple
from urllib.parse import urlparse
from urllib.request import Request, urlopen


def is_http_url(url: str) -> bool:
    try:
        p = urlparse(url)
        return p.scheme in {"http", "https"}
    except Exception:
        return False


def _download_bytes(url: str, *, timeout_s: int = 60) -> bytes:
    req = Request(
        url,
        headers={
            # Some object stores require a UA.
            "User-Agent": "GeoInTime/knowledge-assistant-reindex",
        },
        method="GET",
    )
    with urlopen(req, timeout=timeout_s) as resp:
        return resp.read()


def download_docs_bundle_to_folder(url: str, target_folder: str) -> Tuple[str, int]:
    """Download help-center docs from a URL into a folder.

    Supported:
      - .zip containing one or more .docx files
      - a single .docx file

    Returns (mode, docx_count).
    """
    Path(target_folder).mkdir(parents=True, exist_ok=True)
    payload = _download_bytes(url)

    # ZIP?
    if url.lower().endswith(".zip") or zipfile.is_zipfile(io.BytesIO(payload)):
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            z.extractall(target_folder)
        count = len(list(Path(target_folder).rglob("*.docx")))
        return ("zip", count)

    # DOCX?
    if url.lower().endswith(".docx"):
        out = Path(target_folder) / "help_center.docx"
        out.write_bytes(payload)
        return ("docx", 1)

    raise ValueError("Unsupported docs_url. Provide a .zip of .docx files or a single .docx")


def upload_file_put(local_path: str, put_url: str, *, timeout_s: int = 60) -> None:
    """Upload a file using HTTP PUT.

    This is intentionally minimal because object-storage "presigned URLs" usually expect PUT.
    """
    data = Path(local_path).read_bytes()
    req = Request(
        put_url,
        data=data,
        method="PUT",
        headers={
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(data)),
            "User-Agent": "GeoInTime/knowledge-assistant-reindex",
        },
    )
    with urlopen(req, timeout=timeout_s) as resp:
        code = getattr(resp, "status", None) or getattr(resp, "getcode", lambda: None)()
        if code is not None and not (200 <= int(code) < 300):
            raise RuntimeError(f"Upload failed with status {code}")
