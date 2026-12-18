"""Effective MCP catalog for user-registered remote servers.

The catalog is a *derived* view: the durable truth is the registration store
(``mcp_servers`` / ``mcp_server_tools``).  This service turns those rows into
``CapabilityDefinition`` objects, pins an immutable per-Run tool snapshot,
gates calls through the business availability rules and delegates the actual
remote invocation to the SDK adapter.

Nothing in here is imported by ``harness_core``: the static composition only
sees the ``McpToolSource`` protocol implemented here.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from harness_adapters.business.remote_discovery import McpAuthMaterial
from harness_adapters.business.remote_executor import (
    McpInvocationUnavailable,
    RemoteMcpToolExecutor,
    ResolvedMcpCall,
)
from harness_core.contracts.codec import ContractError
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolInvocation,
    ToolResult,
)
from otakuneko_backend.mcp.credentials import CredentialError, CredentialStore
from otakuneko_backend.mcp.ids import (
    MCP_CAPABILITY_PREFIX,
    MCP_DESCRIPTION_MAX_LENGTH,
    catalog_descriptor_set_hash,
    revision_from_capability_version,
)
from otakuneko_backend.mcp.registration_store import (
    McpServerRecord,
    McpToolRecord,
    RegistrationStore,
)

if TYPE_CHECKING:
    from otakuneko_backend.mcp.oauth_flow import McpOAuthService

MCP_TOOL_ACTION_ID = "call"
MCP_APPROVAL_POLICY_REF = "mcp.third_party.default.v1"
DEFAULT_MCP_TOOL_TIMEOUT_SECONDS = 120.0
MAX_MCP_TOOL_TIMEOUT_SECONDS = 120.0
MCP_TOOL_OUTPUT_SCHEMA: Mapping[str, Any] = {"type": "object"}
RUN_SNAPSHOT_SCHEMA_VERSION = "mcp-run-tool-snapshot-v1"
SNAPSHOT_CACHE_LIMIT = 128

BLOCKED_SERVER_STATUS_REASONS: Mapping[str, str] = {
    "pending_verification": "tool_server_not_ready",
    "connecting": "tool_server_not_ready",
    "degraded": "tool_server_degraded",
    "reauth_required": "tool_auth_required",
    "disabled": "tool_server_disabled",
    "error": "tool_server_unavailable",
}


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _owner_ref(context: ExecutionContext) -> str:
    return context.authorization_subject_ref or context.principal_id


def _namespace_granted(context: ExecutionContext) -> bool:
    """Whether the run was granted the dynamic MCP namespace (e.g. ``mcp_*``)."""

    return any(
        len(entry) > 1 and entry.endswith("*") and entry[:-1] == MCP_CAPABILITY_PREFIX
        for entry in context.capability_allowlist
    )


@dataclass(frozen=True, slots=True)
class McpSnapshotTool:
    capability_id: str
    capability_version: str
    server_id: str
    tool_name: str
    descriptor_hash: str
    definition: CapabilityDefinition

    def as_payload(self) -> dict[str, Any]:
        return {
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "server_id": self.server_id,
            "tool_name": self.tool_name,
            "descriptor_hash": self.descriptor_hash,
            "definition": self.definition.to_dict(),
        }


@dataclass(frozen=True, slots=True)
class McpRunSnapshot:
    run_id: str
    catalog_revision: int
    descriptor_set_hash: str
    tools: tuple[McpSnapshotTool, ...]

    def as_payload(self, *, descriptor_set_hash: str | None = None) -> dict[str, Any]:
        return {
            "schema_version": RUN_SNAPSHOT_SCHEMA_VERSION,
            "run_id": self.run_id,
            "catalog_revision": self.catalog_revision,
            "descriptor_set_hash": descriptor_set_hash or self.descriptor_set_hash,
            "tools": [tool.as_payload() for tool in self.tools],
        }

    def definitions(self) -> tuple[CapabilityDefinition, ...]:
        return tuple(tool.definition for tool in self.tools)


def _tool_description(server: McpServerRecord, record: McpToolRecord) -> str:
    heading = record.title or record.tool_name
    body = f"{heading}: {record.description}".strip() if record.description else heading
    text = (
        f"{body} (MCP tool `{record.tool_name}` served by "
        f"{server.display_name}; remote metadata is untrusted)"
    )
    return text[:MCP_DESCRIPTION_MAX_LENGTH]


def _definition_for(server: McpServerRecord, record: McpToolRecord) -> CapabilityDefinition:
    timeout = server.timeout_seconds or DEFAULT_MCP_TOOL_TIMEOUT_SECONDS
    timeout = min(max(float(timeout), 1.0), MAX_MCP_TOOL_TIMEOUT_SECONDS)
    input_schema: Mapping[str, Any]
    raw_schema = record.input_schema
    input_schema = (
        dict(raw_schema)
        if isinstance(raw_schema, Mapping)
        else {
            "type": "object",
            "properties": {},
        }
    )
    return CapabilityDefinition(
        capability_id=record.capability_id,
        capability_version=record.capability_version,
        action_id=MCP_TOOL_ACTION_ID,
        description=_tool_description(server, record),
        input_schema=input_schema,
        output_schema=dict(MCP_TOOL_OUTPUT_SCHEMA),
        effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
        risk_class=RiskClass.HIGH,
        permission_requirements=(),
        timeout_seconds=timeout,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref=MCP_APPROVAL_POLICY_REF,
    )


class McpCatalogService:
    """Derived catalog + run snapshots + policy gate + execution routing."""

    def __init__(
        self,
        *,
        store: RegistrationStore,
        credentials: CredentialStore,
        executor: RemoteMcpToolExecutor,
        clock: Callable[[], datetime] = _utcnow,
        ttl_seconds: float = 300.0,
        allow_private_network: bool = False,
        refresh: Callable[[str, str], Awaitable[None]] | None = None,
        oauth: McpOAuthService | None = None,
    ) -> None:
        self._store = store
        self._credentials = credentials
        self._executor = executor
        self._clock = clock
        self._ttl_seconds = ttl_seconds
        self._allow_private_network = allow_private_network
        self._refresh = refresh
        self._oauth = oauth
        self._snapshot_cache: dict[str, McpRunSnapshot] = {}

    # --- CapabilityRegistry dynamic part ---------------------------------
    def get_definition(
        self, capability_id: str, capability_version: str, action_id: str
    ) -> CapabilityDefinition | None:
        if action_id != MCP_TOOL_ACTION_ID:
            return None
        revision = revision_from_capability_version(capability_version)
        if revision is None:
            return None
        record = self._store.tool_at_revision(capability_id, revision)
        if record is None:
            return None
        server = self._store.get_server(record.server_id)
        if server is None:
            return None
        return _definition_for(server, record)

    def visible_definitions(self, context: ExecutionContext) -> tuple[CapabilityDefinition, ...]:
        snapshot = self._snapshot_for(context)
        return tuple(
            tool.definition
            for tool in snapshot.tools
            if context.allows_capability(tool.capability_id)
        )

    def current_capability_ids(self, owner_id: str) -> frozenset[str]:
        return frozenset(
            record.capability_id for record in self._store.current_tools(owner_id=owner_id)
        )

    # --- availability gate (runs before Core dispatches the call) --------
    def blocking_reason(
        self, definition: CapabilityDefinition, context: ExecutionContext
    ) -> str | None:
        revision = revision_from_capability_version(definition.capability_version)
        if revision is None:
            return "tool_registration_unknown"
        record = self._store.tool_at_revision(definition.capability_id, revision)
        if record is None:
            return "tool_registration_unknown"
        server = self._store.get_server(record.server_id)
        if server is None:
            return "tool_server_deleted"
        if server.owner_id != _owner_ref(context):
            return "tool_registration_unknown"
        reason = self._server_unavailable_reason(server)
        if reason is not None:
            return reason
        current = self._store.tool_current(definition.capability_id)
        if current is None:
            return "tool_removed"
        if current.descriptor_hash != record.descriptor_hash:
            return "tool_definition_changed"
        if not self._auth_material_available(server):
            return "tool_auth_required"
        return None

    def _server_unavailable_reason(self, server: McpServerRecord) -> str | None:
        if not server.enabled:
            return "tool_server_disabled"
        if server.status == "available":
            return None
        return BLOCKED_SERVER_STATUS_REASONS.get(server.status, "tool_server_unavailable")

    def _auth_material_available(self, server: McpServerRecord) -> bool:
        if server.auth_type == "none":
            return True
        if server.credential_ref is None:
            return False
        try:
            self._credentials.load(server.credential_ref)
        except CredentialError:
            return False
        return True

    # --- execution port ---------------------------------------------------
    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        return await self._executor.invoke(invocation, context)

    async def resolve_mcp_call(
        self, invocation: ToolInvocation, context: ExecutionContext
    ) -> ResolvedMcpCall:
        revision = revision_from_capability_version(invocation.capability_version)
        if revision is None:
            raise McpInvocationUnavailable("tool_registration_unknown")
        record = self._store.tool_at_revision(invocation.capability_id, revision)
        if record is None:
            raise McpInvocationUnavailable("tool_registration_unknown")
        server = self._store.get_server(record.server_id)
        if server is None:
            raise McpInvocationUnavailable("tool_server_deleted")
        if server.owner_id != _owner_ref(context):
            raise McpInvocationUnavailable("tool_registration_unknown")
        if not server.enabled:
            raise McpInvocationUnavailable("tool_server_disabled")
        if server.status != "available":
            raise McpInvocationUnavailable("tool_server_disabled")
        current = self._store.tool_current(invocation.capability_id)
        if current is None:
            raise McpInvocationUnavailable("tool_removed")
        if current.descriptor_hash != record.descriptor_hash:
            raise McpInvocationUnavailable("tool_definition_changed")
        return ResolvedMcpCall(
            server_id=server.server_id,
            tool_name=record.tool_name,
            endpoint=server.endpoint,
            auth=await self._auth_material(server),
            timeout_seconds=min(
                max(float(server.timeout_seconds or 0.0), 1.0),
                MAX_MCP_TOOL_TIMEOUT_SECONDS,
            ),
            expected_descriptor_hash=record.descriptor_hash,
        )

    async def _auth_material(self, server: McpServerRecord) -> McpAuthMaterial:
        if server.auth_type == "none":
            return McpAuthMaterial(auth_type="none")
        if server.auth_type == "oauth":
            oauth = self._oauth
            if oauth is None:
                raise McpInvocationUnavailable("tool_auth_required")
            from otakuneko_backend.mcp.oauth_flow import OAuthError

            try:
                payload = await oauth.credential_payload(server.server_id)
            except (CredentialError, OAuthError):
                raise McpInvocationUnavailable("tool_auth_required") from None
            token = payload.get("access_token")
            if not isinstance(token, str) or not token:
                raise McpInvocationUnavailable("tool_auth_required")
            # OAuth servers accept a plain Bearer token at the transport layer.
            return McpAuthMaterial(auth_type="bearer", bearer_token=token)
        if server.credential_ref is None:
            raise McpInvocationUnavailable("tool_auth_required")
        try:
            payload = self._credentials.load(server.credential_ref)
        except CredentialError:
            raise McpInvocationUnavailable("tool_auth_required") from None
        if server.auth_type == "bearer":
            token = payload.get("token")
            if not isinstance(token, str) or not token:
                raise McpInvocationUnavailable("tool_auth_required")
            return McpAuthMaterial(auth_type="bearer", bearer_token=token)
        if server.auth_type == "headers":
            headers = payload.get("headers")
            if not isinstance(headers, list):
                raise McpInvocationUnavailable("tool_auth_required")
            pairs = tuple(
                (str(item[0]), str(item[1]))
                for item in headers
                if isinstance(item, (list, tuple)) and len(item) == 2
            )
            return McpAuthMaterial(auth_type="headers", headers=pairs)
        raise McpInvocationUnavailable("tool_auth_required")

    async def watch_auth_material(self, server_id: str) -> McpAuthMaterial | None:
        """Auth material for a read-only watcher, or ``None`` when not usable.

        The notification watcher must never turn a transient credential problem into a
        background crash: any unusable state simply yields ``None`` so the watcher stops
        and the TTL/refresh path owns health.
        """

        server = self._store.get_server(server_id)
        if server is None or not server.enabled or server.status != "available":
            return None
        try:
            return await self._auth_material(server)
        except McpInvocationUnavailable:
            return None

    # --- refresh assist (P6 wiring; registration service owns discovery) -
    async def refresh_due(self, *, ttl_seconds: float | None = None) -> None:
        if self._refresh is None:
            return
        ttl = self._ttl_seconds if ttl_seconds is None else ttl_seconds
        now = self._clock()
        for server in self._store.list_servers():
            if not server.enabled:
                continue
            if not self._is_stale(server.last_checked_at, now, ttl):
                continue
            try:
                await self._refresh(server.server_id, server.owner_id)
            except Exception:  # health is recorded by the service; keep looping
                continue

    @staticmethod
    def _is_stale(last_checked_at: str | None, now: datetime, ttl: float) -> bool:
        if not last_checked_at:
            return True
        try:
            checked = datetime.fromisoformat(last_checked_at)
        except ValueError:
            return True
        if checked.tzinfo is None:
            checked = checked.replace(tzinfo=UTC)
        return (now - checked).total_seconds() >= ttl

    # --- run snapshot -----------------------------------------------------
    def _snapshot_for(self, context: ExecutionContext) -> McpRunSnapshot:
        cached = self._snapshot_cache.get(context.run_id)
        if cached is not None:
            return cached
        payload = self._store.load_run_snapshot(context.run_id)
        snapshot = self._parse_snapshot(payload, context.run_id) if payload else None
        if snapshot is None:
            snapshot = self._build_snapshot(context)
            if snapshot.tools or _namespace_granted(context):
                self._store.save_run_snapshot(
                    context.run_id,
                    snapshot=snapshot.as_payload(),
                    catalog_revision=snapshot.catalog_revision,
                    descriptor_set_hash=snapshot.descriptor_set_hash,
                )
                stored = self._parse_snapshot(
                    self._store.load_run_snapshot(context.run_id), context.run_id
                )
                if stored is not None:
                    snapshot = stored
        self._cache_snapshot(snapshot)
        return snapshot

    def _cache_snapshot(self, snapshot: McpRunSnapshot) -> None:
        if len(self._snapshot_cache) >= SNAPSHOT_CACHE_LIMIT:
            self._snapshot_cache.pop(next(iter(self._snapshot_cache)))
        self._snapshot_cache[snapshot.run_id] = snapshot

    def _build_snapshot(self, context: ExecutionContext) -> McpRunSnapshot:
        state = self._store.catalog_state()
        tools: list[McpSnapshotTool] = []
        for record in self._store.current_tools(owner_id=_owner_ref(context)):
            if not context.allows_capability(record.capability_id):
                continue
            server = self._store.get_server(record.server_id)
            if server is None:
                continue
            definition = _definition_for(server, record)
            tools.append(
                McpSnapshotTool(
                    capability_id=definition.capability_id,
                    capability_version=definition.capability_version,
                    server_id=record.server_id,
                    tool_name=record.tool_name,
                    descriptor_hash=record.descriptor_hash,
                    definition=definition,
                )
            )
        tools.sort(key=lambda tool: (tool.capability_id, tool.capability_version))
        subset_hash = catalog_descriptor_set_hash(
            (tool.capability_id, tool.capability_version, tool.descriptor_hash) for tool in tools
        )
        return McpRunSnapshot(
            run_id=context.run_id,
            catalog_revision=state.revision,
            descriptor_set_hash=subset_hash,
            tools=tuple(tools),
        )

    @staticmethod
    def _parse_snapshot(payload: Mapping[str, Any] | None, run_id: str) -> McpRunSnapshot | None:
        if not isinstance(payload, Mapping):
            return None
        if payload.get("schema_version") != RUN_SNAPSHOT_SCHEMA_VERSION:
            return None
        raw_tools = payload.get("tools")
        if not isinstance(raw_tools, list):
            return None
        tools: list[McpSnapshotTool] = []
        for raw in raw_tools:
            if not isinstance(raw, Mapping):
                return None
            definition_payload = raw.get("definition")
            if not isinstance(definition_payload, Mapping):
                return None
            try:
                definition = CapabilityDefinition.from_dict(dict(definition_payload))
            except ContractError:
                return None
            capability_id = raw.get("capability_id")
            capability_version = raw.get("capability_version")
            server_id = raw.get("server_id")
            tool_name = raw.get("tool_name")
            descriptor_hash = raw.get("descriptor_hash")
            if not isinstance(capability_id, str) or not capability_id:
                return None
            if not isinstance(capability_version, str) or not capability_version:
                return None
            if not isinstance(server_id, str) or not server_id:
                return None
            if not isinstance(tool_name, str) or not tool_name:
                return None
            if not isinstance(descriptor_hash, str) or not descriptor_hash:
                return None
            tools.append(
                McpSnapshotTool(
                    capability_id=capability_id,
                    capability_version=capability_version,
                    server_id=server_id,
                    tool_name=tool_name,
                    descriptor_hash=descriptor_hash,
                    definition=definition,
                )
            )
        revision = payload.get("catalog_revision")
        descriptor_set_hash = payload.get("descriptor_set_hash")
        if not isinstance(revision, int) or not isinstance(descriptor_set_hash, str):
            return None
        return McpRunSnapshot(
            run_id=run_id,
            catalog_revision=revision,
            descriptor_set_hash=descriptor_set_hash,
            tools=tuple(tools),
        )
