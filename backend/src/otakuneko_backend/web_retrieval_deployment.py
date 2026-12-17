"""Owner-managed web retrieval deployment: configuration, credentials and runtime state.

WEB-R1 turns the formerly environment-only switch into a product surface: the
local owner configures the DeepSeek API key and the bounded call parameters in
the real application settings page, and the same backend process picks the
change up for the next Run without a restart.

Design invariants:

* the DeepSeek API key is AES-256-GCM ciphertext in its own table, encrypted
  with a key file created automatically under the application data directory;
  it never enters the settings JSON, the Journal, logs, responses or the UI once
  saved;
* the deployment row holds only non-secret parameters, enablement and a
  monotonically increasing revision used for optimistic concurrency;
* pause keeps the encrypted credential, resume re-enables it, explicit removal
  deletes it, and there is no silent fallback to an environment key, the model
  credential or another principal's key;
* one service instance keeps a per-process snapshot so trust decisions and the
  request-time credential resolution see saves immediately without rebuilding
  the Host; HTTP reads refresh from the database so multiple tabs agree.
"""

from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from otakuneko_infrastructure.credential_cipher import (
    CredentialCipher,
    CredentialError,
    CredentialStoreDatabase,
    EncryptedCredentialStore,
    load_key,
)
from otakuneko_services.contracts import ServiceError

WEB_RETRIEVAL_DEPLOYMENT_PURPOSE = "web_retrieval"
WEB_RETRIEVAL_DEPLOYMENT_TABLE = "web_retrieval_deployments"
WEB_RETRIEVAL_CREDENTIAL_TABLE = "web_retrieval_credentials"

WEB_RETRIEVAL_CREDENTIAL_KEY_ENV = "OTAKUNEKO_WEB_RETRIEVAL_KEY"
WEB_RETRIEVAL_CREDENTIAL_KEY_FILE_NAME = "web-retrieval.key"

WEB_RETRIEVAL_DEPLOYMENT_ID_PREFIX = "wrd_"
WEB_RETRIEVAL_CREDENTIAL_ID_PREFIX = "wrc_"
WEB_RETRIEVAL_API_KEY_PAYLOAD_KEY = "api_key"

WEB_RETRIEVAL_CONFIG_SCHEMA_VERSION = "web-retrieval-config-v2"

# The business wheel must remain importable without the Harness packages.
# These are the server-side ceilings of the Web Retrieval capability contract;
# keep them aligned with harness_core.tools.web_retrieval (tested by the
# independent business-wheel import gate).
MAX_RUN_EXTERNAL_CALLS = 8
MAX_RUN_FETCH_URLS = 4
MAX_SEARCH_RESULTS = 10

WEB_RETRIEVAL_ACTIONS = ("save", "pause", "resume", "replace_key", "remove")

MAX_API_KEY_CHARS = 512
MIN_API_KEY_CHARS = 8

_LAST_OUTCOME_STATUSES = frozenset({"succeeded", "failed", "unknown", "quota_exhausted"})


# ---------------------------------------------------------------------------
# Parameters (server defaults, ranges and validation)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class WebRetrievalParameters:
    """The bounded, owner-visible knobs of one installation.

    The server address and billing subject are trusted deployment facts.
    Approval follows the Run permission mode.
    """

    max_calls_per_run: int = 5
    max_fetch_urls_per_run: int = 4
    default_search_results: int = 5
    search_timeout_seconds: int = 10
    fetch_timeout_seconds: int = 20
    max_response_bytes: int = 524288

    def to_dict(self) -> dict[str, int]:
        return {
            "max_calls_per_run": self.max_calls_per_run,
            "max_fetch_urls_per_run": self.max_fetch_urls_per_run,
            "default_search_results": self.default_search_results,
            "search_timeout_seconds": self.search_timeout_seconds,
            "fetch_timeout_seconds": self.fetch_timeout_seconds,
            "max_response_bytes": self.max_response_bytes,
        }


