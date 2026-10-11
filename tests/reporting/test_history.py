from app.reporting.history import HISTORY_KEY, append_entry, load_entries
from tests.reporting.helpers import all_blocks, entry


def test_ring_buffer_keeps_the_last_n_in_order():
    memory: dict = {}
    for n in range(1, 13):
        memory = append_entry(memory, entry(n), limit=10)
    loaded = load_entries(memory)
    assert [e.id for e in loaded] == [f"e{n}" for n in range(3, 13)]
    assert memory[HISTORY_KEY]["updated_at"] == loaded[-1].asked_at


def test_append_is_pure_and_keeps_other_keys():
    original = {"wizard": {"status": "in_progress"}, "standalone_agent": {"active": None}}
    out = append_entry(original, entry(1), limit=10)
    assert HISTORY_KEY not in original                       # the input is not mutated
    assert out["wizard"] == {"status": "in_progress"} and out["standalone_agent"] == {"active": None}


def test_limit_zero_turns_the_history_off():
    assert append_entry({"x": 1}, entry(1), limit=0) == {"x": 1}


def test_blocks_round_trip_through_the_memory():
    memory = append_entry({}, entry(1, blocks=all_blocks()), limit=10)
    loaded = load_entries(memory)[0]
    assert [b.type for b in loaded.blocks] == ["kpis", "table", "bars", "text", "notes"]


def test_invalid_entries_are_skipped_not_fatal():
    memory = append_entry({}, entry(1), limit=10)
    memory[HISTORY_KEY]["entries"].insert(0, {"id": "broken"})
    assert [e.id for e in load_entries(memory)] == ["e1"]
    assert load_entries({HISTORY_KEY: "nonsense"}) == [] and load_entries(None) == []
