from __future__ import annotations

import re
from typing import Dict, Any

from app.orchestrator.state import OrchestratorState, audit_event, state_get
from app.core.language import preferred_language


_ws_re = re.compile(r"\s+")


def normalize_message(text: str) -> str:
    text = (text or "").strip()
    text = _ws_re.sub(" ", text)
    return text


def guarded_intake_node(state: OrchestratorState) -> Dict[str, Any]:
    node = "guarded_intake"

    raw = state_get(state, "raw_message") or ""
    normalized = normalize_message(raw)

    ctx = state_get(state, "context") or {}
    # Decide response language:
    # - If locale is Arabic => always Arabic
    # - Else if message contains Arabic script => Arabic
    # - Else => English
    ctx = dict(ctx)
    ctx["language"] = preferred_language(locale=str(ctx.get("locale") or ""), message=raw)
    request_id = state_get(state, "request_id")
    trace_id = state_get(state, "trace_id")

    return {
        "normalized_message": normalized,
        "context": ctx,
        "audit_log": [
            audit_event(
                node,
                "intake_normalized",
                {
                    "request_id": request_id,
                    "trace_id": trace_id,
                    "normalized_len": len(normalized),
                    "employer_id": ctx.get("employer_id"),
                    "user_id": ctx.get("user_id"),
                    "role": ctx.get("role"),
                    "timezone": ctx.get("timezone"),
                    "locale": ctx.get("locale"),
                    "language": ctx.get("language"),
                },
            )
        ],
    }
