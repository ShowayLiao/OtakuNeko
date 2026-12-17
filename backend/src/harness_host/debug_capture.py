"""Host-owned controlled store for opt-in Debug Payload Capture (P8/RI8a).

Capture facts are tenant/principal/run bound, time limited and capacity bounded.
Reads must match the capture's tenant and principal; revoked or expired captures
are never returned. Payloads are already redacted by the Runtime contract, and
oversized payloads are truncated before storage. This store never participates
in Run state or the Journal.

RI8a adds a trusted capture policy (off by default), per-Run and host capacity,
safe payload descriptors, capture failure markers and a bounded access audit.
The host composition may restore facts persisted by a local spill at startup;
restored facts keep the same policy, TTL, capacity and authorization rules.
"""

from __future__ import annotations

import asyncio
import json
from collections import OrderedDict, deque
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta

from harness_core.contracts.codec import to_jsonable
from harness_core.contracts.debug_capture import (
    DebugCaptureFact,
    DebugCaptureKind,
    DebugCaptureStatus,
)

# Local Operator requested to keep captured payloads for the whole work session.
# The store is still in-process and byte bounded; the TTL only prevents captures
# from lingering for days after the process stays up.
_DEFAULT_TTL = timedelta(hours=24)
DEBUG_CAPTURE_READ_SCOPE = "debug:capture:read"

_CAPTURE_BOUNDARIES: dict[DebugCaptureKind, str] = {
    DebugCaptureKind.MODEL_REQUEST: "model_adapter",
    DebugCaptureKind.MODEL_RESPONSE: "model_adapter",
    DebugCaptureKind.CONTEXT_CONTRIBUTION: "context_builder",
    DebugCaptureKind.TOOL_DISPATCH: "tool_executor",
    DebugCaptureKind.TOOL_SETTLEMENT: "tool_executor",
}

_Clock = Callable[[], datetime]


class DebugCaptureUnavailable(LookupError):
    """The capture does not exist or is no longer readable."""


class DebugCaptureDenied(PermissionError):
    """The caller's tenant or principal does not own the capture."""


class DebugCaptureRevoked(DebugCaptureUnavailable):
    """Capture access for this Run was explicitly revoked."""


@dataclass(frozen=True, slots=True)
class DebugCapturePolicy:
    """Trusted Host policy for opt-in capture and controlled reads.

    Capture stays off unless ``enabled`` is set by trusted assembly. Body reads
    additionally require ``read_scope`` on the inspecting identity; ordinary Run
    read permission only exposes safe descriptors.
    """

    enabled: bool = True
    read_scope: str = DEBUG_CAPTURE_READ_SCOPE
    # A single long browser Run easily produces >100 tool captures plus model
    # request/response/context captures. Operators asked to see *all* captures,
    # so no per-Run count eviction is applied by default; the host store is
    # still bounded by ``max_total_bytes`` and evicts the oldest capture only
    # when that byte budget is exhausted.
    per_run_capacity: int = 100_000
    audit_limit: int = 256

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled must be a bool")
        if not isinstance(self.read_scope, str) or not self.read_scope:
            raise ValueError("read_scope must be a non-empty str")
        for name, value in (
            ("per_run_capacity", self.per_run_capacity),
            ("audit_limit", self.audit_limit),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value < 1:
                raise ValueError(f"{name} must be a positive int")


@dataclass(frozen=True, slots=True)
class CapturedPayloadDescriptor:
    """Safe metadata about one captured payload slot; never carries a body."""

    slot_id: str
    run_id: str
    kind: str
    boundary: str
    capture_state: str
    quality: str
    captured_at: str | None
    expires_at: str | None
    safe_code: str | None
    byte_count: int | None
    model_call_id: str | None
    invocation_id: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "slot_id": self.slot_id,
            "run_id": self.run_id,
            "kind": self.kind,
            "boundary": self.boundary,
            "capture_state": self.capture_state,
            "quality": self.quality,
            "captured_at": self.captured_at,
            "expires_at": self.expires_at,
            "safe_code": self.safe_code,
            "byte_count": self.byte_count,
            "model_call_id": self.model_call_id,
            "invocation_id": self.invocation_id,
        }


@dataclass(frozen=True, slots=True)
class CaptureAccessRecord:
    """Audit record for one payload body access attempt."""

    access_id: str
    run_id: str
    slot_id: str
    principal_id: str
    tenant_id: str
    result: str
    reason_code: str
    occurred_at: str

    def to_dict(self) -> dict[str, object]:
        return {
            "access_id": self.access_id,
            "run_id": self.run_id,
            "slot_id": self.slot_id,
            "principal_id": self.principal_id,
            "tenant_id": self.tenant_id,
            "result": self.result,
            "reason_code": self.reason_code,
            "occurred_at": self.occurred_at,
        }


