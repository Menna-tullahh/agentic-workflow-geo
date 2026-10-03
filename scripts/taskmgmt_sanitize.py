"""Turn a raw Task Management capture into committable test fixtures (Part 0 of docs/tasks_analyzer/PLAN.md).

Strips URLs (e.g. pre-signed S3 image links), phone numbers and coordinates; keeps names and titles
(staging test data, decision D-14). Auth probes are skipped.

Usage:
    python scripts/taskmgmt_sanitize.py                      # latest folder under tests/fixtures/taskmgmt/raw
    python scripts/taskmgmt_sanitize.py --raw tests/fixtures/taskmgmt/raw/20261003_073428
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
RAW_ROOT = REPO_ROOT / "tests" / "fixtures" / "taskmgmt" / "raw"
DEFAULT_OUT_DIR = REPO_ROOT / "tests" / "fixtures" / "taskmgmt"

DROP_KEYS = {"image", "imagePresignedUrl", "fileUrl", "clientWhatsApp", "maskedWhatsApp", "latitude", "longitude", "coordinate"}
URL_RE = re.compile(r"https?://\S+")
FORBIDDEN_SUBSTRINGS = ("amazonaws", "X-Amz", "http://", "https://")


def sanitize(node: Any) -> Any:
    if isinstance(node, dict):
        return {k: sanitize(v) for k, v in node.items() if k not in DROP_KEYS}
    if isinstance(node, list):
        return [sanitize(v) for v in node]
    if isinstance(node, str):
        return URL_RE.sub("<url>", node)
    return node


def _latest_raw_dir() -> Path:
    dirs = sorted(p for p in RAW_ROOT.iterdir() if p.is_dir()) if RAW_ROOT.exists() else []
    if not dirs:
        sys.exit(f"No raw captures under {RAW_ROOT}")
    return dirs[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", default=None, help="Raw capture folder (default: latest).")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    args = parser.parse_args()

    raw_dir = Path(args.raw) if args.raw else _latest_raw_dir()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    # Fixtures always reflect exactly one capture: drop the previous set (raw/ is untouched).
    for stale in out_dir.glob("*.json"):
        stale.unlink()

    written = 0
    for src in sorted(raw_dir.glob("*.json")):
        if src.name.startswith("auth_probe_"):
            continue
        text = json.dumps(sanitize(json.loads(src.read_text(encoding="utf-8"))), ensure_ascii=False, indent=2)
        leaked = [s for s in FORBIDDEN_SUBSTRINGS if s in text]
        if leaked:
            sys.exit(f"{src.name}: sanitized output still contains {leaked}")
        (out_dir / src.name).write_text(text + "\n", encoding="utf-8")
        written += 1
    (out_dir / "_source.json").write_text(json.dumps({"raw_capture": raw_dir.name}) + "\n", encoding="utf-8")
    print(f"Wrote {written} sanitized fixtures from {raw_dir} to {out_dir}")


if __name__ == "__main__":
    main()
