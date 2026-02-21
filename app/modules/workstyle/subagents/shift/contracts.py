from __future__ import annotations

from typing import List, Literal, Optional
from pydantic import BaseModel, Field

RecurringChoice = Literal["one_time", "weekly", "monthly"]


class SkipDecision(BaseModel):
    skip: bool = False


class GenericConfirmExtract(BaseModel):
    is_confirm: Optional[bool] = None


class NamedIntentExtract(BaseModel):
    """Generic extractor for office/team names."""
    mentioned_name: Optional[str] = None


class Step1Extract(BaseModel):
    shift_name: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step2Extract(BaseModel):
    recurring_choice: Optional[RecurringChoice] = None
    cancel: bool = False
    restart: bool = False


class Step3Extract(BaseModel):
    # one_time: date
    date: Optional[str] = None
    # recurring: start_date, end_date
    start_date: Optional[str] = None
    end_date: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step4Extract(BaseModel):
    start_time: Optional[str] = None
    end_time: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step8Extract(BaseModel):
    break_type: Optional[Literal["paid", "unpaid"]] = None
    skip: bool = False
    cancel: bool = False
    restart: bool = False


class Step9Extract(BaseModel):
    duration_minutes: Optional[int] = None
    skip: bool = False
    cancel: bool = False
    restart: bool = False


class Step10Extract(BaseModel):
    confirm: bool = False
    publish: bool = False
    save_draft: bool = False
    cancel: bool = False
    restart: bool = False


class EditShiftRequest(BaseModel):
    is_edit_request: bool = False
    step: Optional[int] = None
    field: Optional[str] = None


class Step7Extract(BaseModel):
    """Employees selection: names or ids, or 'all'."""
    employee_names: List[str] = Field(default_factory=list)
    employee_ids: List[str] = Field(default_factory=list)
    all_employees: bool = False
    cancel: bool = False
    restart: bool = False


class Step5Extract(BaseModel):
    office_name: Optional[str] = None
    office_id: Optional[str] = None
    cancel: bool = False
    restart: bool = False


class Step6Extract(BaseModel):
    team_name: Optional[str] = None
    team_id: Optional[str] = None
    cancel: bool = False
    restart: bool = False
