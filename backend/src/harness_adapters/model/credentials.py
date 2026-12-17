"""Request/run-scoped model credential context.

The credential is held only for the current async context and is never written
to Host configuration, the Journal, events, traces or logs. A future frontend
transport can wrap a Run in ``use_model_credential`` without changing Core.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar

_Credential = str | Callable[[], str | None]
_CURRENT: ContextVar[_Credential | None] = ContextVar("harness_model_credential", default=None)


def current_model_credential() -> str | None:
    value = _CURRENT.get()
    return value() if callable(value) else value


def clear_model_credential() -> None:
    """Clear an inherited credential from the current execution context."""

    _CURRENT.set(None)


@contextmanager
def use_model_credential(credential: _Credential | None) -> Iterator[None]:
    """Override one Run's credential or resolve it afresh at each provider call."""

    value = credential if credential else None
    token = _CURRENT.set(value)
    try:
        yield
    finally:
        _CURRENT.reset(token)


__all__ = ["clear_model_credential", "current_model_credential", "use_model_credential"]
