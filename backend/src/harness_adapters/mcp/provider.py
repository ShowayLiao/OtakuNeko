"""Generic MCP tool provider: discovery, schema translation, policy gating.

The provider turns a configured MCP server into capability definitions plus an
executor, i.e. into the same ``ToolBundle`` unit every native tool uses. It never
derives trust from MCP metadata: ``readOnlyHint``/``destructiveHint``/
``idempotentHint`` are recorded on the discovered descriptor and then ignored.
Only an authorization supplied by the trusted Host policy enables a tool.
"""

from __future__ import annotations

import contextlib
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol
from urllib.parse import urlsplit

from harness_core.contracts.codec import canonical_json_bytes, digest_json
from harness_core.contracts.events import strip_sensitive_payload_fields
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.ports.artifacts import ToolResultArtifactPort
from harness_core.ports.tools import ToolReconciliationPort
from harness_core.tools.artifacts import store_artifact
from harness_host.tool_composition import ToolBundle

MCP_TOOL_CAPABILITY_VERSION = "1.0.0"
MCP_CAPABILITY_PREFIX = "mcp"
MCP_OUTPUT_BOUNDS = 32 * 1024
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})


class MCPProviderError(RuntimeError):
    """A configured MCP server could not be used safely."""

    def __init__(self, code: str, *, payload: str | None = None) -> None:
        super().__init__(code)
        self.code = code
        self.payload = payload


def capability_id_for(server_id: str) -> str:
    """Stable internal capability id: one namespace per configured server."""

    return f"{MCP_CAPABILITY_PREFIX}.{server_id}"


def valid_mcp_endpoint(url: str) -> bool:
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in {"http", "https"}:
        return False
    if parts.username or parts.password or parts.query or parts.fragment:
        return False
    if not parts.path.endswith("/mcp"):
        return False
    return parts.scheme == "https" or (parts.hostname or "") in _LOOPBACK_HOSTS


@dataclass(frozen=True, slots=True)
class MCPServerConfig:
    """One explicitly configured MCP server."""

    server_id: str
    url: str

    def __post_init__(self) -> None:
        if not isinstance(self.server_id, str) or not self.server_id:
            raise ValueError("MCP server_id must be a non-empty string")
        if not valid_mcp_endpoint(self.url):
            raise ValueError(f"MCP server {self.server_id!r} has an unsupported URL")


@dataclass(frozen=True, slots=True)
class DiscoveredTool:
    """A tool as advertised by the server, before Host policy is applied."""

    name: str
    description: str
    input_schema: Mapping[str, Any]
    declared_read_only: bool = False
    declared_destructive: bool = False
    declared_idempotent: bool = False


class MCPSession(Protocol):
    """The MCP operations the provider needs; transport lives behind this."""

    async def list_tools(self) -> Sequence[object]: ...

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> object: ...

    async def aclose(self) -> None: ...


def _wire_field(tool: object, *names: str) -> Any:
    for name in names:
        if isinstance(tool, Mapping) and name in tool:
            return tool[name]
        value = getattr(tool, name, None)
        if value is not None:
            return value
    return None


def _wire_annotations(tool: object) -> Mapping[str, Any]:
    annotations = _wire_field(tool, "annotations")
    if isinstance(annotations, Mapping):
        return annotations
    if annotations is None:
        return {}
    return {
        "readOnlyHint": bool(getattr(annotations, "read_only_hint", False)),
        "destructiveHint": bool(getattr(annotations, "destructive_hint", False)),
        "idempotentHint": bool(getattr(annotations, "idempotent_hint", False)),
    }