WEB_RETRIEVAL_PARAMETER_LIMITS: dict[str, tuple[int, int]] = {
    "max_calls_per_run": (1, MAX_RUN_EXTERNAL_CALLS),
    "max_fetch_urls_per_run": (1, MAX_RUN_FETCH_URLS),
    "default_search_results": (1, MAX_SEARCH_RESULTS),
    "search_timeout_seconds": (1, 30),
    "fetch_timeout_seconds": (1, 30),
    "max_response_bytes": (1024, 1048576),
}
"""Inclusive ``(minimum, maximum)`` bounds of every configurable parameter."""

WEB_RETRIEVAL_PARAMETER_NAMES = frozenset(WEB_RETRIEVAL_PARAMETER_LIMITS)

DEFAULT_WEB_RETRIEVAL_PARAMETERS = WebRetrievalParameters()


def default_web_retrieval_parameters() -> WebRetrievalParameters:
    return DEFAULT_WEB_RETRIEVAL_PARAMETERS


def web_retrieval_parameter_limits() -> dict[str, dict[str, int]]:
    """Limits in the JSON shape the settings page renders (``min``/``max``)."""

    return {
        name: {"min": bounds[0], "max": bounds[1]}
        for name, bounds in WEB_RETRIEVAL_PARAMETER_LIMITS.items()
    }


def normalize_web_retrieval_parameters(
    value: Mapping[str, Any] | None,
    *,
    base: WebRetrievalParameters | None = None,
) -> WebRetrievalParameters:
    """Merge one trusted owner payload over *base* and validate every field."""

    resolved = base if base is not None else DEFAULT_WEB_RETRIEVAL_PARAMETERS
    if value is None:
        return resolved
    if not isinstance(value, Mapping):
        raise ServiceError("invalid_arguments")
    unknown = set(value) - WEB_RETRIEVAL_PARAMETER_NAMES
    if unknown:
        raise ServiceError("invalid_arguments")
    changes: dict[str, int] = {}
    for name, raw in value.items():
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ServiceError("invalid_arguments")
        minimum, maximum = WEB_RETRIEVAL_PARAMETER_LIMITS[name]
        if not minimum <= raw <= maximum:
            raise ServiceError("invalid_arguments")
        changes[name] = raw
    return replace(resolved, **changes) if changes else resolved


def validate_api_key(value: object) -> str:
    """Return a usable plaintext API key or raise without echoing the value."""

    if not isinstance(value, str):
        raise ServiceError("invalid_arguments")
    if any(character.isspace() for character in value) or any(
        ord(character) < 32 for character in value
    ):
        raise ServiceError("invalid_arguments")
    if "*" in value or "•" in value:
        # A masked placeholder must never overwrite the stored credential.
        raise ServiceError("invalid_arguments")
    if not MIN_API_KEY_CHARS <= len(value) <= MAX_API_KEY_CHARS:
        raise ServiceError("invalid_arguments")
    return value


# ---------------------------------------------------------------------------
# Owner scope and snapshot
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True, kw_only=True)
class WebRetrievalOwner:
    tenant_id: str
    owner_id: str


def web_retrieval_owner(
    *,
    tenant_id: str,
    principal_id: str,
    principal_kind: str,
    authorization_subject_ref: str | None,
    delegation_ref: str | None,
) -> WebRetrievalOwner:
    """Resolve the local-owner scope; only a direct user may manage the Key."""

    if principal_kind != "user" or delegation_ref is not None:
        raise ServiceError("permission_denied")
    subject = authorization_subject_ref or principal_id
    if subject != principal_id:
        raise ServiceError("permission_denied")
    if not tenant_id or not principal_id:
        raise ServiceError("permission_denied")
    return WebRetrievalOwner(tenant_id=tenant_id, owner_id=principal_id)


@dataclass(frozen=True, slots=True, kw_only=True)
class WebRetrievalDeploymentSnapshot:
    """Non-secret persisted state, safe to hand to trust decisions and views."""

    deployment_id: str
    tenant_id: str
    owner_id: str
    enabled: bool
    parameters: WebRetrievalParameters
    revision: int
    credential_id: str | None = None
    last_outcome: Mapping[str, Any] | None = None
    updated_at: str | None = None

    @property
    def credential_configured(self) -> bool:
        return self.credential_id is not None

    @property
    def active(self) -> bool:
        """Enabled with a stored credential: the only state that may call out."""

        return self.enabled and self.credential_id is not None


