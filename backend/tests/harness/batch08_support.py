"""Deterministic long-conversation fixtures."""

from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)


def history(count: int = 20) -> tuple[ContextMessage, ...]:
    return tuple(
        ContextMessage(
            role=MessageRole.USER if index % 2 == 0 else MessageRole.ASSISTANT,
            content=f"turn {index}: " + "long conversation data " * 80,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=f"history:{index}"),
        )
        for index in range(count)
    )
