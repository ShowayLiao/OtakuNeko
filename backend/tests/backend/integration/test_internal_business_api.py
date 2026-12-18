from __future__ import annotations

import asyncio
import socket
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import create_app
from otakuneko_backend.internal_api import (
    INTERNAL_API_PREFIX,
    SERVICE_IDENTITY_HEADER,
    internal_api_audience,
    internal_api_base_url,
)
from otakuneko_backend.mcp.business_client import (
    MEDIA_MCP_SERVICE_ID,
    BusinessApiClient,
    RemoteLibrarySync,
    RemoteMediaReads,
)
from otakuneko_backend.mcp.catalog import MediaReadError
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
from otakuneko_backend.mcp.internal_identity import mint_internal_token
from otakuneko_infrastructure.auth import VerifiedExternalIdentity
from otakuneko_services.library import LibraryService

ISSUER = "https://identity.example.test"
INTERNAL_SECRET = "internal-media-secret-with-at-least-32-bytes"
READ_SCOPES = {"catalog.read", "library.read", "progress.read", MCP_ACCESS_SCOPE}


def test_remote_library_sync_extends_both_sync_read_timeouts() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"ok": True, "data": {"preview_id": "test-preview"}})

    async def run() -> None:
        timeout = httpx.Timeout(connect=2.0, read=15.0, write=15.0, pool=2.0)
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler), timeout=timeout
        ) as client:
            business_client = BusinessApiClient(
                base_url=f"http://127.0.0.1{INTERNAL_API_PREFIX}",
                service_secret=INTERNAL_SECRET,
                client=client,
            )
            sync = RemoteLibrarySync(business_client)
            token = SimpleNamespace(token="synthetic-token")
            await sync.create_plan(token, request_key="preview-key")
            await sync.apply_plan(
                token, preview_id="test-preview", plan_digest="test-digest", request_key="apply-key"
            )
            await RemoteMediaReads(business_client).library_stats(token)

    asyncio.run(run())
    preview, apply, stats = requests
    assert preview.url.path.endswith("/library/sync/plan")
    assert preview.extensions["timeout"] == {
        "connect": 2.0,
        "read": 120.0,
        "write": 15.0,
        "pool": 2.0,
    }
    assert apply.url.path.endswith("/library/sync/apply")
    assert apply.extensions["timeout"] == preview.extensions["timeout"]
    assert stats.url.path.endswith("/library/stats")
    assert stats.extensions["timeout"] == {"connect": 2.0, "read": 15.0, "write": 15.0, "pool": 2.0}


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _caller_token(
    principal_id: str,
    *,
    tenant_id: str,
    audience: str,
    scopes: set[str] | None = None,
) -> str:
    return mint_internal_token(
        secret=INTERNAL_SECRET,
        audience=audience,
        principal_id=principal_id,
        principal_kind="internal_user",
        tenant_id=tenant_id,
        authorization_subject_ref=principal_id,
        delegation_ref=None,
        run_id="media-mcp-test",
        scopes=scopes or READ_SCOPES,
        ttl_seconds=60,
    )


def _service_token(principal_id: str = MEDIA_MCP_SERVICE_ID) -> str:
    return mint_internal_token(
        secret=INTERNAL_SECRET,
        audience=internal_api_audience(),
        principal_id=principal_id,
        principal_kind="internal_user",
        tenant_id="otakuneko",
        authorization_subject_ref=principal_id,
        delegation_ref=None,
        run_id="media-mcp-test",
        scopes={"internal.business.read"},
        ttl_seconds=60,
    )


def _config(tmp_path: Path, port: int) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=tmp_path / "internal-api.sqlite3",
        postgres_dsn=None,
        local_setup_secret="internal-api-setup-secret",
        trusted_issuers=frozenset({ISSUER}),
        allow_remote_registration=True,
        bangumi_enabled=False,
        http_cursor_secret="internal-api-http-cursor-secret-with-32-bytes",
        http_host="127.0.0.1",
        http_port=port,
        mcp_internal_url=f"http://127.0.0.1:{_free_port()}/mcp",
        mcp_internal_secret=INTERNAL_SECRET,
    )


