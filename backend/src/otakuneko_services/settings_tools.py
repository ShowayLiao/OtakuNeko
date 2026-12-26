from __future__ import annotations

import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import uuid4

from otakuneko_services.context import check_context_access
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.ports import RepositorySet
from otakuneko_services.settings import validate_setting

DEFAULT_SETTINGS_EDIT_GRANT_TTL_SECONDS = 900
MAX_SETTINGS_EDIT_GRANT_TTL_SECONDS = 3600

_OPEN_SETTINGS_ALLOWED_KEYS = frozenset({"target_id", "focus_section"})
_FOCUS_SECTION_RE = re.compile(r"[a-z0-9._-]{1,64}")

WEB_RETRIEVAL_MAX_CALLS_PER_RUN_RANGE = (1, 8)
WEB_RETRIEVAL_DEFAULT_SEARCH_RESULTS_RANGE = (1, 10)
STYLE_PRESET_IDS = frozenset({"default", "natural", "professional", "direct"})


@dataclass(frozen=True, slots=True)
class SettingsTargetSpec:
    """Metadata descriptor for one settings target shared by open_settings/edit_settings."""

    target_id: str
    group: str
    label: str
    route: str
    allowed_draft_fields: tuple[str, ...] = ()
    feature_flag: str | None = None
    focus_sections: tuple[str, ...] = ()
    phase: str = "P2"


