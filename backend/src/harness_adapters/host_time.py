"""Host-owned clock and user-timezone tools (READ, no external service).

Both capabilities are read-only and are served from the Host process itself:

* ``host.clock.now`` reports the current instant from an injected :class:`Clock`;
* ``host.user_timezone.get`` reports the timezone the Host was configured with,
  falling back to the host machine's local offset when none is configured.

The timezone source is deliberately Host-owned: the model and the tool result
cannot change it, and a wrong or unknown zone never fabricates a name. When no
IANA name is configured the tool reports ``source="host_local_offset"`` and the
local tzname (or a ``UTC+HH:MM`` rendering) instead of guessing.
"""

from __future__ import annotations

import os
import time
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Protocol
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_host.tool_composition import ToolBundle

CLOCK_CAPABILITY_ID = "host.clock"
CLOCK_ACTION_ID = "now"
USER_TIMEZONE_CAPABILITY_ID = "host.user_timezone"
USER_TIMEZONE_ACTION_ID = "get"
HOST_TIME_PROVIDER_ID = "host.time"
HOST_TIME_CAPABILITY_VERSION = "1.0.0"
TIMEZONE_ENVIRONMENT_VARIABLE = "OTAKUNEKO_USER_TIMEZONE"

SOURCE_CONFIGURED = "configured"
SOURCE_HOST_LOCAL = "host_local_offset"


class Clock(Protocol):
    def now(self) -> datetime: ...


class SystemClock:
    """Wall clock bound to the Host process."""

    def now(self) -> datetime:
        return datetime.now(UTC)


@dataclass(frozen=True, slots=True, kw_only=True)
class ResolvedTimezone:
    name: str
    offset_seconds: int
    local_now: datetime
    source: str


class HostTimezone:
    """A fixed, server-side timezone setting for the signed-in user."""

    def __init__(self, name: str | None = None) -> None:
        self._name = name.strip() if name and name.strip() else None
        if self._name is not None:
            try:
                ZoneInfo(self._name)
            except (ZoneInfoNotFoundError, ValueError) as error:
                raise ValueError(f"unknown timezone: {self._name!r}") from error

    @classmethod
    def from_environment(cls) -> HostTimezone:
        return cls(os.environ.get(TIMEZONE_ENVIRONMENT_VARIABLE))

    def resolve(self, now: datetime) -> ResolvedTimezone:
        if self._name is not None:
            local = now.astimezone(ZoneInfo(self._name))
            return ResolvedTimezone(
                name=self._name,
                offset_seconds=_offset_seconds(local),
                local_now=local,
                source=SOURCE_CONFIGURED,
            )
        local = now.astimezone()
        offset = _offset_seconds(local)
        return ResolvedTimezone(
            # A localized tzname ("中国标准时间") is ambiguous to the model; the numeric
            # offset is exact for this instant, and ``source`` carries the caveat.
            name=_utc_offset_label(offset),
            offset_seconds=offset,
            local_now=local,
            source=SOURCE_HOST_LOCAL,
        )


def clock_now_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=CLOCK_CAPABILITY_ID,
        capability_version=HOST_TIME_CAPABILITY_VERSION,
        action_id=CLOCK_ACTION_ID,
        description=(
            "Return the current time from the Host clock: the UTC instant, the epoch "
            "seconds, and the same instant in the user's configured timezone. Takes no "
            "arguments. Use it whenever the answer depends on the current date or time; "
            "never guess the time from the conversation."
        ),
        input_schema={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {
                "iso8601": {"type": "string"},
                "epoch_seconds": {"type": "integer"},
                "local_iso8601": {"type": "string"},
                "utc_offset_seconds": {"type": "integer"},
            },
            "required": ["iso8601", "epoch_seconds", "local_iso8601", "utc_offset_seconds"],
            "additionalProperties": False,
        },
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=(),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        output_bounds=4_096,
    )


