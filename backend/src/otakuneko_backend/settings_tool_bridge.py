"""Deterministic Policy and ToolExecutionPort bridge for open_settings / edit_settings.

Enforces ADR-0051 invariants:
- No save/apply/delete/clear settings tool is ever registered or allowed.
- Regardless of Run permission mode (manual, auto, or full_access / approval_bypassed),
  edit_settings is deterministically denied without an active SettingsEditGrant.
- open_settings is strictly allowlisted, zero-write, and returns no secrets.
- edit_settings validates grant binding/version/fields and advances draft_version only,
  never writing to user_settings.
"""

from __future__ import annotations

from collections.abc import Callable

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.policy.authorization import PolicyDecision, ToolPolicy
from harness_core.ports.tools import ToolExecutionPort
from otakuneko_services.contracts import ServiceError
from otakuneko_services.settings_tools import (
    SettingsEditGrantService,
    build_open_settings_result,
    validate_open_settings_args,
)

OPEN_SETTINGS_CAPABILITY_ID = "settings.open"
OPEN_SETTINGS_ACTION_ID = "open_settings"
EDIT_SETTINGS_CAPABILITY_ID = "settings.edit"
EDIT_SETTINGS_ACTION_ID = "edit_settings"
SETTINGS_TOOL_VERSION = "1.0.0"

_FORBIDDEN_SETTINGS_CAPABILITY_IDS = frozenset(
    {
        "settings.save",
        "settings.apply",
        "settings.update",
        "settings.delete",
        "account.delete",
        "account.clear_data",
    }
)
_FORBIDDEN_SETTINGS_ACTION_IDS = frozenset(
    {
        "save_settings",
        "apply_settings",
        "update_settings",
        "delete_settings",
        "delete_account",
        "clear_personal_data",
    }
)

OPEN_SETTINGS_CAPABILITY = CapabilityDefinition(
    capability_id=OPEN_SETTINGS_CAPABILITY_ID,
    capability_version=SETTINGS_TOOL_VERSION,
    action_id=OPEN_SETTINGS_ACTION_ID,
    description=(
        "Open a trusted settings card or page by allowlisted target_id. "
        "Zero side effects; cannot preselect values or save settings."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "target_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "focus_section": {"type": "string", "minLength": 1, "maxLength": 64},
        },
        "required": ["target_id"],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "card_id": {"type": "string"},
            "target_id": {"type": "string"},
            "mode": {"type": "string"},
            "route": {"type": "string"},
            "label": {"type": "string"},
            "allowed_draft_fields": {"type": "array", "items": {"type": "string"}},
            "focus_section": {"type": "string"},
            "status_summary": {"type": "string"},
        },
        "required": ["card_id", "target_id", "mode", "route", "label", "allowed_draft_fields"],
        "additionalProperties": False,
    },
    effect_class=EffectClass.READ,
    risk_class=RiskClass.LOW,
    permission_requirements=("settings.read",),
    timeout_seconds=10.0,
    retry_class=RetryClass.READ_ONLY_RETRY,
    idempotency_requirement=IdempotencyRequirement.NONE,
    concurrency_class=ConcurrencyClass.PARALLEL_SAFE,
)

