"""工具执行管线：Registry → Schema/大小 → Policy → InvocationIntent → Port。

Runtime 负责在调用前后提交 Journal 事实；本执行器只做调用前的纯校验和
调用后的结果归一，不直接推进 Run 状态。
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from harness_core.contracts.codec import (
    ContractError,
    PayloadTooLargeError,
    canonical_json_bytes,
    check_payload_limit,
    payload_size,
)
from harness_core.contracts.events import strip_sensitive_payload_fields
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.models import ToolProposal
from harness_core.contracts.reconciliation import (
    ReconciliationObservation,
    ReconciliationOutcome,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    EffectClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.policy.authorization import ToolPolicy
from harness_core.policy.digests import ApprovalDigestError, approval_digest, normalize_arguments
from harness_core.ports.artifacts import ToolResultArtifactPort
from harness_core.ports.identity import DelegationVerifier
from harness_core.ports.tools import (
    CapabilityRegistry,
    ToolExecutionPort,
    ToolReconciliationPort,
)
from harness_core.tools.artifacts import store_artifact
from harness_core.tools.ask_user import ASK_USER_CAPABILITY_ID
from harness_core.tools.reconciliation import normalize_reconciliation_observation
from harness_core.tools.validation import ToolArgumentException, validate_arguments

logger = logging.getLogger(__name__)

# Adapter-declared rejections that prove no external effect was attempted. A
# write adapter reporting one of these has decided the call before its side
# effect, so the Runtime may surface a plain failure instead of parking the Run
# in WAITING_RECONCILIATION for a result that can never be queried.
_DECLARED_NO_EFFECT_CATEGORIES = frozenset(
    {
        ToolErrorCategory.VALIDATION,
        ToolErrorCategory.AUTHORIZATION,
        ToolErrorCategory.NOT_FOUND,
        ToolErrorCategory.BUDGET,
    }
)


@dataclass(frozen=True, slots=True, kw_only=True)
class PreparedTool:
    definition: CapabilityDefinition
    invocation: ToolInvocation
    requires_approval: bool = False
    approval_granted: bool = False
    approval_bypassed: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolRejection:
    reason_code: str
    error_category: ToolErrorCategory


class ReconciliationUnavailable(RuntimeError):
    """The capability declares a query contract but no query adapter is wired."""


class ToolExecutor:
    def __init__(
        self,
        *,
        registry: CapabilityRegistry,
        policy: ToolPolicy,
        port: ToolExecutionPort,
        reconciliation_port: ToolReconciliationPort | None = None,
        delegation_verifier: DelegationVerifier | None = None,
        artifact_store: ToolResultArtifactPort | None = None,
    ) -> None:
        self._registry = registry
        self._policy = policy
        self._port = port
        self._reconciliation_port = reconciliation_port
        self._delegation_verifier = delegation_verifier
        self._artifact_store = artifact_store

    def prepare(
        self,
        *,
        proposal: ToolProposal,
        context: ExecutionContext,
        invocation_id: str,
        step_id: str,
        model_call_id: str,
        idempotency_key: str,
        approval_bypassed: bool = False,
    ) -> PreparedTool | ToolRejection:
        definition = self._registry.get(
            proposal.capability_id,
            proposal.capability_version,
            proposal.action_id,
        )
        if definition is None:
            return ToolRejection(
                reason_code="unknown_capability",
                error_category=ToolErrorCategory.NOT_FOUND,
            )
        if not self._interaction_is_builtin(definition):
            return ToolRejection(
                reason_code="interaction_capability_not_permitted",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        if context.delegation_ref is not None and self._delegation_verifier is None:
            return ToolRejection(
                reason_code="delegation_verifier_unavailable",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        try:
            arguments = normalize_arguments(definition.input_schema, proposal.arguments)
            check_payload_limit(
                arguments,
                limit=definition.input_bounds,
                label="tool arguments",
            )
        except (PayloadTooLargeError, ApprovalDigestError, ContractError):
            return ToolRejection(
                reason_code="invalid_arguments",
                error_category=ToolErrorCategory.VALIDATION,
            )
        decision = self._policy.authorize(definition, context, approval_bypassed=approval_bypassed)
        if not decision.allowed and not decision.approval_required:
            return ToolRejection(
                reason_code=decision.reason_code or "policy_denied",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        try:
            invocation = ToolInvocation(
                invocation_id=invocation_id,
                run_id=context.run_id,
                step_id=step_id,
                model_call_id=model_call_id,
                capability_id=proposal.capability_id,
                capability_version=proposal.capability_version,
                action_id=proposal.action_id,
                arguments=arguments,
                trusted_principal_id=context.principal_id,
                trusted_tenant_id=context.tenant_id,
                trusted_scopes=context.scopes,
                idempotency_key=idempotency_key,
                trusted_principal_kind=context.principal_kind,
                trusted_authorization_subject_ref=context.authorization_subject_ref,
                trusted_delegation_ref=context.delegation_ref,
                deadline=context.deadline,
            )
        except ContractError:
            return ToolRejection(
                reason_code="invalid_arguments",
                error_category=ToolErrorCategory.VALIDATION,
            )
        return PreparedTool(
            definition=definition,
            invocation=invocation,
            requires_approval=decision.approval_required,
            approval_bypassed=approval_bypassed,
        )

    def prepare_existing(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
        *,
        approval_granted: bool,
        approval_bypassed: bool = False,
    ) -> PreparedTool | ToolRejection:
        definition = self._registry.get(
            invocation.capability_id,
            invocation.capability_version,
            invocation.action_id,
        )
        if definition is None:
            return ToolRejection(
                reason_code="capability_changed",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        if not self._interaction_is_builtin(definition):
            return ToolRejection(
                reason_code="interaction_capability_not_permitted",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        if (
            invocation.run_id != context.run_id
            or invocation.trusted_principal_id != context.principal_id
            or invocation.trusted_principal_kind != context.principal_kind
            or invocation.trusted_authorization_subject_ref != context.authorization_subject_ref
            or invocation.trusted_delegation_ref != context.delegation_ref
            or invocation.trusted_tenant_id != context.tenant_id
            or invocation.trusted_scopes != context.scopes
        ):
            return ToolRejection(
                reason_code="invocation_owner_changed",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        try:
            normalized = normalize_arguments(definition.input_schema, invocation.arguments)
            if approval_digest(normalized) != approval_digest(invocation.arguments):
                return ToolRejection(
                    reason_code="invocation_arguments_changed",
                    error_category=ToolErrorCategory.VALIDATION,
                )
            check_payload_limit(
                normalized,
                limit=definition.input_bounds,
                label="tool arguments",
            )
        except (PayloadTooLargeError, ApprovalDigestError, ContractError):
            return ToolRejection(
                reason_code="invalid_arguments",
                error_category=ToolErrorCategory.VALIDATION,
            )
        decision = self._policy.authorize(
            definition,
            context,
            approved=approval_granted,
            approval_bypassed=approval_bypassed,
        )
        if not decision.allowed or decision.approval_required:
            return ToolRejection(
                reason_code=decision.reason_code or "policy_denied",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        if approval_granted and invocation.approval_ref is None:
            return ToolRejection(
                reason_code="approval_reference_missing",
                error_category=ToolErrorCategory.AUTHORIZATION,
            )
        return PreparedTool(
            definition=definition,
            invocation=invocation,
            approval_granted=approval_granted,
            approval_bypassed=approval_bypassed,
        )

    async def execute(
        self,
        prepared: PreparedTool,
        context: ExecutionContext,
    ) -> ToolResult:
        invocation = prepared.invocation
        if not self._invocation_matches_context(invocation, context):
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="invocation_identity_changed",
                effect_started=False,
            )
        if not await self._delegation_is_current(context):
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="delegation_not_current",
                effect_started=False,
            )
        decision = self._policy.authorize(
            prepared.definition,
            context,
            approved=prepared.approval_granted and invocation.approval_ref is not None,
            approval_bypassed=prepared.approval_bypassed,
        )
        if not decision.allowed or decision.approval_required:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code=decision.reason_code or "policy_denied",
                effect_started=False,
            )
        if prepared.definition.effect_class is EffectClass.INTERACTION:
            # INTERACTION is owned by the Runtime: it commits a question and
            # suspends instead of ever reaching an external execution port.
            return self._failed(invocation, "interaction_requires_runtime")
        try:
            result = await self._port.invoke(invocation, context)
        except PayloadTooLargeError:
            return self._invalid_or_unknown(prepared, "output_too_large")
        except ContractError:
            return self._invalid_or_unknown(prepared, "invalid_tool_result")
        except Exception:
            return self._uncertain_or_failed(prepared, "tool_adapter_error")
        if result.invocation_id != invocation.invocation_id or result.attempt != invocation.attempt:
            return self._invalid_or_unknown(prepared, "invalid_tool_result")
        if result.status is ToolStatus.UNKNOWN_OUTCOME:
            return result
        if (
            prepared.definition.effect_class is not EffectClass.READ
            and result.status is not ToolStatus.SUCCEEDED
            and not self._is_definite_failure(result)
        ):
            return self._unknown(
                invocation,
                "effect_outcome_uncertain",
                artifact=self._artifact_fields(result),
            )
        if result.status is ToolStatus.SUCCEEDED:
            assert result.output is not None
            output_size = payload_size(result.output)
            invalid_error: str | None = None
            try:
                validate_arguments(prepared.definition.output_schema, result.output)
            except (ContractError, ToolArgumentException):
                invalid_error = "invalid_tool_result"
            if invalid_error is None and output_size > prepared.definition.output_bounds:
                invalid_error = "output_too_large"
            if invalid_error is not None:
                # The projection would drop the payload; keep the scrubbed
                # original behind an Artifact reference when a store is wired.
                artifact = await self._capture_artifact(
                    prepared,
                    result.output,
                    capture_reason=(
                        "output_too_large"
                        if invalid_error == "output_too_large"
                        else "output_invalid"
                    ),
                )
                return self._invalid_or_unknown(prepared, invalid_error, artifact=artifact)
        return result

    async def query_outcome(
        self,
        prepared: PreparedTool,
        context: ExecutionContext,
    ) -> ReconciliationObservation:
        """Query an uncertain effect after rechecking current authorization."""

        if self._reconciliation_port is None:
            raise ReconciliationUnavailable("no tool reconciliation adapter is configured")
        invocation = prepared.invocation
        if not self._invocation_matches_context(invocation, context):
            raise PermissionError("invocation identity does not match the trusted context")
        if not await self._delegation_is_current(context):
            raise PermissionError("delegation is no longer current")
        decision = self._policy.authorize(
            prepared.definition,
            context,
            approved=prepared.approval_granted and invocation.approval_ref is not None,
            approval_bypassed=prepared.approval_bypassed,
        )
        if not decision.allowed or decision.approval_required:
            raise PermissionError(decision.reason_code or "policy_denied")
        try:
            observation = await asyncio.wait_for(
                self._reconciliation_port.query_outcome(invocation, context),
                timeout=prepared.definition.timeout_seconds,
            )
        except Exception:
            return ReconciliationObservation(
                invocation_id=invocation.invocation_id,
                outcome=ReconciliationOutcome.UNKNOWN,
            )
        return normalize_reconciliation_observation(
            observation,
            invocation_id=invocation.invocation_id,
            output_schema=prepared.definition.output_schema,
            output_bounds=prepared.definition.output_bounds,
        )

    @staticmethod
    def _interaction_is_builtin(definition: CapabilityDefinition) -> bool:
        if definition.effect_class is not EffectClass.INTERACTION:
            return True
        return definition.capability_id == ASK_USER_CAPABILITY_ID

    @staticmethod
    def _invocation_matches_context(
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> bool:
        return (
            invocation.run_id == context.run_id
            and invocation.trusted_principal_id == context.principal_id
            and invocation.trusted_principal_kind == context.principal_kind
            and invocation.trusted_authorization_subject_ref == context.authorization_subject_ref
            and invocation.trusted_delegation_ref == context.delegation_ref
            and invocation.trusted_tenant_id == context.tenant_id
            and invocation.trusted_scopes == context.scopes
        )

    async def _delegation_is_current(self, context: ExecutionContext) -> bool:
        if context.delegation_ref is None:
            return True
        verifier = self._delegation_verifier
        if verifier is None:
            return False
        try:
            return await verifier.is_current(context)
        except Exception:
            return False

    def _failed(self, invocation: ToolInvocation, error_code: str) -> ToolResult:
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.FAILED,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.INTERNAL,
            error_code=error_code,
            retryable=False,
            effect_started=False,
        )

    @staticmethod
    def _is_definite_failure(result: ToolResult) -> bool:
        """Whether a non-successful effectful result has a known outcome."""

        if result.status not in {ToolStatus.FAILED, ToolStatus.REJECTED}:
            return False
        if result.effect_started is False or result.explicit_rejection is True:
            # The adapter observed a trusted pre-send failure (for example a
            # connection that was never established) or an explicit refusal
            # after sending. Keep the concrete failure instead of turning it
            # into an unknown outcome; the latter still counts against quota.
            return True
        return result.error_category in _DECLARED_NO_EFFECT_CATEGORIES

    def _uncertain_or_failed(self, prepared: PreparedTool, error_code: str) -> ToolResult:
        if prepared.definition.effect_class is not EffectClass.READ:
            return self._unknown(prepared.invocation, error_code)
        return self._failed(prepared.invocation, error_code)

    def _invalid_or_unknown(
        self,
        prepared: PreparedTool,
        error_code: str,
        *,
        artifact: Mapping[str, Any] | None = None,
    ) -> ToolResult:
        if prepared.definition.effect_class is not EffectClass.READ:
            return self._unknown(prepared.invocation, error_code, artifact=artifact)
        return ToolResult(
            invocation_id=prepared.invocation.invocation_id,
            status=ToolStatus.FAILED,
            attempt=prepared.invocation.attempt,
            error_category=ToolErrorCategory.VALIDATION,
            error_code=error_code,
            **dict(artifact or {}),
        )

    @staticmethod
    def _artifact_fields(result: ToolResult) -> dict[str, Any]:
        if result.artifact_ref is not None:
            return {
                "artifact_ref": result.artifact_ref,
                "artifact_bytes": result.artifact_bytes,
                "artifact_preview": result.artifact_preview,
            }
        if result.artifact_error is not None:
            return {"artifact_error": result.artifact_error}
        return {}

    async def _capture_artifact(
        self,
        prepared: PreparedTool,
        output: Mapping[str, Any],
        *,
        capture_reason: str,
    ) -> dict[str, Any]:
        """Keep the scrubbed original behind an Artifact ref, or a safe error code."""

        content = canonical_json_bytes(strip_sensitive_payload_fields(output)).decode("utf-8")
        invocation = prepared.invocation
        return await store_artifact(
            self._artifact_store,
            run_id=invocation.run_id,
            invocation_id=invocation.invocation_id,
            tenant_id=invocation.trusted_tenant_id,
            principal_id=invocation.trusted_principal_id,
            content=content,
            capture_reason=capture_reason,
        )

    @staticmethod
    def _unknown(
        invocation: ToolInvocation,
        error_code: str,
        *,
        artifact: Mapping[str, Any] | None = None,
    ) -> ToolResult:
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.UNKNOWN_OUTCOME,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
            error_code=error_code,
            **dict(artifact or {}),
        )


__all__ = ["PreparedTool", "ToolExecutor", "ToolRejection"]