# Aligned with RFC-67 section 1.2. Targets marked unavailable (extensions.skills,
# data.storage) are intentionally excluded so open_settings never exposes them.
ALLOWED_OPEN_SETTINGS_TARGETS: dict[str, SettingsTargetSpec] = {
    "general.appearance": SettingsTargetSpec(
        target_id="general.appearance",
        group="general",
        label="外观与主题",
        route="/console/appearance",
        allowed_draft_fields=("appearance", "primary_color"),
        phase="P2",
    ),
    "general.external_links": SettingsTargetSpec(
        target_id="general.external_links",
        group="general",
        label="外部链接",
        route="/console/settings/external-links",
        phase="P5",
    ),
    "general.external_links.editor": SettingsTargetSpec(
        target_id="general.external_links.editor",
        group="general",
        label="编辑外部链接",
        route="/console/settings/external-links",
        phase="P5",
    ),
    "general.genui": SettingsTargetSpec(
        target_id="general.genui",
        group="general",
        label="对话显示",
        route="/console/settings/genui",
        phase="P5",
    ),
    "ai.models": SettingsTargetSpec(
        target_id="ai.models",
        group="ai",
        label="模型服务",
        route="/console/models",
        phase="P3",
    ),
    "ai.models.provider": SettingsTargetSpec(
        target_id="ai.models.provider",
        group="ai",
        label="服务商配置",
        route="/console/models",
        phase="P3",
    ),
    "ai.models.add_picker": SettingsTargetSpec(
        target_id="ai.models.add_picker",
        group="ai",
        label="添加服务商",
        route="/console/models",
        phase="P3",
    ),
    "ai.models.trial": SettingsTargetSpec(
        target_id="ai.models.trial",
        group="ai",
        label="体验模型",
        route="/console/models",
        feature_flag="trial_model",
        phase="P3",
    ),
    "ai.styles": SettingsTargetSpec(
        target_id="ai.styles",
        group="ai",
        label="语气与风格",
        route="/console/personalization",
        allowed_draft_fields=("preset_id",),
        phase="P3",
    ),
    "ai.styles.editor": SettingsTargetSpec(
        target_id="ai.styles.editor",
        group="ai",
        label="编辑风格",
        route="/console/personalization",
        phase="P5",
    ),
    "ai.memory": SettingsTargetSpec(
        target_id="ai.memory",
        group="ai",
        label="记忆与隐私",
        route="/console/memory",
        allowed_draft_fields=(
            "privacy.memory",
            "privacy.activity",
            "privacy.analytics",
        ),
        phase="P3",
    ),
    "ai.memory.learning": SettingsTargetSpec(
        target_id="ai.memory.learning",
        group="ai",
        label="自动学习",
        route="/console/memory",
        phase="P3",
    ),
    "ai.web_retrieval": SettingsTargetSpec(
        target_id="ai.web_retrieval",
        group="ai",
        label="网页检索",
        route="/console/settings/web-retrieval",
        allowed_draft_fields=(
            "allow_paid_calls",
            "confirm_each_call",
            "max_calls_per_run",
            "default_search_results",
        ),
        feature_flag="web_retrieval",
        phase="P3",
    ),
    "ai.web_retrieval.key_dialog": SettingsTargetSpec(
        target_id="ai.web_retrieval.key_dialog",
        group="ai",
        label="网页检索密钥",
        route="/console/settings/web-retrieval",
        feature_flag="web_retrieval",
        phase="P3",
    ),
    "extensions.integrations": SettingsTargetSpec(
        target_id="extensions.integrations",
        group="extensions",
        label="扩展与集成",
        route="/console/integrations",
        phase="P5",
    ),
    "extensions.mcp.detail": SettingsTargetSpec(
        target_id="extensions.mcp.detail",
        group="extensions",
        label="MCP 服务详情",
        route="/console/integrations",
        phase="P5",
    ),
    "extensions.mcp.add": SettingsTargetSpec(
        target_id="extensions.mcp.add",
        group="extensions",
        label="添加 MCP 服务",
        route="/console/integrations/add",
        phase="P5",
    ),
    "data.sources": SettingsTargetSpec(
        target_id="data.sources",
        group="data",
        label="数据源",
        route="/console/settings/data-sources",
        phase="P3",
    ),
    "data.sources.bangumi_public": SettingsTargetSpec(
        target_id="data.sources.bangumi_public",
        group="data",
        label="Bangumi 公共数据源",
        route="/console/settings/data-sources/bangumi.public",
        phase="P5",
    ),
    "data.sources.bangumi_account": SettingsTargetSpec(
        target_id="data.sources.bangumi_account",
        group="data",
        label="Bangumi 账户",
        route="/console/settings/data-sources/bangumi.account",
        phase="P3",
    ),
    "data.sources.tmdb": SettingsTargetSpec(
        target_id="data.sources.tmdb",
        group="data",
        label="TMDB 数据源",
        route="/console/settings/data-sources",
        phase="P3",
    ),
    "account.profile": SettingsTargetSpec(
        target_id="account.profile",
        group="account",
        label="账号信息",
        route="/console/settings/account",
        phase="P5",
    ),
    "account.legal": SettingsTargetSpec(
        target_id="account.legal",
        group="account",
        label="协议与隐私条款",
        route="/console/settings/legal",
        phase="P1-C",
    ),
    "account.clear_data": SettingsTargetSpec(
        target_id="account.clear_data",
        group="account",
        label="清除个人数据",
        route="/console/settings/account",
        phase="P5",
    ),
    "account.delete": SettingsTargetSpec(
        target_id="account.delete",
        group="account",
        label="注销账号",
        route="/console/settings/account",
        phase="P5",
    ),
}


@dataclass(frozen=True, slots=True)
class SettingsEditGrant:
    """Metadata-only temporary draft edit grant persisted in DB (U2 / ADR-0051)."""

    grant_id: str
    tenant_id: str
    owner_ref: str
    session_id: str
    card_id: str
    draft_id: str
    target_id: str
    allowed_fields: tuple[str, ...]
    base_revision: str | None
    draft_version: int
    issued_at: str
    expires_at: str
    revoked_at: str | None
    consumed_at: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "grant_id": self.grant_id,
            "tenant_id": self.tenant_id,
            "owner_ref": self.owner_ref,
            "session_id": self.session_id,
            "card_id": self.card_id,
            "draft_id": self.draft_id,
            "target_id": self.target_id,
            "allowed_fields": list(self.allowed_fields),
            "base_revision": self.base_revision,
            "draft_version": self.draft_version,
            "issued_at": self.issued_at,
            "expires_at": self.expires_at,
            "revoked_at": self.revoked_at,
            "consumed_at": self.consumed_at,
        }


