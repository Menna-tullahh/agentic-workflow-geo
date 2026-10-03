from __future__ import annotations

from app.modules.tasks_analyzer.semantic.roles import (
    ROLE_ALIASES,
    SCOPE_TABLE,
    normalize_role,
    scope_for,
    scope_sentence,
)


def test_normalize_role():
    assert normalize_role("employer") == "EMPLOYER"
    assert normalize_role("Head-Of-Operations") == "HEAD_OF_OPERATION"
    assert normalize_role("employee") == "USER"
    assert normalize_role("hr") == "HR_ADMIN"
    assert normalize_role("product_manager") == "UNKNOWN"
    assert normalize_role(None) == "UNKNOWN"


def test_scope_table():
    employer = scope_for("EMPLOYER")
    assert (employer.scope, employer.user_is_assignee) == ("all", False)
    assert scope_for("SITE_SUPERVISOR").scope == "sites"
    assert scope_for("USER").scope == "own"
    assert scope_for("HR_ADMIN").scope == "none"


# ---- extras (not in the P02 test table) ----


def test_every_alias_lands_in_the_scope_table():
    for alias, canonical in ROLE_ALIASES.items():
        assert canonical in SCOPE_TABLE, alias
        assert normalize_role(alias) == canonical
        assert normalize_role(alias.lower()) == canonical
    assert scope_for("super admin").scope == "all" and scope_for("super admin").user_is_assignee is True
    assert scope_for("HEAD_OF_OPERATION").scope == "all"
    assert scope_for("accountant").scope == "none"
    assert scope_for("").role == "UNKNOWN" and scope_for("   ").scope == "none"
    assert normalize_role("  site   supervisor ") == "SITE_SUPERVISOR"


def test_only_the_employer_is_not_an_assignee():
    assert [role for role, scope in SCOPE_TABLE.items() if not scope.user_is_assignee] == ["EMPLOYER"]


def test_scope_sentence():
    assert scope_sentence(scope_for("employer"), "en") == "The user can see all tasks of the employer."
    assert scope_sentence(scope_for("site_supervisor"), "en") == "The user can see only tasks at their own sites."
    assert scope_sentence(scope_for("user"), "en") == "The user can see only tasks assigned to them."
    assert scope_sentence(scope_for("hr"), "en") == "The user has no access to task analytics."
    sentences_ar = {scope_sentence(scope, "ar") for scope in SCOPE_TABLE.values()}
    assert len(sentences_ar) == 4 and all(s.strip() for s in sentences_ar)
    assert scope_sentence(scope_for("user"), "ar-EG") == scope_sentence(scope_for("user"), "ar")
    assert scope_sentence(scope_for("user"), "fr") == scope_sentence(scope_for("user"), "en")
