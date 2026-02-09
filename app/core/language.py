from __future__ import annotations


def is_arabic_locale(locale: str | None) -> bool:
    """Return True when locale indicates Arabic.

    Examples: ar, ar-EG, ar_SA
    """
    if not locale:
        return False
    loc = locale.strip().lower().replace("_", "-")
    return loc == "ar" or loc.startswith("ar-")