def _parse_utc(value: Any) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, str):
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    else:
        raise ServiceError("grant_invalid")
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _grant_from_row(row: Mapping[str, Any]) -> SettingsEditGrant:
    raw_fields = row.get("allowed_fields")
    if not isinstance(raw_fields, list) or not all(isinstance(item, str) for item in raw_fields):
        raise ServiceError("grant_invalid")
    return SettingsEditGrant(
        grant_id=str(row["grant_id"]),
        tenant_id=str(row["tenant_id"]),
        owner_ref=str(row["owner_ref"]),
        session_id=str(row["session_id"]),
        card_id=str(row["card_id"]),
        draft_id=str(row["draft_id"]),
        target_id=str(row["target_id"]),
        allowed_fields=tuple(raw_fields),
        base_revision=(None if row.get("base_revision") is None else str(row["base_revision"])),
        draft_version=int(row["draft_version"]),
        issued_at=_parse_utc(row["issued_at"]).isoformat(),
        expires_at=_parse_utc(row["expires_at"]).isoformat(),
        revoked_at=(
            None if row.get("revoked_at") is None else _parse_utc(row["revoked_at"]).isoformat()
        ),
        consumed_at=(
            None if row.get("consumed_at") is None else _parse_utc(row["consumed_at"]).isoformat()
        ),
    )


def _require_identifier(value: Any, *, max_length: int = 128) -> str:
    if not isinstance(value, str) or not value or len(value) > max_length or value != value.strip():
        raise ServiceError("invalid_arguments")
    return value


def _validate_target_field_value(target_id: str, field: str, value: Any) -> None:
    if target_id == "general.appearance":
        if field == "appearance":
            validate_setting("theme", value)
            return
        if field == "primary_color":
            validate_setting("primary_color", value)
            return
    elif target_id == "ai.web_retrieval":
        if field in {"allow_paid_calls", "confirm_each_call"}:
            if type(value) is not bool:
                raise ServiceError("invalid_setting")
            return
        if field == "max_calls_per_run":
            min_calls, max_calls = WEB_RETRIEVAL_MAX_CALLS_PER_RUN_RANGE
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not (min_calls <= value <= max_calls)
            ):
                raise ServiceError("invalid_setting")
            return
        if field == "default_search_results":
            min_results, max_results = WEB_RETRIEVAL_DEFAULT_SEARCH_RESULTS_RANGE
            if (
                isinstance(value, bool)
                or not isinstance(value, int)
                or not (min_results <= value <= max_results)
            ):
                raise ServiceError("invalid_setting")
            return
    elif target_id == "ai.memory":
        if field in {"privacy.memory", "privacy.activity", "privacy.analytics"}:
            if type(value) is not bool:
                raise ServiceError("invalid_setting")
            return
    elif target_id == "ai.styles":
        if field == "preset_id":
            if not isinstance(value, str) or value not in STYLE_PRESET_IDS:
                raise ServiceError("invalid_setting")
            return
    raise ServiceError("grant_field_not_allowed")


def validate_open_settings_args(
    args: Mapping[str, Any],
    *,
    visible_targets: frozenset[str] | None = None,
) -> tuple[SettingsTargetSpec, str | None]:
    """Validate open_settings arguments strictly (additionalProperties: false).

    Performs zero persistence or side effects. Rejects preset/value/submit/url/
    account_id/redirect/auto_apply and any other extra argument.
    """

    if not isinstance(args, Mapping):
        raise ServiceError("invalid_arguments")
    if set(args) - _OPEN_SETTINGS_ALLOWED_KEYS:
        raise ServiceError("invalid_arguments")
    target_id = args.get("target_id")
    if not isinstance(target_id, str) or not target_id:
        raise ServiceError("invalid_arguments")
    spec = ALLOWED_OPEN_SETTINGS_TARGETS.get(target_id)
    if spec is None:
        raise ServiceError("settings_target_not_found")
    if visible_targets is not None and target_id not in visible_targets:
        raise ServiceError("settings_target_not_found")
    focus_section = args.get("focus_section")
    if focus_section is not None:
        if not isinstance(focus_section, str) or _FOCUS_SECTION_RE.fullmatch(focus_section) is None:
            raise ServiceError("invalid_arguments")
        if spec.focus_sections and focus_section not in spec.focus_sections:
            raise ServiceError("invalid_arguments")
    return spec, focus_section


