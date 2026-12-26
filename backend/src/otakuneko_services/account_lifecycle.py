"""Shared scope definitions and short-lived confirmation tokens for account lifecycle actions.

Implements the backend contract for #59 item 13 (RFC-59 §4, Owner decision U6):
- One authoritative scope definition shared by preview (`GET /api/v2/account/lifecycle-summary`)
  and execution (`POST /api/v2/account/clear-data` / `DELETE /api/v2/account`).
- Single-process, short-lived, single-use confirmation tokens storing ONLY SHA-256 hashes.
  These tokens are explicitly NOT cross-process durable recovery state.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

from otakuneko_services.contracts import ServiceError

ACCOUNT_LIFECYCLE_SCOPE_VERSION = "2026-12-26.v1"
ACCOUNT_LIFECYCLE_CONFIRM_TTL_SECONDS = 300
ACCOUNT_LIFECYCLE_ACTIONS: frozenset[str] = frozenset({"clear_data", "delete_account"})

CLEAR_DATA_CONFIRM_TEXT = "清除个人数据"
DELETE_ACCOUNT_CONFIRM_TEXT = "注销账号"

# Exact keys persisted in user_settings (verified against otakuneko_services.settings).
# "appearance" is only a SettingsEditGrant alias; the persisted key is "theme".
RETAINED_CLEAR_DATA_SETTING_KEYS: frozenset[str] = frozenset({"language", "theme", "primary_color"})

ACTION_CONFIRM_TEXT: dict[str, str] = {
    "clear_data": CLEAR_DATA_CONFIRM_TEXT,
    "delete_account": DELETE_ACCOUNT_CONFIRM_TEXT,
}

_CLEAR_DATA_RETAINED: tuple[dict[str, str], ...] = (
    {"id": "account_identity", "label": "账号身份与登录状态"},
    {"id": "credentials_and_recovery", "label": "登录凭据与恢复码"},
    {"id": "legal_consents", "label": "已记录的协议同意凭证"},
    {"id": "language_and_appearance", "label": "语言、主题与主色偏好"},
)

_CLEAR_DATA_CLEARED: tuple[dict[str, str], ...] = (
    {"id": "library_and_progress", "label": "收藏、标签、进度与观看活动"},
    {"id": "plans_and_calendar", "label": "计划、日程与业务任务"},
    {"id": "private_media", "label": "本人创建的私有作品资料"},
    {"id": "personal_memory", "label": "个人记忆、证据、目标与派生记录"},
    {"id": "merge_and_idempotency", "label": "合并记录、预览与幂等操作账本"},
    {"id": "grants_and_delegations", "label": "临时设置编辑授权与委派授权"},
    {"id": "third_party_bindings", "label": "第三方账号绑定与服务端个人凭据（含 Bangumi / TMDB）"},
    {"id": "other_settings_and_profile", "label": "除语言与外观外的个人设置及资料快照"},
    {"id": "attachments", "label": "已上传的个人附件与关联"},
    {"id": "conversations", "label": "对话记录、运行日志与关联辅助数据"},
)

_UNTOUCHED_ITEMS: tuple[dict[str, str], ...] = (
    {"id": "shared_catalog", "label": "共享公共作品资料"},
    {"id": "other_accounts", "label": "其他账号的数据"},
    {"id": "trial_redemption_ledger", "label": "体验码核销账本（不返还已核销额度）"},
)

CLEAR_DATA_SCOPE: dict[str, Any] = {
    "action": "clear_data",
    "confirm_text": CLEAR_DATA_CONFIRM_TEXT,
    "keeps_session": True,
    "retained_setting_keys": sorted(RETAINED_CLEAR_DATA_SETTING_KEYS),
    "retained": list(_CLEAR_DATA_RETAINED),
    "cleared": list(_CLEAR_DATA_CLEARED),
    "untouched": list(_UNTOUCHED_ITEMS),
}

DELETE_ACCOUNT_SCOPE: dict[str, Any] = {
    "action": "delete_account",
    "confirm_text": DELETE_ACCOUNT_CONFIRM_TEXT,
    "keeps_session": False,
    "retained_setting_keys": [],
    "retained": [
        {
            "id": "trial_redemption_ledger_anonymized",
            "label": "脱敏后的体验码核销记录（解除账号关联）",
        },
    ],
    "cleared": [
        *_CLEAR_DATA_CLEARED,
        {"id": "language_and_appearance", "label": "语言、主题与主色偏好"},
        {"id": "account_identity", "label": "账号身份、登录凭据与恢复码"},
        {"id": "auth_sessions", "label": "全部已登录会话"},
        {"id": "legal_consents", "label": "协议同意凭证（随账号级联清除）"},
    ],
    "untouched": list(_UNTOUCHED_ITEMS),
}

BACKUP_RETENTION_NOTE = (
    "本操作仅清除本服务保存的数据与凭据，无法撤销第三方平台授权或清除其他设备本地缓存。"
    "已有系统备份按既定保留期限自然过期；从备份恢复须经人工复核以防止已删除数据重新出现。"
    "二次确认凭证为单进程、5 分钟有效的单次令牌，服务重启后需重新确认。"
)


def build_account_lifecycle_summary(*, retention_days: int | None = None) -> dict[str, Any]:
    """Build the non-sensitive preview payload shared with account lifecycle dialogs."""

    conversation_retention: dict[str, Any]
    if isinstance(retention_days, int) and retention_days > 0:
        conversation_retention = {"status": "enabled", "days": retention_days}
    else:
        conversation_retention = {"status": "disabled", "days": None}

    return {
        "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
        "confirmation_ttl_seconds": ACCOUNT_LIFECYCLE_CONFIRM_TTL_SECONDS,
        "confirmation_storage": "single_process_ephemeral",
        "clear_data": {
            **CLEAR_DATA_SCOPE,
            "retained": [dict(item) for item in CLEAR_DATA_SCOPE["retained"]],
            "cleared": [dict(item) for item in CLEAR_DATA_SCOPE["cleared"]],
            "untouched": [dict(item) for item in CLEAR_DATA_SCOPE["untouched"]],
            "retained_setting_keys": list(CLEAR_DATA_SCOPE["retained_setting_keys"]),
        },
        "delete_account": {
            **DELETE_ACCOUNT_SCOPE,
            "retained": [dict(item) for item in DELETE_ACCOUNT_SCOPE["retained"]],
            "cleared": [dict(item) for item in DELETE_ACCOUNT_SCOPE["cleared"]],
            "untouched": [dict(item) for item in DELETE_ACCOUNT_SCOPE["untouched"]],
            "retained_setting_keys": [],
        },
        "conversation_retention": conversation_retention,
        "backup_retention_note": BACKUP_RETENTION_NOTE,
    }


def _hash_confirmation_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class _ConfirmationRecord:
    tenant_id: str
    user_id: str
    session_id: str
    action: str
    scope_version: str
    expires_at: datetime


class AccountLifecycleConfirmationStore:
    """Thread-safe, single-process store for hashed single-use confirmation tokens.

    Stores ONLY SHA-256 digests bound to (tenant_id, user_id, session_id, action, scope_version).
    Not durable across process restarts and NOT claimed to be cross-process recovery state.
    """

    def __init__(
        self,
        *,
        ttl_seconds: int = ACCOUNT_LIFECYCLE_CONFIRM_TTL_SECONDS,
        max_entries: int = 10_000,
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._ttl_seconds = max(1, int(ttl_seconds))
        self._max_entries = max(1, int(max_entries))
        self._clock = clock or (lambda: datetime.now(UTC))
        self._lock = threading.Lock()
        self._records: dict[str, _ConfirmationRecord] = {}

    def _now(self) -> datetime:
        current = self._clock()
        if current.tzinfo is None:
            return current.replace(tzinfo=UTC)
        return current.astimezone(UTC)

    def _prune_expired(self, now: datetime) -> None:
        expired_keys = [key for key, record in self._records.items() if record.expires_at <= now]
        for key in expired_keys:
            self._records.pop(key, None)

    def issue(
        self,
        *,
        tenant_id: str,
        user_id: str,
        session_id: str,
        action: str,
        scope_version: str,
    ) -> tuple[str, datetime]:
        if action not in ACCOUNT_LIFECYCLE_ACTIONS:
            raise ServiceError("invalid_arguments")
        if scope_version != ACCOUNT_LIFECYCLE_SCOPE_VERSION:
            raise ServiceError("lifecycle_scope_outdated")
        if not tenant_id or not user_id or not session_id:
            raise ServiceError("authentication_required")
        now = self._now()
        expires_at = now + timedelta(seconds=self._ttl_seconds)
        token = secrets.token_urlsafe(32)
        digest = _hash_confirmation_token(token)
        record = _ConfirmationRecord(
            tenant_id=tenant_id,
            user_id=user_id,
            session_id=session_id,
            action=action,
            scope_version=scope_version,
            expires_at=expires_at,
        )
        with self._lock:
            self._prune_expired(now)
            if len(self._records) >= self._max_entries:
                oldest_key = min(self._records, key=lambda key: self._records[key].expires_at)
                self._records.pop(oldest_key, None)
            self._records[digest] = record
        return token, expires_at

    def consume(
        self,
        *,
        token: str,
        tenant_id: str,
        user_id: str,
        session_id: str,
        action: str,
        scope_version: str,
    ) -> None:
        if action not in ACCOUNT_LIFECYCLE_ACTIONS:
            raise ServiceError("invalid_arguments")
        if scope_version != ACCOUNT_LIFECYCLE_SCOPE_VERSION:
            raise ServiceError("lifecycle_scope_outdated")
        if not isinstance(token, str) or not token or len(token) > 256:
            raise ServiceError("confirmation_invalid")
        if not tenant_id or not user_id or not session_id:
            raise ServiceError("authentication_required")
        digest = _hash_confirmation_token(token)
        now = self._now()
        with self._lock:
            record = self._records.get(digest)
            if record is None:
                self._prune_expired(now)
                raise ServiceError("confirmation_invalid")
            if record.expires_at <= now:
                self._records.pop(digest, None)
                self._prune_expired(now)
                raise ServiceError("confirmation_expired")
            matches = (
                hmac.compare_digest(record.tenant_id, tenant_id)
                and hmac.compare_digest(record.user_id, user_id)
                and hmac.compare_digest(record.session_id, session_id)
                and hmac.compare_digest(record.action, action)
                and hmac.compare_digest(record.scope_version, scope_version)
            )
            if not matches:
                raise ServiceError("confirmation_invalid")
            # Single-use atomic consume only after all bindings match.
            self._records.pop(digest, None)


__all__ = [
    "ACCOUNT_LIFECYCLE_ACTIONS",
    "ACCOUNT_LIFECYCLE_CONFIRM_TTL_SECONDS",
    "ACCOUNT_LIFECYCLE_SCOPE_VERSION",
    "ACTION_CONFIRM_TEXT",
    "BACKUP_RETENTION_NOTE",
    "CLEAR_DATA_CONFIRM_TEXT",
    "CLEAR_DATA_SCOPE",
    "DELETE_ACCOUNT_CONFIRM_TEXT",
    "DELETE_ACCOUNT_SCOPE",
    "RETAINED_CLEAR_DATA_SETTING_KEYS",
    "AccountLifecycleConfirmationStore",
    "build_account_lifecycle_summary",
]
