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

import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from harness_core.contracts.codec import digest_json
from harness_core.contracts.context import (
    ContextFragment,
    ContextProviderRequest,
    ContextProviderResult,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.events import EventType
from harness_core.contracts.execution import ExecutionContext, RunRequest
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
from harness_core.ports.context_contributor import ContextContributor
from harness_core.ports.tools import ToolExecutionPort
from otakuneko_services.contracts import ServiceError
from otakuneko_services.settings_tools import (
    ALLOWED_OPEN_SETTINGS_TARGETS,
    SettingsEditGrantService,
    build_open_settings_result,
    validate_open_settings_args,
)

if TYPE_CHECKING:
    from harness_core.ports.journal import RunJournalPort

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
        "clear_data",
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
            "patch": {"type": "object", "additionalProperties": True},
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
            "patch",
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
            if not context.allows_capability(definition.capability_id):
                return PolicyDecision.deny("capability_not_allowed")
            missing = set(definition.permission_requirements) - set(context.scopes)
            if missing:
                return PolicyDecision.deny("missing_scope")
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


_MAX_CONTEXT_GRANTS = 8
_SETTINGS_GRANTS_FRAGMENT_REF = "settings_edit_grants"

SettingsRunScopeResolver = Callable[[ExecutionContext, RunRequest], ExecutionContext]
SettingsActionsProjector = Callable[[str], Awaitable[tuple[dict[str, Any], ...]]]


def _format_utc_z(timestamp: str) -> str:
    parsed = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat().replace("+00:00", "Z")


def make_settings_edit_run_scope_resolver(
    grant_service: SettingsEditGrantService,
    *,
    edit_enabled: Callable[[], bool] | None = None,
) -> SettingsRunScopeResolver:
    """Narrow ``settings.edit`` out of a Run unless an active grant exists.

    Enforces ADR-0051: ``edit_settings`` is hidden from the model by default and
    exposed only when the user has issued an active ``SettingsEditGrant`` for the
    current session. Never widens beyond the trusted upper bound.
    """

    def resolve(context: ExecutionContext, request: RunRequest) -> ExecutionContext:
        del request
        if EDIT_SETTINGS_CAPABILITY_ID not in context.capability_allowlist:
            return context
        has_grant = False
        if (
            (edit_enabled is None or edit_enabled())
            and context.run_kind == "conversation"
            and context.session_id
        ):
            owner_ref = context.authorization_subject_ref or context.principal_id
            if owner_ref:
                try:
                    has_grant = grant_service.has_active_grant_for_session(
                        tenant_id=context.tenant_id,
                        owner_ref=owner_ref,
                        session_id=context.session_id,
                    )
                except Exception:
                    has_grant = False
        if has_grant:
            return context
        return replace(
            context,
            capability_allowlist=context.capability_allowlist - {EDIT_SETTINGS_CAPABILITY_ID},
        )

    return resolve


class SettingsGrantContextContributor(ContextContributor):
    """Read-only contributor exposing active user-issued SettingsEditGrant metadata."""

    contributor_id = "otakuneko.settings.grants"
    contributor_version = "1"

    def __init__(
        self,
        grant_service: SettingsEditGrantService,
        *,
        edit_enabled: Callable[[], bool] | None = None,
    ) -> None:
        self._grant_service = grant_service
        self._edit_enabled = edit_enabled

    async def contribute(
        self,
        request: ContextProviderRequest,
        context: ExecutionContext,
    ) -> ContextProviderResult:
        if "context_provider" not in request.source_allowlist:
            return ContextProviderResult()
        if self._edit_enabled is not None and not self._edit_enabled():
            return ContextProviderResult()
        if context.run_kind != "conversation" or not context.session_id:
            return ContextProviderResult()
        owner_ref = context.authorization_subject_ref or context.principal_id
        if not owner_ref:
            return ContextProviderResult()
        active_grants = self._grant_service.list_active_settings_edit_grants_for_session(
            tenant_id=context.tenant_id,
            owner_ref=owner_ref,
            session_id=context.session_id,
        )
        if not active_grants:
            return ContextProviderResult()
        bounded = active_grants[:_MAX_CONTEXT_GRANTS]
        grant_summaries = [
            {
                "grant_id": grant.grant_id,
                "card_id": grant.card_id,
                "draft_id": grant.draft_id,
                "target_id": grant.target_id,
                "allowed_fields": list(grant.allowed_fields),
                "expected_draft_version": grant.draft_version,
            }
            for grant in bounded
        ]
        earliest_expiry = min(
            (_format_utc_z(grant.expires_at) for grant in bounded),
            key=lambda ts: datetime.fromisoformat(ts.replace("Z", "+00:00")),
        )
        content = (
            "Active user-authorized settings draft edit grants for this session. "
            "You may call settings.edit with these exact grant_id, card_id, draft_id, "
            "expected_draft_version, and allowed_fields values to update draft values only. "
            "Draft edits are NOT saved; never claim settings have been saved or persisted. "
            f"Grants={json.dumps(grant_summaries, ensure_ascii=False, separators=(',', ':'))}"
        )
        fragment = ContextFragment(
            source=SourceRef(
                kind=SourceKind.CONTEXT_PROVIDER,
                ref_id=_SETTINGS_GRANTS_FRAGMENT_REF,
            ),
            trust=TrustLabel.AUTHORIZED_DATA,
            content=content,
            source_version=f"settings-grants:{digest_json(grant_summaries)}",
            expires_at=earliest_expiry,
            truncated=len(active_grants) > _MAX_CONTEXT_GRANTS,
        )
        return ContextProviderResult(fragments=(fragment,))


def _non_empty_str(value: object) -> str | None:
    if isinstance(value, str) and value:
        return value
    return None


def _project_open_action(
    *,
    invocation_id: str,
    sequence: int,
    output: Mapping[str, Any],
) -> dict[str, Any] | None:
    card_id = _non_empty_str(output.get("card_id"))
    target_id = _non_empty_str(output.get("target_id"))
    route = _non_empty_str(output.get("route"))
    label = _non_empty_str(output.get("label"))
    if card_id is None or target_id is None or route is None or label is None:
        return None
    spec = ALLOWED_OPEN_SETTINGS_TARGETS.get(target_id)
    if spec is None:
        return None
    raw_fields = output.get("allowed_draft_fields")
    if isinstance(raw_fields, (str, bytes)) or not isinstance(raw_fields, Sequence):
        return None
    allowed_set = set(spec.allowed_draft_fields)
    allowed_draft_fields: list[str] = []
    for field in raw_fields:
        if not isinstance(field, str) or field not in allowed_set:
            return None
        if field not in allowed_draft_fields:
            allowed_draft_fields.append(field)
    raw_focus = output.get("focus_section")
    if raw_focus is not None and not isinstance(raw_focus, str):
        return None
    return {
        "invocation_id": invocation_id,
        "sequence": sequence,
        "kind": "open",
        "card_id": card_id,
        "target_id": target_id,
        "focus_section": raw_focus,
        "route": route,
        "label": label,
        "allowed_draft_fields": allowed_draft_fields,
    }


def _project_edit_action(
    *,
    invocation_id: str,
    sequence: int,
    output: Mapping[str, Any],
) -> dict[str, Any] | None:
    grant_id = _non_empty_str(output.get("grant_id"))
    card_id = _non_empty_str(output.get("card_id"))
    draft_id = _non_empty_str(output.get("draft_id"))
    target_id = _non_empty_str(output.get("target_id"))
    draft_version = output.get("draft_version")
    if (
        grant_id is None
        or card_id is None
        or draft_id is None
        or target_id is None
        or isinstance(draft_version, bool)
        or not isinstance(draft_version, int)
        or draft_version < 1
    ):
        return None
    spec = ALLOWED_OPEN_SETTINGS_TARGETS.get(target_id)
    if spec is None or not spec.allowed_draft_fields:
        return None
    raw_patch = output.get("patch")
    if not isinstance(raw_patch, Mapping) or not raw_patch:
        return None
    allowed_set = set(spec.allowed_draft_fields)
    sanitized_patch = {
        key: raw_patch[key]
        for key in sorted(raw_patch.keys())
        if isinstance(key, str) and key in allowed_set
    }
    if not sanitized_patch:
        return None
    return {
        "invocation_id": invocation_id,
        "sequence": sequence,
        "kind": "edit",
        "grant_id": grant_id,
        "card_id": card_id,
        "draft_id": draft_id,
        "target_id": target_id,
        "draft_version": draft_version,
        "patch": sanitized_patch,
    }


async def project_run_settings_actions(
    journal: RunJournalPort,
    *,
    run_id: str,
) -> tuple[dict[str, Any], ...]:
    """Project committed, succeeded settings.open / settings.edit results for one Run.

    Reads only committed ``tool.completed`` events for ``run_id`` ordered by durable
    ``sequence``, verifies each ``ToolInvocation`` and ``ToolResult`` is committed and
    ``SUCCEEDED``, and strips all non-whitelisted fields. Uncommitted, failed, rejected,
    unknown, or malformed results are dropped.
    """

    events = await journal.list_events(run_id)
    seen_invocations: set[str] = set()
    actions: list[dict[str, Any]] = []
    for event in events:
        if event.event_type != EventType.TOOL_COMPLETED.value or event.sequence is None:
            continue
        raw_invocation_id = event.invocation_id or event.payload.get("invocation_id")
        if not isinstance(raw_invocation_id, str) or not raw_invocation_id:
            continue
        if raw_invocation_id in seen_invocations:
            continue
        seen_invocations.add(raw_invocation_id)
        invocation = await journal.load_invocation(raw_invocation_id)
        result = await journal.load_result(raw_invocation_id)
        if (
            invocation is None
            or invocation.run_id != run_id
            or result is None
            or result.status is not ToolStatus.SUCCEEDED
            or not isinstance(result.output, Mapping)
        ):
            continue
        projected: dict[str, Any] | None = None
        if (
            invocation.capability_id == OPEN_SETTINGS_CAPABILITY_ID
            and invocation.action_id == OPEN_SETTINGS_ACTION_ID
        ):
            projected = _project_open_action(
                invocation_id=raw_invocation_id,
                sequence=event.sequence,
                output=result.output,
            )
        elif (
            invocation.capability_id == EDIT_SETTINGS_CAPABILITY_ID
            and invocation.action_id == EDIT_SETTINGS_ACTION_ID
        ):
            projected = _project_edit_action(
                invocation_id=raw_invocation_id,
                sequence=event.sequence,
                output=result.output,
            )
        if projected is not None:
            actions.append(projected)
    return tuple(actions)


def make_settings_actions_projector(
    journal_getter: Callable[[], RunJournalPort | None],
) -> SettingsActionsProjector:
    """Bind the settings actions projector lazily to the Host's RunJournal."""

    async def project(run_id: str) -> tuple[dict[str, Any], ...]:
        journal = journal_getter()
        if journal is None:
            return ()
        return await project_run_settings_actions(journal, run_id=run_id)

    return project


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
    "SettingsActionsProjector",
    "SettingsGrantContextContributor",
    "SettingsRunScopeResolver",
    "SettingsToolExecutionBridge",
    "SettingsToolPolicy",
    "create_settings_tool_bundle",
    "make_settings_actions_projector",
    "make_settings_edit_run_scope_resolver",
    "project_run_settings_actions",
]