EDIT_SETTINGS_CAPABILITY = CapabilityDefinition(
    capability_id=EDIT_SETTINGS_CAPABILITY_ID,
    capability_version=SETTINGS_TOOL_VERSION,
    action_id=EDIT_SETTINGS_ACTION_ID,
    description=(
        "Update draft-only fields on an open settings card under an active "
        "user-issued SettingsEditGrant. Never persists settings or triggers side effects."
    ),
    input_schema={
        "type": "object",
        "properties": {
            "card_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "draft_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "expected_draft_version": {"type": "integer", "minimum": 1},
            "grant_id": {"type": "string", "minLength": 1, "maxLength": 128},
            "patch": {"type": "object", "additionalProperties": True},
        },
        "required": [
            "card_id",
            "draft_id",
            "expected_draft_version",
            "grant_id",
            "patch",
        ],
        "additionalProperties": False,
    },
    output_schema={
        "type": "object",
        "properties": {
            "grant_id": {"type": "string"},
            "card_id": {"type": "string"},
            "draft_id": {"type": "string"},
            "target_id": {"type": "string"},
            "draft_version": {"type": "integer"},
            "updated_fields": {"type": "array", "items": {"type": "string"}},
            "diff": {"type": "object", "additionalProperties": True},
            "persisted": {"type": "boolean"},
        },
        "required": [
            "grant_id",
            "card_id",
            "draft_id",
            "target_id",
            "draft_version",
            "updated_fields",
            "diff",
            "persisted",
        ],
        "additionalProperties": False,
    },
    effect_class=EffectClass.WRITE,
    risk_class=RiskClass.MEDIUM,
    permission_requirements=("settings.write",),
    approval_policy_ref="settings_edit_grant",
    timeout_seconds=10.0,
    retry_class=RetryClass.NO_RETRY,
    idempotency_requirement=IdempotencyRequirement.REQUIRED,
    concurrency_class=ConcurrencyClass.SERIAL,
)

SETTINGS_CAPABILITIES: tuple[CapabilityDefinition, ...] = (
    OPEN_SETTINGS_CAPABILITY,
    EDIT_SETTINGS_CAPABILITY,
)


class SettingsToolPolicy(ToolPolicy):
    """Deterministic grant gate enforced identically across manual/auto/full_access."""

    def __init__(
        self,
        inner: ToolPolicy | None = None,
        *,
        grant_service: SettingsEditGrantService,
        edit_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._inner = inner if inner is not None else ToolPolicy()
        self._grant_service = grant_service
        self._edit_enabled = edit_enabled

    def authorize(
        self,
        definition: CapabilityDefinition,
        context: ExecutionContext,
        *,
        approved: bool = False,
        approval_bypassed: bool = False,
    ) -> PolicyDecision:
        if (
            definition.capability_id in _FORBIDDEN_SETTINGS_CAPABILITY_IDS
            or definition.action_id in _FORBIDDEN_SETTINGS_ACTION_IDS
        ):
            return PolicyDecision.deny("settings_save_tool_forbidden")

        if definition.capability_id == EDIT_SETTINGS_CAPABILITY_ID:
            # Never bypass SettingsEditGrant, even when approval_bypassed=True
            # (full_access mode) or approved=True.
            if self._edit_enabled is not None and not self._edit_enabled():
                return PolicyDecision.deny("settings_edit_disabled")
            if not context.allows_capability(definition.capability_id):
                return PolicyDecision.deny("capability_not_allowed")
            missing = set(definition.permission_requirements) - set(context.scopes)
            if missing:
                return PolicyDecision.deny("missing_scope")
            if context.run_kind != "conversation" or not context.session_id:
                return PolicyDecision.deny("settings_edit_grant_required")
            owner_ref = context.authorization_subject_ref or context.principal_id
            try:
                has_grant = self._grant_service.has_active_grant_for_session(
                    tenant_id=context.tenant_id,
                    owner_ref=owner_ref,
                    session_id=context.session_id,
                )
            except Exception:
                return PolicyDecision.deny("settings_edit_grant_unavailable")
            if not has_grant:
                return PolicyDecision.deny("settings_edit_grant_required")
            return PolicyDecision.allow()

        return self._inner.authorize(
            definition,
            context,
            approved=approved,
            approval_bypassed=approval_bypassed,
        )


def _error_category_for_service_code(code: str) -> ToolErrorCategory:
    if code in {
        "grant_invalid",
        "grant_revoked",
        "grant_expired",
        "grant_consumed",
        "grant_field_not_allowed",
        "grant_target_not_editable",
        "permission_denied",
        "settings_edit_disabled",
    }:
        return ToolErrorCategory.AUTHORIZATION
    if code in {"settings_target_not_found", "not_found"}:
        return ToolErrorCategory.NOT_FOUND
    return ToolErrorCategory.VALIDATION


class SettingsToolExecutionBridge(ToolExecutionPort):
    """ToolExecutionPort bridge for open_settings and edit_settings."""

    def __init__(
        self,
        grant_service: SettingsEditGrantService,
        *,
        fallback: ToolExecutionPort | None = None,
        visible_targets: Callable[[ExecutionContext], frozenset[str] | None] | None = None,
        edit_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._grant_service = grant_service
        self._fallback = fallback
        self._visible_targets = visible_targets
        self._edit_enabled = edit_enabled

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        if invocation.capability_id == OPEN_SETTINGS_CAPABILITY_ID:
            return self._invoke_open_settings(invocation, context)
        if invocation.capability_id == EDIT_SETTINGS_CAPABILITY_ID:
            return self._invoke_edit_settings(invocation, context)
        if self._fallback is not None:
            return await self._fallback.invoke(invocation, context)
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.REJECTED,
            attempt=invocation.attempt,
            error_category=ToolErrorCategory.NOT_FOUND,
            error_code="unknown_capability",
            effect_started=False,
        )

    def _invoke_open_settings(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        try:
            visible = self._visible_targets(context) if self._visible_targets is not None else None
            spec, focus_section = validate_open_settings_args(
                invocation.arguments,
                visible_targets=visible,
            )
            output = build_open_settings_result(spec, focus_section=focus_section)
        except ServiceError as exc:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=_error_category_for_service_code(exc.code),
                error_code=exc.code,
                effect_started=False,
            )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
        )

    def _invoke_edit_settings(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        if self._edit_enabled is not None and not self._edit_enabled():
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="settings_edit_disabled",
                effect_started=False,
            )
        if context.run_kind != "conversation" or not context.session_id:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.AUTHORIZATION,
                error_code="settings_edit_grant_required",
                effect_started=False,
            )
        args = invocation.arguments
        expected_keys = {
            "card_id",
            "draft_id",
            "expected_draft_version",
            "grant_id",
            "patch",
        }
        if set(args) != expected_keys:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.VALIDATION,
                error_code="invalid_arguments",
                effect_started=False,
            )
        owner_ref = context.authorization_subject_ref or context.principal_id
        try:
            output = self._grant_service.validate_and_advance_grant(
                tenant_id=context.tenant_id,
                owner_ref=owner_ref,
                grant_id=args["grant_id"],
                session_id=context.session_id,
                card_id=args["card_id"],
                draft_id=args["draft_id"],
                expected_draft_version=args["expected_draft_version"],
                patch=args["patch"],
            )
        except ServiceError as exc:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.REJECTED,
                attempt=invocation.attempt,
                error_category=_error_category_for_service_code(exc.code),
                error_code=exc.code,
                effect_started=False,
            )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
        )


