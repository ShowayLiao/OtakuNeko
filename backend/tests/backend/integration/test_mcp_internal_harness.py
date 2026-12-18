from __future__ import annotations

import asyncio
import socket
import time
from pathlib import Path

import httpx2
from mcp import Client
from mcp.client.streamable_http import streamable_http_client
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
from otakuneko_backend.mcp.internal_identity import (
    InternalHarnessTokenVerifier,
    mint_internal_token,
)
from otakuneko_backend.mcp.server import MCPHTTPSettings, create_mcp_app
from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_services.library import LibraryService
from otakuneko_services.progress import CompletionProgress, ProgressService

ISSUER = "https://identity.example.test"
TENANT_ID = "tenant-1"
INTERNAL_SECRET = "internal-media-secret-with-at-least-32-bytes"


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _mint(principal_id: str, tenant_id: str, **overrides: object) -> str:
    values: dict[str, object] = {
        "secret": INTERNAL_SECRET,
        "audience": "__audience__",
        "principal_id": principal_id,
        "principal_kind": "internal_user",
        "tenant_id": tenant_id,
        "authorization_subject_ref": principal_id,
        "delegation_ref": None,
        "run_id": "run-internal-1",
        "scopes": {"catalog.read", "library.read", "progress.read", MCP_ACCESS_SCOPE},
        "ttl_seconds": 60,
    }
    values.update(overrides)
    return mint_internal_token(**values)  # type: ignore[arg-type]


