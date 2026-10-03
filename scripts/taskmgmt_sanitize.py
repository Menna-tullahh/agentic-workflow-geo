"""Turn a raw Task Management capture into committable test fixtures (Part 0 of docs/tasks_analyzer/PLAN.md).

Strips URLs (e.g. pre-signed S3 image links), phone numbers and coordinates; keeps names and titles
(staging test data, decision D-14). Auth probes are skipped.

Usage:
    python scripts/taskmgmt_sanitize.py                      # latest folder under tests/fixtures/taskmgmt/raw
    python scripts/taskmgmt_sanitize.py --raw tests/fixtures/taskmgmt/raw/20261003_073428
    python scripts/taskmgmt_sanitize.py --only cards_p0_s1000,tasks_list_p0_s1000
                                                             # add/replace just these fixtures; the others are kept

`_source.json` records where fixtures came from: {"default": "<capture>", "files": {"<name>": "<capture>"}}.
A full run sets `default` (and empties `files`); `--only` adds the named files to `files`.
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


def _write_fixture(src: Path, out_dir: Path) -> None:
    text = json.dumps(sanitize(json.loads(src.read_text(encoding="utf-8"))), ensure_ascii=False, indent=2)
    leaked = [s for s in FORBIDDEN_SUBSTRINGS if s in text]
    if leaked:
        sys.exit(f"{src.name}: sanitized output still contains {leaked}")
    (out_dir / src.name).write_text(text + "\n", encoding="utf-8")


def _read_source(out_dir: Path) -> dict:
    """Current `_source.json`, accepting the older {"raw_capture": "<capture>"} form."""
    path = out_dir / "_source.json"
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        current = {}
    default = current.get("default", current.get("raw_capture"))
    files = current.get("files") if isinstance(current.get("files"), dict) else {}
    return {"default": default, "files": dict(files)}


def _write_source(out_dir: Path, source: dict) -> None:
    (out_dir / "_source.json").write_text(json.dumps(source) + "\n", encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--raw", default=None, help="Raw capture folder (default: latest).")
    parser.add_argument("--out", default=str(DEFAULT_OUT_DIR))
    parser.add_argument(
        "--only",
        default=None,
        help="Comma-separated fixture names (e.g. cards_p0_s1000,tasks_list_p0_s1000). "
        "Writes only these and keeps every other fixture as it is.",
    )
    args = parser.parse_args()

    raw_dir = Path(args.raw) if args.raw else _latest_raw_dir()
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)

    if args.only is not None:
        names = [n.strip().removesuffix(".json") for n in args.only.split(",") if n.strip()]
        if not names:
            sys.exit("--only needs at least one fixture name")
        sources = []
        for name in names:
            src = raw_dir / f"{name}.json"
            if name.startswith("auth_probe_") or not src.is_file():
                sys.exit(f"{name}: no such capture file in {raw_dir}")
            sources.append(src)
        source = _read_source(out_dir)
        for src in sources:
            _write_fixture(src, out_dir)
            source["files"][src.stem] = raw_dir.name
        _write_source(out_dir, source)
        print(f"Wrote {len(sources)} sanitized fixtures ({', '.join(names)}) from {raw_dir} to {out_dir}; others untouched")
        return

    # Fixtures always reflect exactly one capture: drop the previous set (raw/ is untouched).
    for stale in out_dir.glob("*.json"):
        stale.unlink()

    written = 0
    for src in sorted(raw_dir.glob("*.json")):
        if src.name.startswith("auth_probe_"):
            continue
        _write_fixture(src, out_dir)
        written += 1
    _write_source(out_dir, {"default": raw_dir.name, "files": {}})
    print(f"Wrote {written} sanitized fixtures from {raw_dir} to {out_dir}")


if __name__ == "__main__":
    main()