def test_internal_api_serves_owner_data_and_rejects_foreign_callers(
    tmp_path: Path, fake_identity_verifier
) -> None:
    async def exercise() -> None:
        port = _free_port()
        config = _config(tmp_path, port)
        services = build_services(config, identity_verifier=fake_identity_verifier)
        identity = services.identity
        owner = identity.initialize_local_owner(
            "internal-api-setup-secret", display_name="Internal Owner"
        )
        owner_context = identity.context_from_session(identity.issue_local_session())
        media = await LibraryService(services.repositories).create_local_media(
            owner_context,
            title="Internal API Private Title",
            media_type="book",
            entity_kind="edition",
            request_key="internal-api-media-1",
        )
        item = await LibraryService(services.repositories).add_item(
            owner_context,
            media.media_id,
            status="in_progress",
            expected_revision=0,
            request_key="internal-api-item-1",
        )
        fake_identity_verifier.add(
            "other-external-token",
            VerifiedExternalIdentity(
                issuer=ISSUER, stable_subject="other-internal-subject", auth_method="oidc"
            ),
        )
        other = identity.register_external_user(
            "other-external-token",
            tenant_id=owner.tenant_id,
            display_name="Other Internal User",
        )

        app = create_app(config=config, services=services)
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
        client = BusinessApiClient.from_backend_config(config)
        reads = RemoteMediaReads(client)
        audience = config.mcp_internal_url or ""
        owner_token = SimpleNamespace(
            token=_caller_token(owner.user_id, tenant_id=owner.tenant_id, audience=audience)
        )
        other_token = SimpleNamespace(
            token=_caller_token(other.user_id, tenant_id=other.tenant_id, audience=audience)
        )
        try:
            deadline = time.monotonic() + 10
            while not uvicorn.started and time.monotonic() < deadline:
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.02)
            assert uvicorn.started, "internal business API server failed to start"

            page = await reads.list_library(owner_token, limit=20)
            assert [row["library_item_id"] for row in page["items"]] == [item.library_item_id]
            assert page["items"][0]["media_title"] == "Internal API Private Title"

            detail = await reads.get_detail(owner_token, media.media_id)
            assert detail["media"]["media_id"] == media.media_id

            search = await reads.search(owner_token, "Internal API", limit=5)
            assert search["query"] == "Internal API"
            assert isinstance(search["items"], list)

            stats = await reads.library_stats(owner_token)
            assert stats["total"] == 1

            providers = await reads.providers_payload(owner_token)
            assert providers["items"], "the business source directory must not be empty"

            with pytest.raises(MediaReadError) as invalid_media_type:
                await reads.query_library(owner_token, media_types=["person"], limit=20)
            assert invalid_media_type.value.code == "invalid_arguments"

            other_page = await reads.list_library(other_token, limit=20)
            assert other_page["items"] == []
            with pytest.raises(MediaReadError):
                await reads.get_detail(other_token, media.media_id)

            async with httpx.AsyncClient(
                base_url=f"{internal_api_base_url(config)}/", timeout=5.0, trust_env=False
            ) as raw:
                foreign_service = await raw.get(
                    "library/stats",
                    headers={
                        "authorization": f"Bearer {owner_token.token}",
                        SERVICE_IDENTITY_HEADER: _service_token("some-other-service"),
                    },
                )
                assert foreign_service.status_code == 403

                local_search_rejects_federation = await raw.post(
                    "catalog/local-search",
                    headers={
                        "authorization": f"Bearer {owner_token.token}",
                        SERVICE_IDENTITY_HEADER: _service_token(),
                    },
                    json={"query": "Internal API", "policy": "offline_only"},
                )
                assert local_search_rejects_federation.status_code == 400
                assert (
                    local_search_rejects_federation.json()["error"]["code"] == "invalid_arguments"
                )

                invalid_media_type = await raw.post(
                    "library/query",
                    headers={
                        "authorization": f"Bearer {owner_token.token}",
                        SERVICE_IDENTITY_HEADER: _service_token(),
                    },
                    json={"media_types": ["person"], "limit": 20},
                )
                assert invalid_media_type.status_code == 400
                assert invalid_media_type.json()["error"]["code"] == "invalid_media_type"

                missing_service = await raw.get(
                    "library/stats",
                    headers={"authorization": f"Bearer {owner_token.token}"},
                )
                assert missing_service.status_code == 401

                forged_caller = await raw.get(
                    "library/stats",
                    headers={
                        "authorization": "Bearer not-a-valid-token",
                        SERVICE_IDENTITY_HEADER: _service_token(),
                    },
                )
                assert forged_caller.status_code == 401

                no_management = await raw.get(
                    "datasets",
                    headers={
                        "authorization": f"Bearer {owner_token.token}",
                        SERVICE_IDENTITY_HEADER: _service_token(),
                    },
                )
                assert no_management.status_code == 404
        finally:
            uvicorn.should_exit = True
            await server_task
            await client.aclose()
            await services.archive_datasets.aclose()

    asyncio.run(exercise())


def test_internal_api_is_reachable_behind_the_browser_host_guard(
    tmp_path: Path, fake_identity_verifier
) -> None:
    """The Media MCP sidecar dials the loopback bind, so its Host never matches PUBLIC_ORIGIN."""

    async def exercise() -> None:
        port = _free_port()
        config = replace(_config(tmp_path, port), public_origin="https://localhost:3000")
        services = build_services(config, identity_verifier=fake_identity_verifier)
        owner = services.identity.initialize_local_owner(
            "internal-api-setup-secret", display_name="Host Guard Owner"
        )
        app = create_app(config=config, services=services)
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
        client = BusinessApiClient.from_backend_config(config)
        reads = RemoteMediaReads(client)
        owner_token = SimpleNamespace(
            token=_caller_token(
                owner.user_id, tenant_id=owner.tenant_id, audience=config.mcp_internal_url or ""
            )
        )
        try:
            deadline = time.monotonic() + 10
            while not uvicorn.started and time.monotonic() < deadline:
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.02)
            assert uvicorn.started, "internal business API server failed to start"

            stats = await reads.library_stats(owner_token)
            assert stats["total"] == 0
            page = await reads.list_library(owner_token, limit=20)
            assert page["items"] == []
        finally:
            uvicorn.should_exit = True
            await server_task
            await client.aclose()
            await services.archive_datasets.aclose()

    asyncio.run(exercise())


def test_internal_api_is_absent_without_a_shared_media_mcp_secret(tmp_path: Path) -> None:
    port = _free_port()
    config = BackendConfig(
        database_backend="sqlite",
        sqlite_path=tmp_path / "no-internal.sqlite3",
        postgres_dsn=None,
        local_setup_secret="internal-api-setup-secret",
        trusted_issuers=frozenset({ISSUER}),
        allow_remote_registration=False,
        bangumi_enabled=False,
        http_cursor_secret="internal-api-http-cursor-secret-with-32-bytes",
        http_host="127.0.0.1",
        http_port=port,
    )
    app = create_app(config=config)
    paths = {getattr(route, "path", "") for route in app.routes}
    assert not any(path.startswith(INTERNAL_API_PREFIX) for path in paths)