# ---------------------------------------------------------------------------
# Encryption key and stores
# ---------------------------------------------------------------------------


def web_retrieval_credential_key_path(data_dir: Path) -> Path:
    return Path(data_dir) / "credentials" / WEB_RETRIEVAL_CREDENTIAL_KEY_FILE_NAME


def load_web_retrieval_cipher(data_dir: Path | None) -> CredentialCipher:
    """Load or create the automatic Key-encryption key for web retrieval.

    The normal local install passes its data directory, so the first save
    creates a key file the owner never sees or manages. A deployment without a
    data directory must supply ``OTAKUNEKO_WEB_RETRIEVAL_KEY``; there is no
    fallback to another feature's key.
    """

    if data_dir is not None:
        return CredentialCipher(
            key=load_key(
                env_names=(WEB_RETRIEVAL_CREDENTIAL_KEY_ENV,),
                key_path=web_retrieval_credential_key_path(data_dir),
            )
        )
    value = os.environ.get(WEB_RETRIEVAL_CREDENTIAL_KEY_ENV)
    if not value or not value.strip():
        raise CredentialError(
            "credential_key_missing",
            "set OTAKUNEKO_WEB_RETRIEVAL_KEY when no data directory is configured",
        )
    from otakuneko_infrastructure.credential_cipher import decode_env_key

    return CredentialCipher(key=decode_env_key(value, env_name=WEB_RETRIEVAL_CREDENTIAL_KEY_ENV))


def _scope_digest(tenant_id: str, owner_id: str) -> str:
    seed = f"{tenant_id}:{owner_id}:{WEB_RETRIEVAL_DEPLOYMENT_PURPOSE}".encode()
    return hashlib.sha256(seed).hexdigest()[:40]


def web_retrieval_deployment_id(tenant_id: str, owner_id: str) -> str:
    return f"{WEB_RETRIEVAL_DEPLOYMENT_ID_PREFIX}{_scope_digest(tenant_id, owner_id)}"


def web_retrieval_credential_id(tenant_id: str, owner_id: str) -> str:
    return f"{WEB_RETRIEVAL_CREDENTIAL_ID_PREFIX}{_scope_digest(tenant_id, owner_id)}"


def _now_iso(clock: Callable[[], datetime] | None) -> str:
    moment = clock() if clock is not None else datetime.now(UTC)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    return moment.astimezone(UTC).isoformat()


def _encode_outcome(outcome: Mapping[str, Any] | None) -> str | None:
    if outcome is None:
        return None
    status = outcome.get("status")
    if status not in _LAST_OUTCOME_STATUSES:
        raise ServiceError("invalid_arguments")
    error_code = outcome.get("error_code")
    if error_code is not None and (not isinstance(error_code, str) or len(error_code) > 128):
        raise ServiceError("invalid_arguments")
    payload: dict[str, Any] = {"status": status}
    if error_code is not None:
        payload["error_code"] = error_code
    encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    if len(encoded) > 1024:
        raise ServiceError("invalid_arguments")
    return encoded


def _decode_outcome(value: object) -> Mapping[str, Any] | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError:
        return None
    if not isinstance(decoded, dict) or decoded.get("status") not in _LAST_OUTCOME_STATUSES:
        return None
    return decoded


