from __future__ import annotations

from typing import Any, Dict, List, Optional
from pydantic import BaseModel, Field, ConfigDict


class ToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: str
    input: Dict[str, Any] = Field(default_factory=dict)
    output: Optional[Dict[str, Any]] = None
    ok: bool = True
    error: Optional[str] = None


class ToolRegistry:
    """
    Placeholder registry for future tool integration (DB, search, etc.).
    For now: only exists so the orchestrator can log tool calls consistently.
    """

    def __init__(self) -> None:
        self._tools: Dict[str, str] = {}  # name -> description

    def register(self, name: str, description: str) -> None:
        self._tools[name] = description

    def list_tools(self) -> List[str]:
        return sorted(self._tools.keys())

    def describe(self, name: str) -> Optional[str]:
        return self._tools.get(name)
