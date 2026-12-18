"""Contract tests for the Host-owned clock and user-timezone tools."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta, timezone
from typing import Any

import pytest

from harness_adapters.host_time import (
    CLOCK_ACTION_ID,
    CLOCK_CAPABILITY_ID,
    HOST_TIME_CAPABILITY_VERSION,
    HOST_TIME_PROVIDER_ID,
    SOURCE_CONFIGURED,
    SOURCE_HOST_LOCAL,
    TIMEZONE_ENVIRONMENT_VARIABLE,
    USER_TIMEZONE_ACTION_ID,
    USER_TIMEZONE_CAPABILITY_ID,
    HostTimeAdapter,
    HostTimezone,
    host_time_bundle,
)
from harness_core.contracts.codec import digest_json
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    EffectClass,
    RetryClass,
    ToolInvocation,
    ToolStatus,
)
from harness_core.tools.validation import ToolArgumentException, validate_arguments
from harness_host.tool_composition import compose_tools

_FIXED_NOW = datetime(2026, 11, 21, 15, 52, 30, tzinfo=UTC)


class _FixedClock:
    def __init__(self, instant: datetime) -> None:
        self._instant = instant

    def now(self) -> datetime:
        return self._instant


def _context(*capabilities: str) -> ExecutionContext:
    return ExecutionContext(
        principal_id="local-operator",
        principal_kind="user",
        tenant_id="local",
        roles=frozenset({"operator"}),
        scopes=frozenset(),
        run_id="run-host-time",
        trace_id="trace-host-time",
        session_id="session-host-time",
        capability_allowlist=frozenset(capabilities),
        policy_version="local-v1",
    )


def _invocation(
    capability_id: str,
    action_id: str,
    *,
    arguments: dict[str, Any] | None = None,
    version: str = HOST_TIME_CAPABILITY_VERSION,
) -> ToolInvocation:
    payload = dict(arguments or {})
    return ToolInvocation(
        invocation_id=f"inv-{capability_id}-{action_id}",
        run_id="run-host-time",
        step_id="step-1",
        model_call_id="call-1",
        capability_id=capability_id,
        capability_version=version,
        action_id=action_id,
        arguments=payload,
        trusted_principal_id="local-operator",
        trusted_tenant_id="local",
        trusted_scopes=frozenset(),
        idempotency_key="idem-host-time",
        attempt=1,
        arguments_digest=digest_json(payload),
    )


def _adapter(timezone_name: str | None = "Asia/Shanghai") -> HostTimeAdapter:
    return HostTimeAdapter(
        clock=_FixedClock(_FIXED_NOW),
        timezones=HostTimezone(timezone_name),
    )


def _run(adapter: HostTimeAdapter, invocation: ToolInvocation):
    return asyncio.run(adapter.invoke(invocation, _context(invocation.capability_id)))


def test_definitions_are_read_only_and_argument_free() -> None:
    bundle = host_time_bundle(clock=_FixedClock(_FIXED_NOW))
    assert bundle.provider_id == HOST_TIME_PROVIDER_ID
    assert [definition.capability_id for definition in bundle.definitions] == [
        CLOCK_CAPABILITY_ID,
        USER_TIMEZONE_CAPABILITY_ID,
    ]
    assert [definition.action_id for definition in bundle.definitions] == [
        CLOCK_ACTION_ID,
        USER_TIMEZONE_ACTION_ID,
    ]
    for definition in bundle.definitions:
        assert definition.effect_class is EffectClass.READ
        assert definition.retry_class is RetryClass.READ_ONLY_RETRY
        assert definition.permission_requirements == ()
        assert definition.approval_policy_ref is None
        validate_arguments(definition.input_schema, {})
        with pytest.raises(ToolArgumentException):
            validate_arguments(definition.input_schema, {"anything": 1})


def test_clock_reports_utc_and_configured_local_instant() -> None:
    result = _run(_adapter(), _invocation(CLOCK_CAPABILITY_ID, CLOCK_ACTION_ID))

    assert result.status is ToolStatus.SUCCEEDED
    assert result.output["iso8601"] == "2026-11-21T15:52:30Z"
    assert result.output["epoch_seconds"] == int(_FIXED_NOW.timestamp())
    assert result.output["local_iso8601"] == "2026-11-21T23:52:30+08:00"
    assert result.output["utc_offset_seconds"] == 8 * 3600


def test_user_timezone_reports_the_configured_zone() -> None:
    result = _run(
        _adapter(),
        _invocation(USER_TIMEZONE_CAPABILITY_ID, USER_TIMEZONE_ACTION_ID),
    )

    assert result.status is ToolStatus.SUCCEEDED
    assert result.output == {
        "timezone": "Asia/Shanghai",
        "utc_offset_seconds": 8 * 3600,
        "source": SOURCE_CONFIGURED,
    }


def test_unconfigured_host_falls_back_to_its_local_offset() -> None:
    result = _run(
        _adapter(timezone_name=None),
        _invocation(USER_TIMEZONE_CAPABILITY_ID, USER_TIMEZONE_ACTION_ID),
    )

    local = _FIXED_NOW.astimezone()
    assert result.status is ToolStatus.SUCCEEDED
    assert result.output["source"] == SOURCE_HOST_LOCAL
    assert result.output["timezone"]
    assert result.output["utc_offset_seconds"] == int(local.utcoffset().total_seconds())


def test_unknown_timezone_name_is_rejected_at_construction() -> None:
    with pytest.raises(ValueError, match="unknown timezone"):
        HostTimezone("Mars/Olympus")


def test_environment_variable_configures_the_zone(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(TIMEZONE_ENVIRONMENT_VARIABLE, "Europe/Berlin")
    resolved = HostTimezone.from_environment().resolve(_FIXED_NOW)

    assert resolved.name == "Europe/Berlin"
    assert resolved.source == SOURCE_CONFIGURED
    assert resolved.offset_seconds == 3600
    assert resolved.local_now.hour == 16


def test_arguments_and_version_are_rejected_without_touching_the_clock() -> None:
    adapter = _adapter()

    with_arguments = _run(
        adapter,
        _invocation(CLOCK_CAPABILITY_ID, CLOCK_ACTION_ID, arguments={"zone": "UTC"}),
    )
    wrong_version = _run(
        adapter,
        _invocation(CLOCK_CAPABILITY_ID, CLOCK_ACTION_ID, version="2.0.0"),
    )
    other_action = _run(adapter, _invocation(CLOCK_CAPABILITY_ID, "later"))

    assert with_arguments.status is ToolStatus.FAILED
    assert with_arguments.error_code == "invalid_arguments"
    assert wrong_version.status is ToolStatus.FAILED
    assert wrong_version.error_code == "unsupported"
    assert other_action.status is ToolStatus.FAILED
    assert other_action.error_code == "unsupported"


def test_naive_clock_is_an_internal_error() -> None:
    adapter = HostTimeAdapter(
        clock=_FixedClock(datetime(2026, 11, 21, 15, 52, 30)),
        timezones=HostTimezone("UTC"),
    )

    result = _run(adapter, _invocation(CLOCK_CAPABILITY_ID, CLOCK_ACTION_ID))

    assert result.status is ToolStatus.FAILED
    assert result.error_code == "invalid_clock"


def test_bundle_composes_and_routes_both_capabilities() -> None:
    tools = compose_tools(
        (host_time_bundle(clock=_FixedClock(_FIXED_NOW), timezones=HostTimezone("Asia/Shanghai")),)
    )

    definitions = tools.catalog.entries
    assert [entry.capability_id for entry in definitions] == [
        CLOCK_CAPABILITY_ID,
        USER_TIMEZONE_CAPABILITY_ID,
    ]
    assert all(
        tools.catalog.provider_bindings[
            f"{entry.capability_id}@1.0.0/{entry.action_id}"
        ].startswith(f"{HOST_TIME_PROVIDER_ID}:")
        for entry in definitions
    )
    visible = tools.registry.list_visible(
        _context(CLOCK_CAPABILITY_ID, USER_TIMEZONE_CAPABILITY_ID)
    )
    assert [item.capability_id for item in visible] == [
        CLOCK_CAPABILITY_ID,
        USER_TIMEZONE_CAPABILITY_ID,
    ]
    assert tools.registry.list_visible(_context()) == ()


def test_router_dispatches_the_composed_bundle() -> None:
    tools = compose_tools(
        (host_time_bundle(clock=_FixedClock(_FIXED_NOW), timezones=HostTimezone("Asia/Shanghai")),)
    )
    invocation = _invocation(USER_TIMEZONE_CAPABILITY_ID, USER_TIMEZONE_ACTION_ID)

    result = asyncio.run(tools.executor.invoke(invocation, _context(USER_TIMEZONE_CAPABILITY_ID)))

    assert result.status is ToolStatus.SUCCEEDED
    assert result.output["timezone"] == "Asia/Shanghai"
    assert result.output["utc_offset_seconds"] == 28_800
    assert result.output_projection_version == "observation-projection-v2"


def test_clock_uses_injected_instant_not_wall_clock() -> None:
    instant = datetime(2024, 2, 29, 23, 59, 59, 500_000, tzinfo=timezone(timedelta(hours=-5)))
    adapter = HostTimeAdapter(clock=_FixedClock(instant), timezones=HostTimezone("UTC"))

    result = _run(adapter, _invocation(CLOCK_CAPABILITY_ID, CLOCK_ACTION_ID))

    assert result.output["iso8601"] == "2024-03-01T04:59:59.500000Z"
    assert result.output["epoch_seconds"] == int(instant.timestamp())
    assert result.output["utc_offset_seconds"] == 0
