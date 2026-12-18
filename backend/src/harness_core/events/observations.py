"""模型可见的工具 Observation：始终是不可信数据。"""

from __future__ import annotations

import json
from dataclasses import dataclass, replace
from typing import Any

from harness_core.contracts.artifacts import TOOL_RESULT_READ_CAPABILITY_ID
from harness_core.contracts.codec import digest_json, to_jsonable, validate_digest
from harness_core.contracts.events import strip_sensitive_payload_fields
from harness_core.contracts.tools import (
    OUTPUT_PROJECTION_VERSION_V2,
    ToolErrorCategory,
    ToolResult,
    ToolStatus,
)

LEGACY_OBSERVATION_PROJECTION_VERSION = "observation-projection-v1"


def project_tool_result_for_observation(result: ToolResult) -> ToolResult:
    """Create the bounded key-scrubbed result persisted and shown to the model."""

    safe_output = None if result.output is None else strip_sensitive_payload_fields(result.output)
    if (
        result.output_projection_version == OUTPUT_PROJECTION_VERSION_V2
        and safe_output == result.output
    ):
        return result
    return replace(
        result,
        output=safe_output,
        output_digest=None,
        output_projection_version=OUTPUT_PROJECTION_VERSION_V2,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class Observation:
    invocation_id: str
    capability_id: str
    action_id: str
    status: ToolStatus
    content: str
    output_digest: str | None = None
    error_code: str | None = None
    projection_version: str = OUTPUT_PROJECTION_VERSION_V2
    observation_digest: str | None = None

    def __post_init__(self) -> None:
        for name in ("invocation_id", "capability_id", "action_id", "content"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} must be a non-empty string")
        if not isinstance(self.status, ToolStatus):
            raise ValueError("status must be a ToolStatus")
        if self.projection_version not in {
            LEGACY_OBSERVATION_PROJECTION_VERSION,
            OUTPUT_PROJECTION_VERSION_V2,
        }:
            raise ValueError("unsupported Observation projection version")
        if self.output_digest is not None:
            validate_digest(self.output_digest, "output_digest")
        if self.error_code is not None and not self.error_code.strip():
            raise ValueError("error_code must be a non-empty string")
        if self.projection_version == OUTPUT_PROJECTION_VERSION_V2:
            expected_digest = digest_json(self._digest_payload())
            if self.observation_digest is not None:
                validate_digest(self.observation_digest, "observation_digest")
                if self.observation_digest != expected_digest:
                    raise ValueError("observation_digest does not match the safe projection")
            object.__setattr__(self, "observation_digest", expected_digest)
        elif self.observation_digest is not None:
            raise ValueError("legacy Observation cannot carry a v2 observation_digest")

    def _digest_payload(self) -> dict[str, Any]:
        return {
            "projection_version": self.projection_version,
            "invocation_id": self.invocation_id,
            "capability_id": self.capability_id,
            "action_id": self.action_id,
            "status": self.status.value,
            "content": self.content,
            "output_digest": self.output_digest,
            "error_code": self.error_code,
        }

    @classmethod
    def from_result(
        cls,
        *,
        capability_id: str,
        action_id: str,
        result: ToolResult,
    ) -> Observation:
        projected = project_tool_result_for_observation(result)
        return cls._from_projected_result(
            capability_id=capability_id,
            action_id=action_id,
            result=projected,
            projection_version=OUTPUT_PROJECTION_VERSION_V2,
        )

    @classmethod
    def from_journal_result(
        cls,
        *,
        capability_id: str,
        action_id: str,
        result: ToolResult,
    ) -> Observation:
        """Reuse a stored projection; preserve unversioned v1 Journal results."""

        if result.output_projection_version is None:
            projection_version = LEGACY_OBSERVATION_PROJECTION_VERSION
        else:
            projection_version = result.output_projection_version
        return cls._from_projected_result(
            capability_id=capability_id,
            action_id=action_id,
            result=result,
            projection_version=projection_version,
        )

    @classmethod
    def _from_projected_result(
        cls,
        *,
        capability_id: str,
        action_id: str,
        result: ToolResult,
        projection_version: str,
    ) -> Observation:
        payload: dict[str, Any] = {"status": result.status.value}
        if result.output is not None:
            payload["output"] = to_jsonable(result.output)
        if result.error_category is not None:
            payload["error_category"] = result.error_category.value
        if result.error_code is not None:
            payload["error_code"] = result.error_code
        if result.artifact_ref is not None:
            payload["artifact"] = {
                "ref": result.artifact_ref,
                "bytes": result.artifact_bytes,
                "preview": result.artifact_preview,
                "read_with": TOOL_RESULT_READ_CAPABILITY_ID,
            }
        elif result.artifact_error is not None:
            payload["artifact_error"] = result.artifact_error
        content = json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        return cls(
            invocation_id=result.invocation_id,
            capability_id=capability_id,
            action_id=action_id,
            status=result.status,
            content=content,
            output_digest=result.output_digest,
            error_code=result.error_code,
            projection_version=projection_version,
        )

    @classmethod
    def rejected(
        cls,
        *,
        invocation_id: str,
        capability_id: str,
        action_id: str,
        error_code: str,
        error_category: ToolErrorCategory,
    ) -> Observation:
        payload = {
            "status": ToolStatus.REJECTED.value,
            "error_category": error_category.value,
            "error_code": error_code,
        }
        return cls(
            invocation_id=invocation_id,
            capability_id=capability_id,
            action_id=action_id,
            status=ToolStatus.REJECTED,
            content=json.dumps(
                payload,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
            error_code=error_code,
        )


__all__ = ["Observation", "project_tool_result_for_observation"]
