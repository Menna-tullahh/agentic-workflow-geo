from __future__ import annotations

from app.modules.tasks_analyzer.models.resolved import EntityRef
from app.modules.tasks_analyzer.resolution.text_match import (
    name_tokens,
    normalize_name,
    pick,
    rank,
)
from tests.helpers.fixtures import load_fixture

MIN = 0.72


def _aggregate_refs(kind: str, fixtures: list[str]) -> list[EntityRef]:
    refs: list[EntityRef] = []
    for fixture in fixtures:
        for row in load_fixture(fixture)["response"]["content"]["data"]:
            group = row["groupData"]
            refs.append(EntityRef(kind=kind, id=group["id"], name=group["name"], count=row["count"]))  # type: ignore[arg-type]
    return refs


def sites() -> list[EntityRef]:
    return _aggregate_refs("site", ["by_site_all"])


def employees() -> list[EntityRef]:
    return _aggregate_refs("employee", ["by_employee_all", "by_employee_all_p1"])


def names(refs: list[EntityRef]) -> list[str]:
    return [r.name for r in refs]


def ref(name: str, id_: str | None = None) -> EntityRef:
    return EntityRef(kind="employee", id=id_ or name, name=name)


def test_normalize_name_arabic():
    assert normalize_name("أحمد") == normalize_name("احمد") == "احمد"
    assert normalize_name("مكتبة").endswith("ه")
    assert normalize_name("مُحَمَّد") == "محمد"  # diacritics removed


def test_rank_scores():
    ranked = rank("lara", employees())
    assert (ranked[0].ref.name, ranked[0].score, ranked[0].reason) == ("Lara Mohamed", 0.95, "prefix")
    by_name = {c.ref.name: c for c in rank("mohamed", employees())}
    assert (by_name["Lara Mohamed"].score, by_name["Lara Mohamed"].reason) == (0.90, "tokens")
    assert by_name["Mohamed Taha"].score == 0.95  # a leading token ranks above a trailing one


def test_pick_site_exact_case_space():
    result = pick("  MAADI ", sites(), min_score=MIN)
    assert result.status == "match" and [r.name for r in result.chosen] == ["maadi"]
    assert result.chosen[0].id.endswith("8d1e0f")


def test_pick_site_fuzzy():
    result = pick("madi", sites(), min_score=MIN)
    assert result.status == "match" and result.chosen[0].name == "maadi"


def test_pick_site_duplicates():
    result = pick("another site", sites(), min_score=MIN)
    assert result.status == "duplicates" and len(result.chosen) == 2
    assert len({r.id for r in result.chosen}) == 2 and {r.name for r in result.chosen} == {"another site"}


def test_pick_site_ambiguous():
    result = pick("internet", sites(), min_score=MIN)
    assert result.status == "ambiguous" and result.chosen == []
    assert "internet plus" in names(result.options) and "internet plus 1" in names(result.options)
    assert len(result.options) <= 5


def test_pick_site_none_suggests():
    result = pick("Alexandria", sites(), min_score=MIN)
    assert result.status == "none" and result.chosen == []
    assert len(result.options) <= 3


def test_pick_employee_ambiguous_ahmed():
    result = pick("Ahmed", employees(), min_score=MIN)
    assert result.status == "ambiguous"
    assert "Ahmed HR" in names(result.options)
    assert len(result.options) <= 5


# ---- extras (not in the P04 test table) ----


def test_normalize_name_details():
    assert normalize_name("  Acuanix-El   Higaz ") == "acuanix el higaz"  # punctuation and spaces
    assert normalize_name("a_b.c") == "a b c"
    assert normalize_name("مــحمد") == "محمد"  # tatweel
    assert normalize_name("إبراهيم") == normalize_name("ابراهيم") == normalize_name("آبراهيم")
    assert normalize_name("ٱلله") == "الله"
    assert normalize_name("مؤمن") == normalize_name("مومن") and normalize_name("هائل") == normalize_name("هايل")
    assert normalize_name("على") == normalize_name("علي")
    assert normalize_name("") == "" and normalize_name(None) == ""  # type: ignore[arg-type]
    assert normalize_name("Ahmed30-4 Nagy") == "ahmed30 4 nagy"
    assert name_tokens("Lara  Mohamed") == ["lara", "mohamed"]


