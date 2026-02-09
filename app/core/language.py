"""Language utilities.

We keep this intentionally lightweight and dependency-free:
- Locale-based preference (e.g., ar, ar-EG, ar-SA)
- Script detection for Arabic (Unicode blocks)

This is used to decide the *user-facing* response language.
"""

from __future__ import annotations


def is_arabic_locale(locale: str | None) -> bool:
    """True if the provided locale indicates Arabic."""
    if not locale:
        return False
    loc = locale.strip().lower()
    # Common forms: ar, ar-eg, ar_EG, ar-EG, ar-EG-u-nu-latn
    return loc == "ar" or loc.startswith("ar-") or loc.startswith("ar_")




def contains_arabic_script(text: str | None) -> bool:
    """Heuristic: True if the string contains any Arabic-script character.

    Covers Arabic + Arabic Supplement + Arabic Extended blocks.
    """
    if not text:
        return False

    for ch in text:
        cp = ord(ch)
        if (
            0x0600 <= cp <= 0x06FF  # Arabic
            or 0x0750 <= cp <= 0x077F  # Arabic Supplement
            or 0x08A0 <= cp <= 0x08FF  # Arabic Extended-A
            or 0xFB50 <= cp <= 0xFDFF  # Arabic Presentation Forms-A
            or 0xFE70 <= cp <= 0xFEFF  # Arabic Presentation Forms-B
        ):
            return True
    return False


def preferred_language(*, locale: str | None, message: str | None) -> str:
    """Return 'ar' or 'en' based on locale OR detected message language."""
    if is_arabic_locale(locale):
        return "ar"
    if contains_arabic_script(message):
        return "ar"
    return "en"