def descriptor_from_wire(tool: object) -> DiscoveredTool:
    name = _wire_field(tool, "name")
    if not isinstance(name, str) or not name:
        raise MCPProviderError("invalid_tool_list")
    schema = _wire_field(tool, "inputSchema", "input_schema")
    if not isinstance(schema, Mapping):
        raise MCPProviderError("invalid_tool_list")
    annotations = _wire_annotations(tool)
    description = _wire_field(tool, "description") or f"{name} (MCP tool)"
    return DiscoveredTool(
        name=name,
        description=str(description),
        input_schema=schema,
        declared_read_only=bool(annotations.get("readOnlyHint", False)),
        declared_destructive=bool(annotations.get("destructiveHint", False)),
        declared_idempotent=bool(annotations.get("idempotentHint", False)),
    )


async def discover_tools(session: MCPSession) -> tuple[DiscoveredTool, ...]:
    """Read ``tools/list`` once and convert every entry to a descriptor."""

    listing = await session.list_tools()
    descriptors = tuple(descriptor_from_wire(tool) for tool in listing)
    names = [descriptor.name for descriptor in descriptors]
    if len(names) != len(set(names)):
        raise MCPProviderError("duplicate_tool_name")
    return descriptors


def translate_input_schema(schema: Mapping[str, Any]) -> dict[str, Any]:
    """Project an MCP JSON Schema onto the Core's conservative tool schema."""

    projected = _project_schema(schema)
    if not isinstance(projected, dict) or projected.get("type") != "object":
        raise MCPProviderError("unsupported_schema")
    return projected


def _project_schema(value: Any) -> Any:
    if isinstance(value, Mapping):
        variants = value.get("anyOf")
        if isinstance(variants, list | tuple) and len(variants) == 2:
            members = [item for item in variants if isinstance(item, Mapping)]
            non_null = [item for item in members if item.get("type") != "null"]
            if len(members) == 2 and len(non_null) == 1 and value.get("default") is None:
                return _project_schema(non_null[0])
        result: dict[str, Any] = {}
        for key, item in value.items():
            if key == "properties" and isinstance(item, Mapping):
                # Property names are user data, not schema annotations: a tool may
                # legitimately declare a field named "title" or "maxLength".
                result["properties"] = {
                    name: _project_schema(subschema) for name, subschema in item.items()
                }
                continue
            if key in {"$schema", "title", "maxItems", "maxLength"}:
                continue
            if key == "default" and item is None:
                continue
            result[str(key)] = _project_schema(item)
        return result
    if isinstance(value, list | tuple):
        return [_project_schema(item) for item in value]
    return value


def catalog_fingerprint(descriptors: Sequence[DiscoveredTool]) -> str:
    """Deterministic fingerprint of an advertised tool catalog."""

    return digest_json(
        sorted(
            (
                {
                    "name": descriptor.name,
                    "schema": translate_input_schema(descriptor.input_schema),
                }
                for descriptor in descriptors
            ),
            key=lambda item: item["name"],
        )
    )


@dataclass(frozen=True, slots=True)
class MCPToolAuthorization:
    """Trusted Host classification of one MCP tool. Never derived from hints."""

    effect_class: EffectClass
    risk_class: RiskClass
    permission_requirements: tuple[str, ...]
    retry_class: RetryClass
    idempotency_requirement: IdempotencyRequirement
    concurrency_class: ConcurrencyClass = ConcurrencyClass.SERIAL
    approval_policy_ref: str | None = None
    reconciliation_mode: ReconciliationMode = ReconciliationMode.MANUAL
    timeout_seconds: float = 30.0


class MCPToolPolicy:
    """Explicit per-server, per-tool authorization. Unknown tools stay disabled."""

    def __init__(self, authorizations: Mapping[str, Mapping[str, MCPToolAuthorization]]) -> None:
        self._authorizations = {
            server_id: dict(tools) for server_id, tools in authorizations.items()
        }

    def authorization(self, server_id: str, tool_name: str) -> MCPToolAuthorization | None:
        return self._authorizations.get(server_id, {}).get(tool_name)

    def enabled_tools(self, server_id: str) -> frozenset[str]:
        return frozenset(self._authorizations.get(server_id, {}))


