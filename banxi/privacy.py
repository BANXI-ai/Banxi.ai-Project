"""Local redaction helpers for sensitive identifiers sent to AI providers."""

import re


_LABELED_ID = re.compile(r"(?i)\b(?:c\s*\.\s*c\s*\.?|cc|nit)\s*[:#-]?\s*\d[\d.\-]{5,}\d(?:\s*-\s*\d)?")
_LONG_NUMBER = re.compile(r"(?<!\d)(?:\d[.\-]?){6,15}\d(?!\d)")


def mask_sensitive_identifiers(value: object) -> str:
    """Mask NIT/CC labels and 7–16 digit account-like sequences in a copy."""
    text = "" if value is None else str(value)
    text = _LABELED_ID.sub("[ID_OCULTO]", text)

    def replace_number(match: re.Match) -> str:
        digits = re.sub(r"\D", "", match.group(0))
        return "[ID_OCULTO]" if 7 <= len(digits) <= 16 else match.group(0)

    return _LONG_NUMBER.sub(replace_number, text)
