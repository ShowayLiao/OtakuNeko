"""Registry-driven provider management for the data-source console page.

The manager is the single place that turns the registered sources, the persisted
source settings and the archive dataset state into the ``ProviderView`` payloads the
frontend renders.  Nothing here invents providers or states: every registered
source is listed even when disabled, and ``enabled``/``configured``/``auth`` are
always derived from real state instead of being hard-coded.
"""

from __future__ import annotations

import hmac
import logging
import uuid
from collections.abc import Iterable, Mapping
from typing import Any
from urllib.parse import quote

from otakuneko_services.account_state import (
    CREDENTIAL_STATUS_MISSING,
    AccountBindingState,
    AccountStateReaderPort,
)
from otakuneko_services.account_sync import AccountSyncService
from otakuneko_services.archive_datasets import (
    DEFAULT_SOURCE_ID,
    MANAGE_SCOPE,
    ArchiveDatasetService,
)
from otakuneko_services.context import require_scope
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.provider_contracts import ProviderError, ProviderSearchRequest
from otakuneko_services.provider_settings import (
    SNAPSHOT_SCHEMA_VERSION,
    SourceConfigurationSchema,
    SourceSettings,
    SourceSettingsService,
)
from otakuneko_services.source_connection_tests import (
    CONNECTION_TEST_FAILED,
    CONNECTION_TEST_SUCCESS,
    SourceConnectionTest,
    SourceConnectionTestStore,
    untested,
)

LOGGER = logging.getLogger(__name__)

ARCHIVE_PROVIDER_ID = "bangumi.archive"
ARCHIVE_NAME = "Bangumi Archive"
ARCHIVE_SUMMARY = "下载并导入后可用于本地作品检索。"
ARCHIVE_KIND = "local_archive"
ONLINE_KIND = "online_api"
ARCHIVE_CAPABILITIES = ("dataset_manage", "local_search", "media_lookup")
_PROVIDER_NAMES = {"bangumi": "Bangumi", "tmdb": "TMDB"}
_GENERIC_SOURCE_LABELS = frozenset({"online api", "offline archive"})
_ACTION_FIELDS = frozenset({"version", "archive_url", "job_id"})
_APPLY_FIELDS = frozenset({"configuration", "expected_revision"})
_REVISION_FIELDS = frozenset({"expected_revision"})
_TEST_FIELDS: frozenset[str] = frozenset()

_STATUS_AVAILABLE = "available"
_STATUS_NOT_READY = "not_ready"
_STATUS_NEEDS_CONFIGURATION = "needs_configuration"
_STATUS_ERROR = "error"
_STATUS_DISABLED = "disabled"

_ARCHIVE_RESOURCE_SUMMARY = "本地离线数据集；下载并导入后用于本地检索。"
_ONLINE_SUMMARY = "在线数据源；公共检索可用，账号授权独立管理。"
_ONLINE_CONFIGURED_SUMMARY = "在线数据源；公共检索能力可用。"
_ONLINE_AUTHORIZED_SUMMARY = "在线数据源；账号已绑定，可用于收藏同步。"
_SOURCE_SUMMARIES = {
    "bangumi.public": "作品检索、公开作品信息",
    "bangumi.account": "个人收藏、观看进度及账户授权访问",
    "tmdb.api": "在线作品检索、作品/剧集/单集信息（只读）",
}
AUTHORIZE_ACTION = "authorize"
AUTHENTICATE_ACTION = "authenticate"
CLEAR_CREDENTIAL_ACTION = "clear_credential"
DISCONNECT_ACTION = "disconnect"
APPLY_ACTION = "apply"
CONFIGURE_ACTION = "configure"
ENABLE_ACTION = "enable"
DISABLE_ACTION = "disable"
TEST_CONNECTION_ACTION = "test_connection"

_OAUTH_UNAVAILABLE_MESSAGE = "尚未配置 OAuth 应用"
_MAX_CREDENTIAL_LENGTH = 8192
_ACCOUNT_CAPABILITY_LABELS = {
    "account.identity.read": "读取账户身份",
    "collection.read": "读取个人收藏",
    "progress.read": "读取观看进度",
    "collection.write": "修改收藏及评分",
}
_IMPLEMENTED_ACCOUNT_CAPABILITIES = frozenset(
    {"account.identity.read", "collection.read", "progress.read"}
)
_PROBE_ERROR_CODES = {
    "provider_timeout": "timeout",
    "timeout": "timeout",
    "provider_rate_limited": "rate_limited",
    "rate_limited": "rate_limited",
    "provider_invalid_response": "invalid_response",
    "invalid_response": "invalid_response",
    "provider_unauthorized": "unauthorized",
    "unauthorized": "unauthorized",
    "proxy_error": "proxy_error",
    "not_found": "upstream_not_found",
}

_CAPABILITY_ALIASES = {
    "lookup_search": "media_lookup",
    "lookup_detail": "media_lookup",
    "catalog_import": "dataset_manage",
}


def _unified_capabilities(capabilities: Any) -> list[str]:
    unified = {_CAPABILITY_ALIASES.get(str(item), str(item)) for item in capabilities}
    return sorted(unified)


