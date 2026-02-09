import re
from typing import  Optional, List

from pydantic import BaseModel, Field, ConfigDict
# from requests import request
# -------------------------
# LLM extraction contracts
# -------------------------

class OfficeIntentExtract(BaseModel):
    """What office the user is referring to (if any)."""
    mentioned_office_name: Optional[str] = Field(
        default=None,
        description="Office name the user is referring to (as text). Null if not provided."
    )


class OfficeConfirmExtract(BaseModel):
    """Whether the user is confirming a suggested office."""
    is_confirm: Optional[bool] = Field(
        default=None,
        description="True if user confirms/accepts suggestion, False if user rejects, null if unclear."
    )



class Step1Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    office_name: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step2Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    workplan_name: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step3Extract(BaseModel):
    """
    Step 3 = Working days.
    Week start day is derived from the input (first weekday mentioned),
    unless explicitly written as 'week start: <weekday>' in the SAME message.
    """
    model_config = ConfigDict(extra="forbid")
    work_days: List[str] = Field(default_factory=list)
    week_start_day: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step4Extract(BaseModel):
    """
    Step 4 = Remote days (subset of working days).
    Office is default for non-remote working days.
    """
    model_config = ConfigDict(extra="forbid")
    answered: Optional[bool] = None
    all_office: bool = False
    all_remote: bool = False
    remote_days: List[str] = Field(default_factory=list)
    cancel: bool = False
    restart: bool = False


class Step5Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answered: Optional[bool] = None
    clock_in_late_minutes: Optional[int] = None
    early_clock_in_minutes: Optional[int] = None
    auto_clock_out_time: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step6Extract(BaseModel):
    """
    Step 6 = Break settings (optional) with 3 substeps:
      1) duration_minutes
      2) break_type (required if duration set)
      3) start_time (optional)
    """
    model_config = ConfigDict(extra="forbid")

    no_break: Optional[bool] = None

    duration_minutes: Optional[int] = None
    break_type: Optional[str] = None
    start_time: Optional[str] = None
    cancel: bool = False
    restart: bool = False



class Step7Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    is_default: Optional[bool] = None
    cancel: bool = False
    restart: bool = False


class Step8Extract(BaseModel):
    model_config = ConfigDict(extra="forbid")
    periodic_attendance: Optional[bool] = None
    cancel: bool = False
    restart: bool = False



class SkipDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    skip: bool = False
    rationale: Optional[str] = None




class ExplicitMultiExtract(BaseModel):
    """
    Extract multiple fields across steps, ONLY when explicitly labeled in the user text.
    Never infer from unlabeled free text.
    """
    model_config = ConfigDict(extra="forbid")

    # Step 1
    office_name: Optional[str] = None

    # Step 2
    workplan_name: Optional[str] = None

    # Step 3 (Working days + derived week start day)
    work_days: List[str] = Field(default_factory=list)

    # Step 4 (Remote days)
    remote_all_office: bool = False
    remote_all_remote: bool = False
    remote_days: List[str] = Field(default_factory=list)

    # Step 5 (optional)
    attendance_none: bool = False
    clock_in_late_minutes: Optional[int] = None
    early_clock_in_minutes: Optional[int] = None
    auto_clock_out_time: Optional[str] = None

    # Step 6 (optional break settings: duration -> type -> start time)
    breaks_none: bool = False
    break_duration_minutes: Optional[int] = None
    break_type: Optional[str] = None
    break_start_time: Optional[str] = None

    # Step 7 (optional)
    is_default: Optional[bool] = None

    # Step 8 (optional)
    periodic_attendance: Optional[bool] = None

    # Global ops (optional; your step extractors already handle these)
    cancel: bool = False
    restart: bool = False



