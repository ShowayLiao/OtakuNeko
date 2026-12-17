"""Run state contracts and persistence validation shared by Journal adapters."""

from typing import Any

__all__ = ["validate_journal_commit"]


def __getattr__(name: str) -> Any:
    if name == "validate_journal_commit":
        from .commit import validate_journal_commit

        return validate_journal_commit
    raise AttributeError(name)
