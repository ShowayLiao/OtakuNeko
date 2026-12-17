"""Stable identifiers and descriptor hashing for dynamically registered MCP tools.

The identifiers produced here must satisfy three constraints at once:

* ``harness_core`` treats ``capability_id`` as an opaque non-empty string, but
  model providers restrict tool names to ``[A-Za-z0-9_-]`` and (for OpenAI
  compatible providers) 64 characters.
* Two servers may expose tools with the same remote name; they must stay
  distinct.
* Versions must be strict semver because ``CapabilityDefinition`` validates
  them, while still pinning one exact descriptor revision per run snapshot.

The original MCP tool name is stored separately by the registration store and
is the value forwarded to ``tools/call``; it is never derived from the
capability id.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping, Sequence
from typing import Any, cast

MCP_CAPABILITY_PREFIX = "mcp_"
MCP_CAPABILITY_ID_MAX_LENGTH = 64
MCP_TOOL_NAME_MAX_LENGTH = 120
MCP_DESCRIPTION_MAX_LENGTH = 4000
MCP_TITLE_MAX_LENGTH = 200

_SAFE_SERVER_SEGMENT = re.compile(r"[a-z0-9_-]{1,16}")
_SAFE_TOOL_SEGMENT = re.compile(r"[A-Za-z0-9_-]{1,40}")
_REVISION_VERSION = re.compile(r"^1\.0\.([1-9][0-9]*)$")


def _digest(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def mcp_capability_id(server_id: str, tool_name: str) -> str:
    """Return the deterministic ``capability_id`` for one discovered tool."""

    if not isinstance(server_id, str) or not server_id.strip():
        raise ValueError("server_id must be a non-empty string")
    if not isinstance(tool_name, str) or not tool_name.strip():
        raise ValueError("tool_name must be a non-empty string")
    server_segment = (
        server_id if _SAFE_SERVER_SEGMENT.fullmatch(server_id) else f"s{_digest(server_id)[:12]}"
    )
    tool_segment = (
        tool_name if _SAFE_TOOL_SEGMENT.fullmatch(tool_name) else f"t{_digest(tool_name)[:16]}"
    )
    candidate = f"{MCP_CAPABILITY_PREFIX}{server_segment}_{tool_segment}"
    if len(candidate) <= MCP_CAPABILITY_ID_MAX_LENGTH:
        return candidate
    # Defensive fallback; the encoding above already fits within the limit.
    return f"mcp_{_digest(server_id)[:10]}_{_digest(tool_name)[:20]}"


def capability_version_for_revision(revision: int) -> str:
    """Map a tool descriptor revision to a strict-semver capability version."""

    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ValueError("revision must be a positive integer")
    return f"1.0.{revision}"


def revision_from_capability_version(version: str | None) -> int | None:
    """Inverse of :func:`capability_version_for_revision`; ``None`` if foreign."""

    if not isinstance(version, str):
        return None
    match = _REVISION_VERSION.fullmatch(version)
    if match is None:
        return None
    return int(match.group(1))


def _canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )


def _normalized_json(value: Any) -> Any:
    return json.loads(_canonical_json(value))


def _normalize_text(value: Any, *, limit: int) -> str | None:
    if value is None:
        return None
    text = " ".join(str(value).split())
    if not text:
        return None
    return text[:limit]


def canonical_tool_descriptor(
    *,
    name: str,
    title: str | None,
    description: str | None,
    input_schema: Mapping[str, Any],
    read_only_hint: bool | None,
) -> dict[str, Any]:
    """Return the normalized descriptor whose digest identifies one revision.

    Only fields that matter to the model-visible contract participate; unknown
    remote metadata is intentionally excluded so servers cannot change tool
    behaviour by mutating untrusted annotations.
    """

    if not isinstance(name, str) or not name.strip():
        raise ValueError("tool name must be a non-empty string")
    if not isinstance(input_schema, Mapping):
        raise ValueError("input_schema must be a mapping")
    return cast(
        "dict[str, Any]",
        _normalized_json(
            {
                "name": name,
                "title": _normalize_text(title, limit=MCP_TITLE_MAX_LENGTH),
                "description": _normalize_text(description, limit=MCP_DESCRIPTION_MAX_LENGTH),
                "input_schema": input_schema,
                "read_only_hint": (
                    bool(read_only_hint) if isinstance(read_only_hint, bool) else None
                ),
            }
        ),
    )


def descriptor_digest(descriptor: Mapping[str, Any]) -> str:
    """SHA-256 over the canonical JSON of a normalized tool descriptor."""

    if not isinstance(descriptor, Mapping):
        raise ValueError("descriptor must be a mapping")
    return hashlib.sha256(_canonical_json(_normalized_json(dict(descriptor))).encode()).hexdigest()


def catalog_descriptor_set_hash(
    entries: Iterable[Sequence[str]],
) -> str:
    """Hash of the effective catalog set.

    ``entries`` yields ``(capability_id, capability_version, descriptor_hash)``
    triples.  Sorting by capability id makes the hash independent of discovery
    order, so repeated discoveries of identical tools do not churn revisions or
    invalidate prompt caches.
    """

    normalized = sorted(
        (str(capability_id), str(version), str(digest))
        for capability_id, version, digest in entries
    )
    return hashlib.sha256(_canonical_json(normalized).encode("utf-8")).hexdigest()


EMPTY_CATALOG_DESCRIPTOR_SET_HASH = catalog_descriptor_set_hash(())


__all__ = [
    "EMPTY_CATALOG_DESCRIPTOR_SET_HASH",
    "MCP_CAPABILITY_ID_MAX_LENGTH",
    "MCP_CAPABILITY_PREFIX",
    "MCP_DESCRIPTION_MAX_LENGTH",
    "MCP_TITLE_MAX_LENGTH",
    "MCP_TOOL_NAME_MAX_LENGTH",
    "canonical_tool_descriptor",
    "capability_version_for_revision",
    "catalog_descriptor_set_hash",
    "descriptor_digest",
    "mcp_capability_id",
    "revision_from_capability_version",
]
