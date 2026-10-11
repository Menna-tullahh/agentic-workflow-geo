import pytest

from app.modules.tasks_analyzer.understanding.export_intent import is_export_request


@pytest.mark.parametrize("text", [
    "export this as pdf",
    "Export as PDF",
    "can I get a P.D.F?",
    "download the report",
    "print it please",
    "export everything",
    "export the last 3 answers",
    "صدّر التقرير PDF",
    "عايز التقرير بي دي اف",
    "نزّلي التقرير",
    "صدرلي ده",
    "اطبع كل الأسئلة",
])
def test_export_requests(text):
    assert is_export_request(text)


@pytest.mark.parametrize("text", [
    "How many tasks are overdue?",
    "show me the urgent tasks at Maadi",
    "how many tasks did we export last week?",     # an export verb alone is not enough
    "ما مصدر هذه المهام؟",                          # «مصدر» is not «صدر»
    "كم مهمة في المنزل؟",                           # «المنزل» is not «نزل»
    "كم عدد المهام المتأخرة؟",
    "",
])
def test_not_export_requests(text):
    assert not is_export_request(text)
