from __future__ import annotations

import json
import os
from typing import Iterable
from app.orchestrator.contracts import AuditEvent

class FileAuditSink:
    def __init__(self, path: str) -> None:
        self.path = path
        os.makedirs(os.path.dirname(path), exist_ok=True)

    def write_events(self, events: Iterable[AuditEvent]) -> None:
        # JSON Lines: one event per line
        with open(self.path, "a", encoding="utf-8") as f:
            for ev in events:
                f.write(json.dumps(ev.model_dump(), ensure_ascii=False) + "\n")
