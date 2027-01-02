from __future__ import annotations

import asyncio
import socket
import time
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.server.auth.provider import AccessToken, TokenVerifier
from tests.backend.personal_retrieval_support import FakeSourceAuthority
from tests.harness.batch02_support import make_runtime
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from harness_adapters.business.client import BusinessMCPDirectory, BusinessMCPServer
from harness_adapters.business.executor import BusinessMCPExecutor
from harness_adapters.fakes.models import FakeModelB
from harness_adapters.memory.personal_client import SessionPersonalTranscriptClient
from harness_adapters.personal_definitions import (
    PERSONAL_MCP_CAPABILITIES,
    WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_application.sessions.transcript import InMemoryTranscript, TranscriptEntry
from harness_core.contracts.context import MessageRole
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolErrorCategory, ToolInvocation, ToolStatus
from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE, MCPIdentityMapper
from otakuneko_backend.mcp.internal_identity import (
    InternalHarnessTokenProvider,
    InternalHarnessTokenVerifier,
)
from otakuneko_backend.mcp.server import MCPHTTPSettings, create_mcp_app
from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.retrieval import TranscriptMessageHit, TranscriptMessageSearchPage
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import BUILTIN_PERSONAL_TYPES, PersonalInformationTypeRegistry
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_services.library import LibraryService
from otakuneko_services.progress import CompletionProgress, ProgressService

ISSUER = "https://identity.example.test"


class _OwnerScopedTranscript:
    def __init__(self) -> None:
        self.owner_ref: str | None = None

    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        return source.source_version if context.subject_ref == self.owner_ref else None

    async def search_authorized_messages(
        self,
        context: TrustedPersonalContext,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> TranscriptMessageSearchPage:
        if context.subject_ref != self.owner_ref or "concise" not in keywords or limit < 1:
            return TranscriptMessageSearchPage(())
        return TranscriptMessageSearchPage(
            (
                TranscriptMessageHit(
                    session_id="older-session",
                    entry_id="old-entry",
                    role="user",
                    text="I prefer concise summaries.",
                    occurred_at="2026-10-01T12:00:00Z",
                    source_version="sha256:" + "a" * 64,
                ),
            )
        )

    async def read_authorized_message(
        self,
        context: TrustedPersonalContext,
        session_id: str,
        entry_id: str,
    ) -> TranscriptMessageHit | None:
        del context, session_id, entry_id
        return None

    async def read_authorized_source(
        self,
        context: TrustedPersonalContext,
        source: SourceRef,
        span_ref: str,
    ) -> TranscriptMessageHit | None:
        del context, source, span_ref
        return None


class _TokenVerifier(TokenVerifier):
    def __init__(self, resource_url: str) -> None:
        self.resource_url = resource_url

    async def verify_token(self, token: str) -> AccessToken | None:
        if token not in {"owner-access-token", "other-access-token"}:
            return None
        return AccessToken(
            token=token,
            client_id="batch12-test-client",
            scopes=[MCP_ACCESS_SCOPE],
            expires_at=int(time.time()) + 600,
            resource=self.resource_url,
            subject="owner-subject" if token.startswith("owner") else "other-subject",
            claims={"iss": ISSUER},
        )


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def test_streamable_http_auth_acl_directory_and_safe_projection(
    tmp_path: Path, fake_identity_verifier
) -> None:
    async def exercise() -> None:
        personal_transcript = _OwnerScopedTranscript()
        owner_token = "owner-access-token"
        other_token = "other-access-token"
        fake_identity_verifier.add(
            owner_token, VerifiedExternalIdentity(ISSUER, "owner-subject", "oidc")
        )
        fake_identity_verifier.add(
            other_token, VerifiedExternalIdentity(ISSUER, "other-subject", "oidc")
        )
        services = build_services(
            BackendConfig(
                database_backend="sqlite",
                sqlite_path=tmp_path / "mcp-business.sqlite3",
                postgres_dsn=None,
                local_setup_secret="batch12-setup-secret",
                trusted_issuers=frozenset({ISSUER}),
                allow_remote_registration=True,
                bangumi_enabled=False,
            ),
            identity_verifier=fake_identity_verifier,
            personal_transcript=personal_transcript,
        )
        owner = services.identity.register_external_user(
            owner_token, tenant_id="tenant-1", display_name="Owner"
        )
        other = services.identity.register_external_user(
            other_token, tenant_id="tenant-1", display_name="Other"
        )
        personal_transcript.owner_ref = owner.user_id
        owner_context = services.identity.context_from_session(
            services.identity.issue_session_for_identity(owner_token)
        )
        media = await LibraryService(services.repositories).create_local_media(
            owner_context,
            title="MCP Private Test Title",
            media_type="book",
            entity_kind="edition",
            request_key="mcp-media-1",
        )
        item = await LibraryService(services.repositories).add_item(
            owner_context,
            media.media_id,
            status="in_progress",
            expected_revision=0,
            request_key="mcp-library-1",
        )
        await ProgressService(services.repositories).put(
            owner_context,
            media.media_id,
            CompletionProgress(completed=False),
            unit_kind="",
            expected_revision=0,
            request_key="mcp-progress-1",
        )
        assert owner.user_id != other.user_id
        port = _free_port()
        resource_url = f"http://127.0.0.1:{port}/mcp"
        assert services.identity.resolve_external_identity(owner_token).user_id == owner.user_id
        verified = await _TokenVerifier(resource_url).verify_token(owner_token)
        assert verified is not None
        assert (
            MCPIdentityMapper(services.identity).context_for(verified).principal_id == owner.user_id
        )
        settings = MCPHTTPSettings(ISSUER, resource_url, port=port)
        app = create_mcp_app(services, settings, _TokenVerifier(resource_url))
        uvicorn = UvicornServer(
            UvicornConfig(
                app,
                host="127.0.0.1",
                port=port,
                log_config=None,
                access_log=False,
            )
        )
        server_task = asyncio.create_task(uvicorn.serve())
        try:
            deadline = time.monotonic() + 10
            while not uvicorn.started and time.monotonic() < deadline:
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.02)
            assert uvicorn.started, "MCP loopback server failed to start"

            async with httpx2.AsyncClient(
                headers={"Authorization": "Bearer owner-access-token"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    directory = await client.list_tools()
                    assert client.protocol_version == "2025-11-25"
                    tools = {tool.name: tool for tool in directory.tools}
                    assert set(tools) == {
                        "media_search",
                        "media_get_detail",
                        "media_get_relations",
                        "media_get_broadcasts",
                        "library_list",
                        "library_query",
                        "library_stats",
                        "library_history",
                        "media_batch_get",
                        "progress_get",
                    }
                    assert not {"personal_memory_search", "personal_memory_expand"} & set(tools)
                    assert all(tool.annotations.read_only_hint for tool in tools.values())
                    assert "cursor" in tools["media_search"].input_schema["properties"]
                    assert "policy" not in tools["media_search"].input_schema["properties"]
                    assert not any(
                        field in tools["library_list"].input_schema
                        for field in (
                            "principal_id",
                            "principal_kind",
                            "tenant_id",
                            "owner_id",
                            "scopes",
                        )
                    )
                    assert not any(
                        field in tools["library_query"].input_schema["properties"]
                        for field in ("principal_id", "principal_kind", "tenant_id", "owner_id")
                    )

                    page = await client.call_tool("library_list", {"limit": 20})
                    library_envelope = page.structured_content
                    assert page.is_error is False
                    assert library_envelope["ok"] is True
                    rows = library_envelope["data"]["items"]
                    assert len(rows) == 1
                    assert rows[0]["library_item_id"] == item.library_item_id
                    assert rows[0]["media_title"] == "MCP Private Test Title"
                    assert "notes" not in rows[0]

                    progress = await client.call_tool("progress_get", {"media_id": media.media_id})
                    assert progress.structured_content["data"]["records"][0]["payload"] == {
                        "completed": False
                    }

                    query_page = await client.call_tool("library_query", {"limit": 20})
                    assert query_page.is_error is False
                    query_rows = query_page.structured_content["data"]["items"]
                    assert [row["library_item_id"] for row in query_rows] == [item.library_item_id]
                    assert query_rows[0]["media_title"] == "MCP Private Test Title"
                    assert query_rows[0]["tags"] == []

                    stats = await client.call_tool("library_stats", {})
                    assert stats.is_error is False
                    assert stats.structured_content["data"]["total"] == 1
                    assert stats.structured_content["data"]["by_status"] == {"in_progress": 1}

                    batch = await client.call_tool(
                        "media_batch_get", {"media_ids": [media.media_id]}
                    )
                    assert batch.is_error is False
                    assert (
                        batch.structured_content["data"]["items"][0]["media_id"] == media.media_id
                    )

                    history = await client.call_tool("library_history", {"limit": 20})
                    assert history.is_error is False
                    history_events = history.structured_content["data"]["events"]
                    assert any(event["event_type"] == "library.added" for event in history_events)
                    assert all(
                        event["event_type"] != "library.imported" for event in history_events
                    )

                    relations = await client.call_tool(
                        "media_get_relations", {"media_id": media.media_id}
                    )
                    assert relations.is_error is False
                    relations_data = relations.structured_content["data"]
                    assert relations_data["media_id"] == media.media_id
                    assert relations_data["relations"] == []

                    broadcasts = await client.call_tool(
                        "media_get_broadcasts", {"media_id": media.media_id}
                    )
                    assert broadcasts.is_error is False
                    broadcasts_data = broadcasts.structured_content["data"]
                    assert broadcasts_data["media_id"] == media.media_id
                    assert broadcasts_data["broadcasts"] == []

                    spoofed = await client.call_tool(
                        "library_list",
                        {"limit": 20, "principal_id": "attacker-user", "tenant_id": "other"},
                    )
                    assert spoofed.is_error is True
                    assert spoofed.structured_content["error"]["code"] == "invalid_arguments"
                    assert "attacker-user" not in str(spoofed.structured_content)

            async with httpx2.AsyncClient(timeout=5) as unauthenticated_client:
                response = await unauthenticated_client.post(
                    resource_url,
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={"Accept": "application/json, text/event-stream"},
                )
                assert response.status_code == 401

            async with httpx2.AsyncClient(timeout=5) as other_http_client:
                transport = streamable_http_client(
                    resource_url,
                    http_client=other_http_client,
                )
                other_http_client.headers["Authorization"] = f"Bearer {other_token}"
                async with Client(transport, mode="legacy") as client:
                    page = await client.call_tool("library_list", {"limit": 20})
                    assert page.structured_content["ok"] is True
                    assert page.structured_content["data"]["items"] == []
                    hidden = await client.call_tool("progress_get", {"media_id": media.media_id})
                    assert hidden.is_error is True
                    assert hidden.structured_content["error"]["code"] == "not_found"
                    hidden_relations = await client.call_tool(
                        "media_get_relations", {"media_id": media.media_id}
                    )
                    assert hidden_relations.is_error is True
                    assert hidden_relations.structured_content["error"]["code"] == "not_found"
                    hidden_broadcasts = await client.call_tool(
                        "media_get_broadcasts", {"media_id": media.media_id}
                    )
                    assert hidden_broadcasts.is_error is True
                    other_history = await client.call_tool("library_history", {"limit": 20})
                    assert other_history.is_error is False
                    assert other_history.structured_content["data"]["events"] == []
                    other_batch = await client.call_tool(
                        "media_batch_get", {"media_ids": [media.media_id]}
                    )
                    assert other_batch.is_error is False
                    assert other_batch.structured_content["data"]["items"] == []
                    assert hidden_broadcasts.structured_content["error"]["code"] == "not_found"
        finally:
            uvicorn.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(exercise())


class _PersonalTokenVerifier(TokenVerifier):
    """OAuth verifier whose tokens may or may not carry an explicit session:read grant."""

    def __init__(self, resource_url: str) -> None:
        self.resource_url = resource_url

    async def verify_token(self, token: str) -> AccessToken | None:
        if token not in {
            "business-only-token",
            "personal-access-token",
            "personal-session-token",
        }:
            return None
        scopes = [MCP_ACCESS_SCOPE]
        if token != "business-only-token":
            scopes.extend(("personal.memory.read", "personal.memory.search"))
        if token == "personal-session-token":
            scopes.append("session:read")
        return AccessToken(
            token=token,
            client_id="batch12-personal-client",
            scopes=scopes,
            expires_at=int(time.time()) + 600,
            resource=self.resource_url,
            subject="personal-subject",
            claims={"iss": ISSUER},
        )


def _personal_identity(context: TrustedPersonalContext) -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=context.actor_ref,
        principal_kind="user",
        authorization_subject_ref=context.subject_ref,
        delegation_ref=context.delegation_ref,
        tenant_id=context.tenant_id,
        roles=frozenset({"user"}),
        scopes=context.scopes,
        capability_allowlist=frozenset(),
        policy_version="policy-1",
    )


def _seed_authorized_personal_memory(
    services: Any, *, owner_user_id: str, tenant_id: str
) -> FakeSourceAuthority:
    """Persist one authorized L1 memory plus its L2 evidence for MCP retrieval."""

    repository = PersonalRepository(cast(Any, services.repositories).database)
    source = SourceRef(
        schema_version="1.0",
        tenant_id=tenant_id,
        source_ref_id="30000000-0000-4000-8000-000000000101",
        subject_ref=owner_user_id,
        owner_service="memory",
        source_kind="user_note",
        source_id="note-1",
        source_version="1",
        access_scope="subject",
        occurred_at="2026-11-02T00:00:00Z",
        observed_at="2026-11-02T00:00:01Z",
        source_updated_at=None,
        audit_ref="seed-source",
    )
    evidence = Evidence(
        schema_version="1.0",
        evidence_id="50000000-0000-4000-8000-000000000101",
        tenant_id=tenant_id,
        subject_ref=owner_user_id,
        source_ref_id=source.source_ref_id,
        source_span_ref="note-1",
        relation="support",
        excerpt_or_digest="The user prefers concise summaries.",
        valid_status="valid",
        version=1,
        registered_at="2026-11-02T00:00:02Z",
        audit_ref="seed-evidence",
    )
    repository.add_source(source)
    repository.add_evidence(evidence)
    authority = FakeSourceAuthority((source,))
    context = TrustedPersonalContext(
        actor_ref=owner_user_id,
        tenant_id=tenant_id,
        subject_ref=owner_user_id,
        authorization_ref="seed-authorization",
        authorization_version=1,
        scopes=frozenset(
            {
                "personal.memory.read",
                "personal.memory.search",
                "personal.memory.write",
                "personal.types.manage",
            }
        ),
        audit_ref="seed-audit",
        received_at="2026-11-02T00:00:00Z",
        delegation_ref=None,
    )
    memory = PersonalMemoryService(
        repository,
        PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES),
        source_authority=authority,
    )
    memory.register_builtin_types(context)
    memory.apply(
        context,
        MemoryChangeProposal(
            schema_version="1.0",
            operation="create",
            memory_id="60000000-0000-4000-8000-000000000101",
            type_id="personal_fact",
            type_version=1,
            payload={"statement": "Prefers concise summaries."},
            source_refs=(source.source_ref_id,),
            evidence_refs=(evidence.evidence_id,),
            applicability={},
            expected_version=0,
            operation_key="mcp-personal-seed",
        ),
    )
    return authority


def test_mcp_personal_search_degrades_unavailable_transcript_reads(
    tmp_path: Path, fake_identity_verifier
) -> None:
    async def exercise() -> None:
        without_scope_token = "personal-access-token"
        with_scope_token = "personal-session-token"
        business_only_token = "business-only-token"
        fake_identity_verifier.add(
            without_scope_token, VerifiedExternalIdentity(ISSUER, "personal-subject", "oidc")
        )
        tenant_id = "tenant-personal"
        transcript = InMemoryTranscript()
        runtime = make_runtime(model=FakeModelB())
        session_service = SessionService(
            runtime=runtime.runtime,
            journal=runtime.journal,
            transcript=transcript,
        )
        services = build_services(
            BackendConfig(
                database_backend="sqlite",
                sqlite_path=tmp_path / "mcp-personal.sqlite3",
                postgres_dsn=None,
                local_setup_secret="batch12-setup-secret",
                trusted_issuers=frozenset({ISSUER}),
                allow_remote_registration=True,
                bangumi_enabled=False,
            ),
            identity_verifier=fake_identity_verifier,
            personal_transcript=SessionPersonalTranscriptClient(
                session_service, _personal_identity
            ),
        )
        owner = services.identity.register_external_user(
            without_scope_token, tenant_id=tenant_id, display_name="Personal Owner"
        )
        transcript.create_session("personal-session", owner_ref=owner.user_id, tenant_id=tenant_id)
        transcript.append(
            "personal-session",
            TranscriptEntry(
                entry_id="personal-entry",
                run_id="prior-run",
                role=MessageRole.USER,
                content="I prefer concise summaries.",
            ),
        )
        authority = _seed_authorized_personal_memory(
            services, owner_user_id=owner.user_id, tenant_id=tenant_id
        )
        services = replace(services, personal_source_authority=authority)

        port = _free_port()
        resource_url = f"http://127.0.0.1:{port}/mcp"
        settings = MCPHTTPSettings(ISSUER, resource_url, catalog="personal", port=port)
        app = create_mcp_app(services, settings, _PersonalTokenVerifier(resource_url))
        uvicorn = UvicornServer(
            UvicornConfig(
                app,
                host="127.0.0.1",
                port=port,
                log_config=None,
                access_log=False,
            )
        )
        server_task = asyncio.create_task(uvicorn.serve())
        try:
            deadline = time.monotonic() + 10
            while not uvicorn.started and time.monotonic() < deadline:
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.02)
            assert uvicorn.started, "MCP loopback server failed to start"

            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {without_scope_token}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    directory = await client.list_tools()
                    assert {tool.name for tool in directory.tools} == {
                        "personal_memory_search",
                        "personal_memory_expand",
                        "personal_goal_list",
                        "personal_goal_get",
                        "personal_goal_overdue",
                        "personal_goal_create",
                        "personal_goal_update",
                        "personal_schedule_list",
                        "personal_schedule_get",
                        "personal_schedule_upcoming",
                        "personal_schedule_create",
                        "personal_schedule_update",
                        "personal_schedule_cancel",
                    }
                    degraded = await client.call_tool(
                        "personal_memory_search", {"query": "concise"}
                    )
                    assert degraded.is_error is False
                    payload = degraded.structured_content
                    assert payload["ok"] is True
                    fragments = payload["data"]["fragments"]
                    assert [fragment["kind"] for fragment in fragments] == ["memory", "evidence"]
                    assert fragments[0]["verification"] == "verified"
                    assert fragments[1]["verification"] == "verified"
                    assert payload["data"]["unverified"] is False
                    assert payload["data"]["warnings"] == []

            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {business_only_token}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    denied = await client.call_tool("personal_memory_search", {"query": "concise"})
                    assert denied.is_error is True
                    assert denied.structured_content["error"]["code"] == "permission_denied"

            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {with_scope_token}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    extended = await client.call_tool(
                        "personal_memory_search", {"query": "concise"}
                    )
                    assert extended.is_error is False
                    fragments = extended.structured_content["data"]["fragments"]
                    kinds = {fragment["kind"] for fragment in fragments}
                    assert {"memory", "evidence", "conversation"} <= kinds
                    conversation = next(
                        fragment for fragment in fragments if fragment["kind"] == "conversation"
                    )
                    assert conversation["ref"] == "conversation:personal-session:personal-entry"
                    assert conversation["verification"] == "verified"
                    assert conversation["role"] == "user"
        finally:
            uvicorn.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(exercise())


