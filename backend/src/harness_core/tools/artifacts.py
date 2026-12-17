"""Best-effort capture of a lost ToolResult original as a retrievable Artifact.

Only the pre-commit capture sites use this helper: the Journal commit has not
happened yet, so a failed store is reported with a safe error code instead of
pretending the original was kept losslessly.
"""

from __future__ import annotations

import logging
from typing import Any

from harness_core.contracts.artifacts import (
    ARTIFACT_ERROR_STORE_FAILED,
    ARTIFACT_ERROR_TOO_LARGE,
    ARTIFACT_MEDIA_TYPE_JSON,
    MAX_TOOL_ARTIFACT_BYTES,
    ArtifactError,
    ToolResultArtifactDraft,
    artifact_byte_size,
    artifact_digest,
    artifact_ref_for,
    make_artifact_preview,
)
from harness_core.ports.artifacts import ToolResultArtifactPort

logger = logging.getLogger(__name__)


async def store_artifact(
    store: ToolResultArtifactPort | None,
    *,
    run_id: str,
    invocation_id: str,
    tenant_id: str,
    principal_id: str,
    content: str,
    capture_reason: str,
    media_type: str = ARTIFACT_MEDIA_TYPE_JSON,
) -> dict[str, Any]:
    """Store ``content`` and return ToolResult artifact fields, or a safe error."""

    if store is None:
        return {}
    byte_size = artifact_byte_size(content)
    if byte_size > MAX_TOOL_ARTIFACT_BYTES:
        return {"artifact_error": ARTIFACT_ERROR_TOO_LARGE}
    sha256 = artifact_digest(content)
    draft = ToolResultArtifactDraft(
        artifact_ref=artifact_ref_for(content),
        run_id=run_id,
        invocation_id=invocation_id,
        tenant_id=tenant_id,
        principal_id=principal_id,
        capture_reason=capture_reason,
        media_type=media_type,
        byte_size=byte_size,
        sha256=sha256,
        preview=make_artifact_preview(content),
        content=content,
    )
    try:
        stored = await store.store(draft)
    except ArtifactError as error:
        return {"artifact_error": error.code}
    except Exception:
        logger.warning(
            "tool result artifact store failed: invocation_id=%s",
            invocation_id,
            exc_info=True,
        )
        return {"artifact_error": ARTIFACT_ERROR_STORE_FAILED}
    return {
        "artifact_ref": stored.artifact_ref,
        "artifact_bytes": stored.byte_size,
        "artifact_preview": stored.preview,
    }


__all__ = ["store_artifact"]