class WebRetrievalDeploymentService:
    """Read/write owner deployment state and resolve it for one Run.

    ``cipher_factory`` is lazy on purpose: the first save creates the key file,
    while a fresh install that never configures the feature needs no key at all.
    """

    def __init__(
        self,
        database: CredentialStoreDatabase,
        *,
        cipher_factory: Callable[[], CredentialCipher],
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._database = database
        self._cipher_factory = cipher_factory
        self._clock = clock
        self._credentials: EncryptedCredentialStore | None = None
        self._snapshot: WebRetrievalDeploymentSnapshot | None = None

    # -- credentials -------------------------------------------------------

    def _credential_store(self) -> EncryptedCredentialStore:
        if self._credentials is None:
            self._credentials = EncryptedCredentialStore(
                self._database,
                self._cipher_factory(),
                table=WEB_RETRIEVAL_CREDENTIAL_TABLE,
                id_prefix=WEB_RETRIEVAL_CREDENTIAL_ID_PREFIX,
            )
        return self._credentials

    def _save_api_key(
        self,
        credential_id: str,
        api_key: str,
        *,
        executor: object,
    ) -> None:
        try:
            self._credential_store().save(
                credential_id,
                {WEB_RETRIEVAL_API_KEY_PAYLOAD_KEY: api_key},
                executor=executor,
            )
        except CredentialError as error:
            raise ServiceError("credential_unavailable") from error

    def _delete_credential(self, credential_id: str, *, executor: object) -> None:
        try:
            self._credential_store().delete(credential_id, executor=executor)
        except CredentialError as error:
            raise ServiceError("credential_unavailable") from error

    def resolve_api_key(self, snapshot: WebRetrievalDeploymentSnapshot) -> str | None:
        """Decrypt the Key at the trusted send boundary; no cross-owner sharing."""

        if snapshot.credential_id is None:
            return None
        try:
            payload = self._credential_store().load(snapshot.credential_id)
        except (CredentialError, ServiceError):
            return None
        value = payload.get(WEB_RETRIEVAL_API_KEY_PAYLOAD_KEY)
        if not isinstance(value, str) or not value:
            return None
        return value

    # -- reads -------------------------------------------------------------

    def _row(self, owner: WebRetrievalOwner) -> Mapping[str, Any] | None:
        with self._database.transaction() as transaction:
            row = transaction.execute(
                f"SELECT deployment_id, enabled, params_json, revision, credential_id, "
                f"last_outcome_json, updated_at FROM {WEB_RETRIEVAL_DEPLOYMENT_TABLE} "
                "WHERE tenant_id = ? AND owner_id = ? AND purpose = ?",
                (owner.tenant_id, owner.owner_id, WEB_RETRIEVAL_DEPLOYMENT_PURPOSE),
            ).fetchone()
        return None if row is None else dict(row)

    def snapshot_for(
        self, owner: WebRetrievalOwner, *, refresh: bool = False
    ) -> WebRetrievalDeploymentSnapshot:
        cached = self._snapshot
        if (
            cached is not None
            and not refresh
            and (cached.tenant_id == owner.tenant_id and cached.owner_id == owner.owner_id)
        ):
            return cached
        row = self._row(owner)
        if row is None:
            raise ServiceError("web_retrieval_unconfigured")
        snapshot = self._snapshot_from_row(owner, row)
        self._snapshot = snapshot
        return snapshot

    def try_snapshot(self) -> WebRetrievalDeploymentSnapshot | None:
        return self._snapshot

    def refresh(self) -> WebRetrievalDeploymentSnapshot | None:
        cached = self._snapshot
        if cached is None:
            return None
        row = self._row(WebRetrievalOwner(tenant_id=cached.tenant_id, owner_id=cached.owner_id))
        if row is None:
            self._snapshot = None
            return None
        snapshot = self._snapshot_from_row(
            WebRetrievalOwner(tenant_id=cached.tenant_id, owner_id=cached.owner_id), row
        )
        self._snapshot = snapshot
        return snapshot

    @staticmethod
    def _snapshot_from_row(
        owner: WebRetrievalOwner, row: Mapping[str, Any]
    ) -> WebRetrievalDeploymentSnapshot:
        try:
            parameters = normalize_web_retrieval_parameters(json.loads(str(row["params_json"])))
        except (json.JSONDecodeError, ValueError, ServiceError):
            parameters = DEFAULT_WEB_RETRIEVAL_PARAMETERS
        return WebRetrievalDeploymentSnapshot(
            deployment_id=str(row["deployment_id"]),
            tenant_id=owner.tenant_id,
            owner_id=owner.owner_id,
            enabled=bool(row["enabled"]),
            parameters=parameters,
            revision=int(row["revision"]),
            credential_id=(None if row["credential_id"] is None else str(row["credential_id"])),
            last_outcome=_decode_outcome(row.get("last_outcome_json")),
            updated_at=None if row.get("updated_at") is None else str(row["updated_at"]),
        )

    def state(
        self, owner: WebRetrievalOwner, *, refresh: bool = False
    ) -> WebRetrievalDeploymentSnapshot | None:
        """Persisted state or ``None`` when this owner never configured it."""

        try:
            return self.snapshot_for(owner, refresh=refresh)
        except ServiceError:
            return None

    # -- writes ------------------------------------------------------------

    @staticmethod
    def _revision_conflict(transaction: Any, owner: WebRetrievalOwner) -> ServiceError:
        row = transaction.execute(
            f"SELECT revision FROM {WEB_RETRIEVAL_DEPLOYMENT_TABLE} "
            "WHERE tenant_id = ? AND owner_id = ? AND purpose = ?",
            (owner.tenant_id, owner.owner_id, WEB_RETRIEVAL_DEPLOYMENT_PURPOSE),
        ).fetchone()
        return ServiceError(
            "revision_mismatch",
            current_revision=0 if row is None else int(row["revision"]),
        )

    def configure(
        self,
        owner: WebRetrievalOwner,
        *,
        action: str,
        api_key: str | None = None,
        parameters: Mapping[str, Any] | None = None,
        expected_revision: int | None = None,
    ) -> WebRetrievalDeploymentSnapshot:
        """Apply one owner action atomically in a single transaction."""

        if action not in WEB_RETRIEVAL_ACTIONS:
            raise ServiceError("invalid_arguments")
        normalized_key = None if api_key is None else validate_api_key(api_key)
        now = _now_iso(self._clock)
        with self._database.transaction() as transaction:
            row = transaction.execute(
                f"SELECT deployment_id, enabled, params_json, revision, credential_id, "
                f"last_outcome_json, updated_at FROM {WEB_RETRIEVAL_DEPLOYMENT_TABLE} "
                "WHERE tenant_id = ? AND owner_id = ? AND purpose = ?",
                (owner.tenant_id, owner.owner_id, WEB_RETRIEVAL_DEPLOYMENT_PURPOSE),
            ).fetchone()
            current = None if row is None else dict(row)
            # Revision 0 is the "never configured" state: a client that observed
            # the unconfigured view (revision null) sends 0 and is still rejected
            # once another writer has created the deployment (stale tab).
            current_revision = 0 if current is None else int(current["revision"])
            if expected_revision is not None and current_revision != expected_revision:
                raise ServiceError("revision_mismatch", current_revision=current_revision)
            if action == "remove":
                if current is None:
                    raise ServiceError("web_retrieval_unconfigured")
                credential_id = (
                    None if current["credential_id"] is None else str(current["credential_id"])
                )
                if credential_id is not None:
                    self._delete_credential(credential_id, executor=transaction)
                parameters_value = normalize_web_retrieval_parameters(
                    json.loads(str(current["params_json"]))
                )
                next_revision = int(current["revision"]) + 1
                updated = transaction.execute(
                    f"UPDATE {WEB_RETRIEVAL_DEPLOYMENT_TABLE} SET enabled = ?, params_json = ?, "
                    "revision = ?, credential_id = ?, last_outcome_json = NULL, updated_at = ? "
                    "WHERE deployment_id = ? AND revision = ?",
                    (
                        False,
                        json.dumps(parameters_value.to_dict(), sort_keys=True),
                        next_revision,
                        None,
                        now,
                        str(current["deployment_id"]),
                        int(current["revision"]),
                    ),
                )
                if updated.rowcount != 1:
                    raise self._revision_conflict(transaction, owner)
                snapshot = WebRetrievalDeploymentSnapshot(
                    deployment_id=str(current["deployment_id"]),
                    tenant_id=owner.tenant_id,
                    owner_id=owner.owner_id,
                    enabled=False,
                    parameters=parameters_value,
                    revision=next_revision,
                    credential_id=None,
                    last_outcome=None,
                    updated_at=now,
                )
                self._snapshot = snapshot
                return snapshot
            if action == "pause":
                if current is None:
                    raise ServiceError("web_retrieval_unconfigured")
                parameters_value = normalize_web_retrieval_parameters(
                    json.loads(str(current["params_json"]))
                )
                next_revision = int(current["revision"]) + 1
                updated = transaction.execute(
                    f"UPDATE {WEB_RETRIEVAL_DEPLOYMENT_TABLE} SET enabled = ?, revision = ?, "
                    "updated_at = ? WHERE deployment_id = ? AND revision = ?",
                    (
                        False,
                        next_revision,
                        now,
                        str(current["deployment_id"]),
                        int(current["revision"]),
                    ),
                )
                if updated.rowcount != 1:
                    raise self._revision_conflict(transaction, owner)
                snapshot = WebRetrievalDeploymentSnapshot(
                    deployment_id=str(current["deployment_id"]),
                    tenant_id=owner.tenant_id,
                    owner_id=owner.owner_id,
                    enabled=False,
                    parameters=parameters_value,
                    revision=next_revision,
                    credential_id=(
                        None if current["credential_id"] is None else str(current["credential_id"])
                    ),
                    last_outcome=_decode_outcome(current.get("last_outcome_json")),
                    updated_at=now,
                )
                self._snapshot = snapshot
                return snapshot
            if action == "resume":
                if current is None or current["credential_id"] is None:
                    raise ServiceError("web_retrieval_unconfigured")
                parameters_value = normalize_web_retrieval_parameters(
                    json.loads(str(current["params_json"]))
                )
                next_revision = int(current["revision"]) + 1
                updated = transaction.execute(
                    f"UPDATE {WEB_RETRIEVAL_DEPLOYMENT_TABLE} SET enabled = ?, revision = ?, "
                    "updated_at = ? WHERE deployment_id = ? AND revision = ?",
                    (
                        True,
                        next_revision,
                        now,
                        str(current["deployment_id"]),
                        int(current["revision"]),
                    ),
                )
                if updated.rowcount != 1:
                    raise self._revision_conflict(transaction, owner)
                snapshot = WebRetrievalDeploymentSnapshot(
                    deployment_id=str(current["deployment_id"]),
                    tenant_id=owner.tenant_id,
                    owner_id=owner.owner_id,
                    enabled=True,
                    parameters=parameters_value,
                    revision=next_revision,
                    credential_id=str(current["credential_id"]),
                    last_outcome=_decode_outcome(current.get("last_outcome_json")),
                    updated_at=now,
                )
                self._snapshot = snapshot
                return snapshot
            # save / replace_key
            if (
                action in {"save", "replace_key"}
                and current is not None
                and current["credential_id"] is not None
                and not current["enabled"]
            ):
                # A paused deployment must be resumed explicitly; re-enabling it as a
                # side effect of a configuration write would silently bypass the pause.
                raise ServiceError("web_retrieval_paused")
            if action == "replace_key" and normalized_key is None:
                raise ServiceError("invalid_arguments")
            existing_credential = (
                None
                if current is None or current["credential_id"] is None
                else str(current["credential_id"])
            )
            if action == "save" and normalized_key is None and existing_credential is None:
                raise ServiceError("invalid_arguments")
            base_parameters = (
                DEFAULT_WEB_RETRIEVAL_PARAMETERS
                if current is None
                else normalize_web_retrieval_parameters(json.loads(str(current["params_json"])))
            )
            parameters_value = normalize_web_retrieval_parameters(parameters, base=base_parameters)
            credential_id = existing_credential
            if normalized_key is not None:
                credential_id = web_retrieval_credential_id(owner.tenant_id, owner.owner_id)
                self._save_api_key(credential_id, normalized_key, executor=transaction)
            deployment_id = (
                str(current["deployment_id"])
                if current is not None
                else web_retrieval_deployment_id(owner.tenant_id, owner.owner_id)
            )
            next_revision = 1 if current is None else int(current["revision"]) + 1
            if current is None:
                written = transaction.execute(
                    f"INSERT INTO {WEB_RETRIEVAL_DEPLOYMENT_TABLE} "
                    "(deployment_id, tenant_id, owner_id, purpose, enabled, params_json, "
                    "revision, credential_id, last_outcome_json, created_at, updated_at) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
                    "ON CONFLICT (deployment_id) DO UPDATE SET "
                    "enabled = excluded.enabled, params_json = excluded.params_json, "
                    "revision = excluded.revision, credential_id = excluded.credential_id, "
                    "last_outcome_json = excluded.last_outcome_json, "
                    "updated_at = excluded.updated_at "
                    f"WHERE {WEB_RETRIEVAL_DEPLOYMENT_TABLE}.revision = ?",
                    (
                        deployment_id,
                        owner.tenant_id,
                        owner.owner_id,
                        WEB_RETRIEVAL_DEPLOYMENT_PURPOSE,
                        True,
                        json.dumps(parameters_value.to_dict(), sort_keys=True),
                        next_revision,
                        credential_id,
                        None,
                        now,
                        now,
                        current_revision,
                    ),
                )
            else:
                written = transaction.execute(
                    f"UPDATE {WEB_RETRIEVAL_DEPLOYMENT_TABLE} SET enabled = ?, params_json = ?, "
                    "revision = ?, credential_id = ?, last_outcome_json = ?, updated_at = ? "
                    "WHERE deployment_id = ? AND revision = ?",
                    (
                        True,
                        json.dumps(parameters_value.to_dict(), sort_keys=True),
                        next_revision,
                        credential_id,
                        None if normalized_key is not None else current.get("last_outcome_json"),
                        now,
                        deployment_id,
                        int(current["revision"]),
                    ),
                )
            if written.rowcount != 1:
                raise self._revision_conflict(transaction, owner)
            snapshot = WebRetrievalDeploymentSnapshot(
                deployment_id=deployment_id,
                tenant_id=owner.tenant_id,
                owner_id=owner.owner_id,
                enabled=True,
                parameters=parameters_value,
                revision=next_revision,
                credential_id=credential_id,
                last_outcome=(
                    None
                    if current is None or normalized_key is not None
                    else _decode_outcome(current.get("last_outcome_json"))
                ),
                updated_at=now,
            )
            self._snapshot = snapshot
            return snapshot

    def record_outcome(
        self, snapshot: WebRetrievalDeploymentSnapshot, outcome: Mapping[str, Any] | None
    ) -> None:
        """Persist the latest real call outcome for the settings page.

        Only safe facts (status and an error code) are stored; prompts, URLs and
        payloads never reach this table.
        """

        encoded = _encode_outcome(outcome)
        if encoded is None:
            return
        now = _now_iso(self._clock)
        with self._database.transaction() as transaction:
            transaction.execute(
                f"UPDATE {WEB_RETRIEVAL_DEPLOYMENT_TABLE} SET last_outcome_json = ?, "
                "updated_at = ? WHERE deployment_id = ? AND revision = ?",
                (encoded, now, snapshot.deployment_id, snapshot.revision),
            )
        if self._snapshot is not None and self._snapshot.deployment_id == snapshot.deployment_id:
            self._snapshot = None


__all__ = [
    "DEFAULT_WEB_RETRIEVAL_PARAMETERS",
    "MAX_API_KEY_CHARS",
    "MIN_API_KEY_CHARS",
    "WEB_RETRIEVAL_API_KEY_PAYLOAD_KEY",
    "WEB_RETRIEVAL_ACTIONS",
    "WEB_RETRIEVAL_CONFIG_SCHEMA_VERSION",
    "WEB_RETRIEVAL_CREDENTIAL_ID_PREFIX",
    "WEB_RETRIEVAL_CREDENTIAL_KEY_ENV",
    "WEB_RETRIEVAL_CREDENTIAL_KEY_FILE_NAME",
    "WEB_RETRIEVAL_CREDENTIAL_TABLE",
    "WEB_RETRIEVAL_DEPLOYMENT_ID_PREFIX",
    "WEB_RETRIEVAL_DEPLOYMENT_PURPOSE",
    "WEB_RETRIEVAL_DEPLOYMENT_TABLE",
    "WEB_RETRIEVAL_PARAMETER_LIMITS",
    "WEB_RETRIEVAL_PARAMETER_NAMES",
    "WebRetrievalDeploymentService",
    "WebRetrievalDeploymentSnapshot",
    "WebRetrievalOwner",
    "WebRetrievalParameters",
    "default_web_retrieval_parameters",
    "load_web_retrieval_cipher",
    "normalize_web_retrieval_parameters",
    "validate_api_key",
    "web_retrieval_credential_id",
    "web_retrieval_credential_key_path",
    "web_retrieval_deployment_id",
    "web_retrieval_owner",
    "web_retrieval_parameter_limits",
]
