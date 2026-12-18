"""Operator-managed registry of third-party MCP servers.

Identity, endpoint and credentials are trusted operator configuration (a JSON file
pointed at by ``OTAKUNEKO_MCP_SERVERS_FILE``); the MCP server itself only
contributes its self-description at discovery time. Nothing in this file comes from
an MCP server or the UI, so registering a server never grants the Agent any tool:
the Agent's capability allowlist stays in the backend registry/policy layer.

The module deliberately does not import the harness at module scope so the business
wheel still imports with the harness absent; the shared endpoint rule is pulled in
lazily when a registry file is actually parsed.
"""

from __future__ import annotations

import json
import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

if TYPE_CHECKING:
    from typing import Self

MAX_REGISTERED_SERVERS = 20
MAX_REGISTRY_BYTES = 64 * 1024
MAX_SERVER_URL_LENGTH = 2048
MAX_BEARER_TOKEN_LENGTH = 8192

_SERVER_ID_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"


class McpServerRegistryError(ValueError):
    """The operator MCP server registry file is missing, malformed or unusable."""


@dataclass(frozen=True, slots=True)
class RegisteredMcpServer:
    """One trusted third-party server entry; ``bearer_token=None`` means no auth."""

    server_id: str
    url: str
    bearer_token: str | None


class _ServerSpec(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: str = Field(pattern=_SERVER_ID_PATTERN)
    url: str = Field(min_length=1, max_length=MAX_SERVER_URL_LENGTH)
    auth: Literal["none", "bearer"] = "none"
    token_env: str | None = Field(default=None, min_length=1, max_length=128)

    @model_validator(mode="after")
    def _validate(self) -> Self:
        if self.auth == "bearer" and self.token_env is None:
            raise ValueError("bearer auth requires token_env")
        if self.auth == "none" and self.token_env is not None:
            raise ValueError("token_env is only valid with bearer auth")
        if not _valid_endpoint(self.url):
            raise ValueError("url must be a pinned HTTP(S) MCP endpoint ending in /mcp")
        return self


class _RegistryFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    servers: tuple[_ServerSpec, ...] = Field(max_length=MAX_REGISTERED_SERVERS)


def _valid_endpoint(url: str) -> bool:
    from harness_adapters.business.transport import valid_mcp_endpoint

    return valid_mcp_endpoint(url)


def _read_registry_file(path: Path) -> _RegistryFile:
    try:
        size = path.stat().st_size
    except OSError as error:
        raise McpServerRegistryError(f"cannot read MCP server registry file: {path}") from error
    if size > MAX_REGISTRY_BYTES:
        raise McpServerRegistryError("MCP server registry file is too large")
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError as error:
        raise McpServerRegistryError(f"cannot read MCP server registry file: {path}") from error
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as error:
        raise McpServerRegistryError("MCP server registry must be valid JSON") from error
    try:
        return _RegistryFile.model_validate(payload)
    except ValidationError as error:
        raise McpServerRegistryError(f"invalid MCP server registry: {error}") from error


def _bearer_token(spec: _ServerSpec, environ: Mapping[str, str]) -> str:
    assert spec.token_env is not None
    token = environ.get(spec.token_env)
    if not token:
        raise McpServerRegistryError(
            f"MCP server {spec.id!r} requires the environment variable {spec.token_env!r}"
        )
    if token != token.strip() or not token.isascii() or len(token) > MAX_BEARER_TOKEN_LENGTH:
        raise McpServerRegistryError(
            f"bearer token for MCP server {spec.id!r} must be unpadded ASCII "
            f"at most {MAX_BEARER_TOKEN_LENGTH} characters"
        )
    return token


def load_registered_mcp_servers(
    path: Path,
    *,
    environ: Mapping[str, str] | None = None,
) -> tuple[RegisteredMcpServer, ...]:
    """Load and fully validate the operator registry; fail fast on any problem."""

    registry = _read_registry_file(path)
    environment = os.environ if environ is None else environ
    servers: list[RegisteredMcpServer] = []
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    for spec in registry.servers:
        if spec.id in seen_ids:
            raise McpServerRegistryError(f"duplicate MCP server id: {spec.id!r}")
        if spec.url in seen_urls:
            raise McpServerRegistryError(f"duplicate MCP server url: {spec.url!r}")
        seen_ids.add(spec.id)
        seen_urls.add(spec.url)
        token = _bearer_token(spec, environment) if spec.auth == "bearer" else None
        servers.append(RegisteredMcpServer(server_id=spec.id, url=spec.url, bearer_token=token))
    return tuple(servers)


__all__ = [
    "MAX_BEARER_TOKEN_LENGTH",
    "MAX_REGISTERED_SERVERS",
    "MAX_REGISTRY_BYTES",
    "McpServerRegistryError",
    "RegisteredMcpServer",
    "load_registered_mcp_servers",
]
