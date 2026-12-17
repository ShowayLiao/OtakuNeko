"""Trusted static registration and matching for lifecycle extensions.

Only the trusted Host assembles a registry, at composition time. Run input,
model output, memory, tool results and workflow data never reach this module,
so none of them can add, remove, re-order or re-scope an extension or change
its authorization. The Runtime consumes a frozen registry through
:class:`harness_core.lifecycle.kernel.LifecycleKernel`.

Contract: ``docs/contracts/harness-lifecycle-extensions-v1.md`` §1.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from harness_core.contracts.context import ContextSourceRule

_MAX_IDENTIFIER_CHARS = 128
_MAX_ORDER = 1_000_000
_MIN_TIMEOUT_MS = 1
_MAX_TIMEOUT_MS = 60_000


class LifecycleRegistrationError(ValueError):
    """A lifecycle extension registration is untrusted, invalid or ambiguous."""


class ExtensionPoint(StrEnum):
    """The fixed trigger points of the lifecycle-extensions contract."""

    APPROVAL_POLICY = "approval.policy"
    APPROVAL_REVIEW = "approval.review"
    CONTEXT_CONTRIBUTE = "context.contribute"
    RUN_PAUSE = "run.pause"
    RUN_BEFORE_COMPLETE = "run.before_complete"
    EVENT_COMMITTED = "event.committed"
    CONTEXT_BUILD_BEFORE = "context.build.before"
    CONTEXT_PROJECTION_AFTER = "context.projection.after"
    CONTEXT_SNAPSHOT_CREATED = "context.snapshot.created"
    CONTEXT_COMPACTION_BEFORE = "context.compaction.before"
    CONTEXT_COMPACTION_AFTER = "context.compaction.after"


#: The five read-only context observation anchors (contract §15, plan §8).
#: They deliver bounded reference facts through
#: :class:`harness_core.ports.context_observer.ContextObservationObserver`.
CONTEXT_OBSERVATION_EXTENSION_POINTS: frozenset[ExtensionPoint] = frozenset(
    {
        ExtensionPoint.CONTEXT_BUILD_BEFORE,
        ExtensionPoint.CONTEXT_PROJECTION_AFTER,
        ExtensionPoint.CONTEXT_SNAPSHOT_CREATED,
        ExtensionPoint.CONTEXT_COMPACTION_BEFORE,
        ExtensionPoint.CONTEXT_COMPACTION_AFTER,
    }
)


#: Points the contract limits to at most one extension per invocation.
#: ``approval.policy`` is explicitly multi-instance (§1 table), so a policy
#: declares ``singleton=False`` to co-apply with other policies; an exclusive
#: policy keeps the default and must not overlap another exclusive policy.
SINGLETON_POINTS: frozenset[ExtensionPoint] = frozenset({ExtensionPoint.APPROVAL_REVIEW})


def _require_identifier(value: object, label: str) -> str:
    if not isinstance(value, str) or not value or value != value.strip():
        raise LifecycleRegistrationError(f"{label} must be a non-empty trimmed string")
    if len(value) > _MAX_IDENTIFIER_CHARS:
        raise LifecycleRegistrationError(
            f"{label} must be at most {_MAX_IDENTIFIER_CHARS} characters"
        )
    return value


def _identifier_set(value: object, label: str) -> frozenset[str]:
    if isinstance(value, str) or not isinstance(value, Iterable):
        raise LifecycleRegistrationError(f"{label} must be a set of identifiers")
    return frozenset(_require_identifier(item, label) for item in value)


def _dimension_overlaps(left: frozenset[str], right: frozenset[str]) -> bool:
    # An empty dimension is a wildcard and therefore overlaps everything.
    return not left or not right or bool(left & right)


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtensionScope:
    """Trusted invocation facts a registration may match on.

    Values come from the server-constructed ``ExecutionContext`` and the
    validated capability definition, never from free-form model or user text.
    """

    run_kind: str
    capability_id: str | None = None
    action_id: str | None = None

    def __post_init__(self) -> None:
        _require_identifier(self.run_kind, "run_kind")
        if self.capability_id is not None:
            _require_identifier(self.capability_id, "capability_id")
        if self.action_id is not None:
            _require_identifier(self.action_id, "action_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtensionMatch:
    """Scope filter for one registration; an empty dimension matches anything."""

    run_kinds: frozenset[str] = frozenset()
    capability_ids: frozenset[str] = frozenset()
    action_ids: frozenset[str] = frozenset()

    def __post_init__(self) -> None:
        for name in ("run_kinds", "capability_ids", "action_ids"):
            object.__setattr__(self, name, _identifier_set(getattr(self, name), name))

    def matches(self, scope: ExtensionScope) -> bool:
        return (
            (not self.run_kinds or scope.run_kind in self.run_kinds)
            and (not self.capability_ids or scope.capability_id in self.capability_ids)
            and (not self.action_ids or scope.action_id in self.action_ids)
        )

    def overlaps(self, other: ExtensionMatch) -> bool:
        return (
            _dimension_overlaps(self.run_kinds, other.run_kinds)
            and _dimension_overlaps(self.capability_ids, other.capability_ids)
            and _dimension_overlaps(self.action_ids, other.action_ids)
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ExtensionRegistration:
    """One immutable Host-supplied extension registration.

    ``handler`` is opaque here because each point has its own typed port; the
    kernel that consumes the point validates the handler type at construction.
    """

    extension_id: str
    version: str
    point: ExtensionPoint
    order: int = 0
    match: ExtensionMatch = field(default_factory=ExtensionMatch)
    timeout_ms: int = 10_000
    singleton: bool = True
    required: bool = False
    handler: object = None
    context_rule: ContextSourceRule | None = None

    def __post_init__(self) -> None:
        point: object = self.point
        if not isinstance(point, ExtensionPoint):
            try:
                point = ExtensionPoint(point)  # type: ignore[arg-type]
            except ValueError:
                raise LifecycleRegistrationError(f"unknown extension point {point!r}") from None
            object.__setattr__(self, "point", point)
        _require_identifier(self.extension_id, "extension_id")
        _require_identifier(self.version, "version")
        if not isinstance(self.match, ExtensionMatch):
            raise LifecycleRegistrationError("match must be an ExtensionMatch")
        order = self.order
        if isinstance(order, bool) or not isinstance(order, int) or abs(order) > _MAX_ORDER:
            raise LifecycleRegistrationError(f"order must be an int within ±{_MAX_ORDER}")
        timeout = self.timeout_ms
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, int)
            or not _MIN_TIMEOUT_MS <= timeout <= _MAX_TIMEOUT_MS
        ):
            raise LifecycleRegistrationError(
                f"timeout_ms must be an int in [{_MIN_TIMEOUT_MS}, {_MAX_TIMEOUT_MS}]"
            )
        if not isinstance(self.singleton, bool):
            raise LifecycleRegistrationError("singleton must be a bool")
        if not isinstance(self.required, bool):
            raise LifecycleRegistrationError("required must be a bool")
        if not self.singleton and self.point in SINGLETON_POINTS:
            raise LifecycleRegistrationError(
                f"{self.point.value} accepts at most one extension per invocation"
            )
        if self.handler is None:
            raise LifecycleRegistrationError("handler is required")
        if self.context_rule is not None:
            if not isinstance(self.context_rule, ContextSourceRule):
                raise LifecycleRegistrationError("context_rule must be a ContextSourceRule")
            if self.point is not ExtensionPoint.CONTEXT_CONTRIBUTE:
                raise LifecycleRegistrationError(
                    f"{self.point.value} does not accept a context_rule"
                )

    @property
    def sort_key(self) -> tuple[int, str]:
        return (self.order, self.extension_id)

    def context_extension_digest_input(self) -> dict[str, Any] | None:
        """Deterministic digest input for one ``context.contribute`` registration.

        Only registration facts participate: no handler, request or contributed
        payload. ``None`` means the registration is not a context contributor.
        """

        if self.point is not ExtensionPoint.CONTEXT_CONTRIBUTE:
            return None
        return {
            "extension_id": self.extension_id,
            "version": self.version,
            "order": self.order,
            "required": self.required,
            "rule": None if self.context_rule is None else self.context_rule.to_dict(),
        }


class ExtensionRegistry:
    """Append-only Host registry; call :meth:`freeze` exactly once at assembly."""

    def __init__(self) -> None:
        self._by_point: dict[ExtensionPoint, list[ExtensionRegistration]] = {}
        self._extension_ids: set[str] = set()
        self._frozen = False

    @property
    def is_frozen(self) -> bool:
        return self._frozen

    def register(self, registration: ExtensionRegistration) -> None:
        if not isinstance(registration, ExtensionRegistration):
            raise LifecycleRegistrationError("registration must be an ExtensionRegistration")
        if self._frozen:
            raise LifecycleRegistrationError("extension registry is frozen")
        if registration.extension_id in self._extension_ids:
            raise LifecycleRegistrationError(
                f"duplicate extension_id {registration.extension_id!r}"
            )
        existing = self._by_point.setdefault(registration.point, [])
        for current in existing:
            if (
                registration.singleton
                and current.singleton
                and current.match.overlaps(registration.match)
            ):
                raise LifecycleRegistrationError(
                    f"singleton registrations at {registration.point.value} overlap: "
                    f"{current.extension_id!r} and {registration.extension_id!r}"
                )
        if (
            registration.point is ExtensionPoint.CONTEXT_CONTRIBUTE
            and registration.context_rule is not None
            and registration.context_rule.source_id != ContextSourceRule.WILDCARD_SOURCE_ID
        ):
            for current in existing:
                current_rule = current.context_rule
                if (
                    current_rule is not None
                    and current_rule.source_id == registration.context_rule.source_id
                    and current.match.overlaps(registration.match)
                ):
                    raise LifecycleRegistrationError(
                        "context.contribute source is already claimed: "
                        f"{registration.context_rule.source_id}"
                    )
        existing.append(registration)
        self._extension_ids.add(registration.extension_id)

    def freeze(self) -> ExtensionRegistry:
        """Freeze the assembly; later registrations are rejected."""

        for registrations in self._by_point.values():
            registrations.sort(key=lambda item: item.sort_key)
        self._frozen = True
        return self

    def registrations(self, point: ExtensionPoint) -> tuple[ExtensionRegistration, ...]:
        """All registrations for a point, ordered by ``(order, extension_id)``."""

        return tuple(self._by_point.get(point, ()))

    def has_extensions(self, point: ExtensionPoint) -> bool:
        """Whether the Host registered any extension for ``point``."""

        return bool(self._by_point.get(point))

    def match(
        self, point: ExtensionPoint, scope: ExtensionScope
    ) -> tuple[ExtensionRegistration, ...]:
        """Registrations for a point whose match accepts ``scope``, in order."""

        return tuple(
            registration
            for registration in self.registrations(point)
            if registration.match.matches(scope)
        )


__all__ = [
    "CONTEXT_OBSERVATION_EXTENSION_POINTS",
    "SINGLETON_POINTS",
    "ExtensionMatch",
    "ExtensionPoint",
    "ExtensionRegistration",
    "ExtensionRegistry",
    "ExtensionScope",
    "LifecycleRegistrationError",
]
