"""ModelGateway adapter for bounded, tool-free approval review."""

from __future__ import annotations

import json
from collections.abc import Mapping
from typing import Any

from harness_core.context.builder import ContextBuilder
from harness_core.contracts.approval_reviewer import (
    ApprovalReviewDecision,
    ApprovalReviewRequest,
    ApprovalReviewResult,
)
from harness_core.contracts.context import ContextSnapshot
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinishReason,
    ModelRequest,
)
from harness_core.ports.approval_reviewer import ApprovalReviewer
from harness_core.ports.models import ModelGateway

_REVIEWER_PROMPT_VERSION = "approval-review-v1"
_REVIEW_SCHEMA: Mapping[str, Any] = {
    "type": "object",
    "properties": {
        "decision": {"type": "string", "enum": ["approve", "escalate"]},
        "reason": {"type": "string", "maxLength": 1000},
    },
    "required": ["decision"],
    "additionalProperties": False,
}


class ModelGatewayApprovalReviewer(ApprovalReviewer):
    """Run an isolated reviewer request through the configured model gateway."""

    def __init__(self, model: ModelGateway) -> None:
        self._model = model

    @property
    def reviewer_id(self) -> str:
        try:
            provider_id = self._model.provider_id
        except (AttributeError, ValueError):
            # A BYOK-only deployment starts from the unbound placeholder model
            # whose endpoint stays empty until a Run binds its target. The
            # reviewer id is static assembly metadata, so use the placeholder
            # provider instead of failing host startup over the empty endpoint.
            # Scripted test models may also omit the ``provider_id`` property.
            provider_id = "browser-byok"
        return f"{provider_id}:approval-review"

    @property
    def reviewer_version(self) -> str:
        return _REVIEWER_PROMPT_VERSION

    async def review(self, request: ApprovalReviewRequest) -> ApprovalReviewResult:
        snapshot = ContextSnapshot.from_dict(request.context_snapshot)
        capabilities = self._model.capabilities
        # Generic JSON mode cannot accept a schema; ask for a JSON object only.
        json_object_mode = (
            capabilities.supports_structured_output
            and getattr(capabilities, "structured_output_mode", None) == "json_object"
        )
        model_request = ModelRequest(
            model_call_id=snapshot.model_call_id,
            run_id=snapshot.run_id,
            trace_id=request.trace_id,
            context_snapshot_ref=snapshot.snapshot_id,
            messages=ContextBuilder.messages_from_snapshot(snapshot),
            tool_definitions=(),
            required_provider_features=(
                frozenset({"structured_output"}) if json_object_mode else frozenset()
            ),
            output_reserve_tokens=snapshot.reserved_output_tokens,
            response_schema=(
                _REVIEW_SCHEMA
                if capabilities.supports_structured_output and not json_object_mode
                else None
            ),
            stream=False,
        )
        response = await self._model.infer(model_request)
        if response.model_call_id != model_request.model_call_id:
            return ApprovalReviewResult(
                decision=ApprovalReviewDecision.ESCALATE,
                reason="review_response_binding_invalid",
            )
        if (
            response.finish_reason is not FinishReason.STOP
            or response.decision.kind is not DecisionKind.FINAL
            or response.decision.final is None
            or response.decision.final.disposition is not Disposition.ANSWERED
        ):
            return ApprovalReviewResult(
                decision=ApprovalReviewDecision.ESCALATE,
                reason="review_response_invalid",
                usage=response.usage,
            )
        try:
            payload = json.loads(response.decision.final.content)
        except (TypeError, ValueError):
            payload = None
        if (
            not isinstance(payload, Mapping)
            or set(payload) - {"decision", "reason"}
            or payload.get("decision") not in {"approve", "escalate"}
            or ("reason" in payload and not isinstance(payload["reason"], str))
        ):
            return ApprovalReviewResult(
                decision=ApprovalReviewDecision.ESCALATE,
                reason="review_output_invalid",
                usage=response.usage,
            )
        reason = payload.get("reason")
        if isinstance(reason, str) and len(reason) > 1000:
            return ApprovalReviewResult(
                decision=ApprovalReviewDecision.ESCALATE,
                reason="review_output_invalid",
                usage=response.usage,
            )
        return ApprovalReviewResult(
            decision=ApprovalReviewDecision(payload["decision"]),
            reason=reason,
            usage=response.usage,
        )


__all__ = ["ModelGatewayApprovalReviewer"]