def _iso(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _json_bytes(payload: Mapping[str, object]) -> bytes:
    jsonable = to_jsonable(dict(payload))
    return json.dumps(jsonable, ensure_ascii=False, sort_keys=True).encode("utf-8")


class DebugCaptureStore:
    """Bounded capture store with policy, authorization, revocation and expiry."""

    def __init__(
        self,
        *,
        capacity: int = 100_000,
        ttl: timedelta = _DEFAULT_TTL,
        max_payload_bytes: int = 262_144,
        max_total_bytes: int = 512 * 1024 * 1024,
        policy: DebugCapturePolicy | None = None,
        clock: _Clock | None = None,
    ) -> None:
        if isinstance(capacity, bool) or not isinstance(capacity, int) or capacity < 1:
            raise ValueError("capacity must be a positive int")
        if not isinstance(ttl, timedelta) or ttl <= timedelta(0):
            raise ValueError("ttl must be positive")
        if (
            isinstance(max_payload_bytes, bool)
            or not isinstance(max_payload_bytes, int)
            or max_payload_bytes < 1
        ):
            raise ValueError("max_payload_bytes must be a positive int")
        if (
            isinstance(max_total_bytes, bool)
            or not isinstance(max_total_bytes, int)
            or max_total_bytes < 1
        ):
            raise ValueError("max_total_bytes must be a positive int")
        self._capacity = capacity
        self._ttl = ttl
        self._max_payload_bytes = max_payload_bytes
        self._max_total_bytes = max_total_bytes
        self._policy = policy or DebugCapturePolicy()
        self._clock: _Clock = clock or (lambda: datetime.now(UTC))
        self._facts: OrderedDict[tuple[str, str], tuple[DebugCaptureFact, datetime]] = OrderedDict()
        self._sizes: dict[tuple[str, str], int] = {}
        self._total_bytes = 0
        self._failures: OrderedDict[tuple[str, str], CapturedPayloadDescriptor] = OrderedDict()
        self._revoked_descriptors: OrderedDict[tuple[str, str], CapturedPayloadDescriptor] = (
            OrderedDict()
        )
        self._revoked: set[str] = set()
        self._audit: deque[CaptureAccessRecord] = deque(maxlen=self._policy.audit_limit)
        self._access_sequence = 0
        self._failure_sequence = 0
        self.captured = 0
        self.truncated = 0
        self.dropped = 0
        self.denied = 0
        self.expired = 0
        self.policy_dropped = 0
        self.per_run_dropped = 0

    @property
    def policy(self) -> DebugCapturePolicy:
        return self._policy

    def expiry_for(self, fact: DebugCaptureFact) -> datetime:
        """Return the expiry instant a live or restored capture would receive."""

        return self._expiry(fact)

    async def capture(self, fact: DebugCaptureFact) -> None:
        self._insert(fact)

    def restore(self, fact: DebugCaptureFact) -> None:
        """Re-insert a capture persisted by the host-owned local spill.

        Restored facts obey the same policy, TTL, capacity and authorization
        rules as live captures; the store never trusts the spill content.
        """

        if not self._policy.enabled:
            return
        self._insert(fact)

    def _insert(self, fact: DebugCaptureFact) -> None:
        if not self._policy.enabled:
            self.policy_dropped += 1
            return
        if fact.run_id in self._revoked:
            self.dropped += 1
            return
        if fact.status is DebugCaptureStatus.TRUNCATED:
            self.truncated += 1
        key = (fact.run_id, fact.capture_id)
        self._drop_fact(key)
        size = len(_json_bytes(fact.payload))
        self._facts[key] = (fact, self._expiry(fact))
        self._sizes[key] = size
        self._total_bytes += size
        self.captured += 1
        self._enforce_per_run(fact.run_id)
        while len(self._facts) > self._capacity or self._total_bytes > self._max_total_bytes:
            oldest = next(iter(self._facts))
            self._drop_fact(oldest)
            self.dropped += 1

    def capture_failure_for(self, fact: DebugCaptureFact) -> None:
        """Record a safe failure marker for a capture whose body could not store."""

        self.record_failure(
            run_id=fact.run_id,
            kind=fact.kind,
            occurred_at=fact.occurred_at,
            model_call_id=fact.model_call_id,
            invocation_id=fact.invocation_id,
        )

    def record_failure(
        self,
        *,
        run_id: str,
        kind: DebugCaptureKind,
        safe_code: str = "capture_store_failed",
        occurred_at: str | None = None,
        model_call_id: str | None = None,
        invocation_id: str | None = None,
    ) -> None:
        """Record a safe capture-failure marker when a body could not be stored."""

        if not self._policy.enabled or run_id in self._revoked:
            return
        self._failure_sequence += 1
        slot_id = f"capture-failure-{self._failure_sequence}"
        descriptor = CapturedPayloadDescriptor(
            slot_id=slot_id,
            run_id=run_id,
            kind=kind.value,
            boundary=_CAPTURE_BOUNDARIES[kind],
            capture_state="failed",
            quality="unknown",
            captured_at=occurred_at,
            expires_at=None,
            safe_code=safe_code,
            byte_count=None,
            model_call_id=model_call_id,
            invocation_id=invocation_id,
        )
        self._failures[(run_id, slot_id)] = descriptor
        while len(self._failures) > self._capacity:
            self._failures.popitem(last=False)

    def read(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str,
        capture_id: str,
        now: datetime | None = None,
    ) -> DebugCaptureFact:
        current = now or self._clock()
        try:
            fact = self._read_checked(
                tenant_id=tenant_id,
                principal_id=principal_id,
                run_id=run_id,
                capture_id=capture_id,
                current=current,
            )
        except DebugCaptureRevoked as error:
            self._record_access(run_id, capture_id, principal_id, tenant_id, "revoked", error)
            raise
        except DebugCaptureDenied as error:
            self._record_access(run_id, capture_id, principal_id, tenant_id, "denied", error)
            raise
        except DebugCaptureUnavailable as error:
            reason = "expired" if str(error) == "capture has expired" else "unavailable"
            self._record_access(run_id, capture_id, principal_id, tenant_id, reason, error)
            raise
        self._record_access(run_id, capture_id, principal_id, tenant_id, "granted", None)
        return fact

    def _read_checked(
        self,
        *,
        tenant_id: str,
        principal_id: str,
        run_id: str,
        capture_id: str,
        current: datetime,
    ) -> DebugCaptureFact:
        if run_id in self._revoked:
            raise DebugCaptureRevoked("capture access was revoked for this Run")
        stored = self._facts.get((run_id, capture_id))
        if stored is None:
            raise DebugCaptureUnavailable("capture is not available")
        fact, expires_at = stored
        if tenant_id != fact.tenant_id or principal_id != fact.principal_id:
            self.denied += 1
            raise DebugCaptureDenied("capture belongs to another tenant or principal")
        if current >= expires_at:
            self.expired += 1
            raise DebugCaptureUnavailable("capture has expired")
        return fact

    def descriptors_for(
        self, run_id: str, *, now: datetime | None = None
    ) -> tuple[CapturedPayloadDescriptor, ...]:
        current = now or self._clock()
        revoked = run_id in self._revoked
        descriptors: list[CapturedPayloadDescriptor] = []
        for (rid, _), (fact, expires_at) in self._facts.items():
            if rid != run_id:
                continue
            if revoked:
                descriptors.append(self._descriptor(fact, "revoked", "capture_revoked", expires_at))
            elif current >= expires_at:
                descriptors.append(self._descriptor(fact, "expired", "capture_expired", expires_at))
            else:
                descriptors.append(self._descriptor(fact, "available", None, expires_at))
        for (rid, _), descriptor in self._failures.items():
            if rid != run_id:
                continue
            descriptors.append(
                replace(descriptor, capture_state="revoked", safe_code="capture_revoked")
                if revoked
                else descriptor
            )
        for (rid, _), descriptor in self._revoked_descriptors.items():
            if rid == run_id:
                descriptors.append(descriptor)
        return tuple(descriptors)

    def revoke(self, run_id: str) -> None:
        self._revoked.add(run_id)
        for key in tuple(self._facts):
            if key[0] != run_id:
                continue
            fact, expires_at = self._facts[key]
            self._drop_fact(key)
            self._revoked_descriptors[key] = self._descriptor(
                fact, "revoked", "capture_revoked", expires_at
            )
        for key, descriptor in tuple(self._failures.items()):
            if key[0] != run_id:
                continue
            self._failures.pop(key)
            self._revoked_descriptors[key] = replace(
                descriptor, capture_state="revoked", safe_code="capture_revoked"
            )
        while len(self._revoked_descriptors) > self._capacity:
            self._revoked_descriptors.popitem(last=False)

    def revoke_all(self) -> None:
        self._facts.clear()
        self._sizes.clear()
        self._total_bytes = 0
        self._failures.clear()
        self._revoked_descriptors.clear()
        self._revoked.clear()

    def entries_for(self, run_id: str) -> tuple[DebugCaptureFact, ...]:
        return tuple(fact for (rid, _), (fact, _) in self._facts.items() if rid == run_id)

    def audit_for(self, run_id: str) -> tuple[CaptureAccessRecord, ...]:
        return tuple(record for record in self._audit if record.run_id == run_id)

    @property
    def audit(self) -> tuple[CaptureAccessRecord, ...]:
        return tuple(self._audit)

    @property
    def size(self) -> int:
        return len(self._facts)

    def to_dict(self) -> dict[str, object]:
        return {
            "size": self.size,
            "capacity": self._capacity,
            "total_bytes": self._total_bytes,
            "max_total_bytes": self._max_total_bytes,
            "ttl_seconds": int(self._ttl.total_seconds()),
            "captured": self.captured,
            "truncated": self.truncated,
            "dropped": self.dropped,
            "denied": self.denied,
            "expired": self.expired,
            "revoked_runs": len(self._revoked),
            "enabled": self._policy.enabled,
            "audit_records": len(self._audit),
            "failures": len(self._failures),
            "policy_dropped": self.policy_dropped,
            "per_run_dropped": self.per_run_dropped,
        }

    def _descriptor(
        self,
        fact: DebugCaptureFact,
        capture_state: str,
        safe_code: str | None,
        expires_at: datetime,
    ) -> CapturedPayloadDescriptor:
        quality = (
            "truncated"
            if fact.status is DebugCaptureStatus.TRUNCATED
            else ("redacted" if fact.status is DebugCaptureStatus.REDACTED else "ok")
        )
        return CapturedPayloadDescriptor(
            slot_id=fact.capture_id,
            run_id=fact.run_id,
            kind=fact.kind.value,
            boundary=_CAPTURE_BOUNDARIES[fact.kind],
            capture_state=capture_state,
            quality=quality,
            captured_at=fact.occurred_at,
            expires_at=_iso(expires_at),
            safe_code=safe_code,
            byte_count=len(_json_bytes(fact.payload)),
            model_call_id=fact.model_call_id,
            invocation_id=fact.invocation_id,
        )

    def _drop_fact(self, key: tuple[str, str]) -> None:
        if self._facts.pop(key, None) is None:
            return
        self._total_bytes = max(0, self._total_bytes - self._sizes.pop(key, 0))

    def _enforce_per_run(self, run_id: str) -> None:
        keys = [key for key in self._facts if key[0] == run_id]
        while len(keys) > self._policy.per_run_capacity:
            self._drop_fact(keys.pop(0))
            self.per_run_dropped += 1

    def _record_access(
        self,
        run_id: str,
        slot_id: str,
        principal_id: str,
        tenant_id: str,
        result: str,
        error: Exception | None,
    ) -> None:
        self._access_sequence += 1
        reason_code = "ok" if error is None else type(error).__name__
        self._audit.append(
            CaptureAccessRecord(
                access_id=f"capture-access-{self._access_sequence}",
                run_id=run_id,
                slot_id=slot_id,
                principal_id=principal_id,
                tenant_id=tenant_id,
                result=result,
                reason_code=reason_code,
                occurred_at=_iso(self._clock()),
            )
        )

    def _expiry(self, fact: DebugCaptureFact) -> datetime:
        occurred = datetime.fromisoformat(fact.occurred_at.replace("Z", "+00:00"))
        return occurred + self._ttl


class SafeDebugCapturePort:
    """Runtime-facing capture port that never fails a Run (RI8a).

    Any storage failure is converted into a safe capture-failure descriptor so
    the Inspector can show ``failed``/``unknown`` instead of silently hiding an
    attempted capture.
    """

    def __init__(self, store: DebugCaptureStore) -> None:
        self._store = store

    async def capture(self, fact: DebugCaptureFact) -> None:
        try:
            await self._store.capture(fact)
        except asyncio.CancelledError:
            raise
        except Exception:
            self._store.capture_failure_for(fact)


__all__ = [
    "CaptureAccessRecord",
    "CapturedPayloadDescriptor",
    "DEBUG_CAPTURE_READ_SCOPE",
    "DebugCaptureDenied",
    "DebugCapturePolicy",
    "DebugCaptureRevoked",
    "DebugCaptureStore",
    "DebugCaptureUnavailable",
    "SafeDebugCapturePort",
]