def build_open_settings_result(
    spec: SettingsTargetSpec,
    *,
    card_id: str | None = None,
    focus_section: str | None = None,
    status_summary: str | None = None,
) -> dict[str, Any]:
    """Build a non-secret, zero-write open_settings tool result projection."""

    result: dict[str, Any] = {
        "card_id": card_id if card_id is not None else str(uuid4()),
        "target_id": spec.target_id,
        "mode": "manual",
        "route": spec.route,
        "label": spec.label,
        "allowed_draft_fields": list(spec.allowed_draft_fields),
    }
    if focus_section is not None:
        result["focus_section"] = focus_section
    if status_summary is not None:
        result["status_summary"] = status_summary
    return result


class SettingsEditGrantService:
    """Lifecycle and atomic version-advancement service for SettingsEditGrant."""

    def __init__(
        self,
        repositories: RepositorySet,
        *,
        default_ttl_seconds: int = DEFAULT_SETTINGS_EDIT_GRANT_TTL_SECONDS,
        clock: Callable[[], datetime] = utc_now,
    ) -> None:
        if default_ttl_seconds < 1 or default_ttl_seconds > MAX_SETTINGS_EDIT_GRANT_TTL_SECONDS:
            raise ValueError("default_ttl_seconds out of allowed range")
        self.repositories = repositories
        self.default_ttl_seconds = default_ttl_seconds
        self._clock = clock

    def _now_utc(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            return now.replace(tzinfo=UTC)
        return now.astimezone(UTC)

    def _require_direct_user_owner(self, context: ServiceRequestContext) -> str:
        # Only a trusted direct user action may issue/revoke a settings edit grant.
        # Delegated agent principals cannot self-issue or revoke user grants.
        if (
            context.principal_kind != "user"
            or context.delegation_ref is not None
            or not context.authorization_subject_ref
            or context.authorization_subject_ref != context.principal_id
        ):
            raise ServiceError("permission_denied")
        return context.authorization_subject_ref

    def issue_grant(
        self,
        context: ServiceRequestContext,
        *,
        session_id: str,
        card_id: str,
        draft_id: str,
        target_id: str,
        allowed_fields: Sequence[str],
        base_revision: str | None = None,
        ttl_seconds: int | None = None,
    ) -> SettingsEditGrant:
        owner_ref = self._require_direct_user_owner(context)
        session_id = _require_identifier(session_id)
        card_id = _require_identifier(card_id)
        draft_id = _require_identifier(draft_id)
        target_id = _require_identifier(target_id)
        spec = ALLOWED_OPEN_SETTINGS_TARGETS.get(target_id)
        if spec is None:
            raise ServiceError("settings_target_not_found")
        if not spec.allowed_draft_fields:
            raise ServiceError("grant_target_not_editable")
        if (
            isinstance(allowed_fields, (str, bytes))
            or not isinstance(allowed_fields, Sequence)
            or not allowed_fields
        ):
            raise ServiceError("invalid_arguments")
        deduped_fields: list[str] = []
        allowed_set = set(spec.allowed_draft_fields)
        for field in allowed_fields:
            if not isinstance(field, str) or field not in allowed_set:
                raise ServiceError("grant_field_not_allowed")
            if field not in deduped_fields:
                deduped_fields.append(field)
        if base_revision is not None and (
            not isinstance(base_revision, str) or len(base_revision) > 512
        ):
            raise ServiceError("invalid_arguments")
        ttl = self.default_ttl_seconds if ttl_seconds is None else ttl_seconds
        if (
            isinstance(ttl, bool)
            or not isinstance(ttl, int)
            or not (1 <= ttl <= MAX_SETTINGS_EDIT_GRANT_TTL_SECONDS)
        ):
            raise ServiceError("invalid_arguments")

        now = self._now_utc()
        now_iso = now.isoformat()
        expires_iso = (now + timedelta(seconds=ttl)).isoformat()
        grant_id = str(uuid4())

        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner_ref,
                scope="settings.write",
            )
            tx.revoke_settings_edit_grants_for_card(
                context.tenant_id, owner_ref, session_id, card_id, now_iso
            )
            tx.create_settings_edit_grant(
                grant_id=grant_id,
                tenant_id=context.tenant_id,
                owner_ref=owner_ref,
                session_id=session_id,
                card_id=card_id,
                draft_id=draft_id,
                target_id=target_id,
                allowed_fields=deduped_fields,
                base_revision=base_revision,
                draft_version=1,
                issued_at=now_iso,
                expires_at=expires_iso,
            )
        return SettingsEditGrant(
            grant_id=grant_id,
            tenant_id=context.tenant_id,
            owner_ref=owner_ref,
            session_id=session_id,
            card_id=card_id,
            draft_id=draft_id,
            target_id=target_id,
            allowed_fields=tuple(deduped_fields),
            base_revision=base_revision,
            draft_version=1,
            issued_at=now_iso,
            expires_at=expires_iso,
            revoked_at=None,
            consumed_at=None,
        )

    def get_active_grant(
        self,
        context: ServiceRequestContext,
        *,
        session_id: str,
        card_id: str,
    ) -> SettingsEditGrant | None:
        owner_ref = context.authorization_subject_ref
        if not owner_ref:
            raise ServiceError("permission_denied")
        session_id = _require_identifier(session_id)
        card_id = _require_identifier(card_id)
        now = self._now_utc()
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner_ref,
                scope="settings.read",
            )
            row = tx.get_active_settings_edit_grant(
                context.tenant_id, owner_ref, session_id, card_id
            )
        if row is None:
            return None
        grant = _grant_from_row(row)
        if _parse_utc(grant.expires_at) <= now:
            return None
        return grant

    def has_active_grant_for_session(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
    ) -> bool:
        """Read-only Policy check: does this owner+session hold any live grant?"""

        now = self._now_utc()
        now_iso = now.isoformat()
        with self.repositories.transaction() as tx:
            return bool(
                tx.has_active_settings_edit_grant_for_session(
                    tenant_id, owner_ref, session_id, now_iso
                )
            )

    def list_active_settings_edit_grants_for_session(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        session_id: str,
    ) -> tuple[SettingsEditGrant, ...]:
        """Read-only metadata query: active, unexpired grants for owner+session."""

        if not tenant_id or not owner_ref or not session_id:
            return ()
        now = self._now_utc()
        now_iso = now.isoformat()
        with self.repositories.transaction() as tx:
            rows = tx.list_active_settings_edit_grants_for_session(
                tenant_id, owner_ref, session_id, now_iso
            )
        active: list[SettingsEditGrant] = []
        for row in rows:
            grant = _grant_from_row(row)
            if (
                grant.revoked_at is None
                and grant.consumed_at is None
                and _parse_utc(grant.expires_at) > now
            ):
                active.append(grant)
        return tuple(active)

    def revoke_grant(self, context: ServiceRequestContext, grant_id: str) -> SettingsEditGrant:
        owner_ref = self._require_direct_user_owner(context)
        grant_id = _require_identifier(grant_id)
        now_iso = self._now_utc().isoformat()
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner_ref,
                scope="settings.write",
            )
            row = tx.get_settings_edit_grant(grant_id)
            if (
                row is None
                or str(row["tenant_id"]) != context.tenant_id
                or str(row["owner_ref"]) != owner_ref
            ):
                raise ServiceError("not_found")
            if row.get("revoked_at") is None and row.get("consumed_at") is None:
                tx.revoke_settings_edit_grant(grant_id, context.tenant_id, owner_ref, now_iso)
                row = tx.get_settings_edit_grant(grant_id)
                if row is None:
                    raise ServiceError("not_found")
        return _grant_from_row(row)

    def revoke_session_grants(self, context: ServiceRequestContext, session_id: str) -> int:
        owner_ref = self._require_direct_user_owner(context)
        session_id = _require_identifier(session_id)
        now_iso = self._now_utc().isoformat()
        with self.repositories.transaction() as tx:
            check_context_access(
                tx,
                context,
                tenant_id=context.tenant_id,
                owner_id=owner_ref,
                scope="settings.write",
            )
            return int(
                tx.revoke_settings_edit_grants_for_session(
                    context.tenant_id, owner_ref, session_id, now_iso
                )
            )

    def validate_and_advance_grant(
        self,
        *,
        tenant_id: str,
        owner_ref: str,
        grant_id: str,
        session_id: str,
        card_id: str,
        draft_id: str,
        expected_draft_version: int,
        patch: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Validate full grant binding and atomically increment draft_version.

        NEVER writes to user_settings; returns sanitized draft diff summary only.
        """

        tenant_id = _require_identifier(tenant_id)
        owner_ref = _require_identifier(owner_ref)
        grant_id = _require_identifier(grant_id)
        session_id = _require_identifier(session_id)
        card_id = _require_identifier(card_id)
        draft_id = _require_identifier(draft_id)
        if (
            isinstance(expected_draft_version, bool)
            or not isinstance(expected_draft_version, int)
            or expected_draft_version < 1
        ):
            raise ServiceError("invalid_arguments")
        if not isinstance(patch, Mapping) or not patch:
            raise ServiceError("invalid_arguments")
        if any(not isinstance(key, str) or not key for key in patch):
            raise ServiceError("invalid_arguments")

        now = self._now_utc()
        now_iso = now.isoformat()

        with self.repositories.transaction() as tx:
            row = tx.get_settings_edit_grant(grant_id)
            if row is None:
                raise ServiceError("grant_invalid")
            if (
                str(row["tenant_id"]) != tenant_id
                or str(row["owner_ref"]) != owner_ref
                or str(row["session_id"]) != session_id
                or str(row["card_id"]) != card_id
                or str(row["draft_id"]) != draft_id
            ):
                raise ServiceError("grant_invalid")
            grant = _grant_from_row(row)
            if grant.revoked_at is not None:
                raise ServiceError("grant_revoked")
            if grant.consumed_at is not None:
                raise ServiceError("grant_consumed")
            if _parse_utc(grant.expires_at) <= now:
                raise ServiceError("grant_expired")
            spec = ALLOWED_OPEN_SETTINGS_TARGETS.get(grant.target_id)
            if spec is None or not spec.allowed_draft_fields:
                raise ServiceError("grant_target_not_editable")
            allowed_fields = set(grant.allowed_fields) & set(spec.allowed_draft_fields)
            if any(field not in allowed_fields for field in patch):
                raise ServiceError("grant_field_not_allowed")
            for field, value in patch.items():
                _validate_target_field_value(grant.target_id, field, value)
            if grant.draft_version != expected_draft_version:
                raise ServiceError("grant_version_conflict")
            advanced = tx.advance_settings_edit_grant_version(
                grant_id=grant_id,
                tenant_id=tenant_id,
                owner_ref=owner_ref,
                session_id=session_id,
                card_id=card_id,
                draft_id=draft_id,
                expected_draft_version=expected_draft_version,
                now=now_iso,
            )
            if not advanced:
                raise ServiceError("grant_version_conflict")

        sanitized_patch = {key: patch[key] for key in sorted(patch.keys())}
        return {
            "grant_id": grant_id,
            "card_id": card_id,
            "draft_id": draft_id,
            "target_id": grant.target_id,
            "draft_version": expected_draft_version + 1,
            "updated_fields": sorted(patch.keys()),
            "patch": sanitized_patch,
            "diff": dict(sanitized_patch),
            "persisted": False,
        }
