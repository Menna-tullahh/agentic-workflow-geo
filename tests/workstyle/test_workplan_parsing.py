"""Work plan wizard parsing: break type, yes/no, the explicit multi-fill guards, and cancel confirmation."""
import pytest

from app.modules.workstyle.cancel_utils import is_cancel_confirmed
from app.modules.workstyle.subagents.workplan import llm_extract, workplan_wizard
from app.modules.workstyle.subagents.workplan.contracts import ExplicitMultiExtract
from app.modules.workstyle.subagents.workplan.utils import parse_bool_from_text, parse_break_type

WORK_DAYS = ["sun", "mon", "tue", "wed", "thu"]


def multi_patch(monkeypatch, user_text: str, **llm_fields):
    """Run the multi-fill with the LLM answering `llm_fields` (it is not called)."""
    monkeypatch.setattr(llm_extract, "_llm_extract", lambda *a, **k: ExplicitMultiExtract(**llm_fields))
    _, patch = llm_extract._explicit_multi_patch(None, user_text=user_text, draft={"work_days": WORK_DAYS})
    return patch


@pytest.mark.parametrize("text, expected", [("unpaid", "unpaid"), ("break type: unpaid", "unpaid"),
                                            ("paid", "paid"), ("45 min", None)])
def test_unpaid_is_not_read_as_paid(text, expected):
    assert parse_break_type(text) == expected


@pytest.mark.parametrize("text, expected", [("yes", True), ("no", False), ("No", False), ("maybe", None)])
def test_plain_yes_and_no(text, expected):
    assert parse_bool_from_text(text) is expected


def test_remote_days_do_not_overwrite_working_days(monkeypatch):
    patch = multi_patch(monkeypatch, "remote days: Tuesday, Thursday",
                        work_days=["tuesday", "thursday"], remote_days=["tuesday", "thursday"])
    assert "work_days" not in patch and "week_start_day" not in patch
    assert patch["day_modes"]["modes"] == {"sun": "office", "mon": "office", "tue": "remote",
                                           "wed": "office", "thu": "remote"}


def test_labeled_working_days_are_kept(monkeypatch):
    patch = multi_patch(monkeypatch, "working days: Sunday, Monday; week start: Sunday", work_days=["sunday", "monday"])
    assert patch["work_days"] == ["sun", "mon"]


def test_unpaid_break_from_the_multi_fill(monkeypatch):
    patch = multi_patch(monkeypatch, "break duration: 45 min, break type: unpaid",
                        break_duration_minutes=45, break_type="unpaid")
    assert patch["break_settings"] == {"answered": True, "skipped": False, "duration_minutes": 45, "break_type": "unpaid"}


def test_yes_no_come_from_their_own_label(monkeypatch):
    # The LLM answered both fields, and wrongly; only the labeled one is taken, from the text.
    patch = multi_patch(monkeypatch, "periodic attendance: yes", is_default=True, periodic_attendance=False)
    assert patch == {"periodic_attendance": True}
    assert multi_patch(monkeypatch, "default: no", is_default=True) == {"is_default": False}


@pytest.mark.parametrize("step, field", [(7, "is_default"), (8, "periodic_attendance")])
@pytest.mark.parametrize("text, expected", [("yes", True), ("no", False)])
def test_a_plain_yes_or_no_answers_steps_7_and_8_without_the_skip_check(step, field, text, expected):
    # llm=None: a clear yes/no must be settled before any LLM call (the skip check read "yes" as "skip").
    _, patch = workplan_wizard._extract_for_step(None, step=step, user_text=text, draft={})
    assert patch == {field: expected}


@pytest.mark.parametrize("text, expected", [("yes", True), ("Yes", True), ("ok", True),
                                            ("confirm", False), ("confirmed", False), ("no", False)])
def test_confirming_a_setup_never_confirms_a_pending_cancel(text, expected):
    assert is_cancel_confirmed(text) is expected
