"""MCP server registration: probe a remote server, persist its tool catalogue safely.

The service is the single write path for user-registered MCP servers. It owns endpoint
and custom-header policy checks, credential handling (delegated to
:class:`~otakuneko_backend.mcp.credentials.CredentialStore`), discovery orchestration and
owner isolation. Discovery itself is injected so tests and the P2/P3 integration can use
a fake without opening a network connection.

Secrets never leave this module: error messages are fixed, redacted strings and the
public DTOs only contain tool metadata.
"""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal

from harness_adapters.business.remote_discovery import (
    DiscoveredTool,
    DiscoveryError,
    DiscoveryResult,
    McpAuthMaterial,
    discover_server_tools,
)
from harness_adapters.business.transport import (
    MAX_BEARER_TOKEN_LENGTH,
    McpEndpointError,
    validate_custom_headers,
    validate_endpoint_url,
)
from otakuneko_backend.mcp.credentials import CredentialError, CredentialStore
from otakuneko_backend.mcp.ids import capability_version_for_revision, mcp_capability_id
from otakuneko_backend.mcp.registration_store import (
    AUTH_TYPES,
    TRANSPORTS,
    McpServerRecord,
    McpToolRecord,
    RegistrationStore,
    ServerConfigFingerprint,
    StaleConfigRevisionError,
)
from otakuneko_services.contracts import as_iso, utc_now

if TYPE_CHECKING:
    from otakuneko_backend.mcp.oauth_flow import McpOAuthService, OAuthAuthorizationStart

MCP_USER_SERVER_TRANSPORT = "streamable_http"
MCP_SERVER_ID_PREFIX = "mcp-"
MCP_SERVER_ID_LENGTH = 16
MCP_PROBE_SERVER_ID_PREFIX = "probe-"
MCP_DISPLAY_NAME_MAX_LENGTH = 120
MCP_TIMEOUT_MAX_SECONDS = 120.0
MCP_INITIAL_CAPABILITY_REVISION = 1

_DEFAULT_MESSAGES: Mapping[str, str] = {
    "invalid_request": "MCP registration request is invalid",
    "invalid_endpoint": "MCP endpoint is invalid",
    "endpoint_not_allowed": "MCP endpoint is not allowed by the outbound policy",
    "invalid_headers": "MCP custom headers are invalid",
    "invalid_credential": "MCP credential is invalid",
    "authentication_required": "MCP authentication is required but not supported in this phase",
    "network_error": "MCP server could not be reached",
    "timeout": "MCP discovery timed out",
    "protocol_error": "MCP server returned an invalid protocol response",
    "schema_invalid": "MCP server returned an invalid tool schema",
    "too_many_tools": "MCP server exposes too many tools",
    "response_too_large": "MCP server response exceeds the bounded budget",
    "not_found": "MCP server was not found",
    "stale_config_revision": "MCP server configuration changed since it was read",
    "credential_unavailable": "MCP credential is not available",
    "internal_error": "MCP discovery failed unexpectedly",
}
_DEGRADED_CODES = frozenset({"network_error", "timeout", "internal_error", "protocol_error"})
_REAUTH_CODES = frozenset({"authentication_required"})
_CONFIG_ERROR_CODES = frozenset(
    {
        "invalid_endpoint",
        "endpoint_not_allowed",
        "invalid_headers",
        "invalid_credential",
        "schema_invalid",
        "too_many_tools",
        "response_too_large",
    }
)


