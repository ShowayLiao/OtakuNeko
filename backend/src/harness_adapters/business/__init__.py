"""Adapters between Harness and the OtakuNeko Business MCP service."""

from .definitions import (
    BUSINESS_READ_CAPABILITIES,
    BUSINESS_SYNC_CAPABILITIES,
    MEDIA_MCP_CAPABILITIES,
    TMDB_MCP_CAPABILITIES,
    TMDB_TOOL_NAME_BY_CAPABILITY,
    TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from .executor import BusinessMCPExecutor
from .identity_mapping import MCPIdentityBinding, MCPIdentityMappingError, map_invocation_identity

__all__ = [
    "BUSINESS_READ_CAPABILITIES",
    "BUSINESS_SYNC_CAPABILITIES",
    "BusinessMCPExecutor",
    "MCPIdentityBinding",
    "MCPIdentityMappingError",
    "MEDIA_MCP_CAPABILITIES",
    "TMDB_MCP_CAPABILITIES",
    "TMDB_TOOL_NAME_BY_CAPABILITY",
    "TMDB_WIRE_INPUT_SCHEMAS_BY_CAPABILITY",
    "map_invocation_identity",
]
