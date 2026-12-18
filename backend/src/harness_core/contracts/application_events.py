"""Generic application-level event contract.

An application event is a durable fact about a state change that other parts of
the application (not only the component that caused it) may observe.  The
contract is intentionally business-agnostic: it carries identity scope, a
resumable position and an opaque JSON payload.  Producers are responsible for
keeping payloads free of model content, reasoning, tool output and credentials.

The journal adapter persists Run state events in the same transaction as the
state transition itself (transactional outbox), so an event exists if and only
if the corresponding state change committed.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from .codec import ContractValidationError

APPLICATION_EVENT_SCHEMA_VERSION = "1.0"

#: Event types produced by the Run state outbox.
RUN_STATE_EVENT = "run.state"
#: Event type published once a terminal Run's result is durably readable.
RUN_RESULT_READABLE_EVENT = "run.result_readable"

#: Keys that must never appear in a global event payload.
FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {
        "content",
        "messages",
        "reasoning",
        "thinking",
        "tool_output",
        "tool_result",
        "arguments",
        "api_key",
        "credential",
        "password",
        "secret",
        "token",
    }
)


#: Error codes that may be exposed outside the owning Run projection.
SAFE_RUN_ERROR_CODES = frozenset(
    {
        "model_not_available",
        "provider_authentication_failed",
        "provider_network_failed",
        "provider_unavailable",
        "provider_stream_limit_exceeded",
        "budget_exhausted",
        "run_failed",
    }
)


def safe_run_error_code(value: str | None) -> str | None:
    """Return the whitelisted error code, or ``None`` when it is not public."""

    return value if value in SAFE_RUN_ERROR_CODES else None


class ApplicationEventValidationError(ContractValidationError):
    """An application event violates the shared event contract."""


@dataclass(frozen=True, slots=True)
class ApplicationEvent:
    """One durable, owner-scoped application event.

    ``sequence`` is the global position in the producing durable event source.
    It is assigned by that source and must never be compared across sources.
    """

    event_id: str
    event_type: str
    source: str
    subject_id: str
    occurred_at: str
    tenant_id: str
    principal_id: str
    sequence: int
    payload: Mapping[str, Any] = field(default_factory=dict)
    session_id: str | None = None
    schema_version: str = APPLICATION_EVENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        for name in ("event_id", "event_type", "source", "subject_id", "occurred_at"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise ApplicationEventValidationError(f"{name} must be a non-empty string")
        if not isinstance(self.sequence, int) or self.sequence <= 0:
            raise ApplicationEventValidationError("sequence must be a positive integer")
        if not self.tenant_id or not self.principal_id:
            raise ApplicationEventValidationError("event must carry identity scope")
        forbidden = sorted(FORBIDDEN_PAYLOAD_KEYS.intersection(self.payload))
        if forbidden:
            raise ApplicationEventValidationError(
                "global event payload must not contain sensitive content: " + ", ".join(forbidden)
            )

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "schema_version": self.schema_version,
            "sequence": self.sequence,
            "event_id": self.event_id,
            "event_type": self.event_type,
            "source": self.source,
            "subject_id": self.subject_id,
            "occurred_at": self.occurred_at,
            "payload": dict(self.payload),
        }
        if self.session_id is not None:
            body["session_id"] = self.session_id
        return body


@dataclass(frozen=True, slots=True)
class RunStateEventPayload:
    """Whitelisted Run lifecycle projection carried by ``run.state`` events."""

    run_id: str
    status: str
    state_version: int
    last_durable_sequence: int
    updated_at: str
    session_id: str | None = None
    error_code: str | None = None

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "run_id": self.run_id,
            "status": self.status,
            "state_version": self.state_version,
            "last_durable_sequence": self.last_durable_sequence,
            "updated_at": self.updated_at,
        }
        if self.session_id is not None:
            body["session_id"] = self.session_id
        if self.error_code is not None:
            body["error_code"] = self.error_code
        return body


@dataclass(frozen=True, slots=True)
class ResultReadableEventPayload:
    """Projection carried by ``run.result_readable`` events."""

    run_id: str
    session_id: str
    position: int
    state_version: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "session_id": self.session_id,
            "position": self.position,
            "state_version": self.state_version,
        }


@dataclass(frozen=True, slots=True)
class RunActivityProjection:
    """Latest known Run activity for one session (session list projection)."""

    run_id: str
    session_id: str
    status: str
    state_version: int
    last_durable_sequence: int
    updated_at: str
    terminal_error: str | None = None

    def to_dict(self) -> dict[str, Any]:
        body: dict[str, Any] = {
            "run_id": self.run_id,
            "session_id": self.session_id,
            "status": self.status,
            "state_version": self.state_version,
            "last_durable_sequence": self.last_durable_sequence,
            "updated_at": self.updated_at,
        }
        if self.terminal_error is not None:
            body["error_code"] = self.terminal_error
        return body


__all__ = [
    "APPLICATION_EVENT_SCHEMA_VERSION",
    "ApplicationEvent",
    "ApplicationEventValidationError",
    "FORBIDDEN_PAYLOAD_KEYS",
    "RUN_RESULT_READABLE_EVENT",
    "RUN_STATE_EVENT",
    "ResultReadableEventPayload",
    "RunActivityProjection",
    "RunStateEventPayload",
    "SAFE_RUN_ERROR_CODES",
    "safe_run_error_code",
]
