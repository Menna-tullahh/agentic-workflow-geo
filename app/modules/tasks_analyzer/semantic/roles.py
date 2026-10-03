"""Who may see what (decisions D-4, D-5, D-10, D-19). Pure data, no I/O."""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

CanonicalRole = Literal["SUPER_ADMIN", "EMPLOYER", "HEAD_OF_OPERATION", "SITE_SUPERVISOR", "USER",
                        "ACCOUNTANT", "HR_ADMIN", "UNKNOWN"]
ScopeKind = Literal["all", "sites", "own", "none"]

ROLE_ALIASES: dict[str, str] = {
    "SUPER_ADMIN": "SUPER_ADMIN", "EMPLOYER": "EMPLOYER",
    "HEAD_OF_OPERATION": "HEAD_OF_OPERATION", "HEAD_OF_OPERATIONS": "HEAD_OF_OPERATION",
    "SITE_SUPERVISOR": "SITE_SUPERVISOR", "USER": "USER", "EMPLOYEE": "USER",
    "ACCOUNTANT": "ACCOUNTANT", "HR_ADMIN": "HR_ADMIN", "HR_SUPERVISOR": "HR_ADMIN", "HR": "HR_ADMIN",
}   # legacy lowercase 'employer'/'hr'/'accountant' normalize into these; 'product_manager' → UNKNOWN


@dataclass(frozen=True)
class RoleScope:
    role: CanonicalRole
    scope: ScopeKind
    user_is_assignee: bool        # False only for EMPLOYER (D-5: user_id is the employer)


SCOPE_TABLE: dict[str, RoleScope] = {
    "SUPER_ADMIN": RoleScope("SUPER_ADMIN", "all", True),
    "EMPLOYER": RoleScope("EMPLOYER", "all", False),
    "HEAD_OF_OPERATION": RoleScope("HEAD_OF_OPERATION", "all", True),
    "SITE_SUPERVISOR": RoleScope("SITE_SUPERVISOR", "sites", True),
    "USER": RoleScope("USER", "own", True),
    "ACCOUNTANT": RoleScope("ACCOUNTANT", "none", True),
    "HR_ADMIN": RoleScope("HR_ADMIN", "none", True),
    "UNKNOWN": RoleScope("UNKNOWN", "none", True),
}

_SEPARATORS = re.compile(r"[\s\-]+")

_SENTENCES: dict[str, dict[str, str]] = {
    "all": {
        "en": "The user can see all tasks of the employer.",
        "ar": "يمكن للمستخدم الاطلاع على جميع مهام صاحب العمل.",
    },
    "sites": {
        "en": "The user can see only tasks at their own sites.",
        "ar": "يمكن للمستخدم الاطلاع فقط على المهام في المواقع الخاصة به.",
    },
    "own": {
        "en": "The user can see only tasks assigned to them.",
        "ar": "يمكن للمستخدم الاطلاع فقط على المهام المسندة إليه.",
    },
    "none": {
        "en": "The user has no access to task analytics.",
        "ar": "ليس لدى المستخدم صلاحية الوصول إلى تحليلات المهام.",
    },
}


def normalize_role(raw: str | None) -> CanonicalRole:
    """strip, upper, '-'/' ' → '_', then ROLE_ALIASES; else UNKNOWN."""
    if not raw or not raw.strip():
        return "UNKNOWN"
    key = _SEPARATORS.sub("_", raw.strip().upper())
    return ROLE_ALIASES.get(key, "UNKNOWN")  # type: ignore[return-value]


def scope_for(raw_role: str | None) -> RoleScope:
    return SCOPE_TABLE[normalize_role(raw_role)]


def scope_sentence(scope: RoleScope, lang: str) -> str:
    """For the P03 prompt context, e.g. EN 'The user can see all tasks of the employer.' /
    'The user can see only tasks at their own sites.' / 'The user can see only tasks assigned to them.' /
    'The user has no access to task analytics.' (+ AR versions)."""
    return _SENTENCES[scope.scope]["ar" if lang.lower().startswith("ar") else "en"]
