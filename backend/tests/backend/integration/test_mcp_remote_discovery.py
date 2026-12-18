from __future__ import annotations

import asyncio
import time

import pytest
from scripts.mcp_dynamic_fixture import (
    DEFAULT_BEARER_TOKEN,
    DEFAULT_REQUIRED_HEADERS,
    FIXTURE_SERVER_NAME,
    FIXTURE_SERVER_VERSION,
    FixtureToolSpec,
    run_dynamic_fixture,
)

from harness_adapters.business.remote_discovery import (
    MCP_DISCOVERY_MAX_TOOLS,
    DiscoveryError,
    McpAuthMaterial,
    discover_server_tools,
)
from otakuneko_backend.mcp.ids import descriptor_digest

_NO_AUTH = McpAuthMaterial(auth_type="none")


def _run(coro: object) -> None:
    asyncio.run(coro)  # type: ignore[arg-type]


def _tool_specs(count: int) -> list[FixtureToolSpec]:
    return [
        FixtureToolSpec(
            name=f"tool_{index}",
            title=f"Tool {index}",
            description=f"Synthetic tool {index}",
            input_schema={"type": "object", "properties": {"value": {"type": "string"}}},
        )
        for index in range(count)
    ]


def test_discovers_tools_without_authentication_and_never_calls_them() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            result = await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)

            assert result.server_name == FIXTURE_SERVER_NAME
            assert result.server_version == FIXTURE_SERVER_VERSION
            assert isinstance(result.protocol_version, str) and result.protocol_version
            assert [tool.name for tool in result.tools] == ["echo", "add"]

            echo = result.tools[0]
            assert echo.title == "Echo"
            assert echo.description
            assert dict(echo.input_schema)["type"] == "object"
            assert echo.read_only_hint is True
            assert echo.descriptor_hash == descriptor_digest(dict(echo.descriptor))
            assert dict(echo.descriptor)["name"] == "echo"

            # A discovery probe must never execute a tool.
            assert fixture.state.tools_call_calls == 0
            assert fixture.state.tool_calls == []

    _run(exercise())


def test_bearer_and_custom_header_authentication_succeed() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(auth_mode="bearer") as fixture:
            result = await discover_server_tools(
                fixture.url,
                McpAuthMaterial(auth_type="bearer", bearer_token=DEFAULT_BEARER_TOKEN),
                timeout_seconds=5.0,
            )
            assert [tool.name for tool in result.tools] == ["echo", "add"]

        async with run_dynamic_fixture(
            auth_mode="headers", required_headers=dict(DEFAULT_REQUIRED_HEADERS)
        ) as fixture:
            result = await discover_server_tools(
                fixture.url,
                McpAuthMaterial(auth_type="headers", headers=fixture.auth_headers()),
                timeout_seconds=5.0,
            )
            assert [tool.name for tool in result.tools] == ["echo", "add"]

    _run(exercise())


def test_wrong_bearer_token_maps_to_authentication_required() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(auth_mode="bearer") as fixture:
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(
                    fixture.url,
                    McpAuthMaterial(auth_type="bearer", bearer_token="wrong-token"),
                    timeout_seconds=5.0,
                )

            assert error.value.code == "authentication_required"
            assert error.value.detail["http_status"] == 401
            assert "Bearer" in str(error.value.detail["www_authenticate"])
            assert "wrong-token" not in str(error.value)

    _run(exercise())


def test_missing_custom_header_maps_to_authentication_required() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(
            auth_mode="headers", required_headers=dict(DEFAULT_REQUIRED_HEADERS)
        ) as fixture:
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)

            assert error.value.code == "authentication_required"
            assert error.value.detail["http_status"] == 401

    _run(exercise())


def test_pagination_visits_every_page_in_order() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(tools=_tool_specs(5), page_size=2) as fixture:
            result = await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)

            assert [tool.name for tool in result.tools] == [
                "tool_0",
                "tool_1",
                "tool_2",
                "tool_3",
                "tool_4",
            ]
            assert fixture.state.tools_list_calls == 3

    _run(exercise())


