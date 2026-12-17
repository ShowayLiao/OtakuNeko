"""P6.2: the public HTTP API and the Media MCP surface share one business truth.

The Media MCP no longer has its own services; it reads the same deployment through
the internal business API. These checks pin that the two consumers agree on data
sources, source availability and library/search results for the same principal.
"""

from __future__ import annotations

import asyncio
import socket
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.http_api import SESSION_COOKIE_NAME, create_app
from otakuneko_backend.mcp.business_client import (
    MEDIA_MCP_SERVICE_ID,
    BusinessApiClient,
    RemoteMediaReads,
)
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
from otakuneko_backend.mcp.internal_identity import mint_internal_token
from otakuneko_backend.provider_directory import _AVAILABILITY_LABELS
from otakuneko_services.library import LibraryService

ISSUER = "https://identity.example.test"
INTERNAL_SECRET = "internal-media-secret-with-at-least-32-bytes"
READ_SCOPES = {"catalog.read", "library.read", "progress.read", MCP_ACCESS_SCOPE}


def _free_port() -> int:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return int(listener.getsockname()[1])


def _config(tmp_path: Path, port: int) -> BackendConfig:
    return BackendConfig(
        database_backend="sqlite",
        sqlite_path=tmp_path / "consistency.sqlite3",
        postgres_dsn=None,
        local_setup_secret="consistency-setup-secret",
        trusted_issuers=frozenset({ISSUER}),
        allow_remote_registration=False,
        bangumi_enabled=True,
        http_cursor_secret="consistency-http-cursor-secret-32-bytes",
        http_host="127.0.0.1",
        http_port=port,
        mcp_internal_url=f"http://127.0.0.1:{_free_port()}/mcp",
        mcp_internal_secret=INTERNAL_SECRET,
    )


def _caller_token(principal_id: str, *, tenant_id: str, audience: str) -> str:
    return mint_internal_token(
        secret=INTERNAL_SECRET,
        audience=audience,
        principal_id=principal_id,
        principal_kind="internal_user",
        tenant_id=tenant_id,
        authorization_subject_ref=principal_id,
        delegation_ref=None,
        run_id="consistency-test",
        scopes=READ_SCOPES,
        ttl_seconds=60,
    )


def _service_token() -> str:
    from otakuneko_backend.internal_api import internal_api_audience

    return mint_internal_token(
        secret=INTERNAL_SECRET,
        audience=internal_api_audience(),
        principal_id=MEDIA_MCP_SERVICE_ID,
        principal_kind="internal_user",
        tenant_id="otakuneko",
        authorization_subject_ref=MEDIA_MCP_SERVICE_ID,
        delegation_ref=None,
        run_id="consistency-test",
        scopes={"internal.business.read"},
        ttl_seconds=60,
    )


def test_http_and_media_mcp_agree_on_sources_and_library(
    tmp_path: Path, fake_identity_verifier
) -> None:
    async def exercise() -> None:
        port = _free_port()
        config = _config(tmp_path, port)
        services = build_services(config, identity_verifier=fake_identity_verifier)
        identity = services.identity
        owner = identity.initialize_local_owner(
            "consistency-setup-secret", display_name="Consistency Owner"
        )
        owner_context = identity.context_from_session(identity.issue_local_session())
        session_token = identity.issue_local_session()
        media = await LibraryService(services.repositories).create_local_media(
            owner_context,
            title="Consistency Title",
            media_type="book",
            entity_kind="edition",
            request_key="consistency-media-1",
        )
        item = await LibraryService(services.repositories).add_item(
            owner_context,
            media.media_id,
            status="in_progress",
            expected_revision=0,
            request_key="consistency-item-1",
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
        caller = SimpleNamespace(
            token=_caller_token(
                owner.user_id,
                tenant_id=owner.tenant_id,
                audience=config.mcp_internal_url or "",
            )
        )
        try:
            deadline = time.monotonic() + 10
            while not uvicorn.started and time.monotonic() < deadline:
                if server_task.done():
                    await server_task
                await asyncio.sleep(0.02)
            assert uvicorn.started, "business server failed to start"

            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                cookies={SESSION_COOKIE_NAME: session_token},
                timeout=10.0,
                trust_env=False,
            ) as public:
                provider_response = await public.get("/api/v2/catalog/providers")
                assert provider_response.status_code == 200
                public_views = provider_response.json()["items"]
                mcp_payload = await reads.providers_payload(caller)
                mcp_items = mcp_payload["items"]

                assert [view["id"] for view in public_views] == [item["id"] for item in mcp_items]
                assert public_views, "the deployment must expose at least one source"
                for view, mcp_item in zip(public_views, mcp_items, strict=True):
                    assert mcp_item["title"] == view["name"]
                    assert mcp_item["status"] == ("enabled" if view["enabled"] else "disabled")
                    assert mcp_item["href"] == view["detail_path"]
                    assert mcp_item["description"] == view["summary"]
                    details = {detail["label"]: detail["value"] for detail in mcp_item["details"]}
                    assert details["状态"] == _AVAILABILITY_LABELS.get(
                        view["availability"], view["availability"]
                    )

                public_search = await public.get(
                    "/api/v2/catalog/local-search",
                    params={
                        "query": "Consistency Title",
                    },
                )
                assert public_search.status_code == 200
                mcp_search = await reads.search(
                    caller,
                    "Consistency Title",
                )
                public_ids = [
                    row["media_id"] for row in public_search.json()["items"] if "media_id" in row
                ]
                mcp_ids = [
                    row["media_id"] for row in mcp_search["items"] if row.get("kind") == "media"
                ]
                # The HTTP local search is owner-scoped and also returns the caller's
                # private entries; the Media MCP catalog search keeps the pre-existing
                # public-only contract, and private media is reached through
                # library_list (asserted below).
                assert public_ids
                assert mcp_ids == []
                assert mcp_search["policy"] == "local_only"
                assert mcp_search["queried_sources"] == []
                assert public_search.json()["queried_sources"] == []

                public_library = await public.get("/api/v2/library/items")
                assert public_library.status_code == 200
                mcp_library = await reads.list_library(caller, limit=20)
                assert [row["library_item_id"] for row in public_library.json()["items"]] == [
                    row["library_item_id"] for row in mcp_library["items"]
                ]
                assert [row["library_item_id"] for row in mcp_library["items"]] == [
                    item.library_item_id
                ]

                public_detail = await public.get(f"/api/v2/catalog/media/{item.media_id}")
                assert public_detail.status_code == 200
                mcp_detail = await reads.get_detail(caller, item.media_id)
                assert mcp_detail["media"]["media_id"] == item.media_id
                assert mcp_detail["media"]["media_id"] == public_detail.json()["media"]["media_id"]
                assert mcp_detail["media"]["title"] == public_detail.json()["media"]["title"]
        finally:
            uvicorn.should_exit = True
            await server_task
            await client.aclose()
            await services.archive_datasets.aclose()

    asyncio.run(exercise())
