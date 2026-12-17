"""ToolResult 原文 Artifact 契约：投影会丢失原文时的派生存储。

Artifact 不是 Journal 事实：它只保存「Observation/Journal 投影会丢掉的原文」，
由 ``ToolResultArtifactPort`` 持久化，并在可信授权下按引用分页回读。
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from typing import Any

from harness_core.contracts.codec import (
    ContractValidationError,
    require_int,
    require_non_empty_str,
    require_optional_str,
)

MAX_TOOL_ARTIFACT_BYTES = 1_048_576
MAX_RUN_ARTIFACT_BYTES = 8_388_608
MAX_ARTIFACT_PREVIEW_CHARS = 512
MAX_ARTIFACT_READ_CHARS = 4_000
DEFAULT_ARTIFACT_READ_CHARS = 4_000
ARTIFACT_REF_PREFIX = "artifact:sha256:"
ARTIFACT_MEDIA_TYPE_JSON = "application/json"
TOOL_RESULT_READ_CAPABILITY_ID = "tool_result.read"
SESSION_EXPAND_CAPABILITY_ID = "session.conversation.expand"

ARTIFACT_ERROR_TOO_LARGE = "artifact_too_large"
ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED = "artifact_run_quota_exceeded"
ARTIFACT_ERROR_STORE_FAILED = "artifact_store_failed"
ARTIFACT_ERROR_UNAVAILABLE = "artifact_unavailable"

ARTIFACT_CAPTURE_REASONS = frozenset(
    {
        "output_too_large",
        "output_invalid",
        "adapter_truncated",
        "adapter_failed",
        "non_replayable_result",
        "write_receipt",
    }
)

_ARTIFACT_REF_PATTERN = re.compile(r"^artifact:sha256:[0-9a-f]{64}$")


class ArtifactError(RuntimeError):
    """A safe, machine-readable Artifact failure (never carries the payload)."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def artifact_digest(content: str) -> str:
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def artifact_ref_for(content: str) -> str:
    return f"{ARTIFACT_REF_PREFIX}{artifact_digest(content)}"


def is_artifact_ref(value: Any) -> bool:
    return isinstance(value, str) and _ARTIFACT_REF_PATTERN.fullmatch(value) is not None


def artifact_byte_size(content: str) -> int:
    return len(content.encode("utf-8"))


def make_artifact_preview(content: str) -> str:
    if len(content) <= MAX_ARTIFACT_PREVIEW_CHARS:
        return content
    return content[:MAX_ARTIFACT_PREVIEW_CHARS] + "…"


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolResultArtifactDraft:
    """One captured original payload, addressed by its sha256."""

    artifact_ref: str
    run_id: str
    invocation_id: str
    tenant_id: str
    principal_id: str
    capture_reason: str
    media_type: str
    byte_size: int
    sha256: str
    preview: str
    content: str
    created_at: str | None = None

    def __post_init__(self) -> None:
        if not is_artifact_ref(self.artifact_ref):
            raise ContractValidationError("artifact_ref must be artifact:sha256:<64 hex>")
        for name in (
            "run_id",
            "invocation_id",
            "tenant_id",
            "principal_id",
            "media_type",
            "sha256",
            "content",
        ):
            require_non_empty_str(getattr(self, name), name)
        if self.capture_reason not in ARTIFACT_CAPTURE_REASONS:
            raise ContractValidationError("unsupported artifact capture reason")
        expected_sha256 = artifact_digest(self.content)
        if self.sha256 != expected_sha256:
            raise ContractValidationError("artifact sha256 does not match content")
        if self.artifact_ref != f"{ARTIFACT_REF_PREFIX}{self.sha256}":
            raise ContractValidationError("artifact_ref does not match sha256")
        require_int(self.byte_size, "byte_size", minimum=0)
        if self.byte_size != artifact_byte_size(self.content):
            raise ContractValidationError("artifact byte_size does not match content")
        if (
            not isinstance(self.preview, str)
            or not self.preview
            or len(self.preview) > MAX_ARTIFACT_PREVIEW_CHARS + 1
        ):
            raise ContractValidationError("artifact preview is outside its bounded contract")
        require_optional_str(self.created_at, "created_at")


@dataclass(frozen=True, slots=True, kw_only=True)
class StoredToolResultArtifact:
    """An Artifact as read back from storage (content included; caller authorizes)."""

    artifact_ref: str
    run_id: str
    invocation_id: str
    tenant_id: str
    principal_id: str
    capture_reason: str
    media_type: str
    byte_size: int
    sha256: str
    preview: str
    content: str
    created_at: str

    def __post_init__(self) -> None:
        if not is_artifact_ref(self.artifact_ref):
            raise ContractValidationError("artifact_ref must be artifact:sha256:<64 hex>")
        for name in ("run_id", "invocation_id", "tenant_id", "principal_id", "created_at"):
            require_non_empty_str(getattr(self, name), name)
        require_int(self.byte_size, "byte_size", minimum=0)


__all__ = [
    "ARTIFACT_CAPTURE_REASONS",
    "ARTIFACT_ERROR_RUN_QUOTA_EXCEEDED",
    "ARTIFACT_ERROR_STORE_FAILED",
    "ARTIFACT_ERROR_TOO_LARGE",
    "ARTIFACT_ERROR_UNAVAILABLE",
    "ARTIFACT_MEDIA_TYPE_JSON",
    "ARTIFACT_REF_PREFIX",
    "ArtifactError",
    "DEFAULT_ARTIFACT_READ_CHARS",
    "MAX_ARTIFACT_PREVIEW_CHARS",
    "MAX_ARTIFACT_READ_CHARS",
    "MAX_RUN_ARTIFACT_BYTES",
    "MAX_TOOL_ARTIFACT_BYTES",
    "SESSION_EXPAND_CAPABILITY_ID",
    "StoredToolResultArtifact",
    "TOOL_RESULT_READ_CAPABILITY_ID",
    "ToolResultArtifactDraft",
    "artifact_byte_size",
    "artifact_digest",
    "artifact_ref_for",
    "is_artifact_ref",
    "make_artifact_preview",
]
