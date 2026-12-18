"""Composition helpers for the dynamic user-registered MCP runtime.

The registration service, the encrypted credential store, the catalog and the remote call
adapter depend on ``harness_adapters``/``harness_core``, so this module is imported lazily
by the HTTP composition root. A deployment without the harness packages keeps the legacy
read-only MCP directory and never advertises registration routes.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from harness_adapters.business.remote_discovery import discover_server_tools
from harness_adapters.business.remote_executor import RemoteMcpToolExecutor
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import ToolInvocation
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.mcp.catalog_service import McpCatalogService
from otakuneko_backend.mcp.credentials import CredentialCipher, CredentialStore
from otakuneko_backend.mcp.notifications import McpNotificationManager, McpWatchTarget
from otakuneko_backend.mcp.oauth_flow import McpOAuthService
from otakuneko_backend.mcp.oauth_store import OAUTH_REDIRECT_PATH, OAuthStore
from otakuneko_backend.mcp.registration_service import McpRegistrationService
from otakuneko_backend.mcp.registration_store import RegistrationStore

DEFAULT_MCP_DISCOVERY_TTL_SECONDS = 300.0


def default_public_origin(config: BackendConfig) -> str:
    """Fallback origin used for OAuth redirects when ``public_origin`` is unset."""

    scheme = "https" if config.http_tls_certfile is not None else "http"
    host = config.http_host
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    return f"{scheme}://{host}:{config.http_port}"


class _LazyCatalogResolver:
    """Break the catalog <-> executor construction cycle.

    :class:`RemoteMcpToolExecutor` needs the resolver owned by
    :class:`McpCatalogService`, while the catalog needs the executor for dispatch. The
    catalog only calls the executor after construction, so a bound forwarder is enough.
    """

    def __init__(self) -> None:
        self._catalog: McpCatalogService | None = None

    def bind(self, catalog: McpCatalogService) -> None:
        self._catalog = catalog

    async def resolve_mcp_call(self, invocation: ToolInvocation, context: ExecutionContext) -> Any:
        if self._catalog is None:  # pragma: no cover - construction invariant
            raise RuntimeError("MCP catalog resolver is not bound")
        return await self._catalog.resolve_mcp_call(invocation, context)


MAX_MCP_WATCH_TIMEOUT_SECONDS = 120.0


@dataclass(frozen=True, slots=True)
class McpRuntime:
    """Owned services for user-registered MCP servers."""

    store: RegistrationStore
    credentials: CredentialStore
    registration: McpRegistrationService
    catalog: McpCatalogService
    oauth: McpOAuthService
    notifications: McpNotificationManager
    public_origin: str
    ttl_seconds: float = DEFAULT_MCP_DISCOVERY_TTL_SECONDS

    async def sync_watchers(self) -> None:
        """Keep notification watchers exactly on the currently usable servers."""

        server_ids = [
            server.server_id
            for server in self.store.list_servers()
            if server.enabled and server.status == "available"
        ]
        await self.notifications.sync(server_ids)


def build_mcp_runtime(
    *,
    config: BackendConfig,
    database: Any,
    allow_private_network: bool = False,
    ttl_seconds: float = DEFAULT_MCP_DISCOVERY_TTL_SECONDS,
) -> McpRuntime:
    """Build the dynamic MCP runtime over the application database.

    Raises :class:`~otakuneko_backend.mcp.credentials.CredentialError` when the credential
    key is missing but required or corrupt: the API must fail loudly instead of silently
    falling back to plaintext storage.
    """

    cipher = CredentialCipher.load(config)
    credentials = CredentialStore(database, cipher)
    store = RegistrationStore(database, credentials=credentials)
    origin = config.public_origin or default_public_origin(config)
    oauth_store = OAuthStore(database, credentials=credentials)
    oauth = McpOAuthService(
        store=oauth_store,
        credentials=credentials,
        redirect_uri=f"{origin.rstrip('/')}{OAUTH_REDIRECT_PATH}",
        allow_private_network=allow_private_network,
    )
    registration = McpRegistrationService(
        store=store,
        credentials=credentials,
        discover=discover_server_tools,
        allow_private_network=allow_private_network,
        oauth=oauth,
    )
    resolver = _LazyCatalogResolver()
    executor = RemoteMcpToolExecutor(resolver)

    async def _refresh(server_id: str, owner_id: str) -> None:
        await registration.refresh_server(owner_id=owner_id, server_id=server_id)

    catalog = McpCatalogService(
        store=store,
        credentials=credentials,
        executor=executor,
        ttl_seconds=ttl_seconds,
        allow_private_network=allow_private_network,
        refresh=_refresh,
        oauth=oauth,
    )
    resolver.bind(catalog)

    async def _watch_target(server_id: str) -> McpWatchTarget | None:
        server = store.get_server(server_id)
        if server is None or not server.enabled or server.status != "available":
            return None
        auth = await catalog.watch_auth_material(server_id)
        if auth is None:
            return None
        return McpWatchTarget(
            server_id=server.server_id,
            endpoint=server.endpoint,
            auth=auth,
            timeout_seconds=min(
                max(float(server.timeout_seconds or 0.0), 1.0),
                MAX_MCP_WATCH_TIMEOUT_SECONDS,
            ),
            allow_private_network=allow_private_network,
        )

    async def _tools_changed(server_id: str) -> None:
        server = store.get_server(server_id)
        if server is None or not server.enabled:
            return
        await registration.refresh_server(owner_id=server.owner_id, server_id=server_id)

    notifications = McpNotificationManager(
        watch_target=_watch_target,
        on_tools_changed=_tools_changed,
    )
    return McpRuntime(
        store=store,
        credentials=credentials,
        registration=registration,
        catalog=catalog,
        oauth=oauth,
        notifications=notifications,
        public_origin=origin,
        ttl_seconds=ttl_seconds,
    )


__all__ = [
    "DEFAULT_MCP_DISCOVERY_TTL_SECONDS",
    "MAX_MCP_WATCH_TIMEOUT_SECONDS",
    "McpRuntime",
    "build_mcp_runtime",
    "default_public_origin",
]