def test_rank_ladder_and_order():
    items = [ref("lara mohamed"), ref("mohamed lara"), ref("lara"), ref("laraa mo"), ref("zzz")]
    ranked = rank("lara", items)
    assert [(c.ref.name, c.score, c.reason) for c in ranked[:4]] == [
        ("lara", 1.0, "exact"), ("lara mohamed", 0.95, "prefix"), ("mohamed lara", 0.90, "tokens"),
        ("laraa mo", 0.85, "token_prefix"),
    ]
    assert ranked[4].reason == "fuzzy" and ranked[4].ref.name == "zzz"
    # ties keep the input order (stable)
    tied = rank("sara", [ref("sara a", "1"), ref("sara b", "2"), ref("sara c", "3")])
    assert [c.ref.id for c in tied] == ["1", "2", "3"]
    assert rank("", [ref("x")])[0].score == 0.0  # an empty query matches nothing


def test_pick_arabic_names():
    people = [ref("محمد طارق"), ref("محمد طارق عيسى"), ref("خلود سيد")]
    assert pick("محمد طارق", people, min_score=MIN).chosen == [people[0]]  # exact beats the longer prefix match
    assert pick("احمد", [ref("أحمد علي")], min_score=MIN).status == "match"  # hamza-insensitive
    assert pick("خلود", people, min_score=MIN).chosen == [people[2]]
    assert pick("محمد", people, min_score=MIN).status == "ambiguous"


def test_pick_collapses_the_same_id_under_two_names():
    # one employee stored under two names must not look ambiguous with himself
    same = [ref("Omar abdelhady", "E1"), ref("Omaaaar abdelhady", "E1")]
    result = pick("omar", same, min_score=MIN)
    assert result.status == "match" and result.chosen[0].id == "E1"
    assert result.chosen[0].name == "Omar abdelhady"  # the best-scoring name is kept


def test_pick_duplicates_after_the_exact_step():
    twins = [ref("Sara Ali", "1"), ref("Sara Ali", "2"), ref("Tarek", "3")]
    exact = pick("sara ali", twins, min_score=MIN)
    assert exact.status == "duplicates" and [r.id for r in exact.chosen] == ["1", "2"]
    # not exact, but every near candidate has the same name → duplicates too
    prefix = pick("sara", twins, min_score=MIN)
    assert prefix.status == "duplicates" and [r.id for r in prefix.chosen] == ["1", "2"]


def test_pick_margin_is_inclusive():
    # 0.95 (prefix) and 0.90 (tokens) are exactly one margin apart → ambiguous
    items = [ref("lara x", "1"), ref("x lara", "2")]
    assert pick("lara", items, min_score=MIN).status == "ambiguous"
    # 0.90 (tokens) vs 0.85 (token_prefix) are also exactly one margin apart. In floating point that difference is
    # 0.05000000000000004, so the comparison must be rounded to count as "within the margin".
    edge = [ref("x lara", "1"), ref("laraa x", "2")]
    assert [c.score for c in rank("lara", edge)] == [0.90, 0.85]
    assert pick("lara", edge, min_score=MIN).status == "ambiguous"
    # 0.95 vs 0.85 are two margins apart → the top one wins
    far = [ref("lara x", "1"), ref("laraa", "2")]
    assert pick("lara", far, min_score=MIN).chosen[0].id == "1"
    assert pick("lara", items, min_score=MIN, margin=0.04).chosen[0].id == "1"


def test_pick_option_limits_and_suggestions():
    many = [ref(f"sara {n}", str(n)) for n in range(9)]
    assert len(pick("sara", many, min_score=MIN).options) == 5
    assert len(pick("sara", many, min_score=MIN, max_options=3).options) == 3
    near_miss = [ref("fayoum", "1"), ref("maadi", "2")]
    result = pick("fayoum city", near_miss, min_score=MIN)  # 0.71: just under the threshold
    assert result.status == "none" and names(result.options) == ["fayoum"]
    assert pick("", near_miss, min_score=MIN).status == "none"
    assert pick("anything", [], min_score=MIN).status == "none"