def create_settings_tool_bundle(
    grant_service: SettingsEditGrantService,
    *,
    inner_policy: ToolPolicy | None = None,
    fallback_port: ToolExecutionPort | None = None,
    visible_targets: Callable[[ExecutionContext], frozenset[str] | None] | None = None,
    edit_enabled: Callable[[], bool] | None = None,
) -> tuple[tuple[CapabilityDefinition, ...], SettingsToolPolicy, SettingsToolExecutionBridge]:
    """Factory returning (capabilities, policy, execution_bridge) for host wiring."""

    policy = SettingsToolPolicy(
        inner_policy,
        grant_service=grant_service,
        edit_enabled=edit_enabled,
    )
    bridge = SettingsToolExecutionBridge(
        grant_service,
        fallback=fallback_port,
        visible_targets=visible_targets,
        edit_enabled=edit_enabled,
    )
    return SETTINGS_CAPABILITIES, policy, bridge


__all__ = [
    "EDIT_SETTINGS_ACTION_ID",
    "EDIT_SETTINGS_CAPABILITY",
    "EDIT_SETTINGS_CAPABILITY_ID",
    "OPEN_SETTINGS_ACTION_ID",
    "OPEN_SETTINGS_CAPABILITY",
    "OPEN_SETTINGS_CAPABILITY_ID",
    "SETTINGS_CAPABILITIES",
    "SETTINGS_TOOL_VERSION",
    "SettingsToolExecutionBridge",
    "SettingsToolPolicy",
    "create_settings_tool_bundle",
]