class McpRegistrationError(RuntimeError):
    """A stable, secret-free registration failure surfaced to the HTTP layer."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        self.message = message if message is not None else _DEFAULT_MESSAGES.get(code, "MCP error")
        super().__init__(self.message)


class _UnsetType:
    """Sentinel distinguishing an absent PATCH credential from an explicit ``null``."""

    __slots__ = ()

    def __repr__(self) -> str:  # pragma: no cover - debugging aid only
        return "UNSET"


UNSET = _UnsetType()


@dataclass(frozen=True, slots=True)
class McpToolView:
    """Public tool metadata; never contains credentials."""

    tool_name: str
    capability_id: str
    capability_version: str
    title: str | None
    description: str
    input_schema: Mapping[str, Any]
    read_only_hint: bool | None

    @classmethod
    def from_record(cls, record: McpToolRecord) -> McpToolView:
        return cls(
            tool_name=record.tool_name,
            capability_id=record.capability_id,
            capability_version=record.capability_version,
            title=record.title,
            description=record.description,
            input_schema=record.input_schema,
            read_only_hint=record.read_only_hint,
        )


@dataclass(frozen=True, slots=True)
class McpServerView:
    """A registered server plus its current tool metadata."""

    server: McpServerRecord
    tools: tuple[McpToolView, ...]
    auth_configured: bool


@dataclass(frozen=True, slots=True)
class McpServerCandidate:
    """Validated-in-shape API input for a probe or a new registration."""

    display_name: str
    endpoint: str
    transport: str = MCP_USER_SERVER_TRANSPORT
    auth_type: Literal["none", "bearer", "headers", "oauth"] = "none"
    credential: Mapping[str, Any] | None = field(default=None, repr=False)
    headers: Mapping[str, str] = field(default_factory=dict, repr=False)
    timeout_seconds: float = 10.0
    enabled: bool = True


@dataclass(frozen=True, slots=True)
class McpProbeResult:
    """The result of a side-effect-free discovery, never persisted."""

    server_name: str | None
    server_version: str | None
    protocol_version: str | None
    tools: tuple[McpToolView, ...]


@dataclass(frozen=True, slots=True)
class McpServerPatch:
    """PATCH fields; ``credential`` is tri-state (UNSET keep, None clear, mapping replace)."""

    display_name: str | None = None
    endpoint: str | None = None
    auth_type: str | None = None
    credential: object = field(default=UNSET, repr=False)
    headers: Mapping[str, str] | None = field(default=None, repr=False)
    timeout_seconds: float | None = None
    enabled: bool | None = None
    expected_config_revision: int | None = None

    @property
    def touches_credentials(self) -> bool:
        return self.credential is not UNSET or self.headers is not None


@dataclass(frozen=True, slots=True)
class _PreparedCandidate:
    display_name: str
    endpoint: str
    auth_type: str
    material: McpAuthMaterial
    credential_payload: Mapping[str, Any] | None
    header_names: tuple[str, ...]
    auth_status: str
    timeout_seconds: float
    enabled: bool


@dataclass(frozen=True, slots=True)
class _AuthUpdate:
    auth_type: str
    material: McpAuthMaterial
    credential_action: Literal["keep", "replace", "clear"]
    credential_payload: Mapping[str, Any] | None
    header_names: tuple[str, ...]
    auth_status: str


DiscoverCallable = Callable[..., Awaitable[DiscoveryResult]]


def _invalid(code: str) -> McpRegistrationError:
    return McpRegistrationError(code)


def _validate_text(value: Any, *, maximum: int, code: str = "invalid_request") -> str:
    if not isinstance(value, str):
        raise _invalid(code)
    normalized = value.strip()
    if not 1 <= len(normalized) <= maximum:
        raise _invalid(code)
    return normalized


def _validate_timeout(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _invalid("invalid_request")
    timeout = float(value)
    if not 0 < timeout <= MCP_TIMEOUT_MAX_SECONDS:
        raise _invalid("invalid_request")
    return timeout


def _bearer_token(payload: Mapping[str, Any]) -> str:
    if payload.get("kind") != "bearer":
        raise _invalid("invalid_credential")
    token = payload.get("token")
    if not isinstance(token, str) or not token or len(token) > MAX_BEARER_TOKEN_LENGTH:
        raise _invalid("invalid_credential")
    if any(ord(character) < 32 or ord(character) == 127 for character in token):
        raise _invalid("invalid_credential")
    return token


def _custom_header_pairs(payload: Mapping[str, Any]) -> tuple[tuple[str, str], ...]:
    if payload.get("kind") != "headers":
        raise _invalid("invalid_credential")
    raw = payload.get("headers")
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        raise _invalid("invalid_credential")
    pairs: list[tuple[str, str]] = []
    for item in raw:
        if not isinstance(item, Sequence) or isinstance(item, (str, bytes)) or len(item) != 2:
            raise _invalid("invalid_credential")
        name, header_value = item[0], item[1]
        if not isinstance(name, str) or not isinstance(header_value, str):
            raise _invalid("invalid_credential")
        pairs.append((name, header_value))
    if not pairs:
        raise _invalid("invalid_credential")
    return _validate_headers(pairs)


def _validate_headers(
    headers: Mapping[str, str] | Sequence[tuple[str, str]],
) -> tuple[tuple[str, str], ...]:
    try:
        return validate_custom_headers(headers)
    except McpEndpointError:
        raise _invalid("invalid_headers") from None


def _validate_header_mapping(headers: Mapping[str, str]) -> tuple[tuple[str, str], ...]:
    if not isinstance(headers, Mapping):
        raise _invalid("invalid_headers")
    pairs: list[tuple[str, str]] = []
    for name, value in headers.items():
        if not isinstance(name, str) or not isinstance(value, str):
            raise _invalid("invalid_headers")
        pairs.append((name, value))
    if not pairs:
        raise _invalid("invalid_credential")
    return _validate_headers(pairs)


def _headers_payload(pairs: tuple[tuple[str, str], ...]) -> dict[str, Any]:
    return {"kind": "headers", "headers": [[name, value] for name, value in pairs]}


def _bearer_payload(token: str) -> dict[str, Any]:
    return {"kind": "bearer", "token": token}


def _auth_status_for(auth_type: str, *, has_credential: bool) -> str:
    if auth_type == "oauth":
        return "authorized" if has_credential else "reauth_required"
    return "configured"


def _tool_records(
    server_id: str, tools: Sequence[DiscoveredTool], *, discovered_at: str
) -> list[McpToolRecord]:
    return [
        McpToolRecord(
            server_id=server_id,
            tool_name=tool.name,
            revision=MCP_INITIAL_CAPABILITY_REVISION,
            capability_id="",
            capability_version="",
            descriptor_hash=tool.descriptor_hash,
            title=tool.title,
            description=tool.description,
            input_schema=tool.input_schema,
            read_only_hint=tool.read_only_hint,
            descriptor=tool.descriptor,
            discovered_at=discovered_at,
            is_current=True,
        )
        for tool in tools
    ]


def _probe_server_id(endpoint: str) -> str:
    digest = hashlib.sha256(endpoint.encode("utf-8")).hexdigest()
    return f"{MCP_PROBE_SERVER_ID_PREFIX}{digest[:10]}"


class McpRegistrationService:
    """Owner-scoped registration lifecycle for user-registered MCP servers."""

    def __init__(
        self,
        *,
        store: RegistrationStore,
        credentials: CredentialStore,
        discover: DiscoverCallable = discover_server_tools,
        clock: Callable[[], datetime] = utc_now,
        allow_private_network: bool = False,
        oauth: McpOAuthService | None = None,
    ) -> None:
        self.store = store
        self.credentials = credentials
        self._discover = discover
        self._clock = clock
        self._allow_private_network = allow_private_network
        self._oauth = oauth

    # ------------------------------------------------------------------ probes

    async def probe_candidate(
        self, *, owner_id: str, candidate: McpServerCandidate
    ) -> McpProbeResult:
        """Discover a candidate without persisting anything."""

        self._require_owner(owner_id)
        prepared = self._prepare_candidate(candidate)
        if prepared.auth_type == "oauth" and self._oauth is not None:
            # Anonymous discovery only tells us whether authorization is still required;
            # a probe never exposes tools that require the OAuth flow to complete.
            try:
                await self._discover_candidate(prepared)
            except McpRegistrationError as error:
                if error.code != "authentication_required":
                    raise
            return McpProbeResult(
                server_name=None,
                server_version=None,
                protocol_version=None,
                tools=(),
            )
        result = await self._discover_candidate(prepared)
        server_id = _probe_server_id(prepared.endpoint)
        views = self._tool_views_from_discovery(server_id, result.tools)
        return McpProbeResult(
            server_name=result.server_name or None,
            server_version=result.server_version or None,
            protocol_version=result.protocol_version or None,
            tools=views,
        )

    # ------------------------------------------------------------- server CRUD

    async def create_server(self, *, owner_id: str, candidate: McpServerCandidate) -> McpServerView:
        """Probe first, then persist the server, its tools and its credential atomically."""

        self._require_owner(owner_id)
        prepared = self._prepare_candidate(candidate)
        now = self._now_iso()
        server_id = self._new_server_id()
        enabled = prepared.enabled
        tools: tuple[McpToolRecord, ...]
        status: str
        auth_status: str
        discovery_revision: int
        last_error_code: str | None
        last_success_at: str | None
        if prepared.auth_type == "oauth" and self._oauth is not None:
            # OAuth servers start unauthorized: anonymous discovery is expected to report
            # authentication_required, so persist an empty catalogue until the flow ends.
            try:
                await self._discover_candidate(prepared)
            except McpRegistrationError as error:
                if error.code != "authentication_required":
                    raise
            tools = ()
            status = "reauth_required"
            auth_status = "reauth_required"
            discovery_revision = 0
            last_error_code = "authentication_required"
            last_success_at = None
        else:
            result = await self._discover_candidate(prepared)
            tools = tuple(_tool_records(server_id, result.tools, discovered_at=now))
            status = "available" if enabled else "disabled"
            auth_status = prepared.auth_status
            discovery_revision = 1
            last_error_code = None
            last_success_at = now
        record = McpServerRecord(
            server_id=server_id,
            owner_id=owner_id,
            display_name=prepared.display_name,
            endpoint=prepared.endpoint,
            transport=MCP_USER_SERVER_TRANSPORT,
            auth_type=prepared.auth_type,
            credential_ref=None,
            header_names=prepared.header_names,
            auth_status=auth_status,
            enabled=enabled,
            status=status,
            timeout_seconds=prepared.timeout_seconds,
            config_revision=1,
            discovery_revision=discovery_revision,
            last_error_code=last_error_code,
            last_checked_at=now,
            last_success_at=last_success_at,
            created_at=now,
            updated_at=now,
        )
        created = self.store.create_server(
            record,
            tools=tools,
            credential=self.credentials,
            credential_payload=prepared.credential_payload,
        )
        return self._view(created)

    async def update_server(
        self, *, owner_id: str, server_id: str, patch: McpServerPatch
    ) -> McpServerView:
        """Apply a PATCH; configuration changes are re-probed before they are stored."""

        record = self._require_server(owner_id, server_id)
        if (
            patch.expected_config_revision is not None
            and patch.expected_config_revision != record.config_revision
        ):
            raise _invalid("stale_config_revision")

        display_name = (
            record.display_name
            if patch.display_name is None
            else _validate_text(patch.display_name, maximum=MCP_DISPLAY_NAME_MAX_LENGTH)
        )
        endpoint = (
            record.endpoint
            if patch.endpoint is None
            else self._validate_endpoint(_validate_text(patch.endpoint, maximum=2048))
        )
        timeout_seconds = (
            record.timeout_seconds
            if patch.timeout_seconds is None
            else _validate_timeout(patch.timeout_seconds)
        )
        auth_type = record.auth_type if patch.auth_type is None else patch.auth_type
        if auth_type not in AUTH_TYPES:
            raise _invalid("invalid_request")
        enabled = record.enabled if patch.enabled is None else patch.enabled
        if record.auth_type == "oauth":
            if patch.auth_type not in (None, "oauth"):
                # Switching an existing registration away from OAuth would
                # orphan the exchanged token; require a fresh registration.
                raise _invalid("invalid_request")
            if endpoint != record.endpoint or patch.touches_credentials:
                # Endpoint or credential edits invalidate the stored token and
                # need a new authorization round.
                raise McpRegistrationError("authentication_required")
            return await self._update_oauth_metadata(
                record=record,
                display_name=display_name,
                timeout_seconds=timeout_seconds,
                enabled=enabled,
                expected=patch.expected_config_revision,
            )
        if auth_type == "oauth":
            raise McpRegistrationError("authentication_required")

        config_changed = (
            endpoint != record.endpoint
            or auth_type != record.auth_type
            or patch.touches_credentials
            or (enabled and not record.enabled)
        )
        if not config_changed:
            fields: dict[str, Any] = {}
            if display_name != record.display_name:
                fields["display_name"] = display_name
            if timeout_seconds != record.timeout_seconds:
                fields["timeout_seconds"] = timeout_seconds
            if enabled != record.enabled:
                fields["enabled"] = enabled
                fields["status"] = "available" if enabled else "disabled"
            if not fields:
                return self._view(record)
            updated = self._update_fields(
                server_id, fields, expected=patch.expected_config_revision
            )
            return self._view(updated)

        auth_update = self._resolve_auth_update(
            record=record,
            patch=patch,
            auth_type=auth_type,
            display_name=display_name,
            endpoint=endpoint,
            enabled=enabled,
        )
        prepared = _PreparedCandidate(
            display_name=display_name,
            endpoint=endpoint,
            auth_type=auth_type,
            material=auth_update.material,
            credential_payload=auth_update.credential_payload,
            header_names=auth_update.header_names,
            auth_status=auth_update.auth_status,
            timeout_seconds=timeout_seconds,
            enabled=enabled,
        )
        result = await self._discover_candidate(prepared)
        now = self._now_iso()
        tools = _tool_records(server_id, result.tools, discovered_at=now)
        fields = {
            "display_name": display_name,
            "endpoint": endpoint,
            "auth_type": auth_type,
            "auth_status": auth_update.auth_status,
            "header_names": auth_update.header_names,
            "enabled": enabled,
            "status": "available" if enabled else "disabled",
            "timeout_seconds": timeout_seconds,
        }
        try:
            updated, _ = self.store.update_config_with_tools(
                server_id,
                fields=fields,
                tools=tools,
                credential_action=auth_update.credential_action,
                credential_payload=auth_update.credential_payload,
                expected_config_revision=patch.expected_config_revision,
                credential=self.credentials,
            )
        except StaleConfigRevisionError:
            raise _invalid("stale_config_revision") from None
        return self._view(updated)

    async def delete_server(self, *, owner_id: str, server_id: str) -> None:
        record = self._require_server(owner_id, server_id)
        self.store.delete_server(record.server_id)

    # -------------------------------------------------------------- oauth flow

    async def authorize(self, *, owner_id: str, server_id: str) -> OAuthAuthorizationStart:
        """Begin the OAuth authorization-code flow for a registered server."""

        record = self._require_server(owner_id, server_id)
        if record.auth_type != "oauth":
            raise _invalid("invalid_request")
        oauth = self._require_oauth()
        from otakuneko_backend.mcp.oauth_flow import OAuthError

        try:
            return await oauth.begin_authorization(
                server_id=record.server_id,
                owner_id=owner_id,
                endpoint=record.endpoint,
            )
        except OAuthError as error:
            raise McpRegistrationError(error.code, error.message) from None

    async def complete_authorization(
        self, *, owner_id: str, server_id: str, credential_ref: str
    ) -> McpServerView:
        """Store the exchanged OAuth credential and activate the server catalogue."""

        record = self._require_server(owner_id, server_id)
        if record.auth_type != "oauth":
            raise _invalid("invalid_request")
        self._require_oauth()
        if not isinstance(credential_ref, str) or not 1 <= len(credential_ref) <= 64:
            raise _invalid("invalid_credential")
        self.store.set_oauth_credential(
            record.server_id,
            credential_ref=credential_ref,
            auth_status="authorized",
            status="pending_verification",
        )
        return await self.refresh_server(owner_id=owner_id, server_id=record.server_id)

    async def revoke_authorization(self, *, owner_id: str, server_id: str) -> McpServerView:
        """Drop the stored OAuth token and require reauthorization."""

        record = self._require_server(owner_id, server_id)
        if record.auth_type != "oauth":
            raise _invalid("invalid_request")
        oauth = self._require_oauth()
        from otakuneko_backend.mcp.oauth_flow import OAuthError

        try:
            await oauth.revoke(record.server_id)
        except OAuthError as error:
            raise McpRegistrationError(error.code, error.message) from None
        self.store.set_oauth_credential(
            record.server_id,
            credential_ref=None,
            auth_status="not_configured",
            status="reauth_required",
        )
        refreshed = self._require_server(owner_id, server_id)
        return self._view(refreshed)

    # ---------------------------------------------------------------- refresh

    async def refresh_server(self, *, owner_id: str, server_id: str) -> McpServerView:
        """Re-discover a server with its stored credential and update health/catalogue."""

        record = self._require_server(owner_id, server_id)
        fingerprint = self._config_fingerprint(record)
        if record.auth_type == "oauth":
            return await self._refresh_oauth_server(record=record, owner_id=owner_id)
        material = self._stored_material(record)
        now = self._now_iso()
        try:
            result = await self._discover_once(record.endpoint, material, record.timeout_seconds)
        except McpRegistrationError as error:
            status, auth_status = self._failure_health(error.code, record)
            self.store.replace_discovery(
                record.server_id,
                tools=(),
                status=status,
                auth_status=auth_status,
                error_code=error.code,
                now=now,
                expected=fingerprint,
            )
            refreshed = self._require_server(owner_id, server_id)
            return self._view(refreshed)
        if record.enabled:
            self.store.replace_discovery(
                record.server_id,
                tools=_tool_records(record.server_id, result.tools, discovered_at=now),
                status="available",
                auth_status=_auth_status_for(record.auth_type, has_credential=True),
                now=now,
                expected=fingerprint,
            )
        else:
            self.store.set_health(
                record.server_id,
                status="disabled",
                error_code=None,
                checked_at=now,
                success_at=now,
                expected=fingerprint,
            )
        refreshed = self._require_server(owner_id, server_id)
        return self._view(refreshed)

    # -------------------------------------------------------------------- reads

    async def list_servers(self, *, owner_id: str) -> tuple[McpServerView, ...]:
        self._require_owner(owner_id)
        return tuple(self._view(record) for record in self.store.list_servers(owner_id=owner_id))

    async def get_server(self, *, owner_id: str, server_id: str) -> McpServerView:
        return self._view(self._require_server(owner_id, server_id))

    async def tools_for_server(self, *, owner_id: str, server_id: str) -> tuple[McpToolView, ...]:
        record = self._require_server(owner_id, server_id)
        return tuple(
            McpToolView.from_record(tool)
            for tool in self.store.current_tools_for_server(record.server_id)
        )

    # --------------------------------------------------------------- internals

    def _require_owner(self, owner_id: str) -> str:
        return _validate_text(owner_id, maximum=128)

    def _require_server(self, owner_id: str, server_id: str) -> McpServerRecord:
        self._require_owner(owner_id)
        record = self.store.get_server(server_id)
        if record is None or record.owner_id != owner_id:
            raise _invalid("not_found")
        return record

    def _view(self, record: McpServerRecord) -> McpServerView:
        tools = tuple(
            McpToolView.from_record(tool)
            for tool in self.store.current_tools_for_server(record.server_id)
        )
        return McpServerView(
            server=record,
            tools=tools,
            auth_configured=record.auth_type == "none" or record.credential_ref is not None,
        )

    def _tool_views_from_discovery(
        self, server_id: str, tools: Sequence[DiscoveredTool]
    ) -> tuple[McpToolView, ...]:
        revision = MCP_INITIAL_CAPABILITY_REVISION
        capability_version = capability_version_for_revision(revision)
        return tuple(
            McpToolView(
                tool_name=tool.name,
                capability_id=mcp_capability_id(server_id, tool.name),
                capability_version=capability_version,
                title=tool.title or None,
                description=tool.description,
                input_schema=tool.input_schema,
                read_only_hint=tool.read_only_hint,
            )
            for tool in tools
        )

    def _now_iso(self) -> str:
        return as_iso(self._clock())

    def _new_server_id(self) -> str:
        suffix_length = MCP_SERVER_ID_LENGTH - len(MCP_SERVER_ID_PREFIX)
        return f"{MCP_SERVER_ID_PREFIX}{uuid.uuid4().hex[:suffix_length]}"

    def _validate_endpoint(self, endpoint: str) -> str:
        try:
            validate_endpoint_url(endpoint, allow_private_network=self._allow_private_network)
        except McpEndpointError as error:
            raise _invalid(self._endpoint_code(error.code)) from None
        return endpoint

    @staticmethod
    def _endpoint_code(code: str) -> str:
        if code in {"insecure_scheme", "forbidden_address"}:
            return "endpoint_not_allowed"
        if code == "invalid_headers":
            return "invalid_headers"
        return "invalid_endpoint"

    def _prepare_candidate(self, candidate: McpServerCandidate) -> _PreparedCandidate:
        display_name = _validate_text(candidate.display_name, maximum=MCP_DISPLAY_NAME_MAX_LENGTH)
        if candidate.transport not in TRANSPORTS:
            raise _invalid("invalid_request")
        timeout_seconds = _validate_timeout(candidate.timeout_seconds)
        endpoint = self._validate_endpoint(_validate_text(candidate.endpoint, maximum=2048))
        if candidate.auth_type not in AUTH_TYPES:
            raise _invalid("invalid_request")
        material, payload, header_names, auth_status = self._candidate_credentials(candidate)
        return _PreparedCandidate(
            display_name=display_name,
            endpoint=endpoint,
            auth_type=candidate.auth_type,
            material=material,
            credential_payload=payload,
            header_names=header_names,
            auth_status=auth_status,
            timeout_seconds=timeout_seconds,
            enabled=bool(candidate.enabled),
        )

    def _candidate_credentials(
        self, candidate: McpServerCandidate
    ) -> tuple[McpAuthMaterial, Mapping[str, Any] | None, tuple[str, ...], str]:
        auth_type = candidate.auth_type
        if auth_type == "oauth":
            if self._oauth is None:
                # Phase-1 compatibility: no OAuth wiring, historical rejection applies.
                raise McpRegistrationError("authentication_required")
            if candidate.credential is not None or candidate.headers:
                raise _invalid("invalid_credential")
            return (
                McpAuthMaterial("none"),
                None,
                (),
                _auth_status_for("oauth", has_credential=False),
            )
        if auth_type == "none":
            if candidate.credential is not None or candidate.headers:
                raise _invalid("invalid_credential")
            return McpAuthMaterial("none"), None, (), _auth_status_for("none", has_credential=False)
        credential = candidate.credential
        if auth_type == "bearer":
            if candidate.headers:
                raise _invalid("invalid_headers")
            if not isinstance(credential, Mapping):
                raise _invalid("invalid_credential")
            token = _bearer_token(credential)
            return (
                McpAuthMaterial("bearer", bearer_token=token),
                _bearer_payload(token),
                (),
                _auth_status_for("bearer", has_credential=True),
            )
        if candidate.headers and credential is not None:
            raise _invalid("invalid_credential")
        pairs = (
            _validate_header_mapping(candidate.headers)
            if candidate.headers
            else _custom_header_pairs(credential)
            if isinstance(credential, Mapping)
            else ()
        )
        if not pairs:
            raise _invalid("invalid_credential")
        return (
            McpAuthMaterial("headers", headers=pairs),
            _headers_payload(pairs),
            tuple(name for name, _ in pairs),
            _auth_status_for("headers", has_credential=True),
        )

    def _resolve_auth_update(
        self,
        *,
        record: McpServerRecord,
        patch: McpServerPatch,
        auth_type: str,
        display_name: str,
        endpoint: str,
        enabled: bool,
    ) -> _AuthUpdate:
        if auth_type == "none":
            if patch.headers:
                raise _invalid("invalid_headers")
            if isinstance(patch.credential, Mapping):
                raise _invalid("invalid_credential")
            action: Literal["keep", "replace", "clear"] = (
                "clear" if record.auth_type != "none" else "keep"
            )
            return _AuthUpdate(
                auth_type="none",
                material=McpAuthMaterial("none"),
                credential_action=action,
                credential_payload=None,
                header_names=(),
                auth_status=_auth_status_for("none", has_credential=False),
            )
        if patch.headers is not None:
            if auth_type != "headers":
                raise _invalid("invalid_headers")
            pairs = _validate_header_mapping(patch.headers)
            payload: Mapping[str, Any] = _headers_payload(pairs)
        elif auth_type == "bearer":
            if isinstance(patch.credential, Mapping):
                token = _bearer_token(patch.credential)
                payload = _bearer_payload(token)
            elif patch.credential is None:
                raise _invalid("invalid_credential")
            elif record.auth_type == "bearer":
                payload = self._stored_payload(record)
            else:
                raise _invalid("invalid_credential")
            pairs = ()
        else:
            if isinstance(patch.credential, Mapping):
                pairs = _custom_header_pairs(patch.credential)
                payload = _headers_payload(pairs)
            elif patch.credential is None:
                raise _invalid("invalid_credential")
            elif record.auth_type == "headers":
                pairs = self._stored_pairs(record)
                payload = _headers_payload(pairs)
            else:
                raise _invalid("invalid_credential")

        if auth_type == "bearer":
            token = _bearer_token(payload)
            material = McpAuthMaterial("bearer", bearer_token=token)
            action = "replace" if patch.touches_credentials else "keep"
            header_names: tuple[str, ...] = ()
        else:
            material = McpAuthMaterial("headers", headers=pairs)
            action = "replace" if patch.touches_credentials else "keep"
            header_names = tuple(name for name, _ in pairs)
        return _AuthUpdate(
            auth_type=auth_type,
            material=material,
            credential_action=action,
            credential_payload=payload,
            header_names=header_names,
            auth_status=_auth_status_for(auth_type, has_credential=True),
        )

    def _stored_payload(self, record: McpServerRecord) -> Mapping[str, Any]:
        if record.credential_ref is None:
            raise _invalid("credential_unavailable")
        try:
            payload = self.credentials.load(record.credential_ref)
        except CredentialError:
            raise _invalid("credential_unavailable") from None
        return payload

    def _stored_pairs(self, record: McpServerRecord) -> tuple[tuple[str, str], ...]:
        try:
            return _custom_header_pairs(self._stored_payload(record))
        except McpRegistrationError:
            raise _invalid("credential_unavailable") from None

    def _stored_material(self, record: McpServerRecord) -> McpAuthMaterial:
        if record.auth_type == "none":
            return McpAuthMaterial("none")
        if record.auth_type == "oauth":
            raise McpRegistrationError("authentication_required")
        if record.credential_ref is None:
            raise _invalid("credential_unavailable")
        try:
            payload = self.credentials.load(record.credential_ref)
            if record.auth_type == "bearer":
                return McpAuthMaterial("bearer", bearer_token=_bearer_token(payload))
            return McpAuthMaterial("headers", headers=_custom_header_pairs(payload))
        except CredentialError:
            raise _invalid("credential_unavailable") from None
        except McpRegistrationError:
            raise _invalid("credential_unavailable") from None

    async def _discover_candidate(self, prepared: _PreparedCandidate) -> DiscoveryResult:
        return await self._discover_once(
            prepared.endpoint, prepared.material, prepared.timeout_seconds
        )

    async def _discover_once(
        self, endpoint: str, material: McpAuthMaterial, timeout_seconds: float
    ) -> DiscoveryResult:
        try:
            return await self._discover(
                endpoint,
                material,
                timeout_seconds=timeout_seconds,
                allow_private_network=self._allow_private_network,
            )
        except McpRegistrationError:
            raise
        except DiscoveryError as error:
            raise _invalid(error.code) from None
        except TimeoutError:
            raise _invalid("timeout") from None
        except Exception:
            raise _invalid("internal_error") from None

    async def _refresh_oauth_server(
        self, *, record: McpServerRecord, owner_id: str
    ) -> McpServerView:
        oauth = self._oauth
        now = self._now_iso()
        fingerprint = self._config_fingerprint(record)
        if oauth is None:
            # Phase-1 compatibility: without OAuth wiring the historical rejection
            # semantics stay intact.
            raise McpRegistrationError("authentication_required")
        if record.credential_ref is None:
            self.store.set_health(
                record.server_id,
                status="reauth_required",
                auth_status="reauth_required",
                error_code="authentication_required",
                checked_at=now,
                expected=fingerprint,
            )
            return self._view(self._require_server(owner_id, record.server_id))
        from otakuneko_backend.mcp.oauth_flow import OAuthError

        try:
            payload = await oauth.credential_payload(record.server_id)
        except OAuthError as error:
            reauth = error.code == "oauth_reauth_required"
            self.store.set_health(
                record.server_id,
                status="reauth_required" if reauth else "degraded",
                auth_status="reauth_required" if reauth else None,
                error_code=error.code,
                checked_at=now,
                expected=fingerprint,
            )
            return self._view(self._require_server(owner_id, record.server_id))
        token = payload.get("access_token")
        if not isinstance(token, str) or not token:
            self.store.set_health(
                record.server_id,
                status="reauth_required",
                auth_status="reauth_required",
                error_code="oauth_reauth_required",
                checked_at=now,
                expected=fingerprint,
            )
            return self._view(self._require_server(owner_id, record.server_id))
        try:
            result = await self._discover_once(
                record.endpoint,
                McpAuthMaterial("bearer", bearer_token=token),
                record.timeout_seconds,
            )
        except McpRegistrationError as error:
            if error.code == "authentication_required":
                self.store.set_health(
                    record.server_id,
                    status="reauth_required",
                    auth_status="reauth_required",
                    error_code="oauth_reauth_required",
                    checked_at=now,
                    expected=fingerprint,
                )
            else:
                status, auth_status = self._failure_health(error.code, record)
                self.store.replace_discovery(
                    record.server_id,
                    tools=(),
                    status=status,
                    auth_status=auth_status,
                    error_code=error.code,
                    now=now,
                    expected=fingerprint,
                )
            return self._view(self._require_server(owner_id, record.server_id))
        if record.enabled:
            self.store.replace_discovery(
                record.server_id,
                tools=_tool_records(record.server_id, result.tools, discovered_at=now),
                status="available",
                auth_status=_auth_status_for("oauth", has_credential=True),
                now=now,
                expected=fingerprint,
            )
        else:
            self.store.set_health(
                record.server_id,
                status="disabled",
                error_code=None,
                checked_at=now,
                success_at=now,
                expected=fingerprint,
            )
        return self._view(self._require_server(owner_id, record.server_id))

    def _require_oauth(self) -> McpOAuthService:
        oauth = self._oauth
        if oauth is None:
            raise McpRegistrationError("authentication_required")
        return oauth

    @staticmethod
    def _config_fingerprint(record: McpServerRecord) -> ServerConfigFingerprint:
        return ServerConfigFingerprint(
            config_revision=record.config_revision,
            endpoint=record.endpoint,
            auth_type=record.auth_type,
            credential_ref=record.credential_ref,
        )

    async def _update_oauth_metadata(
        self,
        *,
        record: McpServerRecord,
        display_name: str,
        timeout_seconds: float,
        enabled: bool,
        expected: int | None,
    ) -> McpServerView:
        """Persist plain metadata edits for an OAuth server without re-probing.

        OAuth registrations cannot redisplay their credential, so ordinary edits
        (display name, timeout, enabled) must not be rejected with
        ``authentication_required``.  Re-enabling triggers the regular OAuth
        refresh, which reports ``reauth_required`` when the token is unusable.
        """

        fields: dict[str, Any] = {}
        if display_name != record.display_name:
            fields["display_name"] = display_name
        if timeout_seconds != record.timeout_seconds:
            fields["timeout_seconds"] = timeout_seconds
        reenabled = enabled and not record.enabled
        if enabled != record.enabled:
            fields["enabled"] = enabled
            fields["status"] = "pending_verification" if enabled else "disabled"
        if not fields:
            return self._view(record)
        updated = self._update_fields(record.server_id, fields, expected=expected)
        if reenabled:
            return await self.refresh_server(owner_id=record.owner_id, server_id=record.server_id)
        return self._view(updated)

    def _update_fields(
        self, server_id: str, fields: Mapping[str, Any], *, expected: int | None
    ) -> McpServerRecord:
        try:
            return self.store.update_server(
                server_id, fields=fields, expected_config_revision=expected
            )
        except StaleConfigRevisionError:
            raise _invalid("stale_config_revision") from None

    def _failure_health(self, code: str, record: McpServerRecord) -> tuple[str, str | None]:
        if not record.enabled:
            return "disabled", None
        if code in _REAUTH_CODES:
            return "reauth_required", "reauth_required"
        if code in _CONFIG_ERROR_CODES:
            return "error", None
        if code in _DEGRADED_CODES:
            return "degraded", None
        return "degraded", None


__all__ = [
    "MCP_DISPLAY_NAME_MAX_LENGTH",
    "MCP_PROBE_SERVER_ID_PREFIX",
    "MCP_SERVER_ID_PREFIX",
    "MCP_TIMEOUT_MAX_SECONDS",
    "MCP_USER_SERVER_TRANSPORT",
    "UNSET",
    "McpProbeResult",
    "McpRegistrationError",
    "McpRegistrationService",
    "McpServerCandidate",
    "McpServerPatch",
    "McpServerView",
    "McpToolView",
]