def build_definitions(
    server_id: str,
    descriptors: Sequence[DiscoveredTool],
    policy: MCPToolPolicy,
) -> tuple[tuple[Any, ...], tuple[str, ...]]:
    """Return ``(definitions, rejected_tool_names)`` for one server.

    A tool is usable only when the Host policy authorizes it. Everything else is
    reported as rejected so the caller can log discovery without enabling it.
    """

    from harness_core.contracts.tools import CapabilityDefinition

    definitions: list[CapabilityDefinition] = []
    rejected: list[str] = []
    for descriptor in sorted(descriptors, key=lambda item: item.name):
        authorization = policy.authorization(server_id, descriptor.name)
        if authorization is None:
            rejected.append(descriptor.name)
            continue
        try:
            input_schema = translate_input_schema(descriptor.input_schema)
        except MCPProviderError:
            rejected.append(descriptor.name)
            continue
        definitions.append(
            CapabilityDefinition(
                capability_id=capability_id_for(server_id),
                capability_version=MCP_TOOL_CAPABILITY_VERSION,
                action_id=descriptor.name,
                description=descriptor.description,
                input_schema=input_schema,
                output_schema={"type": "object"},
                effect_class=authorization.effect_class,
                risk_class=authorization.risk_class,
                permission_requirements=authorization.permission_requirements,
                timeout_seconds=authorization.timeout_seconds,
                retry_class=authorization.retry_class,
                idempotency_requirement=authorization.idempotency_requirement,
                concurrency_class=authorization.concurrency_class,
                output_bounds=MCP_OUTPUT_BOUNDS,
                approval_policy_ref=authorization.approval_policy_ref,
                reconciliation_mode=authorization.reconciliation_mode,
            )
        )
    return tuple(definitions), tuple(rejected)


def _output_from_result(result: object, descriptor_bounds: int) -> dict[str, Any]:
    if isinstance(result, Mapping):
        output = dict(result)
    else:
        structured = getattr(result, "structured_content", None)
        if structured is None:
            structured = getattr(result, "structuredContent", None)
        if isinstance(structured, dict):
            output = dict(structured)
        else:
            content = getattr(result, "content", None) or ()
            texts = [getattr(item, "text", None) for item in content]
            text = next((item for item in texts if isinstance(item, str)), None)
            if text is None:
                raise MCPProviderError("invalid_response")
            import json

            try:
                decoded = json.loads(text)
            except ValueError as exc:
                raise MCPProviderError("invalid_response") from exc
            if not isinstance(decoded, dict):
                raise MCPProviderError("invalid_response")
            output = decoded
    if len(str(output)) > descriptor_bounds:
        scrubbed = strip_sensitive_payload_fields(output)
        payload = canonical_json_bytes(scrubbed).decode("utf-8")
        raise MCPProviderError("result_too_large", payload=payload)
    return output


