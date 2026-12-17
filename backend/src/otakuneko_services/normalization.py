from __future__ import annotations

import unicodedata


def normalize_catalog_title(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def like_pattern(value: str) -> str:
    """Build a SQL LIKE pattern that matches ``value`` as a literal substring."""
    escaped = value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"
