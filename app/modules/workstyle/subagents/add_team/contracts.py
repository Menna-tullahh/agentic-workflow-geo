from __future__ import annotations

from typing import List, Optional

from pydantic import BaseModel, ConfigDict


# ── Per-step LLM extraction models ─────────────────────────────────

class TeamStep1Extract(BaseModel):
    """Step 1: Team name."""
    model_config = ConfigDict(extra="forbid")
    team_name: Optional[str] = None


class TeamStep2Extract(BaseModel):
    """Step 2: Office name (optional)."""
    model_config = ConfigDict(extra="forbid")
    office_name: Optional[str] = None


class TeamStep3Extract(BaseModel):
    """Step 3: Manager name (optional)."""
    model_config = ConfigDict(extra="forbid")
    manager_name: Optional[str] = None


class TeamStep4Extract(BaseModel):
    """Step 4: Overtime allowed (optional, yes/no)."""
    model_config = ConfigDict(extra="forbid")
    is_overtime_allowed: Optional[bool] = None


class TeamStep5Extract(BaseModel):
    """Step 5: Location names (optional, comma-separated or list)."""
    model_config = ConfigDict(extra="forbid")
    locations: Optional[List[str]] = None


# ── Multi-step extraction (explicit labels only) ───────────────────

class TeamMultiExtract(BaseModel):
    """Extract multiple team fields when explicitly labeled in user text."""
    model_config = ConfigDict(extra="forbid")

    team_name: Optional[str] = None
    office_name: Optional[str] = None
    manager_name: Optional[str] = None
    is_overtime_allowed: Optional[bool] = None
    locations: Optional[List[str]] = None


# ── Skip intent ────────────────────────────────────────────────────

class SkipDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skip: bool = False


# ── Question detection ─────────────────────────────────────────────

class QuestionDetection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_question: bool = False