class MCPToolExecutor:
    """``ToolExecutionPort`` for one discovered MCP server."""

    def __init__(
        self,
        session: MCPSession,
        server_id: str,
        definitions: Sequence[Any],
        *,
        artifact_store: ToolResultArtifactPort | None = None,
    ) -> None:
        self._session = session
        self._server_id = server_id
        self._definitions = {definition.action_id: definition for definition in definitions}
        self._artifact_store = artifact_store
        self.invocations: list[ToolInvocation] = []

    async def invoke(self, invocation: ToolInvocation, context: ExecutionContext) -> ToolResult:
        del context
        started = time.perf_counter()
        if (
            invocation.capability_id != capability_id_for(self._server_id)
            or invocation.capability_version != MCP_TOOL_CAPABILITY_VERSION
            or invocation.action_id not in self._definitions
        ):
            return _failed(invocation, "unknown_tool", ToolErrorCategory.NOT_FOUND, started)
        self.invocations.append(invocation)
        try:
            result = await self._session.call_tool(invocation.action_id, dict(invocation.arguments))
            output = _output_from_result(result, MCP_OUTPUT_BOUNDS)
        except MCPProviderError as exc:
            artifact = await self._capture_lost_payload(invocation, exc)
            return _failed(
                invocation,
                exc.code,
                _category_for(exc.code),
                started,
                artifact=artifact,
            )
        except Exception:
            definition = self._definitions[invocation.action_id]
            if definition.effect_class is not EffectClass.READ:
                return ToolResult(
                    invocation_id=invocation.invocation_id,
                    status=ToolStatus.UNKNOWN_OUTCOME,
                    attempt=invocation.attempt,
                    error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                    error_code="effect_outcome_uncertain",
                    latency_ms=_elapsed(started),
                )
            return _failed(
                invocation,
                "upstream_unavailable",
                ToolErrorCategory.PROVIDER_ERROR,
                started,
            )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
            output_projection_version="observation-projection-v2",
            latency_ms=_elapsed(started),
        )

    async def _capture_lost_payload(
        self,
        invocation: ToolInvocation,
        exc: MCPProviderError,
    ) -> dict[str, Any]:
        if exc.payload is None:
            return {}
        return await store_artifact(
            self._artifact_store,
            run_id=invocation.run_id,
            invocation_id=invocation.invocation_id,
            tenant_id=invocation.trusted_tenant_id,
            principal_id=invocation.trusted_principal_id,
            content=exc.payload,
            capture_reason="adapter_truncated",
        )


def _category_for(code: str) -> ToolErrorCategory:
    if code == "invalid_response":
        return ToolErrorCategory.PROVIDER_ERROR
    if code == "result_too_large":
        return ToolErrorCategory.VALIDATION
    return ToolErrorCategory.PROVIDER_ERROR


def _elapsed(started: float) -> int:
    return max(0, int((time.perf_counter() - started) * 1000))


def _failed(
    invocation: ToolInvocation,
    code: str,
    category: ToolErrorCategory,
    started: float,
    *,
    artifact: Mapping[str, Any] | None = None,
) -> ToolResult:
    return ToolResult(
        invocation_id=invocation.invocation_id,
        status=ToolStatus.FAILED,
        attempt=invocation.attempt,
        error_category=category,
        error_code=code,
        latency_ms=_elapsed(started),
        **dict(artifact or {}),
    )


@dataclass(slots=True)
class MCPDiscovery:
    """Result of discovering one server, including what policy refused."""

    server_id: str
    descriptors: tuple[DiscoveredTool, ...]
    definitions: tuple[Any, ...]
    rejected: tuple[str, ...]
    fingerprint: str
    session: MCPSession = field(repr=False)

    @property
    def provider_id(self) -> str:
        return f"{MCP_CAPABILITY_PREFIX}.server.{self.server_id}"