def user_timezone_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id=USER_TIMEZONE_CAPABILITY_ID,
        capability_version=HOST_TIME_CAPABILITY_VERSION,
        action_id=USER_TIMEZONE_ACTION_ID,
        description=(
            "Return the user's timezone as configured on the Host: the zone name, its "
            "current UTC offset in seconds, and whether the name is a configured IANA "
            "zone or only the host machine's local offset. Takes no arguments. Use it "
            "before converting a time for the user; never infer the timezone from "
            "message timestamps. A configured IANA name (source=configured) may be passed "
            "verbatim to schedule write tools; a host-local offset label "
            "(source=host_local_offset) is not an IANA name and must not be used as the "
            "timezone argument of a Calendar write."
        ),
        input_schema={
            "type": "object",
            "properties": {},
            "required": [],
            "additionalProperties": False,
        },
        output_schema={
            "type": "object",
            "properties": {
                "timezone": {"type": "string"},
                "utc_offset_seconds": {"type": "integer"},
                "source": {"type": "string", "enum": [SOURCE_CONFIGURED, SOURCE_HOST_LOCAL]},
            },
            "required": ["timezone", "utc_offset_seconds", "source"],
            "additionalProperties": False,
        },
        effect_class=EffectClass.READ,
        risk_class=RiskClass.LOW,
        permission_requirements=(),
        timeout_seconds=5.0,
        retry_class=RetryClass.READ_ONLY_RETRY,
        idempotency_requirement=IdempotencyRequirement.NONE,
        concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
        output_bounds=4_096,
    )


class HostTimeAdapter:
    """Serves both host time capabilities from the injected clock and timezone."""

    def __init__(self, *, clock: Clock, timezones: HostTimezone) -> None:
        self._clock = clock
        self._timezones = timezones

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        started = time.perf_counter()
        if invocation.capability_version != HOST_TIME_CAPABILITY_VERSION:
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        if dict(invocation.arguments):
            return _failed(invocation, "invalid_arguments", ToolErrorCategory.VALIDATION)
        now = self._clock.now()
        if now.tzinfo is None:
            return _failed(invocation, "invalid_clock", ToolErrorCategory.INTERNAL)
        resolved = self._timezones.resolve(now)
        if (
            invocation.capability_id == CLOCK_CAPABILITY_ID
            and invocation.action_id == CLOCK_ACTION_ID
        ):
            output: Mapping[str, object] = {
                "iso8601": _format_utc(now),
                "epoch_seconds": int(now.timestamp()),
                "local_iso8601": resolved.local_now.isoformat(),
                "utc_offset_seconds": resolved.offset_seconds,
            }
        elif (
            invocation.capability_id == USER_TIMEZONE_CAPABILITY_ID
            and invocation.action_id == USER_TIMEZONE_ACTION_ID
        ):
            output = {
                "timezone": resolved.name,
                "utc_offset_seconds": resolved.offset_seconds,
                "source": resolved.source,
            }
        else:
            return _failed(invocation, "unsupported", ToolErrorCategory.VALIDATION)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=dict(output),
            output_projection_version="observation-projection-v2",
            latency_ms=max(0, int((time.perf_counter() - started) * 1000)),
        )


def host_time_bundle(
    *,
    clock: Clock | None = None,
    timezones: HostTimezone | None = None,
) -> ToolBundle:
    """Declare both host time capabilities as one registration unit."""

    return ToolBundle(
        provider_id=HOST_TIME_PROVIDER_ID,
        definitions=(clock_now_definition(), user_timezone_definition()),
        executor=HostTimeAdapter(
            clock=clock if clock is not None else SystemClock(),
            timezones=timezones if timezones is not None else HostTimezone.from_environment(),
        ),
    )


def _format_utc(value: datetime) -> str:
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _offset_seconds(value: datetime) -> int:
    offset = value.utcoffset()
    return 0 if offset is None else int(offset.total_seconds())


def _utc_offset_label(seconds: int) -> str:
    sign = "+" if seconds >= 0 else "-"
    hours, remainder = divmod(abs(seconds), 3600)
    minutes = remainder // 60
    return f"UTC{sign}{hours:02d}:{minutes:02d}"


def _failed(
    invocation: ToolInvocation,
    code: str,
    category: ToolErrorCategory,
) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        attempt=invocation.attempt,
        error_category=category,
        error_code=code,
        output_projection_version="observation-projection-v2",
    )


__all__ = [
    "CLOCK_ACTION_ID",
    "CLOCK_CAPABILITY_ID",
    "HOST_TIME_CAPABILITY_VERSION",
    "HOST_TIME_PROVIDER_ID",
    "SOURCE_CONFIGURED",
    "SOURCE_HOST_LOCAL",
    "TIMEZONE_ENVIRONMENT_VARIABLE",
    "USER_TIMEZONE_ACTION_ID",
    "USER_TIMEZONE_CAPABILITY_ID",
    "Clock",
    "HostTimeAdapter",
    "HostTimezone",
    "ResolvedTimezone",
    "SystemClock",
    "clock_now_definition",
    "host_time_bundle",
    "user_timezone_definition",
]