def test_personal_mcp_executor_internal_token_round_trip(
    tmp_path: Path, fake_identity_verifier
) -> None:
    async def exercise() -> None:
        owner_ext = "personal-exec-owner-ext"
        other_ext = "personal-exec-other-ext"
        fake_identity_verifier.add(
            owner_ext, VerifiedExternalIdentity(ISSUER, "personal-exec-owner", "oidc")
        )
        fake_identity_verifier.add(
            other_ext, VerifiedExternalIdentity(ISSUER, "personal-exec-other", "oidc")
        )
        tenant_id = "tenant-personal-exec"
        services = build_services(
            BackendConfig(
                database_backend="sqlite",
                sqlite_path=tmp_path / "mcp-personal-exec.sqlite3",
                postgres_dsn=None,
                local_setup_secret="batch12-setup-fixture",
                trusted_issuers=frozenset({ISSUER}),
                allow_remote_registration=True,
                bangumi_enabled=False,
            ),
            identity_verifier=fake_identity_verifier,
        )
        owner = services.identity.register_external_user(
            owner_ext, tenant_id=tenant_id, display_name="Schedule Owner"
        )
        other = services.identity.register_external_user(
            other_ext, tenant_id=tenant_id, display_name="Other User"
        )

        port = _free_port()
        resource_url = f"http://127.0.0.1:{port}/mcp"
        signing_key = "personal-mcp-loopback-hmac-fixture-key"
        settings = MCPHTTPSettings(ISSUER, resource_url, catalog="personal", port=port)
        verifier = InternalHarnessTokenVerifier(secret=signing_key, audience=resource_url)
        app = create_mcp_app(services, settings, verifier)

        directory = BusinessMCPDirectory(
            (
                BusinessMCPServer(
                    server_id="otakuneko-personal",
                    url=resource_url,
                    capabilities=PERSONAL_MCP_CAPABILITIES,
                    wire_input_schemas=dict(WIRE_INPUT_SCHEMAS_BY_CAPABILITY),
                ),
            )
        )
        executor = BusinessMCPExecutor(
            directory=directory,
            token_provider=InternalHarnessTokenProvider(secret=signing_key, audience=resource_url),
            server_id="otakuneko-personal",
        )

        def make_context(user_id: str, scopes: frozenset[str], cap_id: str) -> ExecutionContext:
            return ExecutionContext(
                principal_id=user_id,
                principal_kind="user",
                tenant_id=tenant_id,
                roles=frozenset(),
                scopes=scopes,
                run_id="run-personal-exec",
                trace_id="trace-personal-exec",
                session_id="session-personal-exec",
                capability_allowlist=frozenset({cap_id}),
                policy_version="policy-v1",
                authorization_subject_ref=user_id,
                delegation_ref=None,
            )

        def make_invocation(
            call_id: str,
            context: ExecutionContext,
            capability_id: str,
            action_id: str,
            arguments: dict[str, Any],
        ) -> ToolInvocation:
            return ToolInvocation(
                invocation_id=call_id,
                run_id=context.run_id,
                step_id=f"step-{call_id}",
                model_call_id=f"model-{call_id}",
                capability_id=capability_id,
                capability_version="1.0.0",
                action_id=action_id,
                arguments=arguments,
                trusted_principal_id=context.principal_id,
                trusted_principal_kind=context.principal_kind,
                trusted_authorization_subject_ref=context.authorization_subject_ref,
                trusted_delegation_ref=context.delegation_ref,
                trusted_tenant_id=context.tenant_id,
                trusted_scopes=context.scopes,
                idempotency_key=f"idem-{call_id}",
            )

        all_scopes = frozenset(
            {
                "catalog.read",
                "library.read",
                "progress.read",
                "personal.goal.read",
                "personal.goal.write",
                "personal.schedule.read",
                "personal.schedule.write",
            }
        )
        starts_at = (datetime.now(UTC) + timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")

        uvicorn = UvicornServer(
            UvicornConfig(
                app,
                host="127.0.0.1",
                port=port,
                log_config=None,
                access_log=False,
            )
        )
        server_task = asyncio.create_task(uvicorn.serve())
        try:
            deadline = time.monotonic() + 10
            while not uvicorn.started and time.monotonic() < deadline:
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.02)
            assert uvicorn.started, "Personal MCP loopback server failed to start"

            # 1. Create schedule through BusinessMCPExecutor + InternalHarnessTokenProvider
            create_ctx = make_context(
                owner.user_id, all_scopes, "otakuneko.personal_schedule_create"
            )
            created = await executor.invoke(
                make_invocation(
                    "inv-sched-create",
                    create_ctx,
                    "otakuneko.personal_schedule_create",
                    "write",
                    {
                        "title": "Watch Frieren Ep 4",
                        "starts_at": starts_at,
                        "operation_key": "personal-sched-create-1",
                    },
                ),
                create_ctx,
            )
            assert created.status is ToolStatus.SUCCEEDED
            assert created.output["ok"] is True
            created_id = created.output["data"]["schedule"]["schedule_id"]
            assert created.output["data"]["receipt"]["operation_key"] == "personal-sched-create-1"

            # 2. List and upcoming return the created schedule
            list_ctx = make_context(owner.user_id, all_scopes, "otakuneko.personal_schedule_list")
            listed = await executor.invoke(
                make_invocation(
                    "inv-sched-list",
                    list_ctx,
                    "otakuneko.personal_schedule_list",
                    "read",
                    {},
                ),
                list_ctx,
            )
            assert listed.status is ToolStatus.SUCCEEDED
            assert [item["schedule_id"] for item in listed.output["data"]["schedules"]] == [
                created_id
            ]

            upcoming_ctx = make_context(
                owner.user_id, all_scopes, "otakuneko.personal_schedule_upcoming"
            )
            upcoming = await executor.invoke(
                make_invocation(
                    "inv-sched-upcoming",
                    upcoming_ctx,
                    "otakuneko.personal_schedule_upcoming",
                    "read",
                    {"horizon_days": 7},
                ),
                upcoming_ctx,
            )
            assert upcoming.status is ToolStatus.SUCCEEDED
            assert [item["schedule_id"] for item in upcoming.output["data"]["schedules"]] == [
                created_id
            ]

            # 3. Create and list goal
            goal_create_ctx = make_context(
                owner.user_id, all_scopes, "otakuneko.personal_goal_create"
            )
            goal_created = await executor.invoke(
                make_invocation(
                    "inv-goal-create",
                    goal_create_ctx,
                    "otakuneko.personal_goal_create",
                    "write",
                    {
                        "title": "Finish Frieren S1",
                        "operation_key": "personal-goal-create-1",
                    },
                ),
                goal_create_ctx,
            )
            assert goal_created.status is ToolStatus.SUCCEEDED
            assert goal_created.output["ok"] is True
            goal_id = goal_created.output["data"]["goal"]["goal_id"]

            goal_list_ctx = make_context(owner.user_id, all_scopes, "otakuneko.personal_goal_list")
            goal_listed = await executor.invoke(
                make_invocation(
                    "inv-goal-list",
                    goal_list_ctx,
                    "otakuneko.personal_goal_list",
                    "read",
                    {},
                ),
                goal_list_ctx,
            )
            assert goal_listed.status is ToolStatus.SUCCEEDED
            assert [item["goal_id"] for item in goal_listed.output["data"]["goals"]] == [goal_id]

            # 4. Missing write scope fails closed and does not write
            no_write_ctx = make_context(
                owner.user_id,
                all_scopes - frozenset({"personal.schedule.write"}),
                "otakuneko.personal_schedule_create",
            )
            denied_write = await executor.invoke(
                make_invocation(
                    "inv-sched-create-denied",
                    no_write_ctx,
                    "otakuneko.personal_schedule_create",
                    "write",
                    {
                        "title": "Should be denied",
                        "starts_at": starts_at,
                        "operation_key": "personal-sched-create-denied",
                    },
                ),
                no_write_ctx,
            )
            assert denied_write.status is ToolStatus.FAILED
            assert denied_write.error_category is ToolErrorCategory.AUTHORIZATION
            assert denied_write.error_code == "identity_mismatch"

            listed_after = await executor.invoke(
                make_invocation(
                    "inv-sched-list-after",
                    list_ctx,
                    "otakuneko.personal_schedule_list",
                    "read",
                    {},
                ),
                list_ctx,
            )
            assert listed_after.status is ToolStatus.SUCCEEDED
            assert [item["schedule_id"] for item in listed_after.output["data"]["schedules"]] == [
                created_id
            ]

            # 5. Another user in the same tenant cannot see owner's schedules
            other_ctx = make_context(other.user_id, all_scopes, "otakuneko.personal_schedule_list")
            other_listed = await executor.invoke(
                make_invocation(
                    "inv-sched-list-other",
                    other_ctx,
                    "otakuneko.personal_schedule_list",
                    "read",
                    {},
                ),
                other_ctx,
            )
            assert other_listed.status is ToolStatus.SUCCEEDED
            assert other_listed.output["data"]["schedules"] == ()
        finally:
            uvicorn.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(exercise())