class ProviderManager:
    """Source metadata, status and operations."""

    def __init__(
        self,
        *,
        registry: Any,
        archive_datasets: ArchiveDatasetService,
        authorizable: frozenset[str] = frozenset(),
        settings: SourceSettingsService | None = None,
        oauth_configured: bool = False,
        accounts: AccountSyncService | None = None,
        account_state: AccountStateReaderPort | None = None,
        connection_tests: SourceConnectionTestStore | None = None,
        source_secrets: Any = None,
        now: Any = utc_now,
    ) -> None:
        self._registry = registry
        self._archive = archive_datasets
        # Providers with an interactive authorization flow; only these advertise
        # the ``authorize`` action, which the HTTP layer dispatches to OAuth start.
        self._authorizable = authorizable
        self._settings = settings
        self._oauth_configured = oauth_configured
        self._accounts = accounts
        self._account_state = account_state
        self._connection_tests = connection_tests
        self._source_secrets = source_secrets
        self._now = now
        self._archive_update: dict[str, Any] = {
            "update_available": None,
            "latest_version": None,
            "checked_at": None,
        }
        # Process-local connection probe fallback when no persistent store is
        # injected (used by unit tests); the durable record always wins.
        self._local_tests: dict[tuple[tuple[str, str] | None, str], SourceConnectionTest] = {}

    # ------------------------------------------------------------------
    # views
    # ------------------------------------------------------------------
    def list_providers(
        self,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        bound = authorized or frozenset()
        registrations = self._registry_descriptors()
        views: list[dict[str, Any]] = []
        for source in self._online_sources():
            descriptor = registrations.get(source.provider_id)
            if descriptor is None:
                continue
            views.append(self._online_view(source, descriptor, bound, owner))
        views.append(self._archive_view())
        return views

    def get_provider(
        self,
        provider_id: str,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        for view in self.list_providers(authorized=authorized, owner=owner):
            if view["id"] == provider_id or view["source_id"] == provider_id:
                return view
        raise ServiceError("not_found")

    def configuration(
        self,
        provider_id: str,
        *,
        authorized: frozenset[str] | None = None,
        owner: tuple[str, str] | None = None,
    ) -> dict[str, Any]:
        bound = authorized or frozenset()
        view = self.get_provider(provider_id, authorized=bound, owner=owner)
        if view["id"] == DEFAULT_SOURCE_ID:
            return {
                "provider_id": view["provider_id"],
                "source_id": DEFAULT_SOURCE_ID,
                "configuration": {
                    "type": "archive_resource",
                    "summary": _ARCHIVE_RESOURCE_SUMMARY,
                    "fields": view["configuration_schema"],
                    "values": view["configuration"],
                    "revision": view["revision"],
                    "schema_version": SNAPSHOT_SCHEMA_VERSION,
                    "auth": None,
                    "actions": [
                        action for action in view["available_actions"] if action != "cancel"
                    ],
                },
            }
        descriptor = self._registry_descriptors().get(view["provider_id"])
        if descriptor is None:
            raise ServiceError("not_found")
        view_state = self._account_state_for(owner, view["provider_id"])
        return {
            "provider_id": view["provider_id"],
            "source_id": view["source_id"],
            "configuration": {
                "type": "provider_settings",
                "summary": view["summary"],
                "fields": view["configuration_schema"],
                "values": view["configuration"],
                "revision": view["revision"],
                "schema_version": SNAPSHOT_SCHEMA_VERSION,
                "auth": {
                    "kind": descriptor.auth_kind,
                    "configured": view["configured"],
                    "authorized": True
                    if descriptor.auth_kind == "none"
                    else bool(view_state is not None and view_state.connected),
                },
                "actions": self._online_actions(view, state=view_state),
            },
        }

    # ------------------------------------------------------------------
    # per-user account self-service (no catalog.manage permission)
    # ------------------------------------------------------------------

    @staticmethod
    def _self_service_owner(context: ServiceRequestContext, provider_id: str) -> tuple[str, str]:
        if provider_id != "bangumi":
            raise ServiceError("not_found")
        if (
            context.principal_kind != "user"
            or context.delegation_ref is not None
            or context.authorization_subject_ref != context.principal_id
            or not context.tenant_id
            or not context.principal_id
        ):
            raise ServiceError("permission_denied")
        return (context.tenant_id, context.principal_id)

    def _personal_account_payload(
        self, context: ServiceRequestContext, provider_id: str
    ) -> dict[str, Any]:
        owner = self._self_service_owner(context, provider_id)
        view = self.get_provider(
            f"{provider_id}.account", authorized=frozenset({provider_id}), owner=owner
        )
        auth = view.get("auth")
        if not isinstance(auth, Mapping):
            raise ServiceError("not_found")
        return {
            "provider": provider_id,
            "source_id": str(view["source_id"]),
            "source_enabled": bool(view.get("enabled")),
            "oauth_available": bool(auth.get("oauth_available")),
            "oauth_hint": auth.get("oauth_hint"),
            "auth": dict(auth),
            "last_test": dict(view.get("last_test") or {}),
        }

    def personal_account(
        self, context: ServiceRequestContext, provider_id: str = "bangumi"
    ) -> dict[str, Any]:
        """Return only this direct user's own account binding projection."""
        return self._personal_account_payload(context, provider_id)

    async def connect_personal_account(
        self,
        context: ServiceRequestContext,
        credential: str | None,
        *,
        provider_id: str = "bangumi",
        request_key: str | None = None,
    ) -> dict[str, Any]:
        """Bind or re-authorize the caller's own Bangumi account with an Access Token.

        HTTP callers pass the client's Idempotency-Key through so account_sync's
        durable ledger can replay the same logical operation. The explicit
        keyword remains optional for trusted direct callers that have no key.
        """
        self._self_service_owner(context, provider_id)
        if self._accounts is None:
            raise ServiceError("action_unavailable")
        token = (credential or "").strip()
        if not token or len(token) > _MAX_CREDENTIAL_LENGTH:
            raise ServiceError("invalid_credential", message="访问令牌无效")
        await self._accounts.connect_account(
            context,
            provider=provider_id,
            request_key=request_key if request_key is not None else self._request_key(),
            access_token=token,
        )
        return self._personal_account_payload(context, provider_id)

    async def disconnect_personal_account(
        self,
        context: ServiceRequestContext,
        *,
        provider_id: str = "bangumi",
        request_key: str | None = None,
    ) -> dict[str, Any]:
        self._self_service_owner(context, provider_id)
        if self._accounts is None:
            raise ServiceError("action_unavailable")
        await self._accounts.disconnect_account(
            context,
            provider=provider_id,
            request_key=request_key if request_key is not None else self._request_key(),
        )
        return self._personal_account_payload(context, provider_id)

    async def test_personal_account_connection(
        self, context: ServiceRequestContext, *, provider_id: str = "bangumi"
    ) -> dict[str, Any]:
        owner = self._self_service_owner(context, provider_id)
        view = self.get_provider(
            f"{provider_id}.account", authorized=frozenset({provider_id}), owner=owner
        )
        await self._test_account_connection(context, view, owner)
        return self._personal_account_payload(context, provider_id)

    # ------------------------------------------------------------------
    # operations
    # ------------------------------------------------------------------
    async def perform_action(
        self,
        context: ServiceRequestContext,
        provider_id: str,
        action: str,
        payload: dict[str, Any] | None = None,
        *,
        authorized: frozenset[str] | None = None,
        credential: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        require_scope(context, MANAGE_SCOPE)
        body = dict(payload or {})
        allowed_fields = self._action_fields(action)
        if set(body) - allowed_fields:
            raise ServiceError("invalid_request")
        bound = authorized or frozenset()
        owner = self._owner(context)
        view = self.get_provider(provider_id, authorized=bound, owner=owner)
        if action not in self._allowed_actions(view, action):
            raise ServiceError("action_unavailable")
        if action in {ENABLE_ACTION, DISABLE_ACTION, APPLY_ACTION, CONFIGURE_ACTION}:
            return 200, self._settings_action(
                context, str(view["source_id"]), action, body, authorized=bound
            )
        if action == CLEAR_CREDENTIAL_ACTION:
            return 200, self._clear_credential(
                context, str(view["source_id"]), body, authorized=bound
            )
        if view["id"] == DEFAULT_SOURCE_ID:
            return await self._archive_action(context, action, body)
        if action == TEST_CONNECTION_ACTION:
            return 200, await self._test_connection(context, view, owner)
        if action == AUTHENTICATE_ACTION:
            return 200, await self._authenticate(
                context, view, body, credential=credential, authorized=bound
            )
        if action == DISCONNECT_ACTION:
            return 200, await self._disconnect(context, view, authorized=bound, owner=owner)
        if action == AUTHORIZE_ACTION:
            raise ServiceError("action_unavailable")
        raise ServiceError("invalid_action")

    @staticmethod
    def _action_fields(action: str) -> frozenset[str]:
        if action in {APPLY_ACTION, CONFIGURE_ACTION}:
            return _APPLY_FIELDS
        if action in {ENABLE_ACTION, DISABLE_ACTION}:
            return _REVISION_FIELDS
        if action in {TEST_CONNECTION_ACTION}:
            return _TEST_FIELDS
        if action in {AUTHENTICATE_ACTION}:
            return _REVISION_FIELDS
        if action in {DISCONNECT_ACTION}:
            return _TEST_FIELDS
        if action in {CLEAR_CREDENTIAL_ACTION}:
            return _REVISION_FIELDS
        return _ACTION_FIELDS

    @staticmethod
    def _allowed_actions(view: Mapping[str, Any], action: str) -> list[str]:
        actions = list(view.get("available_actions") or [])
        actions.extend(view.get("actions") or [])
        if action == CONFIGURE_ACTION and APPLY_ACTION in actions:
            # ``configure`` is the contract vocabulary for the same write.
            actions.append(CONFIGURE_ACTION)
        return actions

    def _settings_action(
        self,
        context: ServiceRequestContext,
        source_id: str,
        action: str,
        payload: Mapping[str, Any],
        *,
        authorized: frozenset[str],
    ) -> dict[str, Any]:
        if self._settings is None:
            raise ServiceError("action_unavailable")
        expected_revision = self._expected_revision(payload)
        if action in {APPLY_ACTION, CONFIGURE_ACTION}:
            configuration = payload.get("configuration")
            if not isinstance(configuration, Mapping):
                raise ServiceError("invalid_request")
            self._settings.update(
                context=context,
                source_id=source_id,
                configuration=configuration,
                expected_revision=expected_revision,
            )
        else:
            self._settings.update(
                context=context,
                source_id=source_id,
                enabled=action == ENABLE_ACTION,
                expected_revision=expected_revision,
            )
        return self.get_provider(source_id, authorized=authorized, owner=self._owner(context))

    def _clear_credential(
        self,
        context: ServiceRequestContext,
        source_id: str,
        payload: Mapping[str, Any],
        *,
        authorized: frozenset[str],
    ) -> dict[str, Any]:
        if self._settings is None:
            raise ServiceError("action_unavailable")
        self._settings.clear_credential(
            context=context,
            source_id=source_id,
            expected_revision=self._expected_revision(payload),
        )
        return self.get_provider(source_id, authorized=authorized, owner=self._owner(context))

    @staticmethod
    def _expected_revision(payload: Mapping[str, Any]) -> int | None:
        value = payload.get("expected_revision")
        if value is None:
            return None
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ServiceError("invalid_request")
        return value

    async def _archive_action(
        self,
        context: ServiceRequestContext,
        action: str,
        payload: dict[str, Any],
    ) -> tuple[int, dict[str, Any]]:
        configured_archive_url = self._configured_archive_url()
        if action in {"download", "retry", "update"}:
            job = await self._archive.install(
                context,
                DEFAULT_SOURCE_ID,
                request_key=self._request_key(),
                version=self._optional_string(payload, "version", 128),
                archive_url=(
                    self._optional_string(payload, "archive_url", 2048) or configured_archive_url
                ),
            )
            self._archive_update = {
                "update_available": None,
                "latest_version": None,
                "checked_at": None,
            }
            return 202, {
                "provider_id": ARCHIVE_PROVIDER_ID,
                "action": action,
                "job_id": job["job_id"],
                "status": job["status"],
            }
        if action == "import":
            ready = next(
                (
                    dataset
                    for dataset in self._archive.list_datasets(DEFAULT_SOURCE_ID)
                    if dataset["status"] == "ready"
                ),
                None,
            )
            if ready is None:
                raise ServiceError("conflict")
            dataset = await self._archive.activate_ready(context, ready["dataset_id"])
            return 200, {
                "provider_id": ARCHIVE_PROVIDER_ID,
                "action": action,
                "status": "succeeded",
                "dataset": dataset,
            }
        if action == "cancel":
            job_id = self._optional_string(payload, "job_id", 64)
            if job_id is None:
                pending = self._archive.active_job(DEFAULT_SOURCE_ID)
                job_id = pending["job_id"] if pending else None
            if job_id is None:
                raise ServiceError("not_found")
            return 200, {"job": await self._archive.cancel(job_id, context=context)}
        if action == "check_update":
            result = await self._archive.check_update(
                DEFAULT_SOURCE_ID, archive_url=configured_archive_url
            )
            self._archive_update = {
                "update_available": result.get("update_available"),
                "latest_version": result.get("latest_version"),
                "checked_at": result.get("checked_at"),
            }
            return 200, result
        raise ServiceError("invalid_action")

    async def _test_connection(
        self,
        context: ServiceRequestContext,
        view: Mapping[str, Any],
        owner: tuple[str, str] | None,
    ) -> dict[str, Any]:
        source_id = str(view["source_id"])
        if str(view.get("auth_kind") or "") == "account":
            return await self._test_account_connection(context, view, owner)
        # Never call upstream unless the source is both enabled and has usable
        # credential material; otherwise report the concrete local reason.
        if not bool(view.get("enabled")):
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="disabled",
                message=None,
            )
        if not self._secrets_configured(source_id):
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="needs_configuration",
                message=None,
            )
        try:
            registration = self._registry.lookup_source(source_id)
            if registration is None:
                raise ServiceError("provider_unavailable")
            probe = getattr(registration, "connection_probe", None)
            if not callable(probe):
                lookup = getattr(registration, "lookup", None)
                probe = getattr(lookup, "connection_probe", None)
            if callable(probe):
                image_base = await probe()
                if not isinstance(image_base, str) or not image_base.startswith("https://"):
                    raise ProviderError("invalid_response")
            else:
                await registration.search(
                    ProviderSearchRequest(
                        query="", media_types=frozenset(), entity_kinds=frozenset(), limit=1
                    )
                )
        except ServiceError as error:
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code=_PROBE_ERROR_CODES.get(error.code, "unavailable"),
                message=None,
            )
        except ProviderError as error:
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code=_PROBE_ERROR_CODES.get(error.kind, "unavailable"),
                message=None,
            )
        except Exception:  # noqa: BLE001 - connectivity probe boundary
            LOGGER.debug("source %s connection probe failed", source_id, exc_info=True)
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="unavailable",
                message=None,
            )
        return self._record_test(
            context, source_id, state=CONNECTION_TEST_SUCCESS, error_code=None, message=None
        )

    async def _test_account_connection(
        self,
        context: ServiceRequestContext,
        view: Mapping[str, Any],
        owner: tuple[str, str] | None,
    ) -> dict[str, Any]:
        source_id = str(view["source_id"])
        provider_id = str(view["provider_id"])
        state = self._account_state_for(owner, provider_id)
        if state is None or state.credential_status == CREDENTIAL_STATUS_MISSING:
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="invalid_credential",
                message="尚未绑定账户",
            )
        if self._accounts is None:
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="unavailable",
                message=None,
            )
        try:
            access_token = await self._accounts.access_token_for(context, provider=provider_id)
        except ServiceError:
            access_token = None
        if access_token is None:
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="reauth_required",
                message=None,
            )
        connector = self._registry.account_connector(provider_id)
        if connector is None:
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="unavailable",
                message=None,
            )
        try:
            await connector.verify_credential(access_token)
        except ProviderError as error:
            if error.kind == "unauthorized":
                if not await self._tested_credential_is_current(context, provider_id, access_token):
                    # A reauthorization or disconnect finished while this probe
                    # was in flight. The old result (especially an unauthorized
                    # one) must never expire or overwrite the newer binding.
                    return untested(source_id).action_view()
                await self._accounts.mark_reauth_required(context, provider=provider_id)
                return self._record_test(
                    context,
                    source_id,
                    state=CONNECTION_TEST_FAILED,
                    error_code="invalid_credential",
                    message=None,
                )
            if not await self._tested_credential_is_current(context, provider_id, access_token):
                return untested(source_id).action_view()
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code=_PROBE_ERROR_CODES.get(error.kind, "unavailable"),
                message=None,
            )
        except Exception:  # noqa: BLE001 - connectivity probe boundary
            LOGGER.debug("account source %s probe failed", source_id, exc_info=True)
            if not await self._tested_credential_is_current(context, provider_id, access_token):
                return untested(source_id).action_view()
            return self._record_test(
                context,
                source_id,
                state=CONNECTION_TEST_FAILED,
                error_code="unavailable",
                message=None,
            )
        if not await self._tested_credential_is_current(context, provider_id, access_token):
            return untested(source_id).action_view()
        return self._record_test(
            context, source_id, state=CONNECTION_TEST_SUCCESS, error_code=None, message=None
        )

    async def _tested_credential_is_current(
        self,
        context: ServiceRequestContext,
        provider_id: str,
        tested_access_token: str,
    ) -> bool:
        """Whether the tested credential still belongs to the current binding.

        Comparing the transient tokens in memory avoids recording a late probe
        result against a credential that replaced it. Neither token is stored,
        logged, or returned by this check.
        """

        assert self._accounts is not None
        try:
            current = await self._accounts.access_token_for(context, provider=provider_id)
        except Exception:  # noqa: BLE001 - stale-result guard must fail closed
            return False
        return current is not None and hmac.compare_digest(current, tested_access_token)

    def _record_test(
        self,
        context: ServiceRequestContext,
        source_id: str,
        *,
        state: str,
        error_code: str | None,
        message: str | None,
    ) -> dict[str, Any]:
        test = SourceConnectionTest(
            source_id=source_id,
            state=state,
            error_code=error_code,
            message=message,
            checked_at=self._now().isoformat(),
        )
        owner = self._owner(context)
        if self._connection_tests is not None and owner is not None:
            test = self._connection_tests.record(owner[0], owner[1], test)
        else:
            self._local_tests[(owner, source_id)] = test
        return test.action_view()

    async def _authenticate(
        self,
        context: ServiceRequestContext,
        view: Mapping[str, Any],
        payload: Mapping[str, Any],
        *,
        credential: str | None,
        authorized: frozenset[str],
    ) -> dict[str, Any]:
        if self._accounts is None:
            raise ServiceError("action_unavailable")
        token = (credential or "").strip()
        if not token or len(token) > _MAX_CREDENTIAL_LENGTH:
            raise ServiceError("invalid_credential", message="访问令牌无效")
        provider_id = str(view["provider_id"])
        owner = self._owner(context)
        expected_revision = self._expected_revision(payload)
        if expected_revision is not None:
            state = self._account_state_for(owner, provider_id)
            if state is not None and state.revision != expected_revision:
                raise ServiceError("conflict", current_revision=state.revision)
        await self._accounts.connect_account(
            context,
            provider=provider_id,
            request_key=self._request_key(),
            access_token=token,
        )
        return self.get_provider(str(view["source_id"]), authorized=authorized, owner=owner)

    async def _disconnect(
        self,
        context: ServiceRequestContext,
        view: Mapping[str, Any],
        *,
        authorized: frozenset[str],
        owner: tuple[str, str] | None,
    ) -> dict[str, Any]:
        if self._accounts is None:
            raise ServiceError("action_unavailable")
        await self._accounts.disconnect_account(
            context,
            provider=str(view["provider_id"]),
            request_key=self._request_key(),
        )
        return self.get_provider(str(view["source_id"]), authorized=authorized, owner=owner)

    # ------------------------------------------------------------------
    # view builders
    # ------------------------------------------------------------------
    def _registry_descriptors(self) -> dict[str, Any]:
        descriptor_source = getattr(self._registry, "descriptors", None)
        if not callable(descriptor_source):
            return {
                descriptor.provider_id: descriptor
                for descriptor in self._registry.enabled_descriptors()
            }
        return {descriptor.provider_id: descriptor for descriptor in descriptor_source()}

    def _online_sources(self) -> list[Any]:
        source_source = getattr(self._registry, "sources", None)
        if not callable(source_source):
            sources: list[Any] = []
            source = getattr(self._registry, "source", None)
            for descriptor in self._registry.enabled_descriptors():
                if callable(source):
                    source_id = (
                        "bangumi.public"
                        if descriptor.provider_id == "bangumi"
                        else f"{descriptor.provider_id}.api"
                    )
                    found = source(source_id)
                    if found is not None:
                        sources.append(found)
            return sources
        if self._settings is None:
            # Without settings (registries built directly in tests) every
            # registered source is listed; enablement is then read from the
            # registry itself.
            selected = {str(source.source_id): source for source in source_source()}
        else:
            known = set(self._settings.source_ids())
            enabled_source = getattr(self._registry, "enabled_sources", None)
            candidates = enabled_source() if callable(enabled_source) else source_source()
            selected = {str(source.source_id): source for source in candidates}
            for source in source_source():
                if str(source.source_id) in known:
                    selected[str(source.source_id)] = source
        online = [
            source
            for source in selected.values()
            if str(getattr(source, "kind", "")) == ONLINE_KIND
        ]
        return sorted(
            online,
            key=lambda item: (
                int(getattr(item, "priority", 0)),
                str(item.source_id),
            ),
        )

    def _archive_settings(self) -> SourceSettings | None:
        if self._settings is None:
            return None
        return self._settings.get(DEFAULT_SOURCE_ID)

    def _configured_archive_url(self) -> str | None:
        """Persisted ``archive_url`` for the archive source, when set."""
        settings = self._archive_settings()
        if settings is None:
            return None
        value = settings.configuration.get("archive_url")
        if isinstance(value, str) and value.strip():
            return value.strip()
        return None

    def _archive_source(self) -> dict[str, Any]:
        sources = {item["source_id"]: item for item in self._archive.list_sources()}
        return sources.get(DEFAULT_SOURCE_ID, {})

    def _archive_view(self) -> dict[str, Any]:
        source = self._archive_source()
        settings = self._archive_settings()
        freshness = source.get("freshness_seconds")
        datasets = self._archive.list_datasets(DEFAULT_SOURCE_ID)
        latest = datasets[0] if datasets else None
        ready = next((item for item in datasets if item["status"] == "ready"), None)
        active_row = next((item for item in datasets if item["status"] == "active"), None)
        installed = active_row is not None or ready is not None
        imported = active_row is not None
        job = self._archive.active_job(DEFAULT_SOURCE_ID)
        failed = latest is not None and latest.get("status") == "failed"
        error_code = latest.get("error_code") if failed and latest is not None else None
        if error_code is None and job is not None:
            error_code = job.get("error_code")

        update = self._archive_update
        update_available = update.get("update_available")
        latest_version = update.get("latest_version")

        enabled = self._archive_enabled(source, settings)
        configured = self._archive_configured(settings)

        if not enabled:
            availability = _STATUS_DISABLED
        elif imported:
            availability = _STATUS_AVAILABLE
        elif failed and not ready:
            availability = _STATUS_ERROR
        else:
            availability = _STATUS_NOT_READY

        actions: list[str] = []
        if enabled:
            if job is not None:
                actions.append("cancel")
            else:
                if ready is not None and not imported:
                    actions.append("import")
                if not imported and ready is None:
                    actions.append("download")
                if failed and not imported and ready is None:
                    actions.append("retry")
                if imported:
                    actions.append("check_update")
                    if update_available:
                        actions.append("update")

        resource = {
            "installed": installed,
            "imported": imported,
            "version": (active_row or {}).get("version"),
            "record_count": (active_row or {}).get("record_count"),
            "freshness_seconds": freshness,
            "active_dataset": (active_row or {}).get("dataset_id"),
            "last_error_code": error_code,
            "update_available": update_available if imported else None,
            "latest_version": latest_version if imported else None,
        }
        view = {
            "id": DEFAULT_SOURCE_ID,
            "provider_id": "bangumi",
            "provider_name": _PROVIDER_NAMES["bangumi"],
            "source_id": DEFAULT_SOURCE_ID,
            "source_name": "Archive",
            "name": ARCHIVE_NAME,
            "kind": ARCHIVE_KIND,
            "builtin": True,
            "registered": True,
            "enabled": enabled,
            "configured": configured,
            "availability": availability,
            "summary": ARCHIVE_SUMMARY,
            "capabilities": list(ARCHIVE_CAPABILITIES),
            "available_actions": actions,
            "resource": resource,
            "job": self._job_view(job),
            "detail_path": self._detail_path(DEFAULT_SOURCE_ID),
            "auth": None,
            "auth_kind": "none",
        }
        self._add_management_fields(view, DEFAULT_SOURCE_ID, settings, owner=None)
        return view

    def _archive_enabled(self, source: Mapping[str, Any], settings: SourceSettings | None) -> bool:
        if settings is not None:
            return bool(settings.enabled)
        return bool(source.get("enabled", True))

    def _archive_configured(self, settings: SourceSettings | None) -> bool:
        if settings is None:
            return True
        return self._configuration_valid(DEFAULT_SOURCE_ID, settings)

    def _online_view(
        self,
        source: Any,
        descriptor: Any,
        authorized: frozenset[str],
        owner: tuple[str, str] | None,
    ) -> dict[str, Any]:
        source_id = str(source.source_id)
        provider_id = str(source.provider_id)
        settings = self._online_settings(source_id)
        configured = self._online_configured(source_id, settings)
        enabled = self._online_enabled(source, settings)
        state = self._account_state_for(owner, provider_id)
        if not enabled:
            availability = _STATUS_DISABLED
        elif configured:
            availability = _STATUS_AVAILABLE
        else:
            availability = _STATUS_NEEDS_CONFIGURATION
        auth_kind = str(getattr(source, "auth_kind", "none"))
        view = {
            "id": source_id,
            "provider_id": provider_id,
            "provider_name": self._provider_name(provider_id),
            "source_id": source_id,
            "source_name": self._source_name(source, provider_id),
            "name": self._online_name(source),
            "kind": ONLINE_KIND,
            "builtin": False,
            "registered": True,
            "enabled": enabled,
            "configured": configured,
            "availability": availability,
            "summary": self._online_summary(source, descriptor, authorized),
            "capabilities": _unified_capabilities(getattr(source, "capabilities", ())),
            "available_actions": self._online_actions(
                {"enabled": enabled, "auth_kind": auth_kind, "capabilities": source.capabilities},
                state=state,
            ),
            "resource": None,
            "job": None,
            "detail_path": self._detail_path(source_id),
            "auth_kind": auth_kind,
            "auth": (
                self._account_auth_view(source, state, owner) if auth_kind == "account" else None
            ),
        }
        self._add_management_fields(view, source_id, settings, owner=owner)
        return view

    def _online_configured(self, source_id: str, settings: SourceSettings | None) -> bool:
        if settings is None:
            return True
        if not self._configuration_valid(source_id, settings):
            return False
        return self._secrets_configured(source_id)

    def _has_secret_fields(self, source_id: str) -> bool:
        if self._settings is None:
            return False
        schema = self._settings.schema(source_id)
        return schema is not None and any(item.secret for item in schema.fields)

    def _secrets_configured(self, source_id: str) -> bool:
        """Whether every declared secret field has encrypted material stored."""

        if not self._has_secret_fields(source_id):
            return True
        if self._settings is not None and self._settings.credential_configured(source_id):
            return True
        if self._source_secrets is not None:
            try:
                probe = self._source_secrets
                if callable(probe):
                    return bool(probe(source_id))
                return bool(probe.configured(source_id))
            except ServiceError:
                return False
        return False

    def _online_summary(self, source: Any, descriptor: Any, authorized: frozenset[str]) -> str:
        source_id = str(source.source_id)
        if source_id in _SOURCE_SUMMARIES:
            return _SOURCE_SUMMARIES[source_id]
        if descriptor.auth_kind == "none":
            return _ONLINE_CONFIGURED_SUMMARY
        if descriptor.provider_id in authorized:
            return _ONLINE_AUTHORIZED_SUMMARY
        return _ONLINE_SUMMARY

    def _online_actions(
        self, view: Mapping[str, Any], *, state: AccountBindingState | None
    ) -> list[str]:
        if not view.get("enabled"):
            return []
        actions: list[str] = []
        capabilities = set(view.get("capabilities") or ())
        if "lookup_search" in capabilities:
            actions.append(TEST_CONNECTION_ACTION)
        if str(view.get("auth_kind") or "") == "account":
            actions.append(AUTHORIZE_ACTION)
            actions.append(AUTHENTICATE_ACTION)
            actions.append(TEST_CONNECTION_ACTION)
            if state is not None:
                actions.append(DISCONNECT_ACTION)
        return actions

    def _account_auth_view(
        self,
        source: Any,
        state: AccountBindingState | None,
        owner: tuple[str, str] | None,
    ) -> dict[str, Any]:
        last_test = self._last_test_view(str(source.source_id), owner)
        capabilities = []
        for capability in tuple(getattr(source, "account_capabilities", ()) or ()):
            if capability not in _IMPLEMENTED_ACCOUNT_CAPABILITIES:
                capabilities.append(
                    {
                        "id": capability,
                        "label": _ACCOUNT_CAPABILITY_LABELS.get(capability, capability),
                        "state": "not_implemented",
                        "note": "尚未实现",
                    }
                )
            elif state is not None and state.connected:
                capabilities.append(
                    {
                        "id": capability,
                        "label": _ACCOUNT_CAPABILITY_LABELS.get(capability, capability),
                        "state": "available",
                        "note": None,
                    }
                )
            else:
                capabilities.append(
                    {
                        "id": capability,
                        "label": _ACCOUNT_CAPABILITY_LABELS.get(capability, capability),
                        "state": "pending_authorization",
                        "note": None,
                    }
                )
        return {
            "required": True,
            "status": state.view_status if state is not None else "disconnected",
            "methods": ["oauth", "access_token"],
            "oauth_available": self._oauth_configured,
            "oauth_hint": None if self._oauth_configured else _OAUTH_UNAVAILABLE_MESSAGE,
            "binding_id": state.binding_id if state is not None else None,
            "identity": dict(state.profile) if state is not None and state.profile else None,
            "method": state.credential_method if state is not None else None,
            "credential_status": (
                state.credential_status if state is not None else CREDENTIAL_STATUS_MISSING
            ),
            "credential_expires_at": (state.credential_expires_at if state is not None else None),
            "last_checked_at": last_test.get("checked_at"),
            "capabilities": capabilities,
        }

    def _add_management_fields(
        self,
        view: dict[str, Any],
        source_id: str,
        settings: SourceSettings | None,
        *,
        owner: tuple[str, str] | None,
    ) -> None:
        values = dict(settings.configuration) if settings is not None else {}
        schema = self._settings.schema(source_id) if self._settings is not None else None
        view["configuration_schema"] = self._schema_fields(schema, values)
        view["configuration"] = values
        view["credential_configured"] = self._secrets_configured(source_id)
        view["revision"] = settings.revision if settings is not None else 0
        view["actions"] = self._management_actions(
            view["enabled"], source_id, schema, view["available_actions"]
        )
        view["last_test"] = self._last_test_view(source_id, owner)
        view["description"] = view["summary"]

    @staticmethod
    def _schema_fields(
        schema: SourceConfigurationSchema | None, values: Mapping[str, Any]
    ) -> list[dict[str, Any]]:
        if schema is None:
            return []
        return schema.public_fields(values)

    def _management_actions(
        self,
        enabled: bool,
        source_id: str,
        schema: SourceConfigurationSchema | None,
        legacy_actions: Iterable[str],
    ) -> list[str]:
        if self._settings is None:
            return []
        if self._settings.get(source_id) is None:
            return []
        actions = [DISABLE_ACTION if enabled else ENABLE_ACTION]
        # Configuration is independent from the enabled switch: the UI saves a
        # TMDB token while the source is still disabled, then turns it on.
        if schema is not None:
            actions.append(APPLY_ACTION)
            if any(item.secret for item in schema.fields) and self._secrets_configured(source_id):
                actions.append(CLEAR_CREDENTIAL_ACTION)
        if enabled and TEST_CONNECTION_ACTION in set(legacy_actions):
            actions.append(TEST_CONNECTION_ACTION)
        return actions

    def _online_settings(self, source_id: str) -> SourceSettings | None:
        if self._settings is None:
            return None
        return self._settings.get(source_id)

    def _online_enabled(self, source: Any, settings: SourceSettings | None) -> bool:
        if settings is not None:
            return bool(settings.enabled)
        is_source_enabled = getattr(self._registry, "is_source_enabled", None)
        if callable(is_source_enabled):
            try:
                return bool(is_source_enabled(str(source.source_id)))
            except (ServiceError, KeyError):
                LOGGER.debug("registry has no enabled state for source %s", source.source_id)
        return bool(getattr(source, "enabled_by_default", True))

    def _configuration_valid(self, source_id: str, settings: SourceSettings) -> bool:
        if self._settings is None:
            return True
        schema = self._settings.schema(source_id)
        if schema is None:
            return True
        try:
            schema.validate(settings.configuration, current=settings.configuration)
        except Exception:  # noqa: BLE001 - invalid persisted state must not crash a view
            LOGGER.warning("invalid persisted configuration for source %s", source_id)
            return False
        return True

    def _available_actions(
        self, provider_id: str, *, authorized: frozenset[str] | None = None
    ) -> list[str]:
        for view in self.list_providers(authorized=authorized):
            if view["id"] == provider_id:
                return list(view["available_actions"])
        raise ServiceError("not_found")

    def _online_name(self, source: Any) -> str:
        label = str(getattr(source, "label", "") or "").strip()
        if label and label.casefold() not in _GENERIC_SOURCE_LABELS:
            return label
        provider_id = str(source.provider_id)
        base = _PROVIDER_NAMES.get(provider_id) or provider_id.replace("_", " ").title()
        if str(getattr(source, "auth_kind", "none")) == "account":
            return f"{base} 账户"
        return f"{base} API"

    @staticmethod
    def _provider_name(provider_id: str) -> str:
        return _PROVIDER_NAMES.get(provider_id) or provider_id.replace("_", " ").title()

    def _source_name(self, source: Any, provider_id: str) -> str:
        label = str(getattr(source, "label", "") or "").strip()
        if label.casefold() in _GENERIC_SOURCE_LABELS:
            return ""
        prefix = f"{self._provider_name(provider_id)} "
        if label.casefold().startswith(prefix.casefold()):
            return label[len(prefix) :]
        return label or str(source.source_id)

    def _account_state_for(
        self, owner: tuple[str, str] | None, provider_id: str
    ) -> AccountBindingState | None:
        if self._account_state is None or owner is None:
            return None
        return self._account_state.get(owner[0], owner[1], provider_id)

    def _last_test_view(self, source_id: str, owner: tuple[str, str] | None) -> dict[str, Any]:
        record: SourceConnectionTest | None = None
        if self._connection_tests is not None and owner is not None:
            record = self._connection_tests.get(owner[0], owner[1], source_id)
        if record is None:
            record = self._local_tests.get((owner, source_id))
        return (record or untested(source_id)).last_test_view()

    @staticmethod
    def _owner(context: ServiceRequestContext) -> tuple[str, str]:
        return (
            context.tenant_id,
            context.authorization_subject_ref or context.principal_id,
        )

    @staticmethod
    def _detail_path(source_id: str) -> str:
        return f"/console/settings/data-sources/{quote(source_id, safe='')}"

    @staticmethod
    def _job_view(job: dict[str, Any] | None) -> dict[str, Any] | None:
        if job is None:
            return None
        return {
            "job_id": job.get("job_id"),
            "status": job.get("status"),
            "phase": job.get("phase"),
            "progress": job.get("progress"),
            "error_code": job.get("error_code"),
        }

    @staticmethod
    def _optional_string(payload: dict[str, Any], name: str, maximum: int) -> str | None:
        value = payload.get(name)
        if value is None:
            return None
        if not isinstance(value, str):
            raise ServiceError("invalid_request")
        text = value.strip()
        if not text or len(text) > maximum:
            raise ServiceError("invalid_request")
        return text

    @staticmethod
    def _request_key() -> str:
        return f"provider-action:{uuid.uuid4().hex}"


__all__ = [
    "ARCHIVE_PROVIDER_ID",
    "APPLY_ACTION",
    "AUTHENTICATE_ACTION",
    "AUTHORIZE_ACTION",
    "CLEAR_CREDENTIAL_ACTION",
    "CONFIGURE_ACTION",
    "DISCONNECT_ACTION",
    "DISABLE_ACTION",
    "ENABLE_ACTION",
    "ProviderManager",
    "MANAGE_SCOPE",
    "TEST_CONNECTION_ACTION",
]
