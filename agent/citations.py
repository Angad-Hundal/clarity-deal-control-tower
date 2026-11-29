"""Verbatim citation verification with harmless formatting normalization."""

from __future__ import annotations

import re
import unicodedata

_CHAR_MAP = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2212": "-",
    }
)


def normalize(text: str) -> str:
    """Normalize whitespace, Unicode composition, typographic quotes, and dashes."""
    text = unicodedata.normalize("NFC", text).translate(_CHAR_MAP)
    return re.sub(r"\s+", " ", text).strip()


def quote_in_source(quote: str | None, source: str) -> bool:
    if not quote or not normalize(quote):
        return False
    return normalize(quote) in normalize(source)
