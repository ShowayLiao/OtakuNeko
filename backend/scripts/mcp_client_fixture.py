from __future__ import annotations

import argparse
import asyncio
import contextlib
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp.server.auth.provider import AccessToken, TokenVerifier
from starlette.applications import Starlette
from uvicorn import Config as UvicornConfig
from uvicorn import Server as UvicornServer

from otakuneko_backend.composition import build_services
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
from otakuneko_backend.mcp.internal_identity import (
    CompositeTokenVerifier,
    InternalHarnessTokenVerifier,
)
from otakuneko_backend.mcp.server import MCPHTTPSettings, create_mcp_app
from otakuneko_infrastructure.auth import VerifiedExternalIdentity

_ISSUER = "https://batch12-fixture.invalid"
_SUBJECT = "batch12-synthetic-user"


@dataclass(frozen=True, slots=True)
class MCPClientFixture:
    app: Starlette
    token: str = field(repr=False)
    resource_url: str
    principal_id: str
    tenant_id: str
    media_id: str


class _IdentityVerifier:
    def __init__(self, token: str) -> None:
        self._token = token

    def verify(self, credential: str) -> VerifiedExternalIdentity:
        if not secrets.compare_digest(credential, self._token):
            raise ValueError("unknown fixture credential")
        return VerifiedExternalIdentity(_ISSUER, _SUBJECT, "test")


class _TokenVerifier(TokenVerifier):
    def __init__(self, token: str, resource_url: str) -> None:
        self._token = token
        self._resource_url = resource_url
        self._expires_at = int(time.time()) + 3600

    async def verify_token(self, token: str) -> AccessToken | None:
        if not secrets.compare_digest(token, self._token) or time.time() >= self._expires_at:
            return None
        return AccessToken(
            token=token,
            client_id="batch12-fixture-client",
            scopes=[MCP_ACCESS_SCOPE],
            expires_at=self._expires_at,
            resource=self._resource_url,
            subject=_SUBJECT,
            claims={"iss": _ISSUER},
        )


async def build_fixture(
    database_path: Path, port: int, *, internal_secret: str | None = None
) -> MCPClientFixture:
    resource_url = f"http://127.0.0.1:{port}/mcp"
    token = secrets.token_urlsafe(32)
    services = build_services(
        BackendConfig(
            database_backend="sqlite",
            sqlite_path=database_path,
            postgres_dsn=None,
            local_setup_secret=None,
            trusted_issuers=frozenset({_ISSUER}),
            allow_remote_registration=True,
            bangumi_enabled=False,
        ),
        identity_verifier=_IdentityVerifier(token),
    )
    services.identity.register_external_user(
        token, tenant_id="batch12-synthetic-tenant", display_name="Batch12 Test User"
    )
    session = services.identity.issue_session_for_identity(token)
    context = services.identity.context_from_session(session)
    media = await services.library.create_local_media(
        context,
        title="Batch12 Synthetic Book",
        media_type="book",
        entity_kind="edition",
        request_key="batch12-synthetic-media",
    )
    await services.library.add_item(
        context,
        media.media_id,
        status="in_progress",
        expected_revision=0,
        request_key="batch12-synthetic-library-item",
    )
    settings = MCPHTTPSettings(_ISSUER, resource_url, port=port)
    token_verifier: TokenVerifier = _TokenVerifier(token, resource_url)
    if internal_secret is not None:
        token_verifier = CompositeTokenVerifier(
            [
                InternalHarnessTokenVerifier(secret=internal_secret, audience=resource_url),
                token_verifier,
            ]
        )
    return MCPClientFixture(
        app=create_mcp_app(services, settings, token_verifier),
        token=token,
        resource_url=resource_url,
        principal_id=context.principal_id,
        tenant_id=context.tenant_id,
        media_id=media.media_id,
    )


async def _serve(port: int) -> None:
    artifact_dir = Path(__file__).resolve().parents[1] / ".artifacts"
    artifact_dir.mkdir(exist_ok=True)
    with TemporaryDirectory(prefix="batch12-mcp-client-", dir=artifact_dir) as temp_dir:
        fixture = await build_fixture(Path(temp_dir) / "business.sqlite3", port)
        server = UvicornServer(
            UvicornConfig(fixture.app, host="127.0.0.1", port=port, access_log=False)
        )
        task = asyncio.create_task(server.serve())
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            if task.done():
                await task
            await asyncio.sleep(0.02)
        if not server.started:
            raise RuntimeError("Batch12 fixture did not start")
        print(f"MCP URL: {fixture.resource_url}", flush=True)
        print(f"Temporary test token: {fixture.token}", flush=True)
        print("Synthetic data only. Press Ctrl+C to stop; token expires in one hour.", flush=True)
        await task


def main() -> int:
    parser = argparse.ArgumentParser(description="Run a loopback-only Batch12 MCP client fixture")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    with contextlib.suppress(KeyboardInterrupt):
        asyncio.run(_serve(args.port))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
