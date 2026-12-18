"""Persisted, schema-validated data source settings (app-level, provider-independent).

The backend registration stays the single source of truth for *what* a source is
(``provider_id``, ``source_id``, kind, capabilities, auth contract, identity rules).
This module only owns the small, explicitly declared subset of *how* a built-in source
is operated: whether the source is enabled and a validated, non-sensitive configuration
object.  Secret configuration fields (for example the TMDB API Read Access Token) are
encrypted through an injected :class:`SourceSecretWriter` and never persisted in the
settings row, never returned by a read API and never logged.

Write path (contract §4.3): validate -> build an immutable runtime snapshot ->
persist with revision CAS -> publish the new snapshot atomically.  A failed write never
destroys the currently published configuration.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from types import MappingProxyType
from typing import Any, Literal, Protocol
from urllib.parse import urlparse

from otakuneko_services.archive_datasets import DEFAULT_TRUSTED_HOSTS, MANAGE_SCOPE
from otakuneko_services.context import require_scope
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now

LOGGER = logging.getLogger(__name__)

ConfigurationFieldType = Literal["string", "secret", "boolean", "integer", "enum"]
SNAPSHOT_SCHEMA_VERSION = 1
#: Placeholder accepted (and never stored) for "keep the currently stored secret".
SECRET_PLACEHOLDER = "********"
_MAX_STRING_LENGTH = 2048
_LANGUAGE_PATTERN = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")
_BANGUMI_API_HOSTS = frozenset({"api.bgm.tv"})
_BANGUMI_API_DEFAULT_URL = "https://api.bgm.tv"


class SourceConfigurationError(ValueError):
    """A configuration payload violates the declared schema (safe to show to admins)."""


class SourceSettingsConflict(RuntimeError):
    """A compare-and-swap write lost against a newer persisted revision."""

    def __init__(self, source_id: str, *, current_revision: int | None = None) -> None:
        super().__init__(f"source settings revision conflict: {source_id}")
        self.source_id = source_id
        self.current_revision = current_revision


# ----------------------------------------------------------------------
# schema
# ----------------------------------------------------------------------
def _trusted_https_url_validator(
    trusted_hosts: frozenset[str], *, field_key: str
) -> Callable[[str], None]:
    def _validate(value: str) -> None:
        parsed = urlparse(value)
        if parsed.scheme.lower() != "https":
            raise SourceConfigurationError(f"{field_key} must use https")
        if parsed.username or parsed.password:
            raise SourceConfigurationError(f"{field_key} must not embed credentials")
        if parsed.port not in (None, 443):
            raise SourceConfigurationError(f"{field_key} must use the default https port")
        host = (parsed.hostname or "").lower().rstrip(".")
        if not host or host not in trusted_hosts:
            raise SourceConfigurationError(f"{field_key} host is not trusted")
        if parsed.fragment:
            raise SourceConfigurationError(f"{field_key} must not carry a fragment")

    return _validate


def _language_validator(value: str) -> None:
    if not _LANGUAGE_PATTERN.fullmatch(value):
        raise SourceConfigurationError("language must be a BCP-47 style tag")


@dataclass(frozen=True, slots=True)
class SourceConfigurationField:
    """One declared configuration knob; never identity, capability or credential state."""

    key: str
    label: str
    type: ConfigurationFieldType
    required: bool = False
    default: Any = None
    description: str = ""
    choices: tuple[str, ...] = ()
    locked: bool = False
    validator: Callable[[str], None] | None = field(default=None, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not self.key or len(self.key) > 64:
            raise ValueError("configuration field key must be 1-64 characters")
        if self.type not in {"string", "secret", "boolean", "integer", "enum"}:
            raise ValueError("unsupported configuration field type")
        if self.type == "enum" and not self.choices:
            raise ValueError("enum configuration field requires choices")
        if self.type != "enum" and self.choices:
            raise ValueError("only enum configuration fields may declare choices")

    @property
    def secret(self) -> bool:
        return self.type == "secret"

    def validate(self, value: Any) -> Any:
        if self.type in {"string", "secret"}:
            if not isinstance(value, str):
                raise SourceConfigurationError(f"{self.key} must be a string")
            text = value.strip()
            if not text:
                raise SourceConfigurationError(f"{self.key} must not be blank")
            if len(text) > _MAX_STRING_LENGTH:
                raise SourceConfigurationError(f"{self.key} is too long")
            if self.validator is not None:
                self.validator(text)
            return text
        if self.type == "integer":
            if isinstance(value, bool) or not isinstance(value, int):
                raise SourceConfigurationError(f"{self.key} must be an integer")
            return int(value)
        if self.type == "boolean":
            if not isinstance(value, bool):
                raise SourceConfigurationError(f"{self.key} must be a boolean")
            return value
        if self.type == "enum":
            if not isinstance(value, str) or value not in self.choices:
                raise SourceConfigurationError(f"{self.key} must be one of the declared choices")
            return value
        raise SourceConfigurationError(f"{self.key} has an unsupported type")  # pragma: no cover

    def as_dict(self, values: Mapping[str, Any]) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "key": self.key,
            "label": self.label,
            "type": self.type,
            "required": self.required,
            "default": self.default,
            "description": self.description,
            "locked": self.locked,
            "secret": self.secret,
        }
        if self.choices:
            payload["choices"] = list(self.choices)
        if not self.secret:
            payload["value"] = values.get(self.key)
        return payload


@dataclass(frozen=True, slots=True)
class SourceConfigurationSchema:
    """The complete, ordered set of user-editable fields for one built-in source."""

    source_id: str
    fields: tuple[SourceConfigurationField, ...]

    def __post_init__(self) -> None:
        if not self.source_id or len(self.source_id) > 128:
            raise ValueError("schema source_id must be 1-128 characters")
        keys = [item.key for item in self.fields]
        if len(set(keys)) != len(keys):
            raise ValueError(f"duplicate configuration field: {self.source_id}")

    def field(self, key: str) -> SourceConfigurationField | None:
        for item in self.fields:
            if item.key == key:
                return item
        return None

    def validate(
        self,
        configuration: Mapping[str, Any],
        *,
        current: Mapping[str, Any] | None = None,
    ) -> Mapping[str, Any]:
        """Validate a full replacement payload and return only declared keys."""
        if not isinstance(configuration, Mapping):
            raise SourceConfigurationError("configuration must be an object")
        unknown = set(configuration) - {item.key for item in self.fields}
        if unknown:
            raise SourceConfigurationError(f"unknown configuration field: {sorted(unknown)}")
        normalized: dict[str, Any] = {}
        for item in self.fields:
            present = item.key in configuration
            raw = configuration.get(item.key)
            if item.locked and present and (current is None or raw != current.get(item.key)):
                raise SourceConfigurationError(f"{item.key} is deployment locked")
            if raw is None:
                if present and item.required:
                    raise SourceConfigurationError(f"{item.key} is required")
                if item.required and (current is None or item.key not in current):
                    raise SourceConfigurationError(f"{item.key} is required")
                continue
            if isinstance(raw, str) and not raw.strip() and not item.required:
                # A blank optional value means "not configured"; default applies.
                continue
            normalized[item.key] = item.validate(raw)
        return MappingProxyType(normalized)

    def public_fields(self, values: Mapping[str, Any]) -> list[dict[str, Any]]:
        return [item.as_dict(values) for item in self.fields]


BANGUMI_PUBLIC_SCHEMA = SourceConfigurationSchema(
    source_id="bangumi.public",
    fields=(
        SourceConfigurationField(
            key="base_url",
            label="API Base URL",
            type="string",
            default=_BANGUMI_API_DEFAULT_URL,
            description="仅支持 https 且 host 必须可信；留空使用默认地址。",
            validator=_trusted_https_url_validator(_BANGUMI_API_HOSTS, field_key="base_url"),
        ),
        SourceConfigurationField(
            key="language",
            label="Language",
            type="string",
            description="可选请求语言（BCP-47，例如 zh-CN）；当前适配器可忽略。",
            validator=_language_validator,
        ),
    ),
)

BANGUMI_ACCOUNT_SCHEMA = SourceConfigurationSchema(
    source_id="bangumi.account",
    fields=(),
)

BANGUMI_ARCHIVE_SCHEMA = SourceConfigurationSchema(
    source_id="bangumi.archive",
    fields=(
        SourceConfigurationField(
            key="archive_url",
            label="Archive URL",
            type="string",
            description="离线归档下载地址；仅支持 https 且 host 必须可信。",
            validator=_trusted_https_url_validator(DEFAULT_TRUSTED_HOSTS, field_key="archive_url"),
        ),
    ),
)

TMDB_SOURCE_SCHEMA = SourceConfigurationSchema(
    source_id="tmdb.api",
    fields=(
        SourceConfigurationField(
            key="language",
            label="Language",
            type="string",
            default="zh-CN",
            description="TMDB 请求语言（BCP-47，例如 zh-CN 或 en-US）；留空使用默认值。",
            validator=_language_validator,
        ),
        SourceConfigurationField(
            key="access_token",
            label="API Read Access Token",
            type="secret",
            description="TMDB 账号设置中的 API Read Access Token；加密保存，永不返回。",
        ),
    ),
)

BUILTIN_SOURCE_SCHEMAS: tuple[SourceConfigurationSchema, ...] = (
    BANGUMI_PUBLIC_SCHEMA,
    BANGUMI_ACCOUNT_SCHEMA,
    BANGUMI_ARCHIVE_SCHEMA,
    TMDB_SOURCE_SCHEMA,
)

BUILTIN_SOURCE_IDS: tuple[str, ...] = (
    "bangumi.public",
    "bangumi.account",
    "bangumi.archive",
    "tmdb.api",
)


# ----------------------------------------------------------------------
# persisted state
# ----------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class SourceSettings:
    """Immutable persisted view of one source; ``revision == 0`` means "not persisted"."""

    source_id: str
    enabled: bool
    configuration: Mapping[str, Any] = field(default_factory=dict)
    revision: int = 0
    updated_at: str | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.source_id, str) or not 1 <= len(self.source_id) <= 128:
            raise ValueError("source_id must be 1-128 characters")
        if not isinstance(self.enabled, bool):
            raise ValueError("enabled must be a boolean")
        if isinstance(self.revision, bool) or not isinstance(self.revision, int):
            raise ValueError("revision must be an integer")
        if self.revision < 0:
            raise ValueError("revision must not be negative")
        if not isinstance(self.configuration, Mapping):
            raise ValueError("configuration must be a mapping")
        object.__setattr__(self, "configuration", MappingProxyType(dict(self.configuration)))


class SourceSettingsStore(Protocol):
    """Persistence port; a CAS mismatch must raise :class:`SourceSettingsConflict`."""

    def list_all(self) -> Sequence[SourceSettings]: ...

    def get(self, source_id: str) -> SourceSettings | None: ...

    def upsert(
        self, settings: SourceSettings, *, expected_revision: int | None = None
    ) -> SourceSettings: ...


class RegistryPublisher(Protocol):
    """The snapshot holder the settings service publishes into."""

    def snapshot(self) -> Any: ...

    def publish(self, registry: Any) -> None: ...


class SourceSecretWriter(Protocol):
    """Encrypted per-source secret persistence for secret configuration fields.

    Implementations must never return the plaintext through a read API; only
    :meth:`configured` is safe for that purpose.
    """

    def save(self, source_id: str, value: str) -> str: ...

    def configured(self, source_id: str) -> bool: ...

    def delete(self, source_id: str) -> None: ...


def _copy_effective(settings: SourceSettings, *, enabled: bool | None = None) -> SourceSettings:
    return SourceSettings(
        source_id=settings.source_id,
        enabled=settings.enabled if enabled is None else enabled,
        configuration=settings.configuration,
        revision=settings.revision,
        updated_at=settings.updated_at,
    )


class SourceSettingsService:
    """Merge persisted settings with deployment defaults and publish runtime snapshots."""

    def __init__(
        self,
        *,
        store: SourceSettingsStore,
        holder: RegistryPublisher,
        build_snapshot: Callable[[Sequence[SourceSettings]], Any],
        defaults: Sequence[SourceSettings] = (),
        schemas: Sequence[SourceConfigurationSchema] | None = None,
        forced_disabled_source_ids: frozenset[str] = frozenset(),
        secret_writer: SourceSecretWriter | None = None,
        secret_probe: Callable[[str], bool] | None = None,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._store = store
        self._holder = holder
        self._build_snapshot = build_snapshot
        self._defaults: dict[str, SourceSettings] = {}
        for item in defaults:
            if item.source_id in self._defaults:
                raise ValueError(f"duplicate default source settings: {item.source_id}")
            self._defaults[item.source_id] = item
        self._schemas: dict[str, SourceConfigurationSchema] = {
            item.source_id: item
            for item in (BUILTIN_SOURCE_SCHEMAS if schemas is None else schemas)
        }
        unknown_defaults = set(self._defaults) - set(self._schemas)
        if unknown_defaults:
            LOGGER.debug(
                "source settings defaults without a configuration schema: %s",
                sorted(unknown_defaults),
            )
        self._forced_disabled = frozenset(forced_disabled_source_ids)
        self._secret_writer = secret_writer
        # Deployment-provided credential material (for example an environment
        # token) counts as configured without being stored in the database.
        self._secret_probe = secret_probe
        self._now_callable: Callable[[], datetime] = now
        self._write_lock = threading.RLock()

    # -- reads ---------------------------------------------------------
    @property
    def holder(self) -> RegistryPublisher:
        return self._holder

    def schemas(self) -> tuple[SourceConfigurationSchema, ...]:
        order = [item.source_id for item in BUILTIN_SOURCE_SCHEMAS]
        return tuple(self._schemas[source_id] for source_id in order if source_id in self._schemas)

    def schema(self, source_id: str) -> SourceConfigurationSchema | None:
        return self._schemas.get(source_id)

    def source_ids(self) -> tuple[str, ...]:
        return tuple(self._defaults)

    def list_all(self) -> tuple[SourceSettings, ...]:
        persisted = {item.source_id: item for item in self._store.list_all()}
        unknown = set(persisted) - set(self._defaults)
        if unknown:
            LOGGER.warning(
                "ignoring persisted settings for unregistered sources: %s", sorted(unknown)
            )
        effective: list[SourceSettings] = []
        for source_id, default in self._defaults.items():
            current = persisted.get(source_id, default)
            if current.source_id in self._forced_disabled and current.enabled:
                current = _copy_effective(current, enabled=False)
            effective.append(current)
        return tuple(effective)

    def get(self, source_id: str) -> SourceSettings | None:
        for item in self.list_all():
            if item.source_id == source_id:
                return item
        return None

    def current_registry(self) -> Any:
        return self._holder.snapshot()

    # -- writes --------------------------------------------------------
    def update(
        self,
        *,
        context: ServiceRequestContext,
        source_id: str,
        enabled: bool | None = None,
        configuration: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> SourceSettings:
        """Serialize the full read/build/CAS/publish sequence within this process."""
        with self._write_lock:
            return self._update_serialized(
                context=context,
                source_id=source_id,
                enabled=enabled,
                configuration=configuration,
                expected_revision=expected_revision,
            )

    def _update_serialized(
        self,
        *,
        context: ServiceRequestContext,
        source_id: str,
        enabled: bool | None = None,
        configuration: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> SourceSettings:
        """Validate, snapshot, CAS-persist and publish one source update."""
        require_scope(context, MANAGE_SCOPE)
        current = self.get(source_id)
        if current is None:
            raise ServiceError("not_found")
        if enabled is not None and not isinstance(enabled, bool):
            raise ServiceError("invalid_request")
        if expected_revision is not None and (
            isinstance(expected_revision, bool) or not isinstance(expected_revision, int)
        ):
            raise ServiceError("invalid_request")
        if expected_revision is not None and expected_revision != current.revision:
            raise ServiceError("conflict", current_revision=current.revision)
        if enabled is True and source_id in self._forced_disabled:
            raise ServiceError("deployment_locked")
        resolved_configuration: Mapping[str, Any] = current.configuration
        if configuration is not None:
            schema = self._schemas.get(source_id)
            if schema is None:
                raise ServiceError("invalid_request")
            if not isinstance(configuration, Mapping):
                raise ServiceError("invalid_request")
            settings_payload = dict(configuration)
            secrets_to_store: dict[str, str] = {}
            try:
                for item in schema.fields:
                    if not item.secret:
                        continue
                    raw = settings_payload.pop(item.key, None)
                    if raw is None:
                        continue
                    if not isinstance(raw, str):
                        raise SourceConfigurationError(f"{item.key} must be a string")
                    text = raw.strip()
                    if not text or text == SECRET_PLACEHOLDER:
                        # Blank input or the read-only placeholder keeps the stored secret.
                        continue
                    secrets_to_store[item.key] = item.validate(raw)
            except SourceConfigurationError as error:
                # The message names the field only; the submitted value is never logged.
                LOGGER.debug("rejected source secret for %s: %s", source_id, error)
                raise ServiceError("invalid_request") from error
            try:
                resolved_configuration = schema.validate(
                    settings_payload, current=current.configuration
                )
            except SourceConfigurationError as error:
                LOGGER.debug("rejected source configuration for %s: %s", source_id, error)
                raise ServiceError("invalid_request") from error
            self._save_secrets(source_id, secrets_to_store)
        if enabled is None and configuration is None:
            return current
        new_enabled = current.enabled if enabled is None else enabled
        if new_enabled == current.enabled and resolved_configuration == current.configuration:
            return current

        candidate = SourceSettings(
            source_id=source_id,
            enabled=new_enabled,
            configuration=resolved_configuration,
            revision=current.revision + 1,
            updated_at=self._now().isoformat(),
        )
        effective_after = tuple(
            candidate if item.source_id == source_id else item for item in self.list_all()
        )
        # Build first: a bad adapter snapshot must never reach persistence or the
        # published registry, and the currently available configuration stays intact.
        snapshot = self._build_snapshot(effective_after)
        try:
            persisted = self._store.upsert(candidate, expected_revision=current.revision)
        except SourceSettingsConflict as error:
            latest = self._store.get(source_id)
            raise ServiceError(
                "conflict",
                current_revision=latest.revision if latest is not None else current.revision,
            ) from error
        try:
            self._holder.publish(snapshot)
        except Exception:  # noqa: BLE001 - publish boundary; rebuild from persisted state
            LOGGER.exception("publishing source settings snapshot failed; rebuilding")
            try:
                self._holder.publish(self._build_snapshot(self.list_all()))
            except Exception:  # noqa: BLE001 - recovery boundary
                LOGGER.exception("recovering source settings snapshot failed")
                raise ServiceError("internal_error") from None
        LOGGER.info("updated source settings for %s (revision %s)", source_id, persisted.revision)
        return persisted

    def apply_persisted(self) -> tuple[SourceSettings, ...]:
        """Build and publish the runtime snapshot from persisted settings (startup)."""
        effective = self.list_all()
        self._holder.publish(self._build_snapshot(effective))
        LOGGER.debug("published source settings snapshot for %s sources", len(effective))
        return effective

    # -- credential status ----------------------------------------------
    def credential_configured(self, source_id: str) -> bool:
        """Whether encrypted or deployment credential material is available."""

        probe = self._secret_probe
        if probe is not None and probe(source_id):
            return True
        writer = self._secret_writer
        if writer is None or self._schemas.get(source_id) is None:
            return False
        return writer.configured(source_id)

    def clear_credential(
        self,
        *,
        context: ServiceRequestContext,
        source_id: str,
        expected_revision: int | None = None,
    ) -> SourceSettings:
        """Remove the stored secret without changing the persisted settings revision."""
        with self._write_lock:
            require_scope(context, MANAGE_SCOPE)
            current = self.get(source_id)
            if current is None:
                raise ServiceError("not_found")
            if expected_revision is not None:
                if isinstance(expected_revision, bool) or not isinstance(expected_revision, int):
                    raise ServiceError("invalid_request")
                if expected_revision != current.revision:
                    raise ServiceError("conflict", current_revision=current.revision)
            writer = self._secret_writer
            if writer is None:
                raise ServiceError("credential_unavailable")
            writer.delete(source_id)
            LOGGER.info("removed source credential for %s", source_id)
            return current

    def _save_secrets(self, source_id: str, secrets: Mapping[str, str]) -> None:
        if not secrets:
            return
        writer = self._secret_writer
        if writer is None:
            raise ServiceError("credential_unavailable")
        for value in secrets.values():
            writer.save(source_id, value)

    def _now(self) -> datetime:
        return self._now_callable()


__all__ = [
    "BANGUMI_ACCOUNT_SCHEMA",
    "BANGUMI_ARCHIVE_SCHEMA",
    "BANGUMI_PUBLIC_SCHEMA",
    "BUILTIN_SOURCE_IDS",
    "BUILTIN_SOURCE_SCHEMAS",
    "SECRET_PLACEHOLDER",
    "SNAPSHOT_SCHEMA_VERSION",
    "SourceConfigurationError",
    "SourceConfigurationField",
    "SourceConfigurationSchema",
    "SourceSecretWriter",
    "SourceSettings",
    "SourceSettingsConflict",
    "SourceSettingsService",
    "SourceSettingsStore",
    "TMDB_SOURCE_SCHEMA",
]
