from __future__ import annotations

from typing import Optional

from pydantic import BaseModel, ConfigDict, Field


# ── Per-step LLM extraction models ─────────────────────────────────

class OfficeStep1Extract(BaseModel):
    """Step 1: Office name."""
    model_config = ConfigDict(extra="forbid")
    name: Optional[str] = None


class OfficeStep2Extract(BaseModel):
    """Step 2: Country."""
    model_config = ConfigDict(extra="forbid")
    country: Optional[str] = None


class OfficeStep3Extract(BaseModel):
    """Step 3: City."""
    model_config = ConfigDict(extra="forbid")
    city: Optional[str] = None


class OfficeStep4Extract(BaseModel):
    """Step 4: Area (optional)."""
    model_config = ConfigDict(extra="forbid")
    area: Optional[str] = None


class OfficeStep5Extract(BaseModel):
    """Step 5: Address (optional)."""
    model_config = ConfigDict(extra="forbid")
    address: Optional[str] = None


class OfficeStep6Extract(BaseModel):
    """Step 6: Manager name (optional, string)."""
    model_config = ConfigDict(extra="forbid")
    manager: Optional[str] = None


class OfficeStep7Extract(BaseModel):
    """Step 7: Timezone string (e.g. Africa/Cairo, UTC+2)."""
    model_config = ConfigDict(extra="forbid")
    timezone: Optional[str] = None


class OfficeStep8Extract(BaseModel):
    """Step 8: isDSTApplied — whether daylight saving time is enabled."""
    model_config = ConfigDict(extra="forbid")
    is_dst_applied: Optional[bool] = None


# ── Multi-step extraction (explicit labels only) ───────────────────

class OfficeMultiExtract(BaseModel):
    """Extract multiple office fields when explicitly labeled in user text."""
    model_config = ConfigDict(extra="forbid")

    name: Optional[str] = None
    country: Optional[str] = None
    city: Optional[str] = None
    area: Optional[str] = None
    address: Optional[str] = None
    manager: Optional[str] = None
    timezone: Optional[str] = None


# ── Skip intent ────────────────────────────────────────────────────

class SkipDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skip: bool = False


# ── Question detection ─────────────────────────────────────────────

class QuestionDetection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_question: bool = False