def test_zero_tools_is_a_valid_catalog() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(tools=[]) as fixture:
            result = await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)

            assert result.tools == ()
            assert result.server_name == FIXTURE_SERVER_NAME

    _run(exercise())


def test_more_than_the_tool_limit_is_rejected() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture(tools=_tool_specs(MCP_DISCOVERY_MAX_TOOLS + 1)) as fixture:
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)

            assert error.value.code == "too_many_tools"
            assert error.value.detail["max_tools"] == MCP_DISCOVERY_MAX_TOOLS

    _run(exercise())


def test_bad_or_oversized_tool_schema_is_rejected() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            fixture.state.bad_schema = True
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)
            assert error.value.code == "schema_invalid"

        async with run_dynamic_fixture(tools=[FixtureToolSpec(name="x" * 121)]) as fixture:
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)
            assert error.value.code == "schema_invalid"

    _run(exercise())


def test_descriptor_set_over_the_response_budget_is_rejected() -> None:
    async def exercise() -> None:
        specs = [
            FixtureToolSpec(
                name=f"bulk_{index}",
                input_schema={
                    "type": "object",
                    "properties": {"p": {"type": "string", "description": "x" * 3_000}},
                },
            )
            for index in range(MCP_DISCOVERY_MAX_TOOLS)
        ]
        async with run_dynamic_fixture(tools=specs) as fixture:
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=10.0)

            assert error.value.code == "response_too_large"
            assert error.value.detail["max_descriptor_set_bytes"] > 0

    _run(exercise())


def test_slow_listing_maps_to_timeout() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            fixture.state.list_delay_seconds = 1.0
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=0.2)

            assert error.value.code == "timeout"

    _run(exercise())


def test_unreachable_and_disallowed_endpoints_are_classified() -> None:
    async def exercise() -> None:
        started = time.monotonic()
        with pytest.raises(DiscoveryError) as unreachable:
            await discover_server_tools("http://127.0.0.1:1/mcp", _NO_AUTH, timeout_seconds=2.0)
        elapsed = time.monotonic() - started
        assert unreachable.value.code == "network_error"
        # The requested timeout budget is the whole discovery budget; a
        # connect-phase classification must not add an extra grace second.
        assert elapsed < 2.5

        with pytest.raises(DiscoveryError) as disallowed:
            await discover_server_tools("http://example.com/mcp", _NO_AUTH, timeout_seconds=2.0)
        assert disallowed.value.code == "network_error"
        assert disallowed.value.detail["endpoint_code"] == "insecure_scheme"

    _run(exercise())


def test_timeout_budget_stays_within_requested_limit() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            fixture.state.list_delay_seconds = 5.0
            started = time.monotonic()
            with pytest.raises(DiscoveryError) as error:
                await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=1.2)
            elapsed = time.monotonic() - started
            assert error.value.code == "timeout"
            assert elapsed < 1.8

    _run(exercise())


def test_oauth_material_is_rejected_without_connecting() -> None:
    async def exercise() -> None:
        with pytest.raises(DiscoveryError) as error:
            await discover_server_tools(
                "http://127.0.0.1:1/mcp",
                McpAuthMaterial(auth_type="oauth"),
                timeout_seconds=2.0,
            )
        assert error.value.code == "authentication_required"

    _run(exercise())


def test_tools_listed_after_registration_are_visible_on_the_next_discovery() -> None:
    async def exercise() -> None:
        async with run_dynamic_fixture() as fixture:
            initial = await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)
            assert [tool.name for tool in initial.tools] == ["echo", "add"]

            fixture.state.add_tool(FixtureToolSpec(name="late", title="Late"))
            fixture.state.remove_tool("echo")
            refreshed = await discover_server_tools(fixture.url, _NO_AUTH, timeout_seconds=5.0)

            assert [tool.name for tool in refreshed.tools] == ["add", "late"]
            assert fixture.state.tools_call_calls == 0

    _run(exercise())
