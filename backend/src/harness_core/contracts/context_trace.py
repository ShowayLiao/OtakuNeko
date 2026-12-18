"""Read-only context trace and observation contracts (Ctx-P6, ADR-0038).

The trace is a *reference-level* projection: it records snapshot references,
source-manifest versions, budget facts and compaction counters, never message
content. The rebuild function lives in :mod:`harness_core.context.trace` and is
a pure function over committed Journal events.

Observation DTOs belong to the five read-only lifecycle anchors of contract §15;
they carry bounded reference facts only and never raw prompt text.

Contract: ``docs/contracts/context-management-v1.md`` §14/§15; ADR-0038
decisions 13–15.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from harness_core.contracts.codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    freeze_json_object,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_int,
    require_optional_str,
    require_sequence,
    require_supported_version,
)
from harness_core.contracts.context import MessageRole, SourceKind


class ContextChangeType(StrEnum):
    """The eight reference-level change kinds of contract §15.3."""

    ADDED = "added"
    REMOVED = "removed"
    MODIFIED = "modified"
    MOVED = "moved"
    UNCHANGED = "unchanged"
    COMPRESSED = "compressed"
    RESTORED = "restored"
    SUPERSEDED = "superseded"


#: The five read-only observation anchors (plan §8, contract §6/§15).
CONTEXT_OBSERVATION_POINTS: frozenset[str] = frozenset(
    {
        "context.build.before",
        "context.projection.after",
        "context.snapshot.created",
        "context.compaction.before",
        "context.compaction.after",
    }
)

#: Safe identifier shape shared by observations and trace keys.
_IDENTIFIER_MAX_CHARS = 256


def _require_identifier(value: Any, label: str) -> str:
    text = require_non_empty_str(value, label)
    if len(text) > _IDENTIFIER_MAX_CHARS:
        raise ContractValidationError(f"{label} must be at most {_IDENTIFIER_MAX_CHARS} characters")
    return text


def _require_reason(value: Any) -> str:
    """A reason is a bounded safe code, never free-form text."""

    text = require_non_empty_str(value, "reason")
    if not all(character.isalnum() or character in "._:-" for character in text):
        raise ContractValidationError("reason must be a safe code")
    if len(text) > _IDENTIFIER_MAX_CHARS:
        raise ContractValidationError(f"reason must be at most {_IDENTIFIER_MAX_CHARS} characters")
    return text


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextStateEntry:
    """One reference-level context source state (no content)."""

    key: str
    value: str
    source_kind: SourceKind | None = None
    role: MessageRole | None = None
    token_estimate: int | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_identifier(self.key, "key")
        _require_identifier(self.value, "value")
        if self.source_kind is not None and not isinstance(self.source_kind, SourceKind):
            raise ContractValidationError("source_kind must be a SourceKind")
        if self.role is not None and not isinstance(self.role, MessageRole):
            raise ContractValidationError("role must be a MessageRole")
        require_optional_int(self.token_estimate, "token_estimate", minimum=0)
        require_supported_version(self.schema_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "key": self.key,
            "value": self.value,
            "source_kind": None if self.source_kind is None else self.source_kind.value,
            "role": None if self.role is None else self.role.value,
            "token_estimate": self.token_estimate,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextStateEntry:
        reject_unknown_fields(
            data,
            ("schema_version", "key", "value", "source_kind", "role", "token_estimate"),
        )
        require_supported_version(data.get("schema_version"))
        source_kind = data.get("source_kind")
        role = data.get("role")
        return cls(
            key=data.get("key"),  # type: ignore[arg-type]
            value=data.get("value"),  # type: ignore[arg-type]
            source_kind=None if source_kind is None else SourceKind(source_kind),
            role=None if role is None else MessageRole(role),
            token_estimate=data.get("token_estimate"),
            schema_version=data.get("schema_version"),  # type: ignore[arg-type]
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextChange:
    """One reference-level change between two context states."""

    change_type: ContextChangeType
    key: str
    reason: str
    before: str | None = None
    after: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        if not isinstance(self.change_type, ContextChangeType):
            raise ContractValidationError("change_type must be a ContextChangeType")
        _require_identifier(self.key, "key")
        _require_reason(self.reason)
        require_optional_str(self.before, "before")
        require_optional_str(self.after, "after")
        require_supported_version(self.schema_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "change_type": self.change_type.value,
            "key": self.key,
            "reason": self.reason,
            "before": self.before,
            "after": self.after,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextChange:
        reject_unknown_fields(
            data,
            ("schema_version", "change_type", "key", "reason", "before", "after"),
        )
        require_supported_version(data.get("schema_version"))
        return cls(
            change_type=ContextChangeType(
                _require_identifier(data.get("change_type"), "change_type")
            ),
            key=data.get("key"),  # type: ignore[arg-type]
            reason=data.get("reason"),  # type: ignore[arg-type]
            before=data.get("before"),
            after=data.get("after"),
            schema_version=data.get("schema_version"),  # type: ignore[arg-type]
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextCallTrace:
    """Reference-level context state of one model call."""

    model_call_id: str
    event_id: str
    snapshot_ref: str
    snapshot_hash: str
    compaction_count: int
    step_id: str | None = None
    source_manifest: Mapping[str, Any] = field(default_factory=dict)
    context_budget: Mapping[str, Any] | None = None
    usage: Mapping[str, Any] | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_identifier(self.model_call_id, "model_call_id")
        _require_identifier(self.event_id, "event_id")
        _require_identifier(self.snapshot_ref, "snapshot_ref")
        _require_identifier(self.snapshot_hash, "snapshot_hash")
        require_int(self.compaction_count, "compaction_count", minimum=0)
        require_optional_str(self.step_id, "step_id")
        manifest = require_mapping(self.source_manifest, "source_manifest")
        for key in manifest:
            _require_identifier(key, "source_manifest key")
        frozen_manifest = freeze_json_object(manifest, label="source_manifest")
        object.__setattr__(self, "source_manifest", frozen_manifest)
        if self.context_budget is not None:
            budget = require_mapping(self.context_budget, "context_budget")
            object.__setattr__(
                self,
                "context_budget",
                freeze_json_object(budget, label="context_budget"),
            )
        if self.usage is not None:
            usage = require_mapping(self.usage, "usage")
            object.__setattr__(self, "usage", freeze_json_object(usage, label="usage"))
        require_supported_version(self.schema_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "model_call_id": self.model_call_id,
            "event_id": self.event_id,
            "step_id": self.step_id,
            "snapshot_ref": self.snapshot_ref,
            "snapshot_hash": self.snapshot_hash,
            "compaction_count": self.compaction_count,
            "source_manifest": _jsonable(self.source_manifest),
            "context_budget": (
                None if self.context_budget is None else _jsonable(self.context_budget)
            ),
            "usage": None if self.usage is None else _jsonable(self.usage),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextCallTrace:
        reject_unknown_fields(
            data,
            (
                "schema_version",
                "model_call_id",
                "event_id",
                "step_id",
                "snapshot_ref",
                "snapshot_hash",
                "compaction_count",
                "source_manifest",
                "context_budget",
                "usage",
            ),
        )
        require_supported_version(data.get("schema_version"))
        return cls(
            model_call_id=data.get("model_call_id"),  # type: ignore[arg-type]
            event_id=data.get("event_id"),  # type: ignore[arg-type]
            snapshot_ref=data.get("snapshot_ref"),  # type: ignore[arg-type]
            snapshot_hash=data.get("snapshot_hash"),  # type: ignore[arg-type]
            compaction_count=data.get("compaction_count"),  # type: ignore[arg-type]
            step_id=data.get("step_id"),
            source_manifest=data.get("source_manifest"),  # type: ignore[arg-type]
            context_budget=data.get("context_budget"),
            usage=data.get("usage"),
            schema_version=data.get("schema_version"),  # type: ignore[arg-type]
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextRecovery:
    """One recovery boundary (`run.recovering` / `run.resumed`)."""

    run_id: str
    recovering_event_id: str
    sequence: int
    resumed_event_id: str | None = None
    reason: str = "run_recovering"
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_identifier(self.run_id, "run_id")
        _require_identifier(self.recovering_event_id, "recovering_event_id")
        require_int(self.sequence, "sequence", minimum=1)
        require_optional_str(self.resumed_event_id, "resumed_event_id")
        _require_reason(self.reason)
        require_supported_version(self.schema_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "recovering_event_id": self.recovering_event_id,
            "resumed_event_id": self.resumed_event_id,
            "sequence": self.sequence,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextTrace:
    """Read-only reference-level context history of one Run."""

    run_id: str
    calls: tuple[ContextCallTrace, ...] = ()
    changes: tuple[ContextChange, ...] = ()
    recoveries: tuple[ContextRecovery, ...] = ()
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_identifier(self.run_id, "run_id")
        if not all(isinstance(call, ContextCallTrace) for call in self.calls):
            raise ContractValidationError("calls must be ContextCallTrace values")
        if not all(isinstance(change, ContextChange) for change in self.changes):
            raise ContractValidationError("changes must be ContextChange values")
        if not all(isinstance(item, ContextRecovery) for item in self.recoveries):
            raise ContractValidationError("recoveries must be ContextRecovery values")
        require_supported_version(self.schema_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "run_id": self.run_id,
            "calls": [call.to_dict() for call in self.calls],
            "changes": [change.to_dict() for change in self.changes],
            "recoveries": [item.to_dict() for item in self.recoveries],
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextObservation:
    """Bounded read-only facts delivered to one context observation anchor.

    The observation carries reference identifiers, counters and safe reasons
    only. Prompt text, tool payloads and reasoning never enter this object.
    """

    observation_id: str
    point: str
    run_id: str
    model_call_id: str | None = None
    operation_id: str | None = None
    reason: str = "context_observed"
    refs: tuple[str, ...] = ()
    estimated_tokens_before: int | None = None
    estimated_tokens_after: int | None = None
    entry_count: int = 0
    facts: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        _require_identifier(self.observation_id, "observation_id")
        point = require_non_empty_str(self.point, "point")
        if point not in CONTEXT_OBSERVATION_POINTS:
            raise ContractValidationError(f"unknown context observation point {point!r}")
        _require_identifier(self.run_id, "run_id")
        if self.model_call_id is not None:
            _require_identifier(self.model_call_id, "model_call_id")
        if self.operation_id is not None:
            _require_identifier(self.operation_id, "operation_id")
        _require_reason(self.reason)
        refs = require_sequence(self.refs, "refs")
        for ref in refs:
            _require_identifier(ref, "refs entry")
        object.__setattr__(self, "refs", tuple(self.refs))
        require_optional_int(self.estimated_tokens_before, "estimated_tokens_before", minimum=0)
        require_optional_int(self.estimated_tokens_after, "estimated_tokens_after", minimum=0)
        require_int(self.entry_count, "entry_count", minimum=0)
        facts = freeze_json_object(self.facts, label="facts")
        object.__setattr__(self, "facts", facts)
        require_supported_version(self.schema_version)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "observation_id": self.observation_id,
            "point": self.point,
            "run_id": self.run_id,
            "model_call_id": self.model_call_id,
            "operation_id": self.operation_id,
            "reason": self.reason,
            "refs": list(self.refs),
            "estimated_tokens_before": self.estimated_tokens_before,
            "estimated_tokens_after": self.estimated_tokens_after,
            "entry_count": self.entry_count,
            "facts": {str(key): _jsonable(item) for key, item in self.facts.items()},
        }


def _jsonable(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, Iterable) and not isinstance(value, (str, bytes)):
        return [_jsonable(item) for item in value]
    return value


__all__ = [
    "CONTEXT_OBSERVATION_POINTS",
    "ContextCallTrace",
    "ContextChange",
    "ContextChangeType",
    "ContextObservation",
    "ContextRecovery",
    "ContextStateEntry",
    "ContextTrace",
]