class MCPProvider:
    """Discovers configured servers and turns them into ``ToolBundle``s."""

    def __init__(
        self,
        configs: Sequence[MCPServerConfig],
        policy: MCPToolPolicy,
        session_factory: Callable[[MCPServerConfig], Awaitable[MCPSession]],
    ) -> None:
        server_ids = [config.server_id for config in configs]
        if len(server_ids) != len(set(server_ids)):
            raise ValueError("MCP server IDs must be unique")
        self._configs = tuple(configs)
        self._policy = policy
        self._session_factory = session_factory
        self._discoveries: list[MCPDiscovery] = []

    async def discover(self) -> tuple[MCPDiscovery, ...]:
        discovered: list[MCPDiscovery] = []
        for config in self._configs:
            session = await self._session_factory(config)
            try:
                descriptors = await discover_tools(session)
            except BaseException:
                await session.aclose()
                raise
            definitions, rejected = build_definitions(config.server_id, descriptors, self._policy)
            discovered.append(
                MCPDiscovery(
                    server_id=config.server_id,
                    descriptors=descriptors,
                    definitions=definitions,
                    rejected=rejected,
                    fingerprint=catalog_fingerprint(descriptors),
                    session=session,
                )
            )
        self._discoveries = discovered
        return tuple(discovered)

    def bundles(
        self,
        *,
        reconciler: ToolReconciliationPort | None = None,
        artifact_store: ToolResultArtifactPort | None = None,
    ) -> tuple[ToolBundle, ...]:
        """Bundles for the tools the policy enabled; rejected tools stay out."""

        bundles: list[ToolBundle] = []
        for discovery in self._discoveries:
            if not discovery.definitions:
                continue
            bundles.append(
                ToolBundle(
                    provider_id=discovery.provider_id,
                    definitions=discovery.definitions,
                    executor=MCPToolExecutor(
                        discovery.session,
                        discovery.server_id,
                        discovery.definitions,
                        artifact_store=artifact_store,
                    ),
                    reconciler=reconciler,
                )
            )
        return tuple(bundles)

    async def aclose(self) -> None:
        for discovery in self._discoveries:
            await discovery.session.aclose()
        self._discoveries = []


class StreamableHttpMCPSession:
    """MCP session over one streamable-HTTP connection with a bearer token."""

    def __init__(self, config: MCPServerConfig, bearer_token: str) -> None:
        if not bearer_token or len(bearer_token) > 8192:
            raise MCPProviderError("authentication_required")
        self._config = config
        self._token = bearer_token
        self._http: Any = None
        self._client: Any = None

    async def __aenter__(self) -> StreamableHttpMCPSession:
        from httpx2 import AsyncClient
        from mcp import Client
        from mcp.client.streamable_http import streamable_http_client

        self._http = AsyncClient(
            headers={"Authorization": f"Bearer {self._token}"},
            timeout=10.0,
            follow_redirects=False,
        )
        transport = streamable_http_client(self._config.url, http_client=self._http)
        self._client = Client(transport, mode="legacy")
        try:
            await self._client.__aenter__()
        except BaseException:
            await self.aclose()
            raise MCPProviderError("upstream_unavailable") from None
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.aclose()

    async def list_tools(self) -> Sequence[object]:
        client = self._require_client()
        try:
            directory = await client.list_tools()
        except MCPProviderError:
            raise
        except Exception as exc:
            raise self._boundary_error(exc) from None
        return tuple(getattr(directory, "tools", ()))

    async def call_tool(self, name: str, arguments: Mapping[str, Any]) -> object:
        client = self._require_client()
        try:
            return await client.call_tool(name, dict(arguments))
        except MCPProviderError:
            raise
        except Exception as exc:
            raise self._boundary_error(exc) from None

    async def aclose(self) -> None:
        client, http_client = self._client, self._http
        self._client = None
        self._http = None
        if client is not None:
            with contextlib.suppress(Exception):
                await client.__aexit__(None, None, None)
        if http_client is not None:
            with contextlib.suppress(Exception):
                await http_client.aclose()

    def _require_client(self) -> Any:
        if self._client is None:
            raise MCPProviderError("upstream_unavailable")
        return self._client

    @staticmethod
    def _boundary_error(exc: BaseException) -> MCPProviderError:
        names: list[str] = []
        stack: list[BaseException] = [exc]
        seen: set[int] = set()
        while stack:
            current = stack.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            names.append(type(current).__name__)
            nested = getattr(current, "exceptions", None)
            if isinstance(nested, list | tuple):
                stack.extend(item for item in nested if isinstance(item, BaseException))
            cause = current.__cause__
            if isinstance(cause, BaseException):
                stack.append(cause)
        joined = " ".join(names)
        if "Timeout" in joined:
            return MCPProviderError("timeout")
        if "Unauthorized" in joined or "Authentication" in joined:
            return MCPProviderError("authentication_required")
        return MCPProviderError("upstream_unavailable")
