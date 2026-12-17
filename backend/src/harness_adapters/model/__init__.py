"""Model provider adapters.

The Chat Completions gateway imports ``httpx`` lazily: the package itself must
stay importable in an offline, dependency-free install check, while the actual
transport is only needed when a gateway is constructed.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from .chat_completions import (
        ChatCompletionsConfig,
        ChatCompletionsFeatureProfile,
        ChatCompletionsModelGateway,
    )

__all__ = [
    "ChatCompletionsConfig",
    "ChatCompletionsFeatureProfile",
    "ChatCompletionsModelGateway",
]


def __getattr__(name: str) -> Any:
    if name in __all__:
        from . import chat_completions

        return getattr(chat_completions, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
