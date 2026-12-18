from __future__ import annotations

import asyncio
import json
import socket
import time
from pathlib import Path

import pytest
from scripts.mcp_client_fixture import build_fixture
from starlette.applications import Starlette
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.client import BusinessMCPDirectory, BusinessMCPServer
from harness_adapters.business.definitions import (
    BUSINESS_READ_CAPABILITIES,
    TOOL_NAME_BY_CAPABILITY,
)
from harness_adapters.business.executor import BusinessMCPExecutor
from harness_adapters.business.identity_mapping import MCPIdentityBinding
from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn, fake_model_capabilities
from harness_core.contracts.execution import RunRequest, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_core.contracts.tools import ToolStatus
from harness_host.composition import build_host
from harness_host.config import HostConfig


class _FixtureTokenProvider:
    def __init__(self, token: str) -> None:
        self.token = token
        self.bindings: list[MCPIdentityBinding] = []

    async def token_for(self, identity: MCPIdentityBinding) -> str:
        self.bindings.append(identity)
        return self.token


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _tool_cases() -> tuple[tuple[str, dict[str, object], str, str], ...]:
    return (
        (
            "otakuneko.media_search",
            {"query": "Batch12 Synthetic Book", "limit": 5},
            "catalog.read",
            "Batch12 Synthetic Book",
        ),
        (
            "otakuneko.media_get_detail",
            {"media_id": "__synthetic_media_id__"},
            "catalog.read",
            "Batch12 Synthetic Book",
        ),
        (
            "otakuneko.media_get_relations",
            {"media_id": "__synthetic_media_id__"},
            "catalog.read",
            "__synthetic_media_id__",
        ),
        (
            "otakuneko.media_get_broadcasts",
            {"media_id": "__synthetic_media_id__"},
            "catalog.read",
            "__synthetic_media_id__",
        ),
        (
            "otakuneko.library_list",
            {"limit": 5},
            "library.read",
            "Batch12 Synthetic Book",
        ),
        (
            "otakuneko.progress_get",
            {"media_id": "__synthetic_media_id__"},
            "progress.read",
            "__synthetic_media_id__",
        ),
    )


async def _start_server(app: Starlette, port: int) -> tuple[UvicornServer, asyncio.Task[None]]:
    server = UvicornServer(
        UvicornConfig(
            app,
            host="127.0.0.1",
            port=port,
            log_config=None,
            access_log=False,
        )
    )
    task = asyncio.create_task(server.serve())
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        if task.done():
            await task
        await asyncio.sleep(0.02)
    assert server.started, "synthetic Business MCP server failed to start"
    return server, task


async def _exercise_host_tool(
    tmp_path: Path,
    *,
    capability_id: str,
    arguments: dict[str, object],
    required_scope: str,
    expected_fragment: str,
) -> None:
    port = _free_port()
    fixture = await build_fixture(tmp_path / "business.sqlite3", port)
    arguments = {
        key: fixture.media_id if value == "__synthetic_media_id__" else value
        for key, value in arguments.items()
    }
    if expected_fragment == "__synthetic_media_id__":
        expected_fragment = fixture.media_id
    server, server_task = await _start_server(fixture.app, port)
    capability = next(
        item for item in BUSINESS_READ_CAPABILITIES if item.capability_id == capability_id
    )
    tool_name = TOOL_NAME_BY_CAPABILITY[capability_id]
    proposal = ToolProposal(
        proposal_id=f"batch12-{tool_name}-read",
        capability_id=capability_id,
        capability_version=capability.capability_version,
        action_id=capability.action_id,
        arguments=arguments,
    )
    model = ScriptedModel(
        provider_id="batch12-scripted",
        model_id="batch12-scripted",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content=f"Synthetic {tool_name} result received.",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )
    config = HostConfig(
        data_dir=tmp_path / "host",
        control_token="batch12-host-control-token-0123456789",
        principal_id=fixture.principal_id,
        tenant_id=fixture.tenant_id,
        scopes=frozenset({required_scope}),
        capability_allowlist=frozenset({capability_id}),
    )
    provider = _FixtureTokenProvider(fixture.token)
    executor = BusinessMCPExecutor(
        directory=BusinessMCPDirectory(
            (
                BusinessMCPServer(
                    "local-business",
                    fixture.resource_url,
                    BUSINESS_READ_CAPABILITIES,
                ),
            )
        ),
        token_provider=provider,
        server_id="local-business",
    )
    host = None
    try:
        host = build_host(
            config,
            model=model,
            additional_read_capabilities=(capability,),
            additional_read_adapters={capability_id: executor},
        )
        session = host.sessions.create_session(host.identity)
        outcome = await host.sessions.run(
            host.identity,
            RunRequest(
                session_id=session.session_id,
                input=UserInput(text=f"Call {tool_name} against the synthetic Business service."),
                agent_profile_ref="default",
                client_request_id=f"batch12-host-{tool_name}",
            ),
        )

        assert outcome.state.status.value == "succeeded"
        assert len(outcome.observations) == 1
        observation = outcome.observations[0]
        assert observation.capability_id == capability_id
        assert observation.status is ToolStatus.SUCCEEDED
        assert expected_fragment in observation.content
        assert len(provider.bindings) == 1
        binding = provider.bindings[0]
        assert binding.principal_id == fixture.principal_id
        assert binding.authorization_subject_ref == fixture.principal_id
        assert binding.tenant_id == fixture.tenant_id
        assert binding.delegation_ref is None
        assert binding.scopes == frozenset({required_scope})

        assert len(model.requests) == 2
        tool_context = next(
            message.content
            for message in model.requests[1].messages
            if message.source.kind.value == "tool_result"
        )
        tool_envelope = json.loads(tool_context)
        assert tool_envelope["invocation_id"] == observation.invocation_id
        assert tool_envelope["result"] == observation.content

        events = await host.control_api.dispatch(
            "GET",
            f"/v1/sessions/{session.session_id}/runs/{outcome.state.run_id}/events",
        )
        assert events.status_code == 200
        public_events = json.dumps(events.body, sort_keys=True)
        assert "tool.completed" in public_events
        assert "output_digest" in public_events
        assert observation.content not in public_events
        assert fixture.token not in public_events
        assert fixture.principal_id not in public_events
        assert fixture.tenant_id not in public_events
    finally:
        if host is not None:
            host.close()
        server.should_exit = True
        await asyncio.wait_for(server_task, timeout=10)


@pytest.mark.parametrize(
    ("capability_id", "arguments", "required_scope", "expected_fragment"),
    _tool_cases(),
    ids=[TOOL_NAME_BY_CAPABILITY[item[0]] for item in _tool_cases()],
)
def test_each_business_mcp_read_flows_through_the_real_host_and_synthetic_service(
    tmp_path: Path,
    allow_loopback_connections: None,
    capability_id: str,
    arguments: dict[str, object],
    required_scope: str,
    expected_fragment: str,
) -> None:
    asyncio.run(
        _exercise_host_tool(
            tmp_path,
            capability_id=capability_id,
            arguments=arguments,
            required_scope=required_scope,
            expected_fragment=expected_fragment,
        )
    )