def test_internal_harness_identity_reaches_only_its_own_media_data(
    tmp_path: Path, fake_identity_verifier
) -> None:
    async def exercise() -> None:
        database_path = tmp_path / "mcp-internal.sqlite3"
        config = BackendConfig(
            database_backend="sqlite",
            sqlite_path=database_path,
            postgres_dsn=None,
            local_setup_secret="batch12-setup-secret",
            trusted_issuers=frozenset({ISSUER}),
            allow_remote_registration=True,
            bangumi_enabled=False,
        )
        services = build_services(config, identity_verifier=fake_identity_verifier)
        identity = services.identity
        owner = identity.initialize_local_owner(
            "batch12-setup-secret", display_name="Internal Owner"
        )
        owner_context = identity.context_from_session(identity.issue_local_session())
        media = await LibraryService(services.repositories).create_local_media(
            owner_context,
            title="Internal Harness Private Title",
            media_type="book",
            entity_kind="edition",
            request_key="internal-media-1",
        )
        item = await LibraryService(services.repositories).add_item(
            owner_context,
            media.media_id,
            status="in_progress",
            expected_revision=0,
            request_key="internal-library-1",
        )
        await ProgressService(services.repositories).put(
            owner_context,
            media.media_id,
            CompletionProgress(completed=False),
            unit_kind="",
            expected_revision=0,
            request_key="internal-progress-1",
        )

        fake_identity_verifier.add(
            "other-external-token",
            VerifiedExternalIdentity(
                issuer=ISSUER,
                stable_subject="other-internal-subject",
                auth_method="oidc",
            ),
        )
        other = identity.register_external_user(
            "other-external-token",
            tenant_id=TENANT_ID,
            display_name="Other Internal User",
        )

        port = _free_port()
        resource_url = f"http://127.0.0.1:{port}/mcp"
        secret_input = INTERNAL_SECRET
        settings = MCPHTTPSettings(
            ISSUER,
            resource_url,
            port=port,
            internal_secret=secret_input,
        )
        app = create_mcp_app(
            services,
            settings,
            InternalHarnessTokenVerifier(secret=secret_input, audience=resource_url),
        )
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

            owner_token = _mint(owner.user_id, tenant_id=owner.tenant_id, audience=resource_url)
            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {owner_token}"}, timeout=5
            ) as http_client:
                transport = streamable_http_client(resource_url, http_client=http_client)
                async with Client(transport, mode="legacy") as client:
                    directory = await client.list_tools()
                    assert {tool.name for tool in directory.tools} == {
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

                    search = await client.call_tool(
                        "media_search", {"query": "Internal Harness", "limit": 5}
                    )
                    assert search.is_error is False
                    # Local private media is reached through library_list, not the
                    # public catalog search; a valid empty list is the contract.
                    assert search.structured_content["data"]["items"] == []

                    details = await client.call_tool(
                        "media_get_detail", {"media_id": media.media_id}
                    )
                    assert details.is_error is False
                    assert details.structured_content["data"]["media"]["media_id"] == media.media_id

                    relations = await client.call_tool(
                        "media_get_relations", {"media_id": media.media_id}
                    )
                    assert relations.is_error is False
                    assert relations.structured_content["data"]["relations"] == []

                    broadcasts = await client.call_tool(
                        "media_get_broadcasts", {"media_id": media.media_id}
                    )
                    assert broadcasts.is_error is False
                    assert broadcasts.structured_content["data"]["broadcasts"] == []

                    library = await client.call_tool("library_list", {"limit": 20})
                    assert library.is_error is False
                    library_items = library.structured_content["data"]["items"]
                    assert [row["library_item_id"] for row in library_items] == [
                        item.library_item_id
                    ]
                    assert library_items[0]["media_title"] == "Internal Harness Private Title"

                    progress = await client.call_tool("progress_get", {"media_id": media.media_id})
                    assert progress.is_error is False

            other_token = _mint(other.user_id, tenant_id=other.tenant_id, audience=resource_url)
            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {other_token}"}, timeout=5
            ) as other_http_client:
                transport = streamable_http_client(resource_url, http_client=other_http_client)
                async with Client(transport, mode="legacy") as client:
                    library = await client.call_tool("library_list", {"limit": 20})
                    assert library.is_error is False
                    assert library.structured_content["data"]["items"] == []
                    hidden = await client.call_tool(
                        "media_get_detail", {"media_id": media.media_id}
                    )
                    assert hidden.is_error is True
                    assert hidden.structured_content["error"]["code"] == "not_found"

            wrong_audience = _mint(
                owner.user_id, tenant_id=owner.tenant_id, audience="http://127.0.0.1:9/mcp"
            )
            async with httpx2.AsyncClient(timeout=5) as bad_audience_client:
                response = await bad_audience_client.post(
                    resource_url,
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={
                        "Accept": "application/json, text/event-stream",
                        "Authorization": f"Bearer {wrong_audience}",
                    },
                )
                assert response.status_code == 401

            unknown_principal_token = _mint(
                "unknown-principal", tenant_id=owner.tenant_id, audience=resource_url
            )
            async with httpx2.AsyncClient(
                headers={"Authorization": f"Bearer {unknown_principal_token}"}, timeout=5
            ) as unknown_http_client:
                transport = streamable_http_client(resource_url, http_client=unknown_http_client)
                async with Client(transport, mode="legacy") as client:
                    denied = await client.call_tool("library_list", {"limit": 5})
                    assert denied.is_error is True
                    assert denied.structured_content["error"]["code"] == "authentication_required"

            async with httpx2.AsyncClient(timeout=5) as unauthenticated_client:
                response = await unauthenticated_client.post(
                    resource_url,
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={"Accept": "application/json, text/event-stream"},
                )
                assert response.status_code == 401

            catalog_relations = await services.catalog.get_relations(owner_context, media.media_id)
            assert catalog_relations == ()
        finally:
            uvicorn.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(exercise())


def test_internal_token_is_required_even_for_loopback_requests(tmp_path: Path) -> None:
    async def exercise() -> None:
        config = BackendConfig(
            database_backend="sqlite",
            sqlite_path=tmp_path / "mcp-internal-no-auth.sqlite3",
            postgres_dsn=None,
            local_setup_secret="batch12-setup-secret",
            trusted_issuers=frozenset(),
            allow_remote_registration=False,
            bangumi_enabled=False,
        )
        services = build_services(config)
        services.identity.initialize_local_owner(
            "batch12-setup-secret", display_name="Internal Owner"
        )
        port = _free_port()
        resource_url = f"http://127.0.0.1:{port}/mcp"
        settings = MCPHTTPSettings(
            ISSUER,
            resource_url,
            port=port,
            internal_secret=INTERNAL_SECRET,
        )
        app = create_mcp_app(
            services,
            settings,
            InternalHarnessTokenVerifier(secret=INTERNAL_SECRET, audience=resource_url),
        )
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
            assert uvicorn.started

            async with httpx2.AsyncClient(timeout=5) as client:
                response = await client.post(
                    resource_url,
                    json={"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}},
                    headers={"Accept": "application/json, text/event-stream"},
                )
                assert response.status_code == 401
        finally:
            uvicorn.should_exit = True
            await asyncio.wait_for(server_task, timeout=10)

    asyncio.run(exercise())
