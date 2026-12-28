from __future__ import annotations

import asyncio
import base64
import binascii
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, MutableMapping
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import fields, is_dataclass, replace
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING, Any, Literal, cast
from urllib.parse import urlsplit
from uuid import uuid4

from starlette.applications import Starlette
from starlette.exceptions import HTTPException
from starlette.middleware import Middleware
from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route
from starlette.types import ASGIApp, Receive, Scope, Send

from otakuneko_backend.attachment_http_api import AttachmentOwner, create_attachment_routes
from otakuneko_backend.cloud_guard import DEFAULT_CLOUD_BUCKETS, RateLimiter, RunConcurrencyGuard
from otakuneko_backend.cloud_runtime import DrainAwareServer, DrainGate
from otakuneko_backend.composition import (
    BackendServices,
    PersonalServiceDependencies,
    apply_personal_dependencies,
    build_services,
    tmdb_owner,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.dataset_api import create_dataset_routes
from otakuneko_backend.features import (
    DATA_SOURCES_FEATURE_ID,
    FeatureAccess,
    FeatureAccessPolicy,
    FeatureDescriptor,
    FeatureRegistry,
    create_feature_routes,
)
from otakuneko_backend.internal_api import INTERNAL_API_PREFIX
from otakuneko_backend.mcp.descriptor import MEDIA_MCP_SERVER_ID, TMDB_MCP_SERVER_ID
from otakuneko_backend.personal_context import (
    ServicePersonalAccessAuthority,
    personal_builtin_type_bootstrap_context,
    personal_context,
)
from otakuneko_backend.personal_memory_management import (
    PersonalMemoryManagementService,
    build_personal_memory_service,
    memory_projection,
)
from otakuneko_backend.provider_api import create_provider_routes
from otakuneko_backend.provider_directory import provider_directory as _provider_directory
from otakuneko_backend.web_retrieval_deployment import web_retrieval_owner
from otakuneko_backend.web_retrieval_settings import (
    WebRetrievalAgentDependencies,
    make_web_retrieval_authorizer,
    web_retrieval_principal_allowed,
    web_retrieval_settings_view,
)
from otakuneko_infrastructure.providers.http import create_provider_http_client
from otakuneko_personal.account_snapshot_evidence import ACCOUNT_SNAPSHOT_OWNER_SERVICE
from otakuneko_personal.contracts import ForgetRequest, PersonalEventCursor, PersonalHistoryCursor
from otakuneko_personal.errors import (
    EvidenceConflict,
    IdempotencyConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    PersonalNotFound,
    SourceConflict,
    VersionConflict,
)
from otakuneko_personal.forget import FORGET_SCOPE, PersonalForgetService
from otakuneko_personal.goals import GoalService
from otakuneko_personal.schedule import ScheduleService
from otakuneko_personal.settings import BACKGROUND_BUDGET_LIMITS, normalize_background_budget
from otakuneko_personal.task_memory import personal_task_memory_id
from otakuneko_personal.types import TrustedPersonalTypeDefinition
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_services.account_credentials import AccountCredential, credential_expiry
from otakuneko_services.account_lifecycle import (
    ACCOUNT_LIFECYCLE_ACTIONS,
    ACCOUNT_LIFECYCLE_SCOPE_VERSION,
    ACTION_CONFIRM_TEXT,
    CLEAR_DATA_CONFIRM_TEXT,
    DELETE_ACCOUNT_CONFIRM_TEXT,
    AccountLifecycleConfirmationStore,
    build_account_lifecycle_summary,
)
from otakuneko_services.archive_datasets import MANAGE_SCOPE
from otakuneko_services.collection_sync import (
    SECTIONS,
    CollectionSyncPlan,
    CollectionSyncResult,
)
from otakuneko_services.contracts import ServiceError, ServiceRequestContext, utc_now
from otakuneko_services.media_merge import MergeChoice
from otakuneko_services.progress import CompletionProgress, EpisodicProgress, ReadingProgress
from otakuneko_services.settings import SettingsConflictError

if TYPE_CHECKING:
    from harness_application.identity import AuthenticatedIdentity
    from harness_application.sessions.service import SessionService
    from harness_core.ports.models import ModelGateway
    from otakuneko_backend.agent_http_api import ModelProbeCallable, ModelToolProbeCallable
    from otakuneko_backend.browser_agent import BrowserAgentComposition

MAX_REQUEST_BYTES = 256 * 1024
MAX_RESPONSE_BYTES = 256 * 1024
SESSION_COOKIE_NAME = "otakuneko_session"
FRONTEND_PROXY_SECRET_HEADER = "x-otakuneko-frontend-proxy-secret"
REVERSE_PROXY_SECRET_HEADER = "x-otakuneko-proxy-secret"
CLIENT_IP_HEADER = "x-otakuneko-client-ip"
_FORGET_TARGET_KIND_VALUES: frozenset[str] = frozenset(("memory", "evidence", "source", "type"))
_ForgetTargetKind = Literal["memory", "evidence", "source", "type"]


def _json_value(value: Any) -> Any:
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: _json_value(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _json_value(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_json_value(item) for item in value]
    if isinstance(value, (set, frozenset)):
        return sorted(_json_value(item) for item in value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return value


_FIRST_PARTY_MCP_IDS = frozenset(
    {"otakuneko-media", "otakuneko-bangumi", "otakuneko-personal", TMDB_MCP_SERVER_ID}
)
# The TMDB surface is granted to the Agent only after an explicit per-owner opt-in;
# every older first-party surface keeps its historical default-on behaviour.
_FIRST_PARTY_MCP_DEFAULT_ENABLED = {
    "otakuneko-media": True,
    "otakuneko-bangumi": True,
    "otakuneko-personal": True,
    TMDB_MCP_SERVER_ID: False,
}
_logger = logging.getLogger(__name__)


def _agent_mcp_service_settings(
    services: BackendServices, context: ServiceRequestContext
) -> dict[str, bool]:
    try:
        value = services.settings.get_for_authorization(context, "agent_mcp_services")
    except Exception:
        return {server_id: False for server_id in _FIRST_PARTY_MCP_IDS}
    if not isinstance(value, Mapping) or set(value) - _FIRST_PARTY_MCP_IDS:
        return {server_id: False for server_id in _FIRST_PARTY_MCP_IDS}
    return {
        server_id: value.get(server_id, _FIRST_PARTY_MCP_DEFAULT_ENABLED[server_id]) is True
        for server_id in _FIRST_PARTY_MCP_IDS
    }


def _bangumi_mcp_source_dependencies(services: BackendServices) -> dict[str, Any]:
    """Return backend-owned Source state and per-tool support for Bangumi MCP."""

    provider_views = {
        str(view.get("source_id")): view
        for view in services.provider_manager.list_providers()
        if view.get("provider_id") == "bangumi"
    }
    source_ids = ("bangumi.public", "bangumi.archive")
    sources: list[dict[str, Any]] = []
    for source_id in source_ids:
        view = provider_views.get(source_id)
        if view is None:
            sources.append(
                {
                    "source_id": source_id,
                    "name": "公开 API" if source_id.endswith("public") else "Archive",
                    "registered": False,
                    "enabled": False,
                    "available": False,
                    "status": "unregistered",
                    "reason": "provider_not_registered",
                    "capabilities": [],
                    "detail_path": None,
                    "version": None,
                    "freshness_seconds": None,
                }
            )
            continue
        enabled = view.get("enabled") is True
        availability = str(view.get("availability") or "unavailable")
        reason = None
        if not enabled:
            reason = "source_disabled"
        elif availability == "not_ready":
            reason = "archive_not_imported"
        elif availability == "needs_configuration":
            reason = "source_needs_configuration"
        raw_resource = view.get("resource")
        resource: Mapping[str, Any] = raw_resource if isinstance(raw_resource, Mapping) else {}
        sources.append(
            {
                "source_id": source_id,
                "name": str(view.get("source_name") or view.get("name") or source_id),
                "registered": view.get("registered") is True,
                "enabled": enabled,
                "available": enabled and availability == "available",
                "status": availability,
                "reason": reason,
                "capabilities": list(view.get("capabilities") or ()),
                "detail_path": view.get("detail_path"),
                "version": resource.get("version"),
                "freshness_seconds": resource.get("freshness_seconds"),
            }
        )

    by_id = {source["source_id"]: source for source in sources}
    tool_sources = {
        "bangumi_api": ("bangumi.public",),
        "bangumi_reviews": ("bangumi.public",),
    }
    tools = []
    for tool_name, supported_ids in tool_sources.items():
        available_ids = [source_id for source_id in supported_ids if by_id[source_id]["available"]]
        tools.append(
            {
                "tool_name": tool_name,
                "source_ids": list(supported_ids),
                "available_source_ids": available_ids,
                "availability": (
                    "unavailable"
                    if not available_ids
                    else "available"
                    if len(available_ids) == len(supported_ids)
                    else "partial"
                ),
            }
        )
    return {
        "provider_id": "bangumi",
        "provider_name": "Bangumi",
        "sources": sources,
        "tools": tools,
    }


_TMDB_ATTRIBUTION_TEXT = "This product uses the TMDB API but is not endorsed or certified by TMDB."
_TMDB_TOOL_NAMES = (
    "tmdb_search",
    "tmdb_discover",
    "tmdb_get_work",
    "tmdb_get_season",
    "tmdb_get_episode",
)


def _tmdb_mcp_source_dependencies(services: BackendServices) -> dict[str, Any]:
    """Return backend-owned Source state and per-tool support for the TMDB MCP."""

    view = next(
        (
            item
            for item in services.provider_manager.list_providers()
            if str(item.get("source_id")) == "tmdb.api"
        ),
        None,
    )
    if view is None:
        source: dict[str, Any] = {
            "source_id": "tmdb.api",
            "name": "TMDB API",
            "registered": False,
            "enabled": False,
            "available": False,
            "status": "unregistered",
            "reason": "provider_not_registered",
            "capabilities": [],
            "detail_path": None,
            "version": None,
            "freshness_seconds": None,
            "attribution_text": _TMDB_ATTRIBUTION_TEXT,
        }
    else:
        enabled = view.get("enabled") is True
        availability = str(view.get("availability") or "unavailable")
        configured = view.get("credential_configured") is True or view.get("configured") is True
        reason = None
        if not enabled:
            reason = "source_disabled"
        elif not configured or availability == "needs_configuration":
            reason = "source_needs_configuration"
        source = {
            "source_id": "tmdb.api",
            "name": str(view.get("source_name") or view.get("name") or "TMDB API"),
            "registered": view.get("registered") is True,
            "enabled": enabled,
            "available": enabled and availability == "available",
            "status": availability,
            "reason": reason,
            "capabilities": list(view.get("capabilities") or ()),
            "detail_path": view.get("detail_path"),
            "version": None,
            "freshness_seconds": None,
            "attribution_text": _TMDB_ATTRIBUTION_TEXT,
        }
    available = source["available"] is True
    tools = [
        {
            "tool_name": tool_name,
            "source_ids": ["tmdb.api"],
            "available_source_ids": ["tmdb.api"] if available else [],
            "availability": "available" if available else "unavailable",
        }
        for tool_name in _TMDB_TOOL_NAMES
    ]
    return {
        "provider_id": "tmdb",
        "provider_name": "TMDB",
        "sources": [source],
        "tools": tools,
        "attribution_text": _TMDB_ATTRIBUTION_TEXT,
    }


def _json_response(
    value: Any, *, status_code: int = 200, headers: dict[str, str] | None = None
) -> Response:
    content = _json_value(value)
    encoded = json.dumps(content, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    if len(encoded.encode("utf-8")) > MAX_RESPONSE_BYTES:
        return JSONResponse(
            {"error": {"code": "response_too_large"}},
            status_code=413,
            headers={"Cache-Control": "no-store"},
        )
    return JSONResponse(content, status_code=status_code, headers=headers)


def _cursor_signing_key(secret: str) -> bytes:
    secret_bytes = secret.encode("utf-8")
    if len(secret_bytes) < 32:
        raise ValueError("HTTP cursor secret must contain at least 32 bytes")
    return hmac.new(b"otakuneko-http-page-cursor-v1", secret_bytes, hashlib.sha256).digest()


def _page_cursor(kind: str, resource_id: str, index: int, *, signing_key: bytes) -> str:
    payload = json.dumps(
        {
            "kind": kind,
            "resource_id": resource_id,
            "index": index,
            "expires": int(time.time()) + 600,
        },
        separators=(",", ":"),
    ).encode("utf-8")
    signature = hmac.new(signing_key, payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(payload + signature).decode("ascii").rstrip("=")


def _page_start(
    cursor: str | None,
    kind: str,
    resource_id: str,
    count: int,
    *,
    signing_key: bytes,
) -> int:
    if cursor is None:
        return 0
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        payload, signature = raw[:-32], raw[-32:]
        if not hmac.compare_digest(
            hmac.new(signing_key, payload, hashlib.sha256).digest(), signature
        ):
            raise ValueError
        data = json.loads(payload)
        index = data["index"]
        if (
            data["kind"] != kind
            or data["resource_id"] != resource_id
            or type(index) is not int
            or not 0 < index < count
            or type(data["expires"]) is not int
            or data["expires"] < time.time()
        ):
            raise ValueError
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise ServiceError("invalid_cursor") from None
    return index


def _paged_response(
    request: Request,
    value: Any,
    *,
    collection: str,
    resource_id: str,
    signing_key: bytes,
    status_code: int = 200,
) -> Response:
    limit = _query_int(request.query_params, "limit", 20)
    if not 1 <= limit <= 100:
        raise ServiceError("invalid_arguments")
    content = _json_value(value)
    rows = content[collection]
    start = _page_start(
        request.query_params.get("cursor"),
        collection,
        resource_id,
        len(rows),
        signing_key=signing_key,
    )
    content[collection] = []
    content["next_cursor"] = None
    for index in range(start, min(start + limit, len(rows))):
        content[collection].append(rows[index])
        content["next_cursor"] = (
            _page_cursor(collection, resource_id, index + 1, signing_key=signing_key)
            if index + 1 < len(rows)
            else None
        )
        size = len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if size > MAX_RESPONSE_BYTES:
            content[collection].pop()
            if not content[collection]:
                return _json_response({"error": {"code": "response_too_large"}}, status_code=413)
            content["next_cursor"] = _page_cursor(
                collection, resource_id, index, signing_key=signing_key
            )
            break
    return _json_response(content, status_code=status_code)


def _collection_plan_view(plan: CollectionSyncPlan) -> dict[str, Any]:
    return {
        "preview_id": plan.preview_id,
        "snapshot_id": plan.snapshot_id,
        "preview_digest": plan.preview_digest,
        "plan_digest": plan.plan_digest,
        "strategy": plan.strategy,
        "completeness": plan.completeness,
        "summary": {
            "importable_items": plan.summary.importable_items,
            "existing_items": plan.summary.existing_items,
            "manual_items": plan.summary.manual_items,
            "unchanged_fields": plan.summary.unchanged_fields,
        },
    }


def _collection_plan_rows(plan: CollectionSyncPlan) -> dict[str, list[dict[str, Any]]]:
    return {
        "importable": [
            {
                "item_id": item.item_id,
                "snapshot_item_id": item.snapshot_item_id,
                "media_id": item.media_id,
                "title": item.title,
                "fields": list(item.fields),
                "reasons": list(item.reasons),
            }
            for item in plan.importable
        ],
        "differences": [
            {
                "item_id": difference.item_id,
                "snapshot_item_id": difference.snapshot_item_id,
                "media_id": difference.media_id,
                "title": difference.title,
                "field": difference.field,
                "classification": difference.classification,
                "local_value": difference.local_value,
                "remote_value": difference.remote_value,
            }
            for difference in plan.differences
        ],
        "manual": [
            {
                "item_id": item.item_id,
                "snapshot_item_id": item.snapshot_item_id,
                "media_id": item.media_id,
                "title": item.title,
                "fields": list(item.fields),
                "reasons": list(item.reasons),
            }
            for item in plan.manual
        ],
    }


def _collection_result_view(result: CollectionSyncResult) -> dict[str, Any]:
    return {
        "operation_id": result.operation_id,
        "preview_id": result.preview_id,
        "status": result.status,
        "imported_items": result.imported_items,
        "skipped_items": result.skipped_items,
        "failed_items": result.failed_items,
        "pending_items": result.pending_items,
        "total_items": result.total_items,
    }


def _plan_section_response(
    request: Request,
    plan: CollectionSyncPlan,
    section: str,
    rows: list[dict[str, Any]],
    *,
    signing_key: bytes,
) -> Response:
    limit = _query_int(request.query_params, "limit", 20)
    if not 1 <= limit <= 100:
        raise ServiceError("invalid_arguments")
    resource_id = f"collection-sync-plan:{plan.preview_id}:{section}"
    start = _page_start(
        request.query_params.get("cursor"),
        section,
        resource_id,
        len(rows),
        signing_key=signing_key,
    )
    content = _collection_plan_view(plan)
    content["section"] = section
    content["items"] = []
    content["next_cursor"] = None
    for index in range(start, min(start + limit, len(rows))):
        content["items"].append(rows[index])
        content["next_cursor"] = (
            _page_cursor(section, resource_id, index + 1, signing_key=signing_key)
            if index + 1 < len(rows)
            else None
        )
        size = len(json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        if size > MAX_RESPONSE_BYTES:
            content["items"].pop()
            if not content["items"]:
                return _json_response({"error": {"code": "response_too_large"}}, status_code=413)
            content["next_cursor"] = _page_cursor(
                section, resource_id, index, signing_key=signing_key
            )
            break
    return _json_response(content)


_PERSONAL_DOMAIN_ERRORS = (
    VersionConflict,
    IdempotencyConflict,
    PersonalAccessDenied,
    PersonalNotFound,
    SourceConflict,
    EvidenceConflict,
    InvalidPersonalPayload,
)


def _personal_service_error(error: Exception) -> ServiceError:
    if isinstance(error, VersionConflict):
        return ServiceError("revision_mismatch", current_revision=error.current_version)
    if isinstance(error, IdempotencyConflict):
        return ServiceError("request_key_reused")
    if isinstance(error, PersonalAccessDenied):
        return ServiceError("permission_denied")
    if isinstance(error, PersonalNotFound):
        return ServiceError("not_found")
    if isinstance(error, (SourceConflict, EvidenceConflict)):
        return ServiceError("conflict")
    return ServiceError("invalid_arguments")


def _personal_type_versions(services: BackendServices) -> dict[str, int] | None:
    """Registered Personal type versions used to narrow the proposal tool schema.

    Composition must not fail when the type registry is unavailable; the tool then
    falls back to its untyped schema and the Personal service still rejects unknown
    types.
    """

    try:
        repository = _personal_repository_from(services)
        return dict(repository.list_type_versions())
    except Exception:
        return None


def _personal_type_definitions(
    services: BackendServices,
) -> tuple[TrustedPersonalTypeDefinition, ...] | None:
    """Registered Personal types with payload schemas for the proposal tool description.

    Composition must not fail when the type registry is unavailable; the tool then
    falls back to its untyped schema and the Personal service still rejects unknown
    types or payload shapes.
    """

    try:
        repository = _personal_repository_from(services)
        return repository.list_type_definitions()
    except Exception:
        return None


def _personal_repository_from(services: BackendServices) -> PersonalRepository:
    """Build the Personal repository over the deployment database.

    ``BackendServices.repositories`` is the narrow ``RepositorySet`` Protocol; the
    composition-backed value also exposes the concrete database the Personal repositories
    share, so the HTTP Personal surfaces read/write through the same schema.
    """

    database = getattr(services.repositories, "database", None)
    if database is None:
        raise ServiceError("provider_capability_unavailable")
    return PersonalRepository(database)


def _personal_settings_json(settings: Any) -> dict[str, Any]:
    return {
        "online_enabled": bool(settings.online_enabled),
        "incremental_enabled": bool(settings.incremental_enabled),
        "dreaming_enabled": bool(settings.dreaming_enabled),
        "historical_lookback_enabled": bool(settings.historical_lookback_enabled),
        "external_sources_enabled": bool(settings.external_sources_enabled),
        "informed_at": settings.informed_at,
        "background_budget": dict(settings.background_budget),
        "version": int(settings.version),
        "updated_at": settings.updated_at,
    }


def _personal_learning_status(
    services: BackendServices,
    context: Any,
    *,
    background_runtime_available: bool = False,
    background_model_authorized: bool = False,
    deployment_disabled: bool = False,
) -> dict[str, Any]:
    now = datetime.now(UTC)
    utc_date = now.date().isoformat()
    settings = services.personal_learning.get_settings(context.tenant_id, context.subject_ref)
    budget = normalize_background_budget(settings.background_budget if settings is not None else {})
    used = services.personal_learning.background_dispatch_count(
        context.tenant_id, context.subject_ref, utc_date
    )
    return {
        "background_runtime": {
            "available": background_runtime_available and not deployment_disabled,
            "reason_code": (
                "deployment_disabled"
                if deployment_disabled
                else None
                if background_runtime_available
                else "server_model_not_configured"
            ),
            "model_authorized": background_model_authorized,
            "last_consumed_at": services.personal_learning.latest_source_event_consumed_at(
                context.tenant_id, context.subject_ref
            ),
            "pending_evidence_count": (
                services.personal_learning.pending_analysis_evidence_count(
                    context.tenant_id, context.subject_ref
                )
            ),
        },
        "effective_budget": {
            **budget,
            "dispatched_runs_today": used,
            "remaining_runs_today": max(0, budget["max_runs_per_day"] - used),
            "utc_date": utc_date,
        },
        "background_budget_limits": dict(BACKGROUND_BUDGET_LIMITS),
    }


def _log_personal_learning_task_exit(task: asyncio.Task[None]) -> None:
    """Surface a coordinator crash that would otherwise stop background learning silently."""

    if task.cancelled():
        return
    error = task.exception()
    if error is not None:
        _logger.error(
            "Personal incremental coordinator stopped unexpectedly",
            exc_info=(type(error), error, error.__traceback__),
        )


def _personal_learning_memory_json(memory: Any) -> dict[str, Any]:
    return {
        "memory_id": memory.memory_id,
        "type_id": memory.type_id,
        "type_version": int(memory.type_version),
        "status": memory.status,
        "payload": dict(memory.payload),
        "assertion_origin": memory.assertion_origin,
        "created_at": memory.created_at,
        "updated_at": memory.updated_at,
    }


def _personal_task_learning_memory(repository: Any, context: Any, task_id: str) -> Any | None:
    """Return the memory this task wrote, if any.

    Background learning writes at most one task-scoped memory and only after a
    run proposes an acceptable payload, so a succeeded task with no memory here
    is the honest "analyzed but nothing learned" state.
    """

    return repository.get_memory(
        context.tenant_id,
        context.subject_ref,
        personal_task_memory_id(task_id),
        include_forgotten=True,
    )


async def _personal_task_run_conclusion(journal: Any, task: Any) -> dict[str, Any] | None:
    """Return the task Run's terminal conclusion for the activity log.

    Task Runs are not bound to a browser session, so the conversation Run APIs
    cannot reach them; the owner-scoped task detail is the only surface that
    exposes what the background learning Run actually concluded.
    """

    if journal is None or task.linked_run_id is None:
        return None
    from harness_core.contracts.journal import JournalError

    try:
        state = await journal.load_run(task.linked_run_id)
        if state is None or state.run_kind != "task":
            return None
        answer = await journal.load_final_answer(task.linked_run_id)
    except JournalError:
        return None
    return {
        "run_id": state.run_id,
        "status": state.status.value,
        "terminal_error": state.terminal_error,
        "final_answer": None if answer is None else answer.content,
    }


def _personal_task_summary(task: Any, *, memory: Any | None = None) -> dict[str, Any]:
    return {
        "task_id": task.task_id,
        "task_kind": task.task_kind,
        "status": task.status,
        "trigger_source": task.trigger_source,
        "workflow_profile_ref": task.workflow_profile_ref,
        "workflow_profile_version": int(task.workflow_profile_version),
        "evidence_count": len(task.exact_evidence_refs),
        "receipt_count": len(task.receipt_refs),
        "memory_written": memory is not None,
        "linked_query_id": task.linked_query_id,
        "linked_run_id": task.linked_run_id,
        "result_ref": task.result_ref,
        "created_at": task.created_at,
        "updated_at": task.updated_at,
        "version": int(task.version),
    }


def _personal_task_detail(task: Any, *, memory: Any | None = None) -> dict[str, Any]:
    detail = _personal_task_summary(task, memory=memory)
    detail.update(
        {
            "workflow_profile_ref": task.workflow_profile_ref,
            "workflow_profile_version": int(task.workflow_profile_version),
            "source_scope": [
                {
                    "source_ref_id": ref.source_ref_id,
                    "source_version": ref.source_version,
                }
                for ref in task.source_scope
            ],
            "exact_evidence_refs": [
                {"evidence_id": ref.evidence_id, "version": int(ref.version)}
                for ref in task.exact_evidence_refs
            ],
            "authorization_ref": task.authorization_ref,
            "authorization_version": int(task.authorization_version),
            "budget_snapshot": dict(task.budget_snapshot),
            "attempt": int(task.attempt),
            "receipt_refs": list(task.receipt_refs),
            "learning_memory": (
                _personal_learning_memory_json(memory) if memory is not None else None
            ),
            "result_ref": task.result_ref,
            "version": int(task.version),
            "audit_ref": task.audit_ref,
        }
    )
    return detail


def _personal_goal_json(goal: Any) -> dict[str, Any]:
    return {
        "goal_id": goal.goal_id,
        "title": goal.title,
        "description": goal.description,
        "status": goal.status,
        "progress": int(goal.progress),
        "deadline_at": goal.deadline_at,
        "local_deadline": goal.local_deadline(),
        "time_zone": goal.time_zone,
        "version": int(goal.version),
        "created_at": goal.created_at,
        "updated_at": goal.updated_at,
    }


def _personal_goal_receipt_json(receipt: Any) -> dict[str, Any]:
    return {
        "receipt_id": receipt.receipt_id,
        "operation_key": receipt.operation_key,
        "goal_id": receipt.goal_id,
        "goal_version": int(receipt.goal_version),
        "submitted_at": receipt.submitted_at,
        "audit_ref": receipt.audit_ref,
    }


def _personal_schedule_json(schedule: Any) -> dict[str, Any]:
    return {
        "schedule_id": schedule.schedule_id,
        "title": schedule.title,
        "schedule_kind": schedule.schedule_kind,
        "starts_at": schedule.starts_at,
        "local_start": schedule.local_start(),
        "duration_minutes": int(schedule.duration_minutes),
        "time_zone": schedule.time_zone,
        "repeat_rule": schedule.repeat_rule,
        "deadline_at": schedule.deadline_at,
        "local_deadline": schedule.local_deadline(),
        "status": schedule.status,
        "goal_id": schedule.goal_id,
        "version": int(schedule.version),
        "created_at": schedule.created_at,
        "updated_at": schedule.updated_at,
    }


def _personal_schedule_receipt_json(receipt: Any) -> dict[str, Any]:
    return {
        "receipt_id": receipt.receipt_id,
        "operation_key": receipt.operation_key,
        "schedule_id": receipt.schedule_id,
        "schedule_version": int(receipt.schedule_version),
        "submitted_at": receipt.submitted_at,
        "audit_ref": receipt.audit_ref,
    }


def _personal_schedule_sync_receipt_json(receipt: Any) -> dict[str, Any]:
    return {
        "receipt_id": receipt.receipt_id,
        "operation_key": receipt.operation_key,
        "schedule_id": receipt.schedule_id,
        "sync_target": receipt.sync_target,
        "sync_status": receipt.sync_status,
        "requested_at": receipt.requested_at,
        "audit_ref": receipt.audit_ref,
    }


def _error_status(code: str) -> int:
    if code in {
        "authentication_required",
        "remote_authentication_disabled",
        "provider_unauthorized",
        "invalid_credentials",
        "invalid_recovery_code",
    }:
        return 401
    if code in {
        "permission_denied",
        "local_setup_loopback_only",
        "secure_transport_required",
        "csrf_rejected",
        "local_auth_disabled",
        "feature_disabled",
        "trial_service_disabled",
        "trial_not_bound",
        "trial_profile_unavailable",
        "trial_account_suspended",
        "trial_code_revoked",
        "invite_code_revoked",
        "registration_disabled",
    }:
        return 403
    if code in {"trial_quota_exhausted", "trial_global_budget_exhausted"}:
        return 402
    if code in {"trial_service_paused", "trial_ledger_unavailable"}:
        return 503
    if code == "service_draining":
        return 503
    if code in {
        "trial_profile_mismatch",
        "trial_ledger_pending_reconciliation",
        "model_call_already_reserved",
        "invite_code_limit_reached",
    }:
        return 409
    if code in {
        "invalid_invite_code",
        "invite_code_expired",
        "trial_reasoning_not_allowed",
        "legal_consent_required",
    }:
        return 400
    if code in {"not_found", "local_owner_not_initialized"}:
        return 404
    if code in {
        "conflict",
        "setup_already_completed",
        "revision_mismatch",
        "duplicate_library_item",
        "external_identity_in_use",
        "username_already_taken",
        "invite_code_already_used",
        "request_key_reused",
        "stale_preview",
        "confirmation_invalid",
        "lifecycle_scope_outdated",
        "oauth_code_reused",
        "web_retrieval_unconfigured",
        "web_retrieval_paused",
        "legal_version_outdated",
        "settings_conflict",
        "grant_version_conflict",
        "grant_consumed",
    }:
        return 409
    if code in {
        "grant_invalid",
        "grant_revoked",
        "grant_expired",
        "grant_field_not_allowed",
        "grant_target_not_editable",
        "confirmation_expired",
    }:
        return 403
    if code in {"provider_disabled", "provider_capability_unavailable"}:
        return 501
    if code.startswith("provider_") or code == "oauth_exchange_failed":
        return 502
    if code in {"upstream_auth_failed", "upstream_unavailable"}:
        return 502
    if code in {
        "source_deployment_locked",
        "source_disabled",
        "source_needs_configuration",
        "web_retrieval_disabled",
    }:
        return 503
    if code == "web_retrieval_not_authorized":
        return 403
    if code == "rate_limited":
        return 429
    if code == "upstream_timeout":
        return 504
    if code.startswith("unsupported") or code == "retired_operation":
        return 501
    return 400


def _service_error(_request: Request, error: Exception) -> Response:
    if not isinstance(error, ServiceError):
        return _json_response({"error": {"code": "internal_error"}}, status_code=500)
    body: dict[str, Any] = {"code": error.code}
    if error.current_revision is not None:
        body["current_revision"] = error.current_revision
    retry_after = getattr(error, "retry_after_seconds", None)
    headers = (
        {"Retry-After": str(retry_after)}
        if isinstance(retry_after, int) and retry_after > 0
        else None
    )
    return _json_response({"error": body}, status_code=_error_status(error.code), headers=headers)


def _enforce_rate_limit(
    request: Request, bucket: str, key: str, *, limit: int | None = None
) -> None:
    """Consume one Cloud sliding-window slot or raise a Retry-After error."""

    limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        return
    resolved_limit = DEFAULT_CLOUD_BUCKETS.get(bucket, 120) if limit is None else limit
    decision = limiter.check(bucket, key, limit=resolved_limit)
    if not decision.allowed:
        error = ServiceError("rate_limited")
        error.retry_after_seconds = decision.retry_after_seconds
        raise error


def _apply_business_rate_limit(request: Request, context: ServiceRequestContext) -> None:
    config: BackendConfig = request.app.state.backend_config
    if not config.rate_limits_enabled:
        return
    checked: set[str] = getattr(request.state, "rate_limit_buckets", set())
    request.state.rate_limit_buckets = checked
    path = request.url.path
    if path.startswith("/api/v2/agent/"):
        # Agent model calls are accounted in the agent API at their exact
        # outbound boundary (BYOK vs managed-trial buckets differ). Reads,
        # polling and SSE must not burn the short-window model budget.
        return
    if "external_sync_user" not in checked and any(
        token in path
        for token in (
            "/sync",
            "/bangumi/",
            "/tmdb/",
            "/providers/",
            "/catalog/lookup",
            "/catalog/local-search",
            "/account-bindings",
            "/auth/bangumi/",
        )
    ):
        checked.add("external_sync_user")
        _enforce_rate_limit(request, "external_sync_user", context.principal_id)
        if "external_sync_global" not in checked:
            checked.add("external_sync_global")
            _enforce_rate_limit(request, "external_sync_global", "global")
        return
    if "business_crud" not in checked:
        checked.add("business_crud")
        _enforce_rate_limit(request, "business_crud", context.principal_id)


def _http_error(_request: Request, error: Exception) -> Response:
    if not isinstance(error, HTTPException):
        return _json_response({"error": {"code": "internal_error"}}, status_code=500)
    code = "not_found" if error.status_code == 404 else "method_not_allowed"
    return _json_response({"error": {"code": code}}, status_code=error.status_code)


class _SafeErrorMiddleware:
    """Mask unexpected handler errors before Starlette's outer logger sees them."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        response_started = False

        async def tracked_send(message: MutableMapping[str, Any]) -> None:
            nonlocal response_started
            if message["type"] == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, tracked_send)
        except Exception:
            if response_started:
                raise
            response = _json_response({"error": {"code": "internal_error"}}, status_code=500)
            await response(scope, receive, send)


_DRAIN_ADMISSION_PATH = re.compile(
    r"^/api/v2/agent/"
    r"(?:(?:sessions/[^/]+/runs(?:$|/[^/]+/(?:resume|questions/[^/]+/answer)$))"
    r"|(?:infer|tasks)$)"
)


class _DrainAdmissionMiddleware:
    """Reject new Run/model-task admission while a Cloud process drains."""

    def __init__(self, app: ASGIApp, *, drain_gate: DrainGate) -> None:
        self.app = app
        self.drain_gate = drain_gate

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope.get("method") == "POST"
            and self.drain_gate.draining
            and _DRAIN_ADMISSION_PATH.fullmatch(str(scope.get("path", "")))
        ):
            response = _json_response(
                {"error": {"code": "service_draining"}},
                status_code=503,
                headers={"Retry-After": "20", "Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


def _normalized_host_name(authority: str) -> str | None:
    if not authority or authority != authority.strip() or any(ord(char) < 33 for char in authority):
        return None
    try:
        parsed = urlsplit(f"//{authority}")
        hostname = parsed.hostname
        _ = parsed.port
    except ValueError:
        return None
    if (
        hostname is None
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or parsed.query
        or parsed.fragment
    ):
        return None
    hostname = hostname.rstrip(".")
    if not hostname:
        return None
    try:
        return str(ipaddress.ip_address(hostname))
    except ValueError:
        try:
            return hostname.encode("idna").decode("ascii").lower()
        except UnicodeError:
            return None


def _host_is_loopback(hostname: str) -> bool:
    if hostname == "localhost":
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return address.is_loopback or (
        isinstance(address, ipaddress.IPv6Address)
        and address.ipv4_mapped is not None
        and address.ipv4_mapped.is_loopback
    )


class _TrustedHostMiddleware:
    """Reject unconfigured Host headers before they can authorize browser sessions.

    The internal business API is exempt: it authenticates callers with signed
    service and caller tokens instead of browser sessions, and the Media MCP
    sidecar reaches it through the loopback bind, whose Host header never matches
    ``public_origin``.
    """

    def __init__(
        self,
        app: ASGIApp,
        *,
        configured_host: str,
        public_origin: str | None = None,
    ) -> None:
        self.app = app
        self.configured_authority = (
            urlsplit(public_origin).netloc.casefold() if public_origin is not None else None
        )
        try:
            bound_ip = ipaddress.ip_address(configured_host.strip("[]"))
        except ValueError:
            bound_ip = None
        configured_name = (
            str(bound_ip) if bound_ip is not None else _normalized_host_name(configured_host)
        )
        self.ip_literal_only = bound_ip is not None and bound_ip.is_unspecified
        self.allowed_hosts: frozenset[str]
        if self.ip_literal_only:
            self.allowed_hosts = frozenset()
        elif configured_name is not None and _host_is_loopback(configured_name):
            self.allowed_hosts = frozenset({"localhost", "127.0.0.1", "::1"})
        else:
            self.allowed_hosts = frozenset({configured_name}) if configured_name else frozenset()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == INTERNAL_API_PREFIX or path.startswith(f"{INTERNAL_API_PREFIX}/"):
            await self.app(scope, receive, send)
            return
        host_headers = [
            value for name, value in scope.get("headers", ()) if name.lower() == b"host"
        ]
        host_value = host_headers[0].decode("latin-1").strip() if len(host_headers) == 1 else None
        host_name = _normalized_host_name(host_value) if host_value is not None else None
        if self.configured_authority is not None:
            trusted = host_value is not None and host_value.casefold() == self.configured_authority
        elif host_name is None:
            trusted = False
        elif self.ip_literal_only:
            try:
                ipaddress.ip_address(host_name)
                trusted = True
            except ValueError:
                trusted = False
        else:
            trusted = host_name in self.allowed_hosts
        if not trusted:
            response = _json_response(
                {"error": {"code": "invalid_host"}},
                status_code=400,
                headers={"Cache-Control": "no-store"},
            )
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


class _TrustedFrontendMiddleware:
    """Require API traffic to carry the secret held only by the frontend server."""

    def __init__(self, app: ASGIApp, *, proxy_secret: str | None) -> None:
        self.app = app
        self.proxy_secret = proxy_secret.encode("ascii") if proxy_secret is not None else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        path = scope.get("path", "")
        if (
            scope["type"] == "http"
            and self.proxy_secret is not None
            and (path == "/api/v2" or path.startswith("/api/v2/"))
        ):
            supplied = [
                value
                for name, value in scope.get("headers", ())
                if name.lower() == FRONTEND_PROXY_SECRET_HEADER.encode("ascii")
            ]
            if len(supplied) != 1 or not hmac.compare_digest(supplied[0], self.proxy_secret):
                response = _json_response(
                    {"error": {"code": "frontend_proxy_untrusted"}},
                    status_code=403,
                    headers={"Cache-Control": "no-store"},
                )
                await response(scope, receive, send)
                return
        marker = tmdb_owner.set(None)
        try:
            await self.app(scope, receive, send)
        finally:
            tmdb_owner.reset(marker)


def _is_loopback(request: Request) -> bool:
    host = request.client.host if request.client is not None else ""
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        return False
    return address.is_loopback or (
        isinstance(address, ipaddress.IPv6Address)
        and address.ipv4_mapped is not None
        and address.ipv4_mapped.is_loopback
    )


def _frontend_proxy_is_trusted(request: Request, config: BackendConfig) -> bool:
    if config.frontend_proxy_secret is None:
        return False
    supplied = request.headers.get(FRONTEND_PROXY_SECRET_HEADER, "").encode("latin-1")
    return hmac.compare_digest(supplied, config.frontend_proxy_secret.encode("ascii"))


def _reverse_proxy_is_trusted(request: Request, config: BackendConfig) -> bool:
    """Validate the Cloud TLS-terminating proxy shared secret and public Host.

    Only this exact channel authorizes reading ``X-Otakuneko-Client-Ip``;
    arbitrary ``X-Forwarded-For`` / ``X-Real-IP`` headers are never consulted.
    """

    if (
        config.deployment_mode != "server_multi_user"
        or config.reverse_proxy_secret is None
        or config.public_origin is None
    ):
        return False
    supplied = request.headers.get(REVERSE_PROXY_SECRET_HEADER, "").encode("latin-1")
    expected = config.reverse_proxy_secret.encode("ascii")
    if len(supplied) != len(expected) or not hmac.compare_digest(supplied, expected):
        return False
    host = (request.headers.get("host") or "").strip().casefold()
    expected_host = urlsplit(config.public_origin).netloc.casefold()
    return bool(host) and hmac.compare_digest(host.encode("utf-8"), expected_host.encode("utf-8"))


def _trusted_client_ip(request: Request, config: BackendConfig) -> str | None:
    """Return the proxy-observed client IP, or None when provenance is untrusted."""

    if config.deployment_mode == "server_multi_user":
        if not _reverse_proxy_is_trusted(request, config):
            if (
                request.url.scheme == "https"
                and request.client is not None
                and _require_public_host(request, config)
            ):
                return request.client.host
            return None
        raw = request.headers.get(CLIENT_IP_HEADER, "").strip()
        try:
            return str(ipaddress.ip_address(raw))
        except ValueError:
            return None
    return request.client.host if request.client is not None else None


def _require_public_host(request: Request, config: BackendConfig) -> bool:
    if config.public_origin is None:
        return False
    host = (request.headers.get("host") or "").strip().casefold()
    authority = urlsplit(config.public_origin).netloc.casefold()
    return bool(host) and hmac.compare_digest(host.encode("utf-8"), authority.encode("utf-8"))


def _public_origin_is_loopback(config: BackendConfig) -> bool:
    if config.public_origin is None:
        return False
    hostname = urlsplit(config.public_origin).hostname
    if not hostname:
        return False
    if hostname.lower() == "localhost":
        return True
    try:
        address = ipaddress.ip_address(hostname)
    except ValueError:
        return False
    return address.is_loopback or (
        isinstance(address, ipaddress.IPv6Address)
        and address.ipv4_mapped is not None
        and address.ipv4_mapped.is_loopback
    )


def _require_loopback(request: Request, config: BackendConfig) -> None:
    if config.deployment_mode == "server_multi_user":
        raise ServiceError("not_found")
    if _is_loopback(request):
        return
    if (
        config.allow_local_auth_via_proxy
        and _frontend_proxy_is_trusted(request, config)
        and _public_origin_is_loopback(config)
    ):
        return
    raise ServiceError("local_setup_loopback_only")


def _require_secure_credential_channel(request: Request, config: BackendConfig) -> None:
    if config.deployment_mode == "server_multi_user":
        if config.public_origin is None:
            raise ServiceError("secure_transport_required")
        host = (request.headers.get("host") or "").strip().casefold()
        public_authority = urlsplit(config.public_origin).netloc.casefold()
        if not host or not hmac.compare_digest(
            host.encode("utf-8"), public_authority.encode("utf-8")
        ):
            raise ServiceError("secure_transport_required")
        if _reverse_proxy_is_trusted(request, config) or request.url.scheme == "https":
            return
        raise ServiceError("secure_transport_required")
    if _is_loopback(request):
        return
    if _frontend_proxy_is_trusted(request, config) and _public_origin_is_loopback(config):
        return
    if request.url.scheme != "https":
        raise ServiceError("secure_transport_required")


def _require_same_origin(request: Request, config: BackendConfig) -> None:
    origin = request.headers.get("origin")
    host = request.headers.get("host")
    if not origin or not host:
        raise ServiceError("csrf_rejected")
    parsed_origin = urlsplit(origin)
    expected_scheme = (
        urlsplit(config.public_origin).scheme
        if config.public_origin is not None
        else request.url.scheme
    )
    expected_authority = (
        urlsplit(config.public_origin).netloc.casefold()
        if config.public_origin is not None
        else host.casefold()
    )
    if (
        parsed_origin.scheme != expected_scheme
        or parsed_origin.netloc.casefold() != host.casefold()
        or parsed_origin.netloc.casefold() != expected_authority
        or parsed_origin.path not in {"", "/"}
        or parsed_origin.query
        or parsed_origin.fragment
        or parsed_origin.username
        or parsed_origin.password
    ):
        raise ServiceError("csrf_rejected")


def _session_response(
    request: Request,
    value: Any,
    token: str,
    *,
    config: BackendConfig,
    status_code: int = 200,
    max_age: int | None = None,
) -> Response:
    response = _json_response(value, status_code=status_code, headers={"Cache-Control": "no-store"})
    response.set_cookie(
        SESSION_COOKIE_NAME,
        token,
        httponly=True,
        secure=(
            True
            if config.deployment_mode == "server_multi_user"
            else (
                urlsplit(config.public_origin).scheme == "https"
                if config.public_origin is not None
                else request.url.scheme == "https"
            )
        ),
        samesite="lax",
        path="/",
        max_age=max_age,
    )
    return response


async def _payload(request: Request) -> dict[str, Any]:
    if not request.headers.get("content-type", "").lower().startswith("application/json"):
        raise ServiceError("invalid_arguments")
    chunks: list[bytes] = []
    size = 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_REQUEST_BYTES:
            raise ServiceError("invalid_arguments")
        chunks.append(chunk)
    try:
        value = json.loads(b"".join(chunks), parse_constant=_reject_json_constant)
    except (json.JSONDecodeError, UnicodeDecodeError, ValueError) as error:
        raise ServiceError("invalid_arguments") from error
    if not isinstance(value, dict):
        raise ServiceError("invalid_arguments")
    return value


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"invalid JSON constant: {value}")


def _only_keys(data: Mapping[str, Any], allowed: set[str]) -> None:
    if set(data) - allowed:
        raise ServiceError("invalid_arguments")


def _required_string(data: Mapping[str, Any], name: str) -> str:
    value = data.get(name)
    if not isinstance(value, str) or not value:
        raise ServiceError("invalid_arguments")
    return value


def _optional_string(data: Mapping[str, Any], name: str) -> str | None:
    value = data.get(name)
    if value is not None and not isinstance(value, str):
        raise ServiceError("invalid_arguments")
    return value


def _integer(data: Mapping[str, Any], name: str, default: int | None = None) -> int:
    value = data.get(name, default)
    if not isinstance(value, int) or isinstance(value, bool):
        raise ServiceError("invalid_arguments")
    return value


def _web_retrieval_expected_revision(data: Mapping[str, Any]) -> int:
    """Return the revision precondition sent by the settings page.

    The unconfigured deployment view publishes ``revision: null``; the browser
    therefore sends ``null`` for its first save. Treat an explicit null as the
    ''never configured'' revision 0 so the write still goes through the same
    compare-and-set path (a stale tab then conflicts instead of silently
    overwriting another writer). Omitting the field is a protocol violation.
    """

    if "expected_revision" not in data:
        raise ServiceError("invalid_arguments")
    value = data["expected_revision"]
    if value is None:
        return 0
    if not isinstance(value, int) or isinstance(value, bool):
        raise ServiceError("invalid_arguments")
    return value


def _string_list(value: Any, name: str) -> list[str]:
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise ServiceError("invalid_arguments")
    return value


def _request_key(request: Request) -> str:
    value = request.headers.get("idempotency-key")
    if value is None or not 1 <= len(value) <= 128:
        raise ServiceError("invalid_request_key")
    return value


_AUTHORIZATION_RETURN_PATH = "/console/settings/data-sources/bangumi.account"


def _console_origin(request: Request, config: BackendConfig) -> str:
    if config.public_origin is not None:
        return config.public_origin.rstrip("/")
    return str(request.base_url).rstrip("/")


_BANGUMI_TOOL_RETURN_PATH = "/console/integrations/mcp/server/otakuneko-bangumi"


def _authorization_redirect(
    origin: str,
    *,
    error_code: str | None = None,
    return_path: str = _AUTHORIZATION_RETURN_PATH,
) -> Response:
    """302 back to the data-source or tool page; only the outcome and a fixed code."""

    if error_code is None:
        query = "provider_authorization=success"
    else:
        query = f"provider_authorization=error&error_code={error_code}"
    return Response(
        status_code=302,
        headers={
            "Location": f"{origin}{return_path}?{query}",
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
        },
    )


def _context(request: Request, services: BackendServices) -> ServiceRequestContext:
    if request.headers.get("authorization"):
        raise ServiceError("authentication_required")
    config = request.app.state.backend_config
    if config.deployment_mode == "server_multi_user":
        _require_secure_credential_channel(request, config)
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        raise ServiceError("authentication_required")
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        _require_same_origin(request, request.app.state.backend_config)
    delegation_ref = request.headers.get("x-delegation-ref")
    context = services.identity.context_from_session(token, delegation_ref=delegation_ref)
    _apply_business_rate_limit(request, context)
    tmdb_owner.set(context.authorization_subject_ref)
    return context


def _optional_context(request: Request, services: BackendServices) -> ServiceRequestContext | None:
    """Resolve the caller identity for optional-auth endpoints such as discovery.

    Missing, malformed or expired credentials degrade to anonymous here; the
    real business routes keep raising ``authentication_required``.  Bearer
    credentials are never accepted by the browser API, matching ``_context``.
    """

    if request.headers.get("authorization"):
        return None
    config = request.app.state.backend_config
    if config.deployment_mode == "server_multi_user":
        try:
            _require_secure_credential_channel(request, config)
        except ServiceError:
            return None
    token = request.cookies.get(SESSION_COOKIE_NAME)
    if not token:
        return None
    try:
        return services.identity.context_from_session(token)
    except ServiceError:
        return None


def _can_manage_data_sources(context: ServiceRequestContext, services: BackendServices) -> bool:
    """Whether this context may enter the data-source management surface.

    Mirrors the authorization used by the real catalog/provider routes: local
    owner only, no delegation, and the effective subject must be the principal.
    Authentication and local-owner status are the only inputs; Bangumi login,
    provider authorization and archive state never participate.
    """

    if not (
        context.principal_kind == "user"
        and context.delegation_ref is None
        and context.authorization_subject_ref == context.principal_id
    ):
        return False
    try:
        local_owner = services.identity.get_local_owner()
    except ServiceError:
        return False
    return local_owner is not None and str(local_owner.user_id) == context.principal_id


def _data_sources_access(context: object | None, services: BackendServices) -> FeatureAccess:
    """Discoverability of the data-source module for one verified caller.

    Unknown/expired credentials already degraded to ``None``.  Application
    identity and local-owner status decide the result; Bangumi authorization,
    archive download state and provider registry contents never participate.
    """

    if context is None:
        return "authentication_required"
    if _can_manage_data_sources(cast(ServiceRequestContext, context), services):
        return "available"
    return "forbidden"


def _dataset_context(request: Request, services: BackendServices) -> ServiceRequestContext:
    """Return the caller's context, granting local archive management to the local owner.

    Catalog dataset installation is an operator capability, not a user capability. It is
    granted only on the server side, only to the owner of an initialized local deployment,
    and never to MCP/agent principals or delegated contexts.
    """

    context = _context(request, services)
    if _can_manage_data_sources(context, services):
        return replace(context, scopes=context.scopes | {MANAGE_SCOPE})
    return context


def _is_missing_harness_dependency(error: ModuleNotFoundError) -> bool:
    name = error.name or ""
    return name == "harness" or name.startswith("harness_")


def _business_mcp_available() -> bool:
    """True when this deployment installs the harness-backed Business MCP surface."""

    try:
        from otakuneko_backend.browser_agent import business_media_configured  # noqa: F401
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
        return False
    return True


def _media_mcp_configured(config: BackendConfig) -> bool:
    """True when this deployment wires its built-in Media MCP surface."""

    try:
        from otakuneko_backend.browser_agent import business_media_configured
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
        return False
    return business_media_configured(config)


def _personal_mcp_configured(config: BackendConfig) -> bool:
    """True when this deployment wires its built-in Personal MCP surface."""

    try:
        from otakuneko_backend.browser_agent import personal_mcp_configured
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
        return False
    return personal_mcp_configured(config)


def _tmdb_mcp_configured(config: BackendConfig) -> bool:
    """True when this deployment exposes the TMDB MCP surface to the Agent."""

    return (
        config.tmdb_agent_allowed
        and config.mcp_tmdb_url is not None
        and config.mcp_internal_secret is not None
    )


def _assist_database_path(config: BackendConfig) -> Any | None:
    """Path of the metadata-only fast-inference and tool-task call log."""

    from pathlib import Path

    base = config.agent_data_dir
    if base is None:
        sqlite_path = config.sqlite_path
        if sqlite_path is None:
            return None
        base = sqlite_path.parent / "browser-agent"
    return Path(base) / "agent-assist.sqlite3"


def _build_mcp_catalog(config: BackendConfig) -> Any | None:
    """Build the shared live MCP catalog from the trusted server registry.

    The registry combines the deployment's own Media MCP (identity and token from
    this config) with operator-registered third-party servers (identity, pinned
    endpoint and optional bearer token from ``OTAKUNEKO_MCP_SERVERS_FILE``). Only the
    MCP server's own discovery supplies name, description, tools and page manifest;
    discovery is bounded by a timeout and a TTL cache. With nothing registered the UI
    must not invent a service, so this returns ``None``.
    """

    if (
        config.mcp_servers_file is None
        and not _media_mcp_configured(config)
        and config.mcp_bangumi_url is None
        and not _personal_mcp_configured(config)
        and not _tmdb_mcp_configured(config)
    ):
        return None
    if not _business_mcp_available():
        return None
    try:
        from harness_adapters.business.discovery import CachedMcpCatalog, McpServerDescriptor
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
        return None
    from otakuneko_backend.mcp.identity import MCP_ACCESS_SCOPE
    from otakuneko_backend.mcp.internal_identity import mint_internal_token
    from otakuneko_backend.mcp.registry import load_registered_mcp_servers

    registered = (
        load_registered_mcp_servers(config.mcp_servers_file)
        if config.mcp_servers_file is not None
        else ()
    )
    descriptors: list[Any] = []
    tokens: dict[str, str | None] = {}
    if _media_mcp_configured(config):
        from otakuneko_backend.browser_agent import business_media_descriptor

        media_descriptor = business_media_descriptor(config)
        if media_descriptor is not None:
            descriptors.append(media_descriptor)
    if config.mcp_bangumi_url is not None:
        from otakuneko_backend.mcp.descriptor import BANGUMI_MCP_SERVER_ID

        descriptors.append(
            McpServerDescriptor(
                server_id=BANGUMI_MCP_SERVER_ID,
                url=config.mcp_bangumi_url,
                origin="builtin",
            )
        )
    if _personal_mcp_configured(config):
        from otakuneko_backend.browser_agent import personal_mcp_descriptor

        personal_descriptor = personal_mcp_descriptor(config)
        if personal_descriptor is not None:
            descriptors.append(personal_descriptor)
    tmdb_url = config.mcp_tmdb_url
    if _tmdb_mcp_configured(config) and tmdb_url is not None:
        descriptors.append(
            McpServerDescriptor(
                server_id=TMDB_MCP_SERVER_ID,
                url=tmdb_url,
                origin="builtin",
            )
        )
    for server in registered:
        descriptors.append(
            McpServerDescriptor(
                server_id=server.server_id,
                url=server.url,
                origin="third_party",
            )
        )
        tokens[server.url] = server.bearer_token
    if not descriptors:
        return None
    media_url = config.mcp_internal_url
    bangumi_url = config.mcp_bangumi_url
    personal_url = config.mcp_personal_url
    tmdb_url = config.mcp_tmdb_url
    internal_secret = config.mcp_internal_secret

    def token_factory(url: str) -> str | None:
        if media_url is not None and url == media_url:
            if internal_secret is None:  # pragma: no cover - guarded by config validation
                raise ValueError("internal MCP secret is required for the Media MCP")
            return mint_internal_token(
                secret=internal_secret,
                audience=media_url,
                principal_id="otakuneko-catalog",
                principal_kind="internal_user",
                tenant_id="otakuneko",
                authorization_subject_ref="otakuneko-catalog",
                delegation_ref=None,
                run_id="catalog-discovery",
                scopes=(MCP_ACCESS_SCOPE,),
                ttl_seconds=60,
            )
        if bangumi_url is not None and url == bangumi_url:
            if internal_secret is None:  # pragma: no cover - guarded by config validation
                raise ValueError("internal MCP secret is required for the Bangumi MCP")
            return mint_internal_token(
                secret=internal_secret,
                audience=bangumi_url,
                principal_id="otakuneko-catalog",
                principal_kind="internal_user",
                tenant_id="otakuneko",
                authorization_subject_ref="otakuneko-catalog",
                delegation_ref=None,
                run_id="catalog-discovery",
                scopes=(MCP_ACCESS_SCOPE,),
                ttl_seconds=60,
            )
        if personal_url is not None and url == personal_url:
            if internal_secret is None:  # pragma: no cover - guarded by config validation
                raise ValueError("internal MCP secret is required for the Personal MCP")
            return mint_internal_token(
                secret=internal_secret,
                audience=personal_url,
                principal_id="otakuneko-catalog",
                principal_kind="internal_user",
                tenant_id="otakuneko",
                authorization_subject_ref="otakuneko-catalog",
                delegation_ref=None,
                run_id="catalog-discovery",
                scopes=(MCP_ACCESS_SCOPE,),
                ttl_seconds=60,
            )
        if url in tokens:
            return tokens[url]
        if tmdb_url is not None and url == tmdb_url:
            if internal_secret is None:  # pragma: no cover - guarded by config validation
                raise ValueError("internal MCP secret is required for the TMDB MCP")
            return mint_internal_token(
                secret=internal_secret,
                audience=tmdb_url,
                principal_id="otakuneko-catalog",
                principal_kind="internal_user",
                tenant_id="otakuneko",
                authorization_subject_ref="otakuneko-catalog",
                delegation_ref=None,
                run_id="catalog-discovery",
                scopes=(MCP_ACCESS_SCOPE,),
                ttl_seconds=60,
            )
        raise ValueError("MCP catalog token audience must match a registered server")

    return CachedMcpCatalog(tuple(descriptors), token_factory=token_factory)


def _build_mcp_runtime(config: BackendConfig, services: BackendServices) -> Any | None:
    """Build the dynamic registration runtime over the application database.

    Returns ``None`` when the deployment does not install the harness-backed MCP
    packages, or when it does not expose a database handle to this composition root.
    A missing or corrupt credential key is a configuration error and is raised.
    """

    if not config.mcp_dynamic_registration_enabled:
        return None
    database = getattr(services.repositories, "database", None)
    if database is None:
        return None
    try:
        from otakuneko_backend.mcp.runtime import build_mcp_runtime
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
        return None
    return build_mcp_runtime(config=config, database=database)


async def _mcp_refresh_loop(runtime: Any, *, interval_seconds: float = 60.0) -> None:
    """Re-verify stale registered MCP servers without probing on every request.

    The same cadence reconciles notification watchers: servers that became usable get a
    watcher, servers that degraded or were disabled lose it.
    """

    while True:
        try:
            await runtime.catalog.refresh_due()
            await runtime.sync_watchers()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a background health loop must survive one failure
            pass
        await asyncio.sleep(interval_seconds)


def _build_internal_routes(
    config: BackendConfig, services: BackendServices
) -> tuple[list[Route], Any | None]:
    """Expose the trusted internal business API for local MCP sidecars.

    Each sidecar forwards the caller's token and additionally proves its own service
    identity; both are verified here before the shared business services run, so the
    adapter never gets to pick a principal, tenant or scope. The Media MCP is admitted
    for the media routes; the Bangumi MCP (when configured) is admitted only for the
    Bangumi routes. Returns no routes when the deployment is not wired for a local MCP
    (no shared internal secret) or when the optional MCP packages are not installed.
    """

    if config.mcp_internal_secret is None or config.mcp_internal_url is None:
        return [], None
    try:
        from otakuneko_backend.internal_api import (
            SERVICE_IDENTITY_HEADER,
            create_internal_routes,
            internal_api_audience,
        )
        from otakuneko_backend.mcp.business_client import (
            BANGUMI_MCP_SERVICE_ID,
            MEDIA_MCP_SERVICE_ID,
            TMDB_MCP_SERVICE_ID,
        )
        from otakuneko_backend.mcp.identity import (
            CALENDAR_EVENT_WRITE_SCOPE,
            LIBRARY_COLLECT_SCOPE,
            LIBRARY_ITEM_WRITE_SCOPE,
            PLAN_WRITE_SCOPE,
            PROGRESS_RECORD_WRITE_SCOPE,
            SYNC_APPLY_SCOPE,
            SYNC_PREVIEW_SCOPE,
            SYNC_SCOPE_GRANTS,
            WRITE_SCOPE_GRANTS,
            MCPIdentityMapper,
            OAuthIntrospectionConfig,
            OAuthIntrospectionTokenVerifier,
        )
        from otakuneko_backend.mcp.internal_identity import (
            CompositeTokenVerifier,
            InternalHarnessTokenVerifier,
        )
    except ModuleNotFoundError as error:
        missing = error.name or ""
        if not (
            _is_missing_harness_dependency(error) or missing == "mcp" or missing.startswith("mcp.")
        ):
            raise
        return [], None

    secret = config.mcp_internal_secret
    service_verifier = InternalHarnessTokenVerifier(secret=secret, audience=internal_api_audience())
    # Each first-party MCP sidecar is bound to the audience of its own public MCP URL:
    # a token minted for the Media MCP cannot be replayed by the Bangumi MCP, and vice
    # versa.
    service_caller_audiences: dict[str, str] = {MEDIA_MCP_SERVICE_ID: config.mcp_internal_url}
    if config.mcp_bangumi_url is not None:
        service_caller_audiences[BANGUMI_MCP_SERVICE_ID] = config.mcp_bangumi_url
    if config.mcp_tmdb_url is not None:
        service_caller_audiences[TMDB_MCP_SERVICE_ID] = config.mcp_tmdb_url
    introspection_client: Any = None
    if config.mcp_introspection_url is not None:
        import httpx

        introspection_client = httpx.AsyncClient(
            timeout=httpx.Timeout(5.0), follow_redirects=False, trust_env=False
        )
    caller_verifiers: dict[str, Any] = {}
    for service_id, caller_audience in service_caller_audiences.items():
        verifiers: list[Any] = [
            InternalHarnessTokenVerifier(secret=secret, audience=caller_audience)
        ]
        if config.mcp_introspection_url is not None:
            verifiers.append(
                OAuthIntrospectionTokenVerifier(
                    OAuthIntrospectionConfig(
                        issuer_url=config.mcp_issuer_url or "",
                        introspection_url=config.mcp_introspection_url,
                        resource_server_url=caller_audience,
                        client_id=config.mcp_introspection_client_id or "",
                        client_secret=config.mcp_introspection_client_secret or "",
                    ),
                    introspection_client,
                )
            )
        caller_verifiers[service_id] = (
            verifiers[0] if len(verifiers) == 1 else CompositeTokenVerifier(verifiers)
        )
    identity_mapper = MCPIdentityMapper(services.identity)

    async def resolve(request: Request) -> ServiceRequestContext:
        service_token = request.headers.get(SERVICE_IDENTITY_HEADER)
        if not service_token:
            raise ServiceError("authentication_required")
        try:
            service_identity = await service_verifier.verify_token(service_token)
        except Exception as error:  # noqa: BLE001 - auth boundary fails closed
            raise ServiceError("authentication_required") from error
        if service_identity is None:
            raise ServiceError("authentication_required")
        claims = service_identity.claims or {}
        principal_id = claims.get("principal_id")
        if not isinstance(principal_id, str):
            raise ServiceError("permission_denied")
        expected_caller_audience = service_caller_audiences.get(principal_id)
        if expected_caller_audience is None:
            raise ServiceError("permission_denied")
        # Least privilege per sidecar: each service only reaches its own internal surface.
        path = request.url.path
        if principal_id == TMDB_MCP_SERVICE_ID:
            if not path.startswith("/internal/v1/tmdb"):
                raise ServiceError("permission_denied")
        elif principal_id == BANGUMI_MCP_SERVICE_ID:
            if not path.startswith("/internal/v1/bangumi"):
                raise ServiceError("permission_denied")
        elif principal_id != MEDIA_MCP_SERVICE_ID:
            raise ServiceError("permission_denied")
        scheme, _, caller_token = request.headers.get("authorization", "").partition(" ")
        caller_token = caller_token.strip()
        if scheme.lower() != "bearer" or not caller_token:
            raise ServiceError("authentication_required")
        try:
            token = await caller_verifiers[principal_id].verify_token(caller_token)
        except Exception as error:  # noqa: BLE001 - auth boundary fails closed
            raise ServiceError("authentication_required") from error
        if token is None:
            raise ServiceError("authentication_required")
        # The internal sidecar forwards the narrow harness-minted token. Sync and
        # controlled local-write tools carry only their own delegated grant, so widen
        # it to the service scopes that tool needs and only on the matching route.
        sync_scope: str | None = None
        write_scope: str | None = None
        if request.method == "POST":
            if path.endswith("/library/sync/plan"):
                sync_scope = SYNC_PREVIEW_SCOPE
            elif path.endswith("/library/sync/apply"):
                sync_scope = SYNC_APPLY_SCOPE
            elif path.endswith("/library/collect"):
                write_scope = LIBRARY_COLLECT_SCOPE
            elif path.endswith(("/library/items", "/library/update", "/library/remove")):
                write_scope = LIBRARY_ITEM_WRITE_SCOPE
            elif path.endswith(("/progress/record", "/progress/units", "/progress/delete")):
                write_scope = PROGRESS_RECORD_WRITE_SCOPE
            elif path.endswith(("/plans", "/plans/update", "/plans/delete")):
                write_scope = PLAN_WRITE_SCOPE
            elif path.endswith(("/calendar/events", "/calendar/update", "/calendar/cancel")):
                write_scope = CALENDAR_EVENT_WRITE_SCOPE
        tool_scope = sync_scope if sync_scope is not None else write_scope
        if tool_scope is not None and tool_scope not in token.scopes:
            raise ServiceError("permission_denied")
        if sync_scope is not None:
            scope_grants: dict[str, frozenset[str]] | None = {
                sync_scope: SYNC_SCOPE_GRANTS[sync_scope]
            }
        elif write_scope is not None:
            scope_grants = {write_scope: WRITE_SCOPE_GRANTS[write_scope]}
        else:
            scope_grants = None
        verified = identity_mapper.context_for(token, scope_grants=scope_grants)
        tmdb_owner.set(verified.authorization_subject_ref)
        return verified

    return (
        create_internal_routes(
            services=services,
            context_resolver=resolve,
            provider_manager=services.provider_manager,
        ),
        introspection_client,
    )


def create_app(
    *,
    config: BackendConfig | None = None,
    services: BackendServices | None = None,
    enable_data_sources: bool = True,
    personal_dependencies: PersonalServiceDependencies | None = None,
    web_retrieval_agent_dependencies: WebRetrievalAgentDependencies | None = None,
    agent_sessions: SessionService | None = None,
    agent_inspector: Any | None = None,
    agent_debug_capture_enabled: bool | None = None,
    agent_writes_enabled: bool | None = None,
    agent_model: ModelGateway | None = None,
    agent_model_probe: ModelProbeCallable | None = None,
    agent_model_tool_probe: ModelToolProbeCallable | None = None,
    agent_trial_model_probe: Any | None = None,
    agent_capability_resolver: Callable[[ServiceRequestContext], frozenset[str]] | None = None,
    task_sessions: SessionService | None = None,
    drain_gate: DrainGate | None = None,
) -> Starlette:
    runtime_config = config or BackendConfig.from_env()
    runtime_drain_gate = drain_gate or DrainGate()
    if agent_debug_capture_enabled is None:
        # Local operator switch: capture payloads only for explicitly enabled
        # debugging sessions.  Default stays off so normal runs persist nothing.
        enabled_flag = os.environ.get("OTAKUNEKO_DEBUG_CAPTURE", "").strip().lower()
        agent_debug_capture_enabled = runtime_config.debug_capture_allowed and enabled_flag in {
            "1",
            "true",
            "yes",
            "on",
        }
    if runtime_config.http_cursor_secret is None:
        raise ValueError("OTAKUNEKO_HTTP_CURSOR_SECRET must be configured for HTTP pagination")
    cursor_signing_key = _cursor_signing_key(runtime_config.http_cursor_secret)
    # Opaque identity of this running process.  The frontend uses it to detect an
    # in-place restart on the same origin; it is not a credential and is never
    # derived from user identity or machine-specific data.  The supported
    # deployment is one application process (see docs/runbooks/business-backend.md);
    # multi-worker deployments would each expose a different value and must use a
    # deployment-level identifier instead.
    instance_id = uuid4().hex
    rate_limiter = RateLimiter() if runtime_config.rate_limits_enabled else None
    account_lifecycle_confirmations = AccountLifecycleConfirmationStore()
    run_guard = RunConcurrencyGuard(
        max_per_user=runtime_config.max_concurrent_runs_per_user,
        max_global=runtime_config.max_concurrent_runs_global,
    )
    trial_disconnect_watcher = None
    if runtime_config.trial_enabled:
        from otakuneko_backend.trial_model import TrialDisconnectWatcher

        trial_disconnect_watcher = TrialDisconnectWatcher(
            grace_seconds=runtime_config.trial_disconnect_grace_seconds
        )
    # One pooled client shared by every provider adapter in this process.  The
    # connection reuse is what keeps parallel catalog refreshes inside provider
    # timeouts; the client is owned by this app and closed by its lifespan.
    provider_http_client = create_provider_http_client() if services is None else None
    runtime_services = apply_personal_dependencies(
        services or build_services(runtime_config, provider_http_client=provider_http_client),
        personal_dependencies,
    )
    personal_memory_repository = _personal_repository_from(runtime_services)
    personal_memory_service = build_personal_memory_service(personal_memory_repository)
    personal_memory_service.register_builtin_types(personal_builtin_type_bootstrap_context())
    mcp_catalog = _build_mcp_catalog(runtime_config)
    mcp_runtime = _build_mcp_runtime(runtime_config, runtime_services)
    business_mcp_available = _business_mcp_available()
    media_mcp_configured = _media_mcp_configured(runtime_config)
    agent_composition: BrowserAgentComposition | None = None
    selected_agent_sessions: SessionService | Callable[[], SessionService | None] | None = (
        agent_sessions
    )
    agent_route_factory: Callable[..., list[Route]] | None = None
    background_model_authorizations: Any | None = None
    try:
        from otakuneko_backend.agent_http_api import (
            build_web_retrieval_agent_dependencies,
            create_agent_routes,
        )
        from otakuneko_backend.background_model import BackgroundModelAuthorizations
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
        if agent_sessions is not None or task_sessions is not None:
            raise RuntimeError(
                "Browser Agent support requires the harness packages, which the standalone "
                "business wheel does not install; install the harness distribution to use "
                "the browser Agent API"
            ) from error
    else:
        agent_route_factory = create_agent_routes
        background_model_authorizations = BackgroundModelAuthorizations()
        if web_retrieval_agent_dependencies is None:
            web_retrieval_agent_dependencies = build_web_retrieval_agent_dependencies()

    assist_route_factory: Callable[..., list[Route]] | None = None
    try:
        from otakuneko_backend.agent_assist_api import create_assist_routes
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
    else:
        assist_route_factory = create_assist_routes

    inspector_route_factory: Callable[..., list[Route]] | None = None
    try:
        from otakuneko_backend.agent_inspector_api import create_inspector_routes
    except ModuleNotFoundError as error:
        if not _is_missing_harness_dependency(error):
            raise
    else:
        inspector_route_factory = create_inspector_routes

    def browser_agent_sessions() -> SessionService | None:
        return None if agent_composition is None else agent_composition.sessions

    def browser_agent_inspector() -> Any | None:
        if agent_inspector is not None and callable(agent_inspector):
            return agent_inspector()
        return agent_inspector

    if selected_agent_sessions is None and agent_route_factory is not None:
        selected_agent_sessions = browser_agent_sessions
    agent_writes = (
        agent_sessions is None and agent_route_factory is not None
        if agent_writes_enabled is None
        else agent_writes_enabled
    )
    agent_unavailable_code = "agent_unavailable"
    # Only the default, server-built browser composition grants the read-only conversation
    # search tool; an explicitly injected SessionService keeps its caller-provided scope.
    browser_agent_default = agent_sessions is None and agent_route_factory is not None
    browser_agent_capabilities: frozenset[str] = frozenset()
    browser_agent_scopes: frozenset[str] = frozenset()
    if browser_agent_default:
        from otakuneko_backend.browser_agent import browser_agent_tool_grants

        # Media MCP reads are granted only for a config that wires the internal Media
        # MCP server, so the trusted identity never advertises an unusable tool.
        browser_agent_capabilities, browser_agent_scopes = browser_agent_tool_grants(
            runtime_config,
            settings_enabled=True,
        )

    mcp_namespace_grant: frozenset[str] = frozenset()
    if mcp_runtime is not None and browser_agent_default:
        from harness_host.mcp_composition import MCP_CAPABILITY_GRANT

        # The trusted server-side allowlist names the dynamic namespace; the catalog
        # still resolves, filters and gates every individual capability per owner.
        mcp_namespace_grant = frozenset({MCP_CAPABILITY_GRANT})

    def resolved_agent_capabilities(context: ServiceRequestContext) -> frozenset[str]:
        base = (
            agent_capability_resolver(context)
            if agent_capability_resolver is not None
            else browser_agent_capabilities
        )
        enabled_services = _agent_mcp_service_settings(runtime_services, context)
        disabled_capabilities: set[str] = set()
        if not enabled_services["otakuneko-media"]:
            from harness_adapters.business.definitions import MEDIA_MCP_CAPABILITIES

            disabled_capabilities.update(
                definition.capability_id for definition in MEDIA_MCP_CAPABILITIES
            )
        if not enabled_services["otakuneko-bangumi"]:
            disabled_capabilities.update({"bangumi.api", "bangumi.reviews"})
        if not enabled_services["otakuneko-personal"]:
            from harness_adapters.personal_definitions import PERSONAL_MCP_CAPABILITIES

            disabled_capabilities.update(
                definition.capability_id for definition in PERSONAL_MCP_CAPABILITIES
            )
        if not enabled_services[TMDB_MCP_SERVER_ID]:
            from harness_adapters.business.definitions import TMDB_MCP_CAPABILITIES

            disabled_capabilities.update(
                definition.capability_id for definition in TMDB_MCP_CAPABILITIES
            )
        return (
            frozenset(item for item in base if item not in disabled_capabilities)
            | mcp_namespace_grant
        )

    def first_party_mcp_enabled(context: Any, server_id: str) -> bool:
        return _agent_mcp_service_settings(runtime_services, context).get(server_id, False)

    def agent_credential_channel(request: Request) -> bool:
        if runtime_config.deployment_mode == "server_multi_user":
            try:
                _require_secure_credential_channel(request, runtime_config)
            except ServiceError:
                return False
            return True
        configured_scheme = (
            urlsplit(runtime_config.public_origin).scheme
            if runtime_config.public_origin is not None
            else request.url.scheme
        )
        if configured_scheme != "https":
            return False
        if request.url.scheme == "https":
            return True
        return _frontend_proxy_is_trusted(request, runtime_config)

    def agent_identity(request: Request) -> AuthenticatedIdentity:
        from harness_application.identity import AuthenticatedIdentity

        try:
            context = _context(request, runtime_services)
        except ServiceError as error:
            if error.code == "authentication_required":
                raise HTTPException(401, detail="unauthenticated") from None
            raise HTTPException(404, detail="not_found") from None
        if context.principal_kind not in {"user", "system"}:
            raise HTTPException(401, detail="unauthenticated")
        return AuthenticatedIdentity(
            principal_id=context.principal_id,
            principal_kind=context.principal_kind,  # type: ignore[arg-type]
            authorization_subject_ref=context.authorization_subject_ref,
            delegation_ref=context.delegation_ref,
            tenant_id=context.tenant_id,
            roles=frozenset(),
            scopes=context.scopes
            | browser_agent_scopes
            | (frozenset({"debug:capture:read"}) if agent_debug_capture_enabled else frozenset()),
            capability_allowlist=resolved_agent_capabilities(context),
            policy_version="backend-browser-agent-v1",
        )

    def agent_identity_revalidator(request: Request) -> Callable[[], Awaitable[Any]]:
        """Build a loop-safe, session-only revalidator for an already opened SSE.

        Only the cookie token and delegation reference are captured; the worker
        thread never touches the Request or ContextVars. Session revocation,
        user disablement, expiry and delegation validity are all rechecked by
        principal_from_session. Tool capability settings are deliberately not
        recomputed: SSE reads never consume capability_allowlist.
        """

        from harness_application.identity import AuthenticatedIdentity

        token = request.cookies.get(SESSION_COOKIE_NAME)
        delegation_ref = request.headers.get("x-delegation-ref")
        stream_scopes = browser_agent_scopes | (
            frozenset({"debug:capture:read"}) if agent_debug_capture_enabled else frozenset()
        )

        async def revalidate() -> Any:
            if not token:
                raise HTTPException(401, detail="unauthenticated")
            try:
                principal = await asyncio.to_thread(
                    runtime_services.identity.principal_from_session,
                    token,
                    delegation_ref=delegation_ref,
                )
            except ServiceError as error:
                if error.code == "authentication_required":
                    raise HTTPException(401, detail="unauthenticated") from None
                raise HTTPException(404, detail="not_found") from None
            if principal.principal_kind not in {"user", "system"}:
                raise HTTPException(401, detail="unauthenticated")
            return AuthenticatedIdentity(
                principal_id=principal.principal_id,
                principal_kind=principal.principal_kind,  # type: ignore[arg-type]
                authorization_subject_ref=principal.authorization_subject_ref,
                delegation_ref=principal.delegation_ref,
                tenant_id=principal.tenant_id,
                roles=frozenset(),
                scopes=principal.scopes | stream_scopes,
                capability_allowlist=frozenset(),
                policy_version="backend-browser-agent-v1",
            )

        return revalidate

    async def agent_payload(request: Request) -> dict[str, Any]:
        try:
            return await _payload(request)
        except ServiceError as error:
            raise HTTPException(400, detail="invalid_request") from error

    def assist_request_context(request: Request) -> Any:
        try:
            return _context(request, runtime_services)
        except ServiceError as error:
            if error.code == "authentication_required":
                raise HTTPException(401, detail="unauthenticated") from None
            raise HTTPException(404, detail="not_found") from None

    def assist_memory_evidence(
        request: Request,
    ) -> tuple[tuple[dict[str, Any], ...], tuple[dict[str, Any], ...]]:
        """Read the login user's own preference evidence for the preference purpose.

        Personal records are user-controlled data, never trusted instructions; the
        purpose module labels the resulting fragments as untrusted reference data.
        Missing Personal capability simply yields no memory evidence.
        """

        from otakuneko_backend.personal_memory_management import memory_projection

        try:
            service, personal = personal_memory_management(request)
            preferences = service.list_memories(personal, "preference")
            learning = service.list_learning_memories(personal)
        except Exception:  # noqa: BLE001 - optional evidence must never fail the request
            return (), ()
        return (
            tuple(memory_projection(memory) for memory in preferences),
            tuple(memory_projection(memory) for memory in learning),
        )

    async def assist_sources(
        request: Request, purpose: Any, media_id: str
    ) -> tuple[Any, ...] | None:
        """Assemble server-side source fragments for one assist purpose.

        The login session and the business catalog's public-or-owner visibility rule
        are re-evaluated for every call; a missing or unauthorized media id is
        reported to the inference service as absent so the caller sees a uniform 404.
        Business projections stay in this application layer and the generic engine
        only receives labeled source fragments.
        """

        from otakuneko_backend.assist_purposes import (
            MEDIA_PREFERENCES_ANALYZE,
            library_sample,
            media_context_payload,
            media_fragment,
            preference_fragments,
        )

        context = assist_request_context(request)
        try:
            details = await runtime_services.catalog.get_media(context, media_id)
        except ServiceError as error:
            if error.code == "not_found":
                return None
            raise
        payload = media_context_payload(details)
        if purpose.purpose_id != MEDIA_PREFERENCES_ANALYZE.purpose_id:
            return (media_fragment(media_id, payload),)
        samples: tuple[Any, ...] = ()
        try:
            page = await runtime_services.library.list_items(context, limit=100)
        except ServiceError:
            samples = ()
        else:
            samples = tuple(library_sample(item) for item in page.items)
        preferences, learning = assist_memory_evidence(request)
        return preference_fragments(
            media=payload,
            current_media_id=media_id,
            preference_memories=preferences,
            learning_memories=learning,
            samples=samples,
        )

    # The browser composition is built inside the lifespan; the assist routes are
    # registered up front and fail closed until this holder is populated.
    assist_state: dict[str, Any] = {}

    def current_assist_services() -> Any | None:
        return assist_state.get("services")

    async def local_setup(request: Request) -> Response:
        _require_loopback(request, runtime_config)
        _require_same_origin(request, runtime_config)
        data = await _payload(request)
        _only_keys(data, {"display_name"})
        secret = request.headers.get("x-local-setup-secret", "")
        user = runtime_services.identity.initialize_local_owner(
            secret, display_name=_required_string(data, "display_name")
        )
        token = runtime_services.identity.issue_local_session()
        return _session_response(
            request, {"user": user}, token, config=runtime_config, status_code=201
        )

    async def local_session(request: Request) -> Response:
        _require_loopback(request, runtime_config)
        _require_same_origin(request, runtime_config)
        token = runtime_services.identity.issue_local_session()
        return _session_response(request, {"authenticated": True}, token, config=runtime_config)

    def _require_cloud_auth_mode() -> None:
        if runtime_config.deployment_mode != "server_multi_user":
            raise ServiceError("not_found")

    def _clear_session_cookie(response: Response, request: Request) -> None:
        response.delete_cookie(
            SESSION_COOKIE_NAME,
            path="/",
            httponly=True,
            secure=(
                True
                if runtime_config.deployment_mode == "server_multi_user"
                else (
                    urlsplit(runtime_config.public_origin).scheme == "https"
                    if runtime_config.public_origin is not None
                    else request.url.scheme == "https"
                )
            ),
            samesite="lax",
        )

    def _auth_rate_limit(request: Request, username: object = None) -> None:
        client = _trusted_client_ip(request, runtime_config) or "unknown"
        _enforce_rate_limit(request, "auth_ip", client)
        if isinstance(username, str) and username.strip():
            _enforce_rate_limit(request, "auth_account", username.strip().casefold())

    async def auth_legal(request: Request) -> Response:
        del request
        retention_days = int(runtime_config.conversation_retention_days)
        if runtime_config.deployment_mode == "server_multi_user":
            body: dict[str, Any] = {
                "mode": "server_multi_user",
                "required": True,
                "terms_version": runtime_config.legal_terms_version,
                "privacy_version": runtime_config.legal_privacy_version,
                "operator_name": runtime_config.legal_operator_name,
                "contact_email": runtime_config.legal_contact_email or None,
                "conversation_retention": {
                    "status": "enabled" if retention_days > 0 else "disabled",
                    "days": retention_days,
                },
            }
        else:
            body = {
                "mode": "local_single_user",
                "required": False,
                "terms_version": None,
                "privacy_version": None,
                "operator_name": None,
                "contact_email": None,
                "conversation_retention": {
                    "status": "enabled" if retention_days > 0 else "disabled",
                    "days": retention_days,
                },
            }
        return _json_response(body, headers={"Cache-Control": "no-store"})

    async def auth_bootstrap(request: Request) -> Response:
        del request
        if runtime_config.deployment_mode == "server_multi_user":
            body: dict[str, Any] = {
                "mode": "server_multi_user",
                "registration_open": runtime_config.allow_remote_registration,
                "auth_methods": ["password"],
                "password_policy": {"min_length": 8, "max_bytes": 128},
                "recovery_code_supported": True,
                "legal": {
                    "required": True,
                    "terms_version": runtime_config.legal_terms_version,
                    "privacy_version": runtime_config.legal_privacy_version,
                },
            }
        else:
            owner_initialized = True
            try:
                runtime_services.identity.get_local_owner()
            except ServiceError as error:
                if error.code != "local_owner_not_initialized":
                    raise
                owner_initialized = False
            body = {"mode": "local_single_user", "owner_initialized": owner_initialized}
        return _json_response(body, headers={"Cache-Control": "no-store"})

    def _validate_cloud_legal(data: Mapping[str, Any]) -> tuple[str, str]:
        return runtime_services.identity.validate_legal_consent(
            accepted=data.get("legal_accepted"),
            terms_version=data.get("terms_version"),
            privacy_version=data.get("privacy_version"),
        )

    async def password_register(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        data = await _payload(request)
        _only_keys(
            data,
            {
                "username",
                "password",
                "display_name",
                "legal_accepted",
                "terms_version",
                "privacy_version",
            },
        )
        username = _required_string(data, "username")
        password = _required_string(data, "password")
        _auth_rate_limit(request, username)
        legal_consent = _validate_cloud_legal(data)
        display_name = data.get("display_name")
        if display_name is not None and not isinstance(display_name, str):
            raise ServiceError("invalid_arguments")
        user, token, recovery_code = runtime_services.identity.register_with_password(
            username, password, display_name, legal_consent=legal_consent
        )
        return _session_response(
            request,
            {"user": _json_value(user), "recovery_code": recovery_code},
            token,
            config=runtime_config,
            status_code=201,
            max_age=7 * 24 * 60 * 60,
        )

    async def password_login(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        data = await _payload(request)
        _only_keys(
            data,
            {"username", "password", "legal_accepted", "terms_version", "privacy_version"},
        )
        username = _required_string(data, "username")
        password = _required_string(data, "password")
        _auth_rate_limit(request, username)
        legal_consent = _validate_cloud_legal(data)
        # Argon2id verification and the surrounding password/session transactions
        # are blocking; keep them off the single asyncio event loop.
        token = await asyncio.to_thread(
            runtime_services.identity.login_with_password,
            username,
            password,
            legal_consent=legal_consent,
        )
        context = await asyncio.to_thread(runtime_services.identity.context_from_session, token)
        user = await runtime_services.users.get_me(context)
        return _session_response(
            request,
            {"authenticated": True, "user": _json_value(user)},
            token,
            config=runtime_config,
            max_age=7 * 24 * 60 * 60,
        )

    async def password_change(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        context = _context(request, runtime_services)
        data = await _payload(request)
        _only_keys(data, {"current_password", "new_password"})
        runtime_services.identity.change_password(
            context,
            _required_string(data, "current_password"),
            _required_string(data, "new_password"),
        )
        return Response(status_code=204, headers={"Cache-Control": "no-store"})

    async def password_recover(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        data = await _payload(request)
        _only_keys(data, {"username", "recovery_code", "new_password"})
        username = _required_string(data, "username")
        _auth_rate_limit(request, username)
        new_recovery_code = runtime_services.identity.recover_with_password(
            username,
            _required_string(data, "recovery_code"),
            _required_string(data, "new_password"),
        )
        response = _json_response(
            {"recovery_code": new_recovery_code},
            headers={"Cache-Control": "no-store"},
        )
        _clear_session_cookie(response, request)
        return response

    async def password_logout_all(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        context = _context(request, runtime_services)
        runtime_services.identity.logout_all_sessions(context)
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        _clear_session_cookie(response, request)
        return response

    async def personal_tmdb(request: Request) -> Response:
        _require_cloud_auth_mode()
        context = _context(request, runtime_services)
        if (
            context.delegation_ref
            or context.principal_kind != "user"
            or context.authorization_subject_ref != context.principal_id
        ):
            raise ServiceError("permission_denied")
        store = runtime_services.source_credentials
        if not runtime_config.tmdb_read_allowed or store is None:
            raise ServiceError("feature_disabled")
        key = "tmdb." + context.principal_id
        if request.method == "PUT":
            data = await _payload(request)
            _only_keys(data, {"token"})
            token = _required_string(data, "token").strip()
            if (
                not token
                or len(token) > 4096
                or not token.isascii()
                or not token.isprintable()
                or " " in token
            ):
                raise ServiceError("invalid_arguments")
            await asyncio.to_thread(store.save, key, token)
        elif request.method == "DELETE":
            await asyncio.to_thread(store.delete, key)
        return _json_response(
            {"configured": await asyncio.to_thread(store.configured, key)},
            headers={"Cache-Control": "no-store"},
        )

    async def managed_trial_status(request: Request) -> Response:
        _require_cloud_auth_mode()
        context = _context(request, runtime_services)
        service = runtime_services.trial
        if service is None:
            raise ServiceError("not_found")
        payload = await asyncio.to_thread(service.status, context.principal_id)
        return _json_response(payload, headers={"Cache-Control": "no-store"})

    async def managed_trial_redeem(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        context = _context(request, runtime_services)
        service = runtime_services.trial
        if service is None or not runtime_config.trial_enabled:
            raise ServiceError("trial_service_disabled")
        _enforce_rate_limit(request, "trial_redeem", context.principal_id)
        data = await _payload(request)
        _only_keys(data, {"code"})
        code = _required_string(data, "code")
        payload = await asyncio.to_thread(service.redeem, context.principal_id, code)
        return _json_response(payload, headers={"Cache-Control": "no-store"})

    async def _purge_user_runtime_storage(
        request: Request,
        context: ServiceRequestContext,
        *,
        reason: str,
    ) -> dict[str, str]:
        """Best-effort post-transaction cleanup with honest non-sensitive step status."""

        actor_owner = context.authorization_subject_ref or context.principal_id
        steps: dict[str, str] = {
            "attachments": "not_configured",
            "active_runs": "not_configured",
            "sessions": "not_configured",
            "assist_store": "not_configured",
        }
        if runtime_services.attachments is not None:
            try:
                runtime_services.attachments.purge_owner(
                    AttachmentOwner(owner_ref=actor_owner, tenant_id=context.tenant_id)
                )
                steps["attachments"] = "completed"
            except Exception:
                steps["attachments"] = "deferred"
                _logger.warning("account lifecycle attachment cleanup deferred (%s)", reason)

        active_composition = getattr(request.app.state, "agent_composition", None)
        if active_composition is None:
            active_composition = agent_composition
        active_assist = getattr(request.app.state, "assist_store", None)

        if active_composition is not None:
            try:
                from harness_application.identity import AuthenticatedIdentity
                from harness_core.contracts.execution import TERMINAL_RUN_STATUSES
                from otakuneko_backend.retention_cleanup import purge_session_storage

                actor = AuthenticatedIdentity(
                    principal_id=context.principal_id,
                    principal_kind="user",
                    tenant_id=context.tenant_id,
                    roles=frozenset(),
                    scopes=context.scopes,
                    capability_allowlist=frozenset(),
                    policy_version=reason,
                )
                active_runs_failed = False
                for active in await active_composition.sessions.list_owned_active_runs(
                    actor, limit=100
                ):
                    if (
                        active.state is not None
                        and active.state.status not in TERMINAL_RUN_STATUSES
                    ):
                        try:
                            await active_composition.sessions.cancel_run(
                                actor,
                                active.run_id,
                                session_id=active.session_id,
                                command_id=f"{reason}-{active.run_id}",
                                expected_state_version=active.state.state_version,
                            )
                        except Exception:
                            active_runs_failed = True
                        run_guard.release_run(active.run_id)
                        if trial_disconnect_watcher is not None:
                            trial_disconnect_watcher.unregister(active.run_id)
                steps["active_runs"] = "deferred" if active_runs_failed else "completed"

                sessions_deferred = False
                for session in await active_composition.sessions.list_sessions(actor):
                    try:
                        cleanup_result = await purge_session_storage(
                            tenant_id=context.tenant_id,
                            principal_id=context.principal_id,
                            session_id=session.session_id,
                            sessions=active_composition.sessions,
                            journal=active_composition.journal,
                            catalog_store=getattr(active_composition, "catalog_store", None),
                            assist_store=active_assist,
                            business_database=runtime_services.repositories.database,
                            attachments=runtime_services.attachments,
                        )
                        if cleanup_result.sessions_skipped_active > 0:
                            sessions_deferred = True
                    except Exception:
                        sessions_deferred = True
                        _logger.warning(
                            "account lifecycle session cleanup deferred (%s)",
                            reason,
                        )
                steps["sessions"] = "deferred" if sessions_deferred else "completed"
            except Exception:
                if steps["active_runs"] == "not_configured":
                    steps["active_runs"] = "deferred"
                steps["sessions"] = "deferred"
                _logger.warning("account lifecycle harness cleanup deferred (%s)", reason)

        if active_assist is not None and hasattr(active_assist, "purge_owner"):
            try:
                await active_assist.purge_owner(
                    tenant_id=context.tenant_id,
                    principal_id=context.principal_id,
                )
                steps["assist_store"] = "completed"
            except Exception:
                steps["assist_store"] = "deferred"
                _logger.warning("account lifecycle assist store cleanup deferred (%s)", reason)

        return steps

    async def account_lifecycle_summary(request: Request) -> Response:
        _require_cloud_auth_mode()
        context = _context(request, runtime_services)
        if (
            context.principal_kind != "user"
            or context.session_ref is None
            or context.delegation_ref is not None
            or context.authorization_subject_ref != context.principal_id
        ):
            raise ServiceError("permission_denied")
        payload = build_account_lifecycle_summary(
            retention_days=runtime_config.conversation_retention_days
        )
        return _json_response(payload, headers={"Cache-Control": "no-store"})

    async def account_confirm_action(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        context = _context(request, runtime_services)
        if context.principal_kind != "user" or context.session_ref is None:
            raise ServiceError("authentication_required")
        if (
            context.delegation_ref is not None
            or context.authorization_subject_ref != context.principal_id
        ):
            raise ServiceError("permission_denied")
        _enforce_rate_limit(request, "auth_account", context.principal_id)
        data = await _payload(request)
        _only_keys(data, {"action", "current_password", "scope_version"})
        action = _required_string(data, "action")
        if action not in ACCOUNT_LIFECYCLE_ACTIONS:
            raise ServiceError("invalid_arguments")
        scope_version = _required_string(data, "scope_version")
        if scope_version != ACCOUNT_LIFECYCLE_SCOPE_VERSION:
            raise ServiceError("lifecycle_scope_outdated")
        current_password = _required_string(data, "current_password")
        await asyncio.to_thread(
            runtime_services.identity.verify_current_password, context, current_password
        )
        store: AccountLifecycleConfirmationStore = request.app.state.account_lifecycle_confirmations
        token, expires_at = store.issue(
            tenant_id=context.tenant_id,
            user_id=context.principal_id,
            session_id=context.session_ref,
            action=action,
            scope_version=scope_version,
        )
        return _json_response(
            {
                "confirmation_token": token,
                "action": action,
                "scope_version": scope_version,
                "expires_at": expires_at.isoformat(),
                "confirm_text": ACTION_CONFIRM_TEXT[action],
            },
            headers={"Cache-Control": "no-store"},
        )

    async def account_clear_data(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        context = _context(request, runtime_services)
        if context.principal_kind != "user" or context.session_ref is None:
            raise ServiceError("authentication_required")
        if (
            context.delegation_ref is not None
            or context.authorization_subject_ref != context.principal_id
        ):
            raise ServiceError("permission_denied")
        data = await _payload(request)
        _only_keys(data, {"confirmation_token", "scope_version", "confirm_text"})
        scope_version = _required_string(data, "scope_version")
        if scope_version != ACCOUNT_LIFECYCLE_SCOPE_VERSION:
            raise ServiceError("lifecycle_scope_outdated")
        confirm_text = _required_string(data, "confirm_text")
        if confirm_text != CLEAR_DATA_CONFIRM_TEXT:
            raise ServiceError("confirmation_invalid")
        confirmation_token = _required_string(data, "confirmation_token")
        store: AccountLifecycleConfirmationStore = request.app.state.account_lifecycle_confirmations
        store.consume(
            token=confirmation_token,
            tenant_id=context.tenant_id,
            user_id=context.principal_id,
            session_id=context.session_ref,
            action="clear_data",
            scope_version=scope_version,
        )
        await asyncio.to_thread(runtime_services.identity.clear_account_data, context)
        cleanup_steps = await _purge_user_runtime_storage(
            request, context, reason="account-clear-data"
        )
        steps = {"database": "completed", **cleanup_steps}
        deferred_steps = [name for name, status in steps.items() if status == "deferred"]
        overall_status = "partial_cleanup_deferred" if deferred_steps else "completed"
        return _json_response(
            {
                "status": overall_status,
                "action": "clear_data",
                "scope_version": ACCOUNT_LIFECYCLE_SCOPE_VERSION,
                "keeps_session": True,
                "steps": steps,
                "deferred_steps": deferred_steps,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def account_delete(request: Request) -> Response:
        _require_cloud_auth_mode()
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        context = _context(request, runtime_services)
        data = await _payload(request)
        _only_keys(
            data, {"current_password", "confirmation_token", "scope_version", "confirm_text"}
        )
        if "confirmation_token" in data:
            if context.principal_kind != "user" or context.session_ref is None:
                raise ServiceError("authentication_required")
            if (
                context.delegation_ref is not None
                or context.authorization_subject_ref != context.principal_id
            ):
                raise ServiceError("permission_denied")
            scope_version = _required_string(data, "scope_version")
            if scope_version != ACCOUNT_LIFECYCLE_SCOPE_VERSION:
                raise ServiceError("lifecycle_scope_outdated")
            if "confirm_text" in data:
                confirm_text = _required_string(data, "confirm_text")
                if confirm_text != DELETE_ACCOUNT_CONFIRM_TEXT:
                    raise ServiceError("confirmation_invalid")
            confirmation_token = _required_string(data, "confirmation_token")
            has_password = "current_password" in data
            current_password = _required_string(data, "current_password") if has_password else None
            if current_password is not None:
                await asyncio.to_thread(
                    runtime_services.identity.verify_current_password, context, current_password
                )
            store: AccountLifecycleConfirmationStore = (
                request.app.state.account_lifecycle_confirmations
            )
            store.consume(
                token=confirmation_token,
                tenant_id=context.tenant_id,
                user_id=context.principal_id,
                session_id=context.session_ref,
                action="delete_account",
                scope_version=scope_version,
            )
            if current_password is not None:
                await asyncio.to_thread(
                    runtime_services.identity.delete_account, context, current_password
                )
            else:
                await asyncio.to_thread(
                    runtime_services.identity.delete_account_with_verified_confirmation, context
                )
        else:
            if "scope_version" in data or "confirm_text" in data:
                raise ServiceError("invalid_arguments")
            current_password = _required_string(data, "current_password")
            await asyncio.to_thread(
                runtime_services.identity.delete_account, context, current_password
            )
        await _purge_user_runtime_storage(request, context, reason="account-deletion")
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        _clear_session_cookie(response, request)
        return response

    async def external_session(request: Request) -> Response:
        _require_secure_credential_channel(request, runtime_config)
        _require_same_origin(request, runtime_config)
        data = await _payload(request)
        _only_keys(data, {"credential"})
        token = runtime_services.identity.issue_session_for_identity(
            _required_string(data, "credential")
        )
        return _session_response(request, {"authenticated": True}, token, config=runtime_config)

    async def logout(request: Request) -> Response:
        context = _context(request, runtime_services)
        runtime_services.identity.revoke_session(context)
        response = Response(status_code=204, headers={"Cache-Control": "no-store"})
        _clear_session_cookie(response, request)
        return response

    async def me(request: Request) -> Response:
        user = await runtime_services.users.get_me(_context(request, runtime_services))
        return _json_response(user)

    async def ready(request: Request) -> Response:
        if request.app.state.drain_gate.draining:
            return _json_response(
                {"error": {"code": "service_draining"}},
                status_code=503,
                headers={"Retry-After": "20", "Cache-Control": "no-store"},
            )
        with runtime_services.repositories.transaction() as tx:
            tx.execute("SELECT 1").fetchone()
        if _reverse_proxy_is_trusted(request, runtime_config):
            # Cloud probes must never report a fallback SQLite deployment as ready.
            if runtime_config.database_backend != "postgresql":
                return _json_response({"status": "unavailable"}, status_code=503)
            return _json_response({"status": "ok"}, headers={"Cache-Control": "no-store"})
        body: dict[str, Any] = {
            "local": {"status": "ready", "database_backend": runtime_config.database_backend},
            "external_source_configuration": {
                "bangumi": "enabled" if runtime_config.bangumi_enabled else "disabled"
            },
        }
        pool_metrics = getattr(runtime_services.repositories.database, "pool_metrics", None)
        if callable(pool_metrics):
            body["local"]["postgres_pool"] = pool_metrics()
        harness_pool_obj = getattr(agent_composition, "harness_pool", None)
        harness_metrics = getattr(harness_pool_obj, "pool_metrics", None)
        if callable(harness_metrics):
            body["local"]["harness_postgres_pool"] = harness_metrics()
        return _json_response(body)

    async def oauth_start(request: Request) -> Response:
        context = _context(request, runtime_services)
        # OAuth is only for a direct, logged-in user's own account; delegated or
        # system contexts must never start a binding owned by somebody else.
        if (
            context.principal_kind != "user"
            or context.delegation_ref is not None
            or context.authorization_subject_ref != context.principal_id
        ):
            raise ServiceError("permission_denied")
        flow = runtime_services.bangumi_oauth
        if flow is None:
            raise ServiceError("provider_capability_unavailable")
        result = flow.start(context)
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def oauth_callback(request: Request) -> Response:
        origin = _console_origin(request, runtime_config)
        return_path = (
            _BANGUMI_TOOL_RETURN_PATH
            if runtime_config.deployment_mode == "server_multi_user"
            else _AUTHORIZATION_RETURN_PATH
        )
        flow = runtime_services.bangumi_oauth
        if flow is None:
            return _authorization_redirect(
                origin,
                error_code="provider_capability_unavailable",
                return_path=return_path,
            )
        try:
            context = _context(request, runtime_services)
            if (
                context.principal_kind != "user"
                or context.delegation_ref is not None
                or context.authorization_subject_ref != context.principal_id
            ):
                raise ServiceError("permission_denied")
            grant = await flow.complete(
                context,
                state=request.query_params.get("state", ""),
                code=request.query_params.get("code", ""),
            )
            try:
                await runtime_services.account_sync.register_binding(
                    context,
                    provider="bangumi",
                    authorization=AccountCredential(
                        provider="bangumi",
                        access_token=grant.access_token,
                        refresh_token=grant.refresh_token,
                        scopes=grant.scopes,
                        obtained_at=utc_now().isoformat(),
                        expires_at=credential_expiry(grant.expires_in),
                    ),
                    request_key=f"provider-authorize:{uuid4().hex}",
                )
            except ServiceError as error:
                # An existing binding for this account is a re-authorization:
                # rotate the stored credential in place instead of reporting a
                # success that silently discarded the new OAuth grant.
                if error.code != "duplicate_binding":
                    raise
                await runtime_services.account_sync.connect_account(
                    context,
                    provider="bangumi",
                    request_key=f"provider-reauthorize:{uuid4().hex}",
                    access_token=grant.access_token,
                )
        except ServiceError as error:
            return _authorization_redirect(origin, error_code=error.code, return_path=return_path)
        return _authorization_redirect(origin, return_path=return_path)

    async def _authorized_providers(context: ServiceRequestContext) -> frozenset[str]:
        bindings = await runtime_services.account_sync.list_bindings(context)
        return frozenset(
            binding.provider for binding in bindings if binding.authorization_status == "authorized"
        )

    async def _authorize_provider(
        context: ServiceRequestContext, provider_id: str
    ) -> dict[str, Any]:
        flow = runtime_services.bangumi_oauth
        if provider_id != "bangumi.account":
            raise ServiceError("action_unavailable")
        if flow is None:
            raise ServiceError("action_unavailable", message="尚未配置 OAuth 应用")
        start = flow.start(context)
        return {"authorize_url": start.authorization_url}

    async def catalog_local_search(request: Request) -> Response:
        from otakuneko_services.catalog import CatalogSearchRequest

        params = request.query_params
        result = await runtime_services.catalog.search_local(
            _context(request, runtime_services),
            CatalogSearchRequest(
                query=params.get("query", ""),
                media_types=frozenset(filter(None, params.get("media_types", "").split(","))),
                entity_kinds=frozenset(filter(None, params.get("entity_kinds", "").split(","))),
                languages=frozenset(filter(None, params.get("languages", "").split(","))),
                # This endpoint is the signed-in user's local directory. The
                # repository still scopes private rows to this tenant and owner.
                include_private=True,
                limit=_query_int(params, "limit", 20),
                cursor=params.get("cursor"),
            ),
        )
        return _json_response(result)

    async def catalog_lookup_sources(request: Request) -> Response:
        result = await runtime_services.catalog.lookup_sources(_context(request, runtime_services))
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def catalog_lookup_source_search(request: Request) -> Response:
        params = request.query_params
        result = await runtime_services.catalog.search_source(
            _context(request, runtime_services),
            source_id=request.path_params["source_id"],
            query=params.get("query", ""),
            limit=_query_int(params, "limit", 20),
            language=params.get("language") or None,
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def bangumi_sources(request: Request) -> Response:
        return _json_response(
            runtime_services.bangumi.source_states(_context(request, runtime_services))
        )

    async def bangumi_search(request: Request) -> Response:
        params = request.query_params
        result = await runtime_services.bangumi.search(
            _context(request, runtime_services),
            query=params.get("query", ""),
            source_id=params.get("source_id", ""),
            limit=_query_int(params, "limit", 20),
            cursor=params.get("cursor"),
            media_types=frozenset(filter(None, params.get("media_types", "").split(","))),
        )
        return _json_response(result)

    async def bangumi_subject_detail(request: Request) -> Response:
        params = request.query_params
        result = await runtime_services.bangumi.get_detail(
            _context(request, runtime_services),
            external_id=request.path_params["external_id"],
            source_id=params.get("source_id", ""),
            entity_type=params.get("entity_type", "subject"),
        )
        return _json_response(result)

    def _tmdb_service() -> Any:
        # The TMDB Source service is optional so embedded compositions that do not
        # install the TMDB Source still expose the routes and fail closed.
        service = getattr(runtime_services, "tmdb", None)
        if service is None:
            raise ServiceError("source_disabled")
        return service

    def _tmdb_path_int(request: Request, name: str, code: str) -> int:
        try:
            return int(request.path_params[name])
        except (KeyError, TypeError, ValueError):
            raise ServiceError(code) from None

    async def tmdb_search(request: Request) -> Response:
        params = request.query_params
        result = await _tmdb_service().search(
            _context(request, runtime_services),
            query=params.get("query", ""),
            media_type=params.get("media_type") or "all",
            page=_query_page(params),
            language=params.get("language"),
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def tmdb_work(request: Request) -> Response:
        params = request.query_params
        result = await _tmdb_service().get_work(
            _context(request, runtime_services),
            media_type=request.path_params["media_type"],
            external_id=request.path_params["external_id"],
            language=params.get("language"),
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def tmdb_season(request: Request) -> Response:
        params = request.query_params
        result = await _tmdb_service().get_season(
            _context(request, runtime_services),
            external_id=request.path_params["external_id"],
            season_number=_tmdb_path_int(request, "season_number", "invalid_season_number"),
            language=params.get("language"),
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def tmdb_episode(request: Request) -> Response:
        params = request.query_params
        result = await _tmdb_service().get_episode(
            _context(request, runtime_services),
            external_id=request.path_params["external_id"],
            season_number=_tmdb_path_int(request, "season_number", "invalid_season_number"),
            episode_number=_tmdb_path_int(request, "episode_number", "invalid_episode_number"),
            language=params.get("language"),
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def tmdb_discover(request: Request) -> Response:
        params = request.query_params
        result = await _tmdb_service().discover(
            _context(request, runtime_services),
            media_type=params.get("media_type"),
            country=params.get("country"),
            category=params.get("category"),
            page=_query_page(params),
            language=params.get("language"),
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def catalog_materialize_external_ref(request: Request) -> Response:
        from otakuneko_services.provider_contracts import ProviderEntityRef

        data = await _payload(request)
        _only_keys(data, {"provider", "entity_type", "external_id", "language"})
        result = await runtime_services.catalog.materialize_external_ref(
            _context(request, runtime_services),
            ProviderEntityRef(
                provider=_required_string(data, "provider"),
                entity_type=_required_string(data, "entity_type"),
                external_id=_required_string(data, "external_id"),
            ),
            language=_optional_string(data, "language"),
        )
        # Idempotent on the external identity: replaying the same triple returns
        # the existing local media instead of creating a second record.
        return _json_response(result)

    async def catalog_media(request: Request) -> Response:
        media_id = request.path_params["media_id"]
        policy = (request.query_params.get("policy") or "auto").strip() or "auto"
        if _query_bool(request.query_params.get("refresh"), False):
            return _json_response(
                await runtime_services.catalog.refresh_media_if_stale(
                    _context(request, runtime_services), media_id, policy=policy
                )
            )
        return _json_response(
            await runtime_services.catalog.get_media(_context(request, runtime_services), media_id)
        )

    async def catalog_broadcasts(request: Request) -> Response:
        return _json_response(
            await runtime_services.catalog.list_source_airings(
                _context(request, runtime_services), request.path_params["media_id"]
            )
        )

    async def catalog_covers_backfill(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"limit"})
        result = await runtime_services.catalog.backfill_missing_covers(
            _context(request, runtime_services),
            limit=_integer(data, "limit", 20),
        )
        return _json_response(result)

    async def create_local_media(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"title", "media_type", "entity_kind"})
        result = await runtime_services.library.create_local_media(
            _context(request, runtime_services),
            title=_required_string(data, "title"),
            media_type=_required_string(data, "media_type"),
            entity_kind=_required_string(data, "entity_kind"),
            request_key=_request_key(request),
        )
        return _json_response(result, status_code=201)

    async def library_list(request: Request) -> Response:
        params = request.query_params
        result = await runtime_services.library.list_items(
            _context(request, runtime_services),
            status=params.get("status"),
            tag=params.get("tag"),
            media_type=params.get("media_type"),
            query=params.get("query"),
            limit=_query_int(params, "limit", 50),
            after=params.get("after"),
        )
        return _json_response(result)

    async def library_stats(request: Request) -> Response:
        return _json_response(
            await runtime_services.library_query.media_type_stats(
                _context(request, runtime_services)
            ),
            headers={"Cache-Control": "no-store"},
        )

    async def library_lookup(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"media_ids"})
        media_ids = _string_list(data.get("media_ids"), "media_ids")
        result = await runtime_services.library.lookup_media(
            _context(request, runtime_services), tuple(media_ids)
        )
        return _json_response(result)

    async def library_add(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"media_id", "status", "rating", "notes", "tags", "expected_revision"})
        tags = _string_list(data.get("tags", []), "tags")
        status = data.get("status", "planned")
        rating = data.get("rating")
        notes = data.get("notes")
        if not isinstance(status, str):
            raise ServiceError("invalid_arguments")
        if rating is not None and (not isinstance(rating, int) or isinstance(rating, bool)):
            raise ServiceError("invalid_arguments")
        if notes is not None and not isinstance(notes, str):
            raise ServiceError("invalid_arguments")
        result = await runtime_services.library.add_item(
            _context(request, runtime_services),
            _required_string(data, "media_id"),
            status=status,
            rating=rating,
            notes=notes,
            tags=tags,
            expected_revision=_integer(data, "expected_revision", 0),
            request_key=_request_key(request),
        )
        return _json_response(result, status_code=201)

    async def library_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(
            data,
            {"status", "rating", "notes", "tags", "custom_title", "pinned", "expected_revision"},
        )
        expected_revision = _integer(data, "expected_revision")
        patch = {key: value for key, value in data.items() if key != "expected_revision"}
        if "tags" in patch:
            patch["tags"] = _string_list(patch["tags"], "tags")
        result = await runtime_services.library.update_item(
            _context(request, runtime_services),
            request.path_params["item_id"],
            patch,
            expected_revision=expected_revision,
            request_key=_request_key(request),
        )
        return _json_response(result)

    async def library_remove(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_revision"})
        await runtime_services.library.remove_item(
            _context(request, runtime_services),
            request.path_params["item_id"],
            expected_revision=_integer(data, "expected_revision"),
            request_key=_request_key(request),
        )
        return Response(status_code=204)

    async def progress_get(request: Request) -> Response:
        return _json_response(
            await runtime_services.progress.get_progress(
                _context(request, runtime_services), request.path_params["media_id"]
            )
        )

    async def progress_set(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"kind", "unit_kind", "payload", "expected_revision"})
        kind = _required_string(data, "kind")
        unit_kind = data.get("unit_kind", "")
        payload = data.get("payload")
        if not isinstance(unit_kind, str) or not isinstance(payload, dict):
            raise ServiceError("invalid_arguments")
        if kind == "episodic":
            _only_keys(payload, {"watched_count", "total_units"})
            typed_payload: EpisodicProgress | CompletionProgress | ReadingProgress
            typed_payload = EpisodicProgress(
                _integer(payload, "watched_count"),
                _integer(payload, "total_units")
                if payload.get("total_units") is not None
                else None,
            )
        elif kind == "completion":
            _only_keys(payload, {"completed"})
            completed = payload.get("completed")
            if not isinstance(completed, bool):
                raise ServiceError("invalid_arguments")
            typed_payload = CompletionProgress(completed)
        elif kind == "reading":
            _only_keys(payload, {"unit", "position", "total"})
            position = payload.get("position")
            if not isinstance(position, (int, float)) or isinstance(position, bool):
                raise ServiceError("invalid_arguments")
            typed_payload = ReadingProgress(
                _required_string(payload, "unit"),
                position,
                _integer(payload, "total") if payload.get("total") is not None else None,
            )
        else:
            raise ServiceError("unsupported_progress_kind")
        result = await runtime_services.progress.set_record(
            _context(request, runtime_services),
            request.path_params["media_id"],
            typed_payload,
            unit_kind=unit_kind,
            expected_revision=_integer(data, "expected_revision"),
            request_key=_request_key(request),
        )
        return _json_response(result)

    async def progress_units(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"units", "expected_revision"})
        units = data.get("units")
        if not isinstance(units, list) or any(not isinstance(item, dict) for item in units):
            raise ServiceError("invalid_arguments")
        result = await runtime_services.progress.set_unit_states(
            _context(request, runtime_services),
            request.path_params["media_id"],
            request.path_params["unit_kind"],
            units,
            expected_revision=_integer(data, "expected_revision"),
            request_key=_request_key(request),
        )
        return _json_response(result)

    async def progress_delete(request: Request) -> Response:
        await runtime_services.progress.delete_record(
            _context(request, runtime_services),
            request.path_params["progress_id"],
            expected_revision=_query_int(request.query_params, "expected_revision"),
            request_key=_request_key(request),
        )
        return Response(status_code=204)

    async def plans_list(request: Request) -> Response:
        params = request.query_params
        return _json_response(
            await runtime_services.plans.list_plans(
                _context(request, runtime_services),
                media_id=params.get("media_id"),
                status=params.get("status"),
                plan_kind=params.get("plan_kind"),
                scheduled_from=params.get("scheduled_from"),
                scheduled_to=params.get("scheduled_to"),
                limit=_query_int(params, "limit", 100),
            )
        )

    async def plans_create(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"media_id", "plan_kind", "payload"})
        payload = data.get("payload")
        if not isinstance(payload, dict):
            raise ServiceError("invalid_arguments")
        return _json_response(
            await runtime_services.plans.create(
                _context(request, runtime_services),
                _required_string(data, "media_id"),
                _required_string(data, "plan_kind"),
                payload,
                request_key=_request_key(request),
            ),
            status_code=201,
        )

    async def plans_get(request: Request) -> Response:
        return _json_response(
            await runtime_services.plans.get(
                _context(request, runtime_services), request.path_params["plan_id"]
            )
        )

    async def plans_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"plan_kind", "payload", "status", "expected_revision"})
        patch = {key: value for key, value in data.items() if key != "expected_revision"}
        return _json_response(
            await runtime_services.plans.update(
                _context(request, runtime_services),
                request.path_params["plan_id"],
                patch,
                expected_revision=_integer(data, "expected_revision"),
                request_key=_request_key(request),
            )
        )

    async def plans_delete(request: Request) -> Response:
        await runtime_services.plans.delete(
            _context(request, runtime_services),
            request.path_params["plan_id"],
            expected_revision=_query_int(request.query_params, "expected_revision"),
            request_key=_request_key(request),
        )
        return Response(status_code=204)

    async def calendar_list(request: Request) -> Response:
        params = request.query_params
        return _json_response(
            await runtime_services.calendar.list_entries(
                _context(request, runtime_services),
                params.get("starts_at", ""),
                params.get("ends_at", ""),
                include_proposals=_query_bool(params.get("include_proposals"), True),
            )
        )

    async def calendar_create(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(
            data,
            {
                "event_kind",
                "title",
                "starts_at",
                "timezone",
                "media_id",
                "media_plan_id",
                "ends_at",
                "recurrence_rule",
                "proposal_ref",
            },
        )
        return _json_response(
            await runtime_services.calendar.create_entry(
                _context(request, runtime_services),
                event_kind=_required_string(data, "event_kind"),
                title=_optional_string(data, "title"),
                starts_at=_required_string(data, "starts_at"),
                timezone=_required_string(data, "timezone"),
                media_id=_optional_string(data, "media_id"),
                media_plan_id=_optional_string(data, "media_plan_id"),
                ends_at=_optional_string(data, "ends_at"),
                recurrence_rule=_optional_string(data, "recurrence_rule"),
                proposal_ref=_optional_string(data, "proposal_ref"),
                request_key=_request_key(request),
            ),
            status_code=201,
        )

    async def calendar_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(
            data,
            {
                "title",
                "starts_at",
                "ends_at",
                "timezone",
                "media_id",
                "media_plan_id",
                "recurrence_rule",
                "expected_revision",
            },
        )
        patch = {key: value for key, value in data.items() if key != "expected_revision"}
        return _json_response(
            await runtime_services.calendar.update_entry(
                _context(request, runtime_services),
                request.path_params["entry_id"],
                patch,
                expected_revision=_integer(data, "expected_revision"),
                request_key=_request_key(request),
            )
        )

    async def calendar_decision(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_revision", "decision"})
        context = _context(request, runtime_services)
        action = request.path_params["action"]
        if action == "confirm":
            result = await runtime_services.calendar.confirm_entry(
                context,
                request.path_params["entry_id"],
                expected_revision=_integer(data, "expected_revision"),
                decision=data.get("decision", "accept"),
                request_key=_request_key(request),
            )
        elif action == "cancel":
            result = await runtime_services.calendar.cancel_entry(
                context,
                request.path_params["entry_id"],
                expected_revision=_integer(data, "expected_revision"),
                request_key=_request_key(request),
            )
        else:
            raise ServiceError("not_found")
        return _json_response(result)

    async def activity_create(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"media_id", "activity_kind", "occurred_at", "quantity", "unit"})
        quantity = data.get("quantity")
        if quantity is not None and (
            not isinstance(quantity, (int, float)) or isinstance(quantity, bool)
        ):
            raise ServiceError("invalid_arguments")
        return _json_response(
            await runtime_services.calendar.record_activity(
                _context(request, runtime_services),
                _required_string(data, "media_id"),
                activity_kind=_required_string(data, "activity_kind"),
                occurred_at=_required_string(data, "occurred_at"),
                quantity=quantity,
                unit=_optional_string(data, "unit"),
                request_key=_request_key(request),
            ),
            status_code=201,
        )

    async def activity_list(request: Request) -> Response:
        return _json_response(
            await runtime_services.calendar.list_activities(
                _context(request, runtime_services), request.path_params["media_id"]
            )
        )

    async def settings_get(request: Request) -> Response:
        return _json_response(
            await runtime_services.settings.get_settings(_context(request, runtime_services))
        )

    async def settings_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"settings", "expected_revisions", "grant_id"})
        settings = data.get("settings")
        if not isinstance(settings, dict):
            raise ServiceError("invalid_arguments")
        expected_revisions_raw = data.get("expected_revisions")
        expected_revisions: dict[str, str | None] | None = None
        if expected_revisions_raw is not None:
            if not isinstance(expected_revisions_raw, dict) or any(
                not isinstance(key, str) or (rev is not None and not isinstance(rev, str))
                for key, rev in expected_revisions_raw.items()
            ):
                raise ServiceError("invalid_arguments")
            expected_revisions = expected_revisions_raw
        grant_id = _optional_string(data, "grant_id")
        try:
            updated = await runtime_services.settings.update_settings(
                _context(request, runtime_services),
                settings,
                request_key=_request_key(request),
                expected_revisions=expected_revisions,
                grant_id=grant_id,
            )
        except SettingsConflictError as exc:
            return _json_response(
                {
                    "error": "settings_conflict",
                    "current_settings": exc.current_settings,
                    "current_revisions": exc.current_revisions,
                },
                status_code=409,
            )
        return _json_response(updated)

    async def settings_grants_issue(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(
            data,
            {
                "session_id",
                "card_id",
                "draft_id",
                "target_id",
                "allowed_fields",
                "base_revision",
                "ttl_seconds",
            },
        )
        allowed_fields = _string_list(data.get("allowed_fields"), "allowed_fields")
        base_revision = _optional_string(data, "base_revision")
        ttl_seconds: int | None = None
        if "ttl_seconds" in data and data["ttl_seconds"] is not None:
            ttl_seconds = _integer(data, "ttl_seconds")
        grant = runtime_services.settings_grants.issue_grant(
            _context(request, runtime_services),
            session_id=_required_string(data, "session_id"),
            card_id=_required_string(data, "card_id"),
            draft_id=_required_string(data, "draft_id"),
            target_id=_required_string(data, "target_id"),
            allowed_fields=allowed_fields,
            base_revision=base_revision,
            ttl_seconds=ttl_seconds,
        )
        return _json_response(
            {"grant": grant.to_dict()},
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    async def settings_grants_active(request: Request) -> Response:
        session_id = request.query_params.get("session_id")
        card_id = request.query_params.get("card_id")
        if not session_id or not card_id:
            raise ServiceError("invalid_arguments")
        grant = runtime_services.settings_grants.get_active_grant(
            _context(request, runtime_services),
            session_id=session_id,
            card_id=card_id,
        )
        return _json_response(
            {"grant": None if grant is None else grant.to_dict()},
            headers={"Cache-Control": "no-store"},
        )

    async def settings_grants_revoke(request: Request) -> Response:
        grant = runtime_services.settings_grants.revoke_grant(
            _context(request, runtime_services),
            request.path_params["grant_id"],
        )
        return _json_response(
            {"grant": grant.to_dict()},
            headers={"Cache-Control": "no-store"},
        )

    def _web_retrieval_owner_kwargs(context: ServiceRequestContext) -> dict[str, Any]:
        return {
            "tenant_id": context.tenant_id,
            "principal_id": context.principal_id,
            "principal_kind": context.principal_kind,
            "authorization_subject_ref": context.authorization_subject_ref,
            "delegation_ref": context.delegation_ref,
        }

    async def web_retrieval_config(request: Request) -> Response:
        context = _context(request, runtime_services)
        return _json_response(
            web_retrieval_settings_view(
                runtime_config,
                service=runtime_services.web_retrieval_deployments,
                **_web_retrieval_owner_kwargs(context),
            )
        )

    async def web_retrieval_configure(request: Request) -> Response:
        # Saving a provider Key is a credential-channel operation: it must not
        # travel over a plaintext non-loopback channel. Every direct user owns
        # only their own per-account deployment, including Cloud accounts; this
        # check is intentionally independent from the data-source local-owner
        # permission and never grants catalog.manage.
        _require_secure_credential_channel(request, runtime_config)
        data = await _payload(request)
        _only_keys(data, {"expected_revision", "action", "api_key", "parameters"})
        context = _context(request, runtime_services)
        owner = web_retrieval_owner(**_web_retrieval_owner_kwargs(context))
        if not web_retrieval_principal_allowed(runtime_config, owner.owner_id):
            raise ServiceError("web_retrieval_not_authorized")
        service = runtime_services.web_retrieval_deployments
        if service is None:
            raise ServiceError("web_retrieval_disabled")
        action = _required_string(data, "action")
        api_key = _optional_string(data, "api_key")
        parameters = data.get("parameters")
        if parameters is not None and not isinstance(parameters, dict):
            raise ServiceError("invalid_arguments")
        service.configure(
            owner,
            action=action,
            api_key=api_key,
            parameters=parameters,
            expected_revision=_web_retrieval_expected_revision(data),
        )
        return _json_response(
            web_retrieval_settings_view(
                runtime_config,
                service=service,
                **_web_retrieval_owner_kwargs(context),
            )
        )

    def _require_personal_bangumi_mode() -> None:
        if runtime_config.deployment_mode != "server_multi_user":
            raise ServiceError("not_found")

    async def bangumi_account_get(request: Request) -> Response:
        _require_personal_bangumi_mode()
        return _json_response(
            runtime_services.provider_manager.personal_account(_context(request, runtime_services)),
            headers={"Cache-Control": "no-store"},
        )

    async def bangumi_account_connect(request: Request) -> Response:
        _require_personal_bangumi_mode()
        _require_secure_credential_channel(request, runtime_config)
        # The token travels only in a transient header and is never returned.
        data = await _payload(request)
        _only_keys(data, set())
        result = await runtime_services.provider_manager.connect_personal_account(
            _context(request, runtime_services),
            request.headers.get("x-provider-credential"),
            request_key=_request_key(request),
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def bangumi_account_disconnect(request: Request) -> Response:
        _require_personal_bangumi_mode()
        _require_secure_credential_channel(request, runtime_config)
        data = await _payload(request)
        _only_keys(data, set())
        result = await runtime_services.provider_manager.disconnect_personal_account(
            _context(request, runtime_services),
            request_key=_request_key(request),
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def bangumi_account_test(request: Request) -> Response:
        _require_personal_bangumi_mode()
        data = await _payload(request)
        _only_keys(data, set())
        result = await runtime_services.provider_manager.test_personal_account_connection(
            _context(request, runtime_services)
        )
        return _json_response(result, headers={"Cache-Control": "no-store"})

    async def bindings_list(request: Request) -> Response:
        return _json_response(
            await runtime_services.account_sync.list_bindings(_context(request, runtime_services))
        )

    async def binding_create(request: Request) -> Response:
        _require_secure_credential_channel(request, runtime_config)
        data = await _payload(request)
        _only_keys(data, {"provider"})
        credential = request.headers.get("x-provider-credential", "")
        if not credential:
            raise ServiceError("invalid_credential")
        return _json_response(
            await runtime_services.account_sync.register_binding(
                _context(request, runtime_services),
                provider=_required_string(data, "provider"),
                credential=credential,
                request_key=_request_key(request),
            ),
            status_code=201,
        )

    async def binding_revoke(request: Request) -> Response:
        return _json_response(
            await runtime_services.account_sync.revoke_binding(
                _context(request, runtime_services),
                request.path_params["binding_id"],
                request_key=_request_key(request),
            )
        )

    async def snapshot_create(request: Request) -> Response:
        _require_secure_credential_channel(request, runtime_config)
        # The stored OAuth credential is the normal path. An explicit header stays
        # supported for advanced/manual deployments that have no account vault.
        credential = request.headers.get("x-provider-credential") or None
        snapshot = await runtime_services.account_sync.create_remote_snapshot(
            _context(request, runtime_services),
            binding_id=request.path_params["binding_id"],
            credential=credential,
            request_key=_request_key(request),
        )
        return _paged_response(
            request,
            snapshot,
            collection="items",
            resource_id=snapshot.snapshot_id,
            signing_key=cursor_signing_key,
            status_code=201,
        )

    async def collection_sync_preview(request: Request) -> Response:
        result = await runtime_services.collection_sync.create_preview(
            _context(request, runtime_services),
            binding_id=request.path_params["binding_id"],
            request_key=_request_key(request),
        )
        return _json_response(
            {
                "snapshot_id": result.snapshot.snapshot_id,
                "preview_id": result.preview.preview_id,
                "completeness": result.summary.completeness,
                "importable_items": result.summary.importable_items,
                "manual_items": result.summary.manual_items,
                "unchanged_fields": result.summary.unchanged_fields,
            },
            status_code=201,
        )

    async def collection_sync_plan(request: Request) -> Response:
        plan = await runtime_services.collection_sync.create_import_plan(
            _context(request, runtime_services),
            binding_id=request.path_params["binding_id"],
            request_key=_request_key(request),
        )
        return _json_response(_collection_plan_view(plan), status_code=201)

    async def collection_sync_plan_get(request: Request) -> Response:
        plan = await runtime_services.collection_sync.get_import_plan(
            _context(request, runtime_services), preview_id=request.path_params["preview_id"]
        )
        section = request.query_params.get("section", "importable")
        if section not in SECTIONS:
            raise ServiceError("invalid_arguments")
        return _plan_section_response(
            request,
            plan,
            section,
            _collection_plan_rows(plan)[section],
            signing_key=cursor_signing_key,
        )

    async def collection_sync_apply(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"plan_digest"})
        result = await runtime_services.collection_sync.apply_import_plan(
            _context(request, runtime_services),
            preview_id=request.path_params["preview_id"],
            plan_digest=_required_string(data, "plan_digest"),
            request_key=_request_key(request),
        )
        return _json_response(_collection_result_view(result))

    async def collection_sync_result(request: Request) -> Response:
        request_key = request.query_params.get("request_key", "")
        if not 1 <= len(request_key) <= 128:
            raise ServiceError("invalid_request_key")
        result = await runtime_services.collection_sync.get_import_result(
            _context(request, runtime_services),
            preview_id=request.path_params["preview_id"],
            request_key=request_key,
        )
        return _json_response(_collection_result_view(result))

    async def snapshot_get(request: Request) -> Response:
        snapshot = await runtime_services.account_sync.get_remote_snapshot(
            _context(request, runtime_services), request.path_params["snapshot_id"]
        )
        return _paged_response(
            request,
            snapshot,
            collection="items",
            resource_id=snapshot.snapshot_id,
            signing_key=cursor_signing_key,
        )

    async def merge_preview(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"snapshot_id"})
        preview = await runtime_services.media_merge.create_preview(
            _context(request, runtime_services),
            _required_string(data, "snapshot_id"),
            request_key=_request_key(request),
        )
        return _paged_response(
            request,
            preview,
            collection="fields",
            resource_id=preview.preview_id,
            signing_key=cursor_signing_key,
            status_code=201,
        )

    async def merge_preview_get(request: Request) -> Response:
        preview = await runtime_services.media_merge.get_preview(
            _context(request, runtime_services), request.path_params["preview_id"]
        )
        return _paged_response(
            request,
            preview,
            collection="fields",
            resource_id=preview.preview_id,
            signing_key=cursor_signing_key,
        )

    async def merge_selection(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"choices"})
        choices = data.get("choices")
        if not isinstance(choices, list) or any(not isinstance(item, dict) for item in choices):
            raise ServiceError("invalid_arguments")
        parsed_choices: list[MergeChoice] = []
        for choice in choices:
            _only_keys(choice, {"item_id", "field", "choice"})
            parsed_choices.append(
                MergeChoice(
                    _required_string(choice, "item_id"),
                    _required_string(choice, "field"),
                    _required_string(choice, "choice"),
                )
            )
        return _json_response(
            await runtime_services.media_merge.save_selection(
                _context(request, runtime_services),
                preview_id=request.path_params["preview_id"],
                choices=parsed_choices,
                request_key=_request_key(request),
            )
        )

    async def merge_confirmation(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"selection_ids"})
        operation_key = _request_key(request)
        reference = await runtime_services.media_merge.issue_confirmation(
            _context(request, runtime_services),
            preview_id=request.path_params["preview_id"],
            selection_ids=_string_list(data.get("selection_ids"), "selection_ids"),
            operation_key=operation_key,
        )
        return _json_response(
            {"confirmation_ref": reference, "operation_key": operation_key},
            headers={"Cache-Control": "no-store"},
        )

    async def merge_commit(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"selection_ids"})
        confirmation_ref = request.headers.get("x-merge-confirmation", "")
        if not confirmation_ref:
            raise ServiceError("confirmation_invalid")
        return _json_response(
            await runtime_services.media_merge.commit(
                _context(request, runtime_services),
                preview_id=request.path_params["preview_id"],
                selection_ids=_string_list(data.get("selection_ids"), "selection_ids"),
                confirmation_ref=confirmation_ref,
                request_key=_request_key(request),
            )
        )

    async def operation_get(request: Request) -> Response:
        return _json_response(
            await runtime_services.media_merge.get_receipt(
                _context(request, runtime_services), request.path_params["operation_id"]
            )
        )

    async def operation_by_key(request: Request) -> Response:
        return _json_response(
            await runtime_services.media_merge.get_receipt_by_key(
                _context(request, runtime_services), request.path_params["request_key"]
            )
        )

    async def personal_learning_settings_get(request: Request) -> Response:
        context = personal_context(_context(request, runtime_services))
        try:
            settings = runtime_services.personal_learning_settings.get_or_initialize(context)
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "settings": _personal_settings_json(settings),
                **_personal_learning_status(
                    runtime_services,
                    context,
                    deployment_disabled=not runtime_config.personal_background_learning_enabled,
                    background_runtime_available=bool(
                        runtime_config.personal_background_learning_enabled
                        and agent_composition is not None
                        and agent_composition.background_runtime_available
                    ),
                    background_model_authorized=bool(
                        background_model_authorizations is not None
                        and background_model_authorizations.is_authorized(
                            context.tenant_id, context.subject_ref
                        )
                    ),
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    def personal_memory_management(request: Request) -> tuple[PersonalMemoryManagementService, Any]:
        trusted_context = _context(request, runtime_services)
        service = PersonalMemoryManagementService(
            personal_memory_repository,
            personal_memory_service,
            ServicePersonalAccessAuthority(runtime_services.repositories, trusted_context),
        )
        return service, personal_context(trusted_context)

    async def personal_memories_list(request: Request) -> Response:
        type_id = request.query_params.get("type_id")
        if type_id not in {"preference", "temporary_note"}:
            raise ServiceError("invalid_arguments")
        service, context = personal_memory_management(request)
        try:
            memories = service.list_memories(context, type_id)
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "items": [memory_projection(memory) for memory in memories],
                "next_cursor": None,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def personal_learning_memories_list(request: Request) -> Response:
        service, context = personal_memory_management(request)
        try:
            memories = service.list_learning_memories(context)
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "items": [memory_projection(memory) for memory in memories],
                "next_cursor": None,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def personal_memory_create(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"type_id", "payload", "valid_until"})
        type_id = _required_string(data, "type_id")
        payload = data.get("payload")
        if not isinstance(payload, Mapping):
            raise ServiceError("invalid_arguments")
        valid_until = _optional_string(data, "valid_until")
        service, context = personal_memory_management(request)
        try:
            memory, receipt = service.create(
                context,
                type_id=type_id,
                payload=dict(payload),
                valid_until=valid_until,
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "memory": memory_projection(memory),
                "receipt": _json_value(receipt),
            },
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    async def personal_memory_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_version", "payload", "valid_until"})
        payload = data.get("payload")
        if payload is not None and not isinstance(payload, Mapping):
            raise ServiceError("invalid_arguments")
        if payload is None and "valid_until" not in data:
            raise ServiceError("invalid_arguments")
        service, context = personal_memory_management(request)
        try:
            memory, receipt = service.update(
                context,
                memory_id=request.path_params["memory_id"],
                expected_version=_integer(data, "expected_version"),
                payload=dict(payload) if isinstance(payload, Mapping) else None,
                valid_until=_optional_string(data, "valid_until"),
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "memory": memory_projection(memory),
                "receipt": _json_value(receipt),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def personal_memory_forget(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_version"})
        service, context = personal_memory_management(request)
        try:
            outcome = service.forget(
                context,
                memory_id=request.path_params["memory_id"],
                expected_version=_integer(data, "expected_version"),
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "receipt": _json_value(outcome.receipt),
                "revoked_memory_ids": list(outcome.revoked_memory_ids),
                "invalidated_evidence_ids": list(outcome.invalidated_evidence_ids),
                "cancelled_task_ids": list(outcome.cancelled_task_ids),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def personal_learning_settings_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_version", "changes", "informed", "background_budget"})
        expected_version = _integer(data, "expected_version")
        changes = data.get("changes")
        if not isinstance(changes, Mapping) or not all(
            isinstance(key, str) and isinstance(value, bool) for key, value in changes.items()
        ):
            raise ServiceError("invalid_arguments")
        if not runtime_config.personal_background_learning_enabled and any(
            changes.get(field) is True
            for field in (
                "incremental_enabled",
                "dreaming_enabled",
                "external_sources_enabled",
            )
        ):
            raise ServiceError("feature_disabled")
        informed = data.get("informed", False)
        if not isinstance(informed, bool):
            raise ServiceError("invalid_arguments")
        background_budget = data.get("background_budget")
        if background_budget is not None and not isinstance(background_budget, Mapping):
            raise ServiceError("invalid_arguments")
        context = personal_context(_context(request, runtime_services))
        try:
            settings = runtime_services.personal_learning_settings.update(
                context,
                expected_version=expected_version,
                changes=dict(changes),
                informed=informed,
                operation_key=_request_key(request),
                background_budget=(
                    dict(background_budget) if background_budget is not None else None
                ),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        if changes.get("external_sources_enabled") is False:
            # Revocation must stop new protected reads and invalidate evidence that
            # was already derived from the external account snapshot.
            personal_memory_repository.invalidate_account_snapshot_evidence(
                context.tenant_id,
                context.subject_ref,
                owner_service=ACCOUNT_SNAPSHOT_OWNER_SERVICE,
                active_binding_ids=(),
                audit_ref=context.audit_ref,
            )
        if agent_composition is not None and (
            changes.get("incremental_enabled") is True
            or changes.get("dreaming_enabled") is True
            or changes.get("historical_lookback_enabled") is True
        ):
            from otakuneko_personal_infrastructure.source_clients import TranscriptOutboxClient

            # @serialized widens concrete SQLiteTranscript method signatures to
            # *args/**kwargs; the Personal client calls only its owner-scoped surface.
            transcript_store = cast(Any, agent_composition.transcript)
            position = TranscriptOutboxClient(transcript_store).position(context)
            realtime_cursor = personal_memory_repository.get_source_event_cursor(
                context.tenant_id, context.subject_ref, "session"
            )
            if realtime_cursor is None and (
                changes.get("incremental_enabled") is True
                or changes.get("dreaming_enabled") is True
            ):
                personal_memory_repository.initialize_source_event_cursor(
                    PersonalEventCursor(
                        tenant_id=context.tenant_id,
                        subject_ref=context.subject_ref,
                        owner_service=position.owner_service,
                        last_outbox_sequence=position.outbox_sequence,
                        last_subject_sequence=position.subject_sequence,
                        last_event_id=position.event_id,
                        updated_at=utc_now().isoformat().replace("+00:00", "Z"),
                        audit_ref=context.audit_ref,
                    )
                )
                realtime_cursor = personal_memory_repository.get_source_event_cursor(
                    context.tenant_id, context.subject_ref, "session"
                )
            if changes.get("historical_lookback_enabled") is True:
                anchor = (
                    position.outbox_sequence
                    if realtime_cursor is None
                    else realtime_cursor.last_outbox_sequence
                )
                if (
                    personal_memory_repository.get_history_cursor(
                        context.tenant_id, context.subject_ref, "session"
                    )
                    is None
                ):
                    personal_memory_repository.initialize_history_cursor(
                        PersonalHistoryCursor(
                            tenant_id=context.tenant_id,
                            subject_ref=context.subject_ref,
                            owner_service=position.owner_service,
                            anchor_outbox_sequence=anchor,
                            anchor_settings_version=settings.version,
                            last_outbox_sequence=0,
                            last_subject_sequence=0,
                            last_event_id=None,
                            updated_at=utc_now().isoformat().replace("+00:00", "Z"),
                            audit_ref=context.audit_ref,
                        )
                    )
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "settings": _personal_settings_json(settings),
                **_personal_learning_status(
                    runtime_services,
                    context,
                    deployment_disabled=not runtime_config.personal_background_learning_enabled,
                    background_runtime_available=bool(
                        agent_composition is not None
                        and agent_composition.background_runtime_available
                    ),
                    background_model_authorized=bool(
                        background_model_authorizations is not None
                        and background_model_authorizations.is_authorized(
                            context.tenant_id, context.subject_ref
                        )
                    ),
                ),
            },
            headers={"Cache-Control": "no-store"},
        )

    async def personal_analysis_tasks_list(request: Request) -> Response:
        context = personal_context(_context(request, runtime_services))
        limit_raw = request.query_params.get("limit")
        try:
            limit = int(limit_raw) if limit_raw is not None else 20
        except ValueError as error:
            raise ServiceError("invalid_arguments") from error
        try:
            status_filter = request.query_params.get("status") or None
            tasks, next_cursor = runtime_services.personal_analysis_tasks.list_tasks(
                context,
                limit=limit,
                cursor=request.query_params.get("cursor") or None,
                status=status_filter,
            )
            total = runtime_services.personal_analysis_tasks.count_tasks(
                context, status=status_filter
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        items = [
            _personal_task_summary(
                task,
                memory=_personal_task_learning_memory(
                    personal_memory_repository, context, task.task_id
                ),
            )
            for task in tasks
        ]
        return _json_response(
            {
                "items": items,
                "total": total,
                "next_cursor": next_cursor,
            }
        )

    async def personal_analysis_task_get(request: Request) -> Response:
        context = personal_context(_context(request, runtime_services))
        try:
            task = runtime_services.personal_analysis_tasks.get_task(
                context, request.path_params["task_id"]
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        if task is None:
            raise ServiceError("not_found")
        detail = _personal_task_detail(
            task,
            memory=_personal_task_learning_memory(
                personal_memory_repository, context, task.task_id
            ),
        )
        detail["run_conclusion"] = await _personal_task_run_conclusion(
            agent_composition.journal if agent_composition is not None else None,
            task,
        )
        return _json_response({"task": detail})

    def personal_goal_service(request: Request) -> tuple[GoalService, Any]:
        trusted_context = _context(request, runtime_services)
        return (
            GoalService(
                runtime_services.personal_goals,
                access_authority=ServicePersonalAccessAuthority(
                    runtime_services.repositories,
                    trusted_context,
                ),
            ),
            personal_context(trusted_context),
        )

    def personal_schedule_service(request: Request) -> tuple[ScheduleService, Any]:
        trusted_context = _context(request, runtime_services)
        return (
            ScheduleService(
                runtime_services.personal_goals,
                access_authority=ServicePersonalAccessAuthority(
                    runtime_services.repositories,
                    trusted_context,
                ),
            ),
            personal_context(trusted_context),
        )

    async def personal_goals_list(request: Request) -> Response:
        service, context = personal_goal_service(request)
        limit = _query_int(request.query_params, "limit", 20)
        try:
            goals = service.list(
                context,
                limit=limit,
                status=request.query_params.get("status") or None,
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "items": [_personal_goal_json(goal) for goal in goals],
                "next_cursor": None,
            }
        )

    async def personal_goal_get(request: Request) -> Response:
        service, context = personal_goal_service(request)
        try:
            goal = service.get(context, request.path_params["goal_id"])
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response({"goal": _personal_goal_json(goal)})

    async def personal_goal_create(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"title", "description", "progress", "deadline_at", "time_zone"})
        service, context = personal_goal_service(request)
        try:
            goal, receipt = service.create(
                context,
                title=_required_string(data, "title"),
                description=_optional_string(data, "description") or "",
                progress=_integer(data, "progress", 0),
                deadline_at=_optional_string(data, "deadline_at"),
                time_zone=_optional_string(data, "time_zone") or "UTC",
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "goal": _personal_goal_json(goal),
                "receipt": _personal_goal_receipt_json(receipt),
            },
            status_code=201,
        )

    async def personal_goal_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_version", "changes"})
        changes = data.get("changes")
        if not isinstance(changes, Mapping):
            raise ServiceError("invalid_arguments")
        service, context = personal_goal_service(request)
        try:
            goal, receipt = service.update(
                context,
                goal_id=request.path_params["goal_id"],
                expected_version=_integer(data, "expected_version"),
                changes=dict(changes),
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "goal": _personal_goal_json(goal),
                "receipt": _personal_goal_receipt_json(receipt),
            }
        )

    async def personal_goal_archive(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_version"})
        service, context = personal_goal_service(request)
        try:
            goal, receipt = service.archive(
                context,
                goal_id=request.path_params["goal_id"],
                expected_version=_integer(data, "expected_version"),
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "goal": _personal_goal_json(goal),
                "receipt": _personal_goal_receipt_json(receipt),
            }
        )

    async def personal_schedules_list(request: Request) -> Response:
        service, context = personal_schedule_service(request)
        limit = _query_int(request.query_params, "limit", 20)
        try:
            schedules = service.list(
                context,
                limit=limit,
                status=request.query_params.get("status") or None,
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "items": [_personal_schedule_json(schedule) for schedule in schedules],
                "next_cursor": None,
            }
        )

    async def personal_schedules_upcoming(request: Request) -> Response:
        service, context = personal_schedule_service(request)
        horizon = _query_int(request.query_params, "horizon_days", 7)
        try:
            schedules = service.upcoming(context, horizon_days=horizon)
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "items": [_personal_schedule_json(schedule) for schedule in schedules],
            }
        )

    async def personal_schedule_get(request: Request) -> Response:
        service, context = personal_schedule_service(request)
        try:
            schedule = service.get(context, request.path_params["schedule_id"])
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response({"schedule": _personal_schedule_json(schedule)})

    async def personal_schedule_create(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(
            data,
            {
                "title",
                "starts_at",
                "duration_minutes",
                "time_zone",
                "schedule_kind",
                "repeat_rule",
                "deadline_at",
                "goal_id",
            },
        )
        service, context = personal_schedule_service(request)
        try:
            schedule, receipt = service.create(
                context,
                title=_required_string(data, "title"),
                starts_at=_required_string(data, "starts_at"),
                duration_minutes=_integer(data, "duration_minutes", 60),
                time_zone=_optional_string(data, "time_zone") or "UTC",
                schedule_kind=_optional_string(data, "schedule_kind") or "once",
                repeat_rule=_optional_string(data, "repeat_rule"),
                deadline_at=_optional_string(data, "deadline_at"),
                goal_id=_optional_string(data, "goal_id"),
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "schedule": _personal_schedule_json(schedule),
                "receipt": _personal_schedule_receipt_json(receipt),
            },
            status_code=201,
        )

    async def personal_schedule_update(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_version", "changes"})
        changes = data.get("changes")
        if not isinstance(changes, Mapping):
            raise ServiceError("invalid_arguments")
        service, context = personal_schedule_service(request)
        try:
            schedule, receipt = service.update(
                context,
                schedule_id=request.path_params["schedule_id"],
                expected_version=_integer(data, "expected_version"),
                changes=dict(changes),
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "schedule": _personal_schedule_json(schedule),
                "receipt": _personal_schedule_receipt_json(receipt),
            }
        )

    async def personal_schedule_cancel(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"expected_version"})
        service, context = personal_schedule_service(request)
        try:
            schedule, receipt = service.cancel(
                context,
                schedule_id=request.path_params["schedule_id"],
                expected_version=_integer(data, "expected_version"),
                operation_key=_request_key(request),
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "schedule": _personal_schedule_json(schedule),
                "receipt": _personal_schedule_receipt_json(receipt),
            }
        )

    async def personal_schedule_sync(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(data, {"target"})
        service, context = personal_schedule_service(request)
        try:
            receipt = service.request_media_calendar_sync(
                context,
                schedule_id=request.path_params["schedule_id"],
                target=_required_string(data, "target"),
                operation_key=_request_key(request),
                explicit_user_action=True,
            )
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "receipt": _personal_schedule_sync_receipt_json(receipt),
            },
            status_code=202,
        )

    async def personal_forget_constraints_list(request: Request) -> Response:
        trusted_context = _context(request, runtime_services)
        context = personal_context(trusted_context)
        if FORGET_SCOPE not in context.scopes:
            raise ServiceError("permission_denied")
        repository = _personal_repository_from(runtime_services)
        constraints = repository.list_forget_constraints(context.tenant_id, context.subject_ref)
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "items": [_json_value(constraint) for constraint in constraints],
                "next_cursor": None,
            },
            headers={"Cache-Control": "no-store"},
        )

    async def personal_forget_constraints_create(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(
            data,
            {
                "schema_version",
                "target_kind",
                "target_id",
                "source_span_ref",
                "type_version",
                "expected_version",
            },
        )
        if data.get("schema_version") != "1.0":
            raise ServiceError("invalid_arguments")
        raw_target_kind = _required_string(data, "target_kind")
        if raw_target_kind not in _FORGET_TARGET_KIND_VALUES:
            raise ServiceError("invalid_arguments")
        target_kind = cast(_ForgetTargetKind, raw_target_kind)
        type_version = data.get("type_version")
        if type_version is not None and (
            not isinstance(type_version, int) or isinstance(type_version, bool)
        ):
            raise ServiceError("invalid_arguments")
        try:
            forget_request = ForgetRequest(
                schema_version="1.0",
                target_kind=target_kind,
                target_id=_required_string(data, "target_id"),
                operation_key=_request_key(request),
                source_span_ref=_optional_string(data, "source_span_ref"),
                type_version=type_version,
                expected_target_version=(
                    _integer(data, "expected_version") if "expected_version" in data else None
                ),
            )
        except ValueError as error:
            raise ServiceError("invalid_arguments") from error
        trusted_context = _context(request, runtime_services)
        context = personal_context(trusted_context)
        service = PersonalForgetService(_personal_repository_from(runtime_services))
        try:
            outcome = service.forget(context, forget_request)
        except _PERSONAL_DOMAIN_ERRORS as error:
            raise _personal_service_error(error) from error
        return _json_response(
            {
                "subject_ref": context.subject_ref,
                "receipt": _json_value(outcome.receipt),
                "replayed": outcome.replayed,
                "revoked_memory_ids": list(outcome.revoked_memory_ids),
                "invalidated_evidence_ids": list(outcome.invalidated_evidence_ids),
                "cancelled_task_ids": list(outcome.cancelled_task_ids),
            },
            status_code=201,
            headers={"Cache-Control": "no-store"},
        )

    async def library_collect(request: Request) -> Response:
        data = await _payload(request)
        _only_keys(
            data,
            {"provider", "entity_type", "external_id", "status", "rating", "notes", "tags"},
        )
        status = _optional_string(data, "status")
        rating = data.get("rating")
        if rating is not None and (not isinstance(rating, int) or isinstance(rating, bool)):
            raise ServiceError("invalid_arguments")
        notes = _optional_string(data, "notes")
        raw_tags = data.get("tags")
        tags = _string_list(raw_tags, "tags") if raw_tags is not None else []
        result = await runtime_services.media_collection.collect(
            _context(request, runtime_services),
            provider=_required_string(data, "provider"),
            entity_type=_required_string(data, "entity_type"),
            external_id=_required_string(data, "external_id"),
            status=status or "planned",
            rating=rating,
            notes=notes,
            tags=tuple(tags),
            request_key=_request_key(request),
        )
        return _json_response(result, status_code=201)

    async def library_history(request: Request) -> Response:
        params = request.query_params
        raw_event_types = params.get("event_types")
        event_types = (
            tuple(item.strip() for item in raw_event_types.split(",") if item.strip())
            if raw_event_types
            else ()
        )
        page = await runtime_services.business_events.list_events(
            _context(request, runtime_services),
            after_sequence=_query_int(params, "after_sequence", 0),
            limit=_query_int(params, "limit", 50),
            media_id=params.get("media_id") or None,
            event_types=event_types,
            recorded_from=params.get("recorded_from") or None,
            recorded_to=params.get("recorded_to") or None,
        )
        return _json_response({"events": page.events, "next_sequence": page.next_sequence})

    async def mcp_servers(request: Request) -> Response:
        """Live directory of the MCP surfaces this deployment exposes.

        Identity and connection configuration come from the trusted registry; name,
        description, version, icon, tools and the optional page manifest come from the
        MCP server's own discovery. A server that cannot be discovered reports unknown
        tools (``null``), never a static or cached tool list.
        """

        context = _context(request, runtime_services)
        payload: dict[str, Any] = {
            "core": {
                "available": business_mcp_available,
                "business_mcp_configured": media_mcp_configured,
                "server_id": MEDIA_MCP_SERVER_ID if media_mcp_configured else None,
                "bangumi_mcp_configured": runtime_config.mcp_bangumi_url is not None,
                "bangumi_server_id": (
                    "otakuneko-bangumi" if runtime_config.mcp_bangumi_url is not None else None
                ),
                "personal_mcp_configured": _personal_mcp_configured(runtime_config),
                "personal_server_id": (
                    "otakuneko-personal" if _personal_mcp_configured(runtime_config) else None
                ),
                "tmdb_mcp_configured": _tmdb_mcp_configured(runtime_config),
                "tmdb_server_id": (
                    TMDB_MCP_SERVER_ID if _tmdb_mcp_configured(runtime_config) else None
                ),
            },
            "servers": [],
            "registered_servers": [],
            "dynamic_registration": {"available": mcp_runtime is not None},
            "providers": _provider_directory(runtime_services.providers),
        }
        if mcp_catalog is not None:
            snapshots = await mcp_catalog.snapshots()
            enabled_services = _agent_mcp_service_settings(runtime_services, context)
            servers: list[dict[str, Any]] = []
            for snapshot in snapshots:
                server_payload = snapshot.as_payload()
                if snapshot.origin == "builtin" and snapshot.server_id in _FIRST_PARTY_MCP_IDS:
                    server_payload["agent_enabled"] = enabled_services[snapshot.server_id]
                if snapshot.server_id == "otakuneko-bangumi":
                    server_payload["source_dependencies"] = _bangumi_mcp_source_dependencies(
                        runtime_services
                    )
                elif snapshot.server_id == TMDB_MCP_SERVER_ID:
                    server_payload["source_dependencies"] = _tmdb_mcp_source_dependencies(
                        runtime_services
                    )
                servers.append(server_payload)
            payload["servers"] = servers
        if mcp_runtime is not None:
            from otakuneko_backend.mcp.api import server_view_payload

            views = await mcp_runtime.registration.list_servers(owner_id=context.principal_id)
            payload["registered_servers"] = [server_view_payload(view) for view in views]
        return _json_response(payload)

    async def mcp_server_resource(request: Request) -> Response:
        """Read one page-extension resource the MCP server itself declared."""

        _context(request, runtime_services)
        if mcp_catalog is None:
            return _json_response({"error": {"code": "catalog_unavailable"}}, status_code=503)
        server_id = request.path_params.get("server_id", "")
        uri = request.query_params.get("uri", "").strip()
        if not uri:
            return _json_response({"error": {"code": "invalid_request"}}, status_code=400)
        try:
            resource = await mcp_catalog.read_declared_resource(server_id, uri)
        except Exception as error:  # noqa: BLE001 - bounded error mapping at the HTTP edge
            code = str(getattr(error, "code", "upstream_unavailable"))
            status = 404 if code in {"unknown_server", "resource_not_declared"} else 502
            return _json_response({"error": {"code": code}}, status_code=status)
        return _json_response({"server_id": server_id, "uri": uri, "resource": resource})

    async def mcp_agent_enabled_update(request: Request) -> Response:
        _require_same_origin(request, runtime_config)
        server_id = request.path_params.get("server_id", "")
        if server_id not in _FIRST_PARTY_MCP_IDS:
            raise ServiceError("not_found")
        data = await _payload(request)
        _only_keys(data, {"enabled"})
        enabled = data.get("enabled")
        if type(enabled) is not bool:
            raise ServiceError("invalid_arguments")
        context = _context(request, runtime_services)
        result = await runtime_services.settings.set_agent_mcp_service_enabled(
            context,
            server_id,
            enabled,
            request_key=_request_key(request),
        )
        return _json_response({"server_id": server_id, "agent_enabled": result})

    async def dataset_context(request: Request) -> ServiceRequestContext:
        return _dataset_context(request, runtime_services)

    mcp_routes: list[Route] = []
    if mcp_runtime is not None:
        from otakuneko_backend.mcp.api import McpHttpDeps, create_mcp_routes

        def mcp_owner_context(request: Request) -> ServiceRequestContext:
            context = _context(request, runtime_services)
            if _can_manage_data_sources(context, runtime_services):
                return context
            raise ServiceError("permission_denied")

        mcp_deps = McpHttpDeps(
            owner_context=mcp_owner_context,
            request_context=lambda request: _context(request, runtime_services),
            require_write=lambda request: _require_same_origin(request, runtime_config),
            read_payload=_payload,
            json_response=_json_response,
            no_content_response=lambda: Response(
                status_code=204, headers={"Cache-Control": "no-store"}
            ),
        )
        mcp_routes = create_mcp_routes(
            deps=mcp_deps,
            service=mcp_runtime.registration,
            oauth=mcp_runtime.oauth,
            public_origin=mcp_runtime.public_origin,
        )

    routes = [
        Route(
            "/healthz",
            lambda _request: _json_response(
                {"status": "ok", "instance_id": instance_id},
                headers={"Cache-Control": "no-store"},
            ),
            methods=["GET"],
        ),
        Route("/readyz", ready, methods=["GET"]),
        Route("/api/v2/auth/bootstrap", auth_bootstrap, methods=["GET"]),
        Route("/api/v2/auth/legal", auth_legal, methods=["GET"]),
        Route("/api/v2/auth/setup", local_setup, methods=["POST"]),
        Route("/api/v2/auth/sessions/local", local_session, methods=["POST"]),
        Route("/api/v2/auth/register", password_register, methods=["POST"]),
        Route("/api/v2/auth/login", password_login, methods=["POST"]),
        Route("/api/v2/auth/password/change", password_change, methods=["POST"]),
        Route("/api/v2/auth/password/recover", password_recover, methods=["POST"]),
        Route("/api/v2/auth/sessions", password_logout_all, methods=["DELETE"]),
        Route("/api/v2/trial/status", managed_trial_status, methods=["GET"]),
        Route("/api/v2/trial/redeem", managed_trial_redeem, methods=["POST"]),
        Route("/api/v2/account/lifecycle-summary", account_lifecycle_summary, methods=["GET"]),
        Route("/api/v2/account/confirm-action", account_confirm_action, methods=["POST"]),
        Route("/api/v2/account/clear-data", account_clear_data, methods=["POST"]),
        Route("/api/v2/account", account_delete, methods=["DELETE"]),
        Route("/api/v2/auth/sessions", external_session, methods=["POST"]),
        Route("/api/v2/auth/session", logout, methods=["DELETE"]),
        Route("/api/v2/auth/bangumi/start", oauth_start, methods=["POST"]),
        Route("/api/v2/auth/bangumi/callback", oauth_callback, methods=["GET"]),
        Route("/api/v2/me", me, methods=["GET"]),
        Route("/api/v2/catalog/local-search", catalog_local_search, methods=["GET"]),
        Route("/api/v2/catalog/lookup-sources", catalog_lookup_sources, methods=["GET"]),
        Route(
            "/api/v2/catalog/lookup-sources/{source_id:str}/search",
            catalog_lookup_source_search,
            methods=["GET"],
        ),
        Route("/api/v2/bangumi/sources", bangumi_sources, methods=["GET"]),
        Route("/api/v2/bangumi/search", bangumi_search, methods=["GET"]),
        Route(
            "/api/v2/bangumi/subjects/{external_id:str}",
            bangumi_subject_detail,
            methods=["GET"],
        ),
        Route("/api/v2/tmdb/credential", personal_tmdb, methods=["GET", "PUT", "DELETE"]),
        Route("/api/v2/tmdb/search", tmdb_search, methods=["GET"]),
        Route(
            "/api/v2/tmdb/discover",
            tmdb_discover,
            methods=["GET"],
        ),
        Route(
            "/api/v2/tmdb/works/{media_type:str}/{external_id:str}",
            tmdb_work,
            methods=["GET"],
        ),
        Route(
            "/api/v2/tmdb/tv/{external_id:str}/seasons/{season_number:int}",
            tmdb_season,
            methods=["GET"],
        ),
        Route(
            "/api/v2/tmdb/tv/{external_id:str}/seasons/{season_number:int}/episodes/{episode_number:int}",
            tmdb_episode,
            methods=["GET"],
        ),
        Route(
            "/api/v2/catalog/external-refs/materialize",
            catalog_materialize_external_ref,
            methods=["POST"],
        ),
        Route("/api/v2/catalog/media/{media_id:str}", catalog_media, methods=["GET"]),
        Route(
            "/api/v2/catalog/media/{media_id:str}/broadcasts", catalog_broadcasts, methods=["GET"]
        ),
        Route(
            "/api/v2/catalog/covers/backfill",
            catalog_covers_backfill,
            methods=["POST"],
        ),
        Route("/api/v2/library/media", create_local_media, methods=["POST"]),
        Route("/api/v2/library/items", library_list, methods=["GET"]),
        Route("/api/v2/library/stats", library_stats, methods=["GET"]),
        Route("/api/v2/library/items", library_add, methods=["POST"]),
        Route("/api/v2/library/lookup", library_lookup, methods=["POST"]),
        Route("/api/v2/library/items/{item_id:str}", library_update, methods=["PATCH"]),
        Route("/api/v2/library/items/{item_id:str}", library_remove, methods=["DELETE"]),
        Route("/api/v2/library/collect", library_collect, methods=["POST"]),
        Route("/api/v2/library/history", library_history, methods=["GET"]),
        Route("/api/v2/mcp/servers", mcp_servers, methods=["GET"]),
        Route(
            "/api/v2/mcp/servers/{server_id:str}/resources",
            mcp_server_resource,
            methods=["GET"],
        ),
        Route(
            "/api/v2/mcp/servers/{server_id:str}/agent",
            mcp_agent_enabled_update,
            methods=["PATCH"],
        ),
        Route("/api/v2/progress/{media_id:str}", progress_get, methods=["GET"]),
        Route("/api/v2/progress/{media_id:str}", progress_set, methods=["PUT"]),
        Route(
            "/api/v2/progress/{media_id:str}/units/{unit_kind:str}",
            progress_units,
            methods=["POST"],
        ),
        Route(
            "/api/v2/progress/{media_id:str}/records/{progress_id:str}",
            progress_delete,
            methods=["DELETE"],
        ),
        Route("/api/v2/plans", plans_list, methods=["GET"]),
        Route("/api/v2/plans", plans_create, methods=["POST"]),
        Route("/api/v2/plans/{plan_id:str}", plans_get, methods=["GET"]),
        Route("/api/v2/plans/{plan_id:str}", plans_update, methods=["PATCH"]),
        Route("/api/v2/plans/{plan_id:str}", plans_delete, methods=["DELETE"]),
        Route("/api/v2/calendar/entries", calendar_list, methods=["GET"]),
        Route("/api/v2/calendar/entries", calendar_create, methods=["POST"]),
        Route("/api/v2/calendar/entries/{entry_id:str}", calendar_update, methods=["PATCH"]),
        Route(
            "/api/v2/calendar/entries/{entry_id:str}/{action:str}",
            calendar_decision,
            methods=["POST"],
        ),
        Route("/api/v2/activities", activity_create, methods=["POST"]),
        Route("/api/v2/media/{media_id:str}/activities", activity_list, methods=["GET"]),
        Route("/api/v2/settings", settings_get, methods=["GET"]),
        Route("/api/v2/settings", settings_update, methods=["PATCH"]),
        Route("/api/v2/settings/grants", settings_grants_issue, methods=["POST"]),
        Route("/api/v2/settings/grants/active", settings_grants_active, methods=["GET"]),
        Route(
            "/api/v2/settings/grants/{grant_id:str}/revoke",
            settings_grants_revoke,
            methods=["POST"],
        ),
        Route("/api/v2/agent/web-retrieval/config", web_retrieval_config, methods=["GET"]),
        Route(
            "/api/v2/agent/web-retrieval/config",
            web_retrieval_configure,
            methods=["PATCH"],
        ),
        Route("/api/v2/bangumi/account", bangumi_account_get, methods=["GET"]),
        Route("/api/v2/bangumi/account/connect", bangumi_account_connect, methods=["POST"]),
        Route("/api/v2/bangumi/account/disconnect", bangumi_account_disconnect, methods=["POST"]),
        Route("/api/v2/bangumi/account/test", bangumi_account_test, methods=["POST"]),
        Route("/api/v2/account-bindings", bindings_list, methods=["GET"]),
        Route("/api/v2/account-bindings", binding_create, methods=["POST"]),
        Route("/api/v2/account-bindings/{binding_id:str}/revoke", binding_revoke, methods=["POST"]),
        Route(
            "/api/v2/account-bindings/{binding_id:str}/snapshots", snapshot_create, methods=["POST"]
        ),
        Route(
            "/api/v2/account-bindings/{binding_id:str}/collection-sync/preview",
            collection_sync_preview,
            methods=["POST"],
        ),
        Route(
            "/api/v2/account-bindings/{binding_id:str}/collection-sync/plans",
            collection_sync_plan,
            methods=["POST"],
        ),
        Route(
            "/api/v2/collection-sync/plans/{preview_id:str}",
            collection_sync_plan_get,
            methods=["GET"],
        ),
        Route(
            "/api/v2/collection-sync/plans/{preview_id:str}/apply",
            collection_sync_apply,
            methods=["POST"],
        ),
        Route(
            "/api/v2/collection-sync/plans/{preview_id:str}/result",
            collection_sync_result,
            methods=["GET"],
        ),
        Route("/api/v2/snapshots/{snapshot_id:str}", snapshot_get, methods=["GET"]),
        Route("/api/v2/merge-previews", merge_preview, methods=["POST"]),
        Route("/api/v2/merge-previews/{preview_id:str}", merge_preview_get, methods=["GET"]),
        Route(
            "/api/v2/merge-previews/{preview_id:str}/selections", merge_selection, methods=["PUT"]
        ),
        Route(
            "/api/v2/merge-previews/{preview_id:str}/confirmations",
            merge_confirmation,
            methods=["POST"],
        ),
        Route("/api/v2/merge-previews/{preview_id:str}/commit", merge_commit, methods=["POST"]),
        Route("/api/v2/operations/by-key/{request_key:str}", operation_by_key, methods=["GET"]),
        Route("/api/v2/operations/{operation_id:str}", operation_get, methods=["GET"]),
        Route(
            "/api/v2/personal/learning-settings",
            personal_learning_settings_get,
            methods=["GET"],
        ),
        Route(
            "/api/v2/personal/learning-settings",
            personal_learning_settings_update,
            methods=["PATCH"],
        ),
        Route("/api/v2/personal/memories", personal_memories_list, methods=["GET"]),
        Route(
            "/api/v2/personal/learning-memories",
            personal_learning_memories_list,
            methods=["GET"],
        ),
        Route("/api/v2/personal/memories", personal_memory_create, methods=["POST"]),
        Route(
            "/api/v2/personal/memories/{memory_id:str}",
            personal_memory_update,
            methods=["PATCH"],
        ),
        Route(
            "/api/v2/personal/memories/{memory_id:str}",
            personal_memory_forget,
            methods=["DELETE"],
        ),
        Route(
            "/api/v2/personal/analysis-tasks",
            personal_analysis_tasks_list,
            methods=["GET"],
        ),
        Route(
            "/api/v2/personal/analysis-tasks/{task_id:str}",
            personal_analysis_task_get,
            methods=["GET"],
        ),
        Route(
            "/api/v2/personal/forget-constraints",
            personal_forget_constraints_list,
            methods=["GET"],
        ),
        Route(
            "/api/v2/personal/forget-constraints",
            personal_forget_constraints_create,
            methods=["POST"],
        ),
        Route("/api/v2/personal/goals", personal_goals_list, methods=["GET"]),
        Route("/api/v2/personal/goals", personal_goal_create, methods=["POST"]),
        Route("/api/v2/personal/goals/{goal_id:str}", personal_goal_get, methods=["GET"]),
        Route("/api/v2/personal/goals/{goal_id:str}", personal_goal_update, methods=["PATCH"]),
        Route(
            "/api/v2/personal/goals/{goal_id:str}/archive",
            personal_goal_archive,
            methods=["POST"],
        ),
        Route("/api/v2/personal/schedules", personal_schedules_list, methods=["GET"]),
        Route("/api/v2/personal/schedules", personal_schedule_create, methods=["POST"]),
        Route(
            "/api/v2/personal/schedules/upcoming",
            personal_schedules_upcoming,
            methods=["GET"],
        ),
        Route(
            "/api/v2/personal/schedules/{schedule_id:str}",
            personal_schedule_get,
            methods=["GET"],
        ),
        Route(
            "/api/v2/personal/schedules/{schedule_id:str}",
            personal_schedule_update,
            methods=["PATCH"],
        ),
        Route(
            "/api/v2/personal/schedules/{schedule_id:str}/cancel",
            personal_schedule_cancel,
            methods=["POST"],
        ),
        Route(
            "/api/v2/personal/schedules/{schedule_id:str}/sync",
            personal_schedule_sync,
            methods=["POST"],
        ),
    ]
    features = FeatureRegistry()
    access_policy = FeatureAccessPolicy()
    if enable_data_sources:
        # The data-source module owns its HTTP surface: mounting those routes and
        # advertising the feature are the same assembly decision.  Provider state
        # (login, credentials, downloaded data) never affects this registration.
        routes.extend(
            create_dataset_routes(
                context_factory=dataset_context,
                datasets=runtime_services.archive_datasets,
                jobs=runtime_services.business_jobs,
            )
        )
        routes.extend(
            create_provider_routes(
                context_factory=dataset_context,
                manager=runtime_services.provider_manager,
                bindings=_authorized_providers,
                authorize=_authorize_provider,
            )
        )
        features.register(FeatureDescriptor(id=DATA_SOURCES_FEATURE_ID))
        access_policy.register(
            DATA_SOURCES_FEATURE_ID,
            lambda context: _data_sources_access(context, runtime_services),
        )

    def _deployment_capabilities() -> dict[str, object]:
        trial_service = runtime_services.trial
        trial_available = bool(
            runtime_config.deployment_mode == "server_multi_user"
            and runtime_config.trial_enabled
            and trial_service is not None
        )
        trial_paused = False
        if trial_available and trial_service is not None:
            try:
                trial_paused = bool(trial_service.is_paused())
            except Exception:
                trial_paused = True
        return {
            "deployment_mode": runtime_config.deployment_mode,
            "personal_tmdb": runtime_config.deployment_mode == "server_multi_user"
            and runtime_config.tmdb_read_allowed
            and runtime_services.source_credentials is not None,
            "personal_bangumi": runtime_config.deployment_mode == "server_multi_user"
            and runtime_config.bangumi_enabled
            and runtime_services.account_sync.credentials is not None,
            "trial_model": {
                "available": trial_available,
                "paused": trial_paused,
            },
            "bangumi_sync": {"available": bool(runtime_config.bangumi_enabled)},
            "personal_background_learning": {
                "available": bool(runtime_config.personal_background_learning_enabled)
            },
            "mcp_dynamic_registration": {
                "available": bool(runtime_config.mcp_dynamic_registration_enabled)
            },
            "web_retrieval": {
                "available": runtime_config.web_retrieval_allowed,
                "billing_mode": "user_self_billed",
            },
            "conversation_retention_days": int(runtime_config.conversation_retention_days),
        }

    routes.extend(
        create_feature_routes(
            features,
            access_policy=access_policy,
            context_factory=lambda request: _optional_context(request, runtime_services),
            deployment_capabilities=_deployment_capabilities,
        )
    )
    internal_routes, internal_http_client = _build_internal_routes(runtime_config, runtime_services)
    routes.extend(internal_routes)
    routes.extend(mcp_routes)
    routes.extend(
        create_attachment_routes(
            context_factory=lambda request: _context(request, runtime_services),
            attachments=runtime_services.attachments,
        )
    )
    if agent_route_factory is not None:
        if web_retrieval_agent_dependencies is None:
            raise RuntimeError(
                "Browser Agent support requires web retrieval agent dependencies; "
                "compose the full Harness entry adapter"
            )
        from otakuneko_backend.rich_content_v3_provenance import (
            make_schedule_provenance_projector,
        )
        from otakuneko_backend.settings_tool_bridge import make_settings_actions_projector

        routes.extend(
            agent_route_factory(
                sessions=selected_agent_sessions,
                identity=agent_identity,
                identity_revalidator=agent_identity_revalidator,
                payload_reader=agent_payload,
                cursor_key=cursor_signing_key,
                writes_enabled=agent_writes,
                credential_channel=agent_credential_channel,
                model_endpoints=runtime_config.agent_model_endpoints,
                model_probe=agent_model_probe,
                model_tool_probe=agent_model_tool_probe,
                trial_model_probe=agent_trial_model_probe,
                background_model_authorizations=background_model_authorizations,
                attachment_references_enabled=runtime_services.attachments is not None,
                debug_capture_enabled=agent_debug_capture_enabled,
                genui_enabled=runtime_config.genui_enabled,
                genui_v3_enabled=runtime_config.genui_v3_enabled,
                trial_service=runtime_services.trial,
                run_guard=run_guard,
                trial_disconnect_watcher=trial_disconnect_watcher,
                unavailable_code=agent_unavailable_code,
                web_retrieval_authorizer=make_web_retrieval_authorizer(
                    runtime_config, runtime_services.web_retrieval_deployments
                ),
                web_citation_projector=web_retrieval_agent_dependencies.citation_projector_factory(
                    lambda: None if agent_composition is None else agent_composition.journal
                ),
                settings_actions_projector=make_settings_actions_projector(
                    lambda: (
                        agent_composition.journal
                        if agent_composition is not None
                        else getattr(agent_sessions, "_journal", None)
                    )
                ),
                schedule_provenance_projector=make_schedule_provenance_projector(
                    lambda: (
                        agent_composition.journal
                        if agent_composition is not None
                        else getattr(agent_sessions, "_journal", None)
                    )
                ),
            )
        )
        routes.extend(
            _create_task_run_approval_routes(
                sessions=task_sessions,
                services=runtime_services,
                payload_reader=agent_payload,
            )
        )
    if inspector_route_factory is not None:
        routes.extend(
            inspector_route_factory(
                inspector=browser_agent_inspector,
                identity=agent_identity,
                unavailable_code=agent_unavailable_code,
            )
        )
    if assist_route_factory is not None:
        from otakuneko_backend.assist_purposes import ASSIST_PURPOSES

        routes.extend(
            assist_route_factory(
                identity=agent_identity,
                payload_reader=agent_payload,
                writes_enabled=agent_writes,
                credential_channel=agent_credential_channel,
                model_endpoints=runtime_config.agent_model_endpoints,
                services=current_assist_services,
                purposes=ASSIST_PURPOSES,
                sources=assist_sources,
                unavailable_code=agent_unavailable_code,
                trial_service=runtime_services.trial,
            )
        )

    @asynccontextmanager
    async def lifespan(_app: Starlette) -> AsyncIterator[None]:
        nonlocal agent_composition, agent_inspector
        # Keep the composition local to this lifespan invocation: a Starlette app can enter
        # its lifespan more than once (for example nested test clients), and closing another
        # invocation's SQLite handles from a different thread would fail.
        composition: BrowserAgentComposition | None = None
        assist_store: Any | None = None
        harness_pool: Any | None = None
        assist_authorizations: Any | None = None
        assist_services: Any | None = None
        mcp_refresh_task: asyncio.Task[None] | None = None
        personal_learning_task: asyncio.Task[None] | None = None
        retention_cleanup_task: asyncio.Task[None] | None = None
        try:
            runtime_services.archive_datasets.load_active()
            await runtime_services.archive_datasets.recover()
            if agent_sessions is None and agent_route_factory is not None:
                from otakuneko_backend.browser_agent import build_browser_agent
                from otakuneko_backend.library_sync_reconciliation import (
                    LibrarySyncReconciler,
                )
                from otakuneko_backend.local_write_reconciliation import (
                    LocalWriteReconciler,
                )
                from otakuneko_backend.message_references import (
                    CatalogMediaReferenceResolver,
                    ManagedAttachmentReferenceResolver,
                )

                assist_task_context_factory: Any | None = None
                assist_task_input_reader: Any | None = None
                assist_task_run_scope: Any | None = None
                task_run_scope_factory: Any = background_task_run_scope
                assist_path = (
                    _assist_database_path(runtime_config)
                    if assist_route_factory is not None
                    else None
                )
                use_pg_harness = runtime_config.harness_db_backend == "postgresql"
                harness_dsn = (
                    runtime_config.harness_postgres_dsn or runtime_config.postgres_dsn
                    if use_pg_harness
                    else None
                )
                if use_pg_harness and harness_dsn:
                    from harness_adapters.state.postgres_pool import HarnessPostgresPool

                    harness_pool = HarnessPostgresPool(
                        harness_dsn,
                        min_connections=runtime_config.pg_harness_pool_min,
                        max_connections=runtime_config.pg_harness_pool_max,
                        pool_timeout_seconds=runtime_config.pg_pool_timeout_seconds,
                        statement_timeout_ms=runtime_config.pg_statement_timeout_ms,
                        idle_transaction_timeout_ms=runtime_config.pg_idle_transaction_timeout_ms,
                    )
                if assist_route_factory is not None and (
                    (use_pg_harness and harness_pool is not None) or assist_path is not None
                ):
                    from harness_application.assist import AssistInferenceService
                    from otakuneko_backend.agent_assist_api import AssistServices
                    from otakuneko_backend.assist_tasks import (
                        AssistTaskAuthorizations,
                        AssistTaskContextFactory,
                        AssistTaskInputReader,
                        AssistTaskRunScope,
                        AssistTaskService,
                    )

                    if use_pg_harness and harness_pool is not None:
                        from otakuneko_backend.postgres_assist_store import PostgresAssistStore

                        assist_store = PostgresAssistStore(harness_pool)
                    else:
                        from otakuneko_backend.assist_store import AssistStore

                        assert assist_path is not None
                        assist_store = AssistStore(assist_path)
                    _app.state.assist_store = assist_store
                    assist_authorizations = AssistTaskAuthorizations()
                    assist_task_context_factory = AssistTaskContextFactory(
                        store=assist_store, authorizations=assist_authorizations
                    )
                    assist_task_input_reader = AssistTaskInputReader(
                        store=assist_store, authorizations=assist_authorizations
                    )
                    assist_task_run_scope = AssistTaskRunScope(assist_authorizations)

                    def task_run_scope_factory(context: Any) -> Any:
                        # The task context factory binds run -> task before the scope is
                        # created, so an assist Run resolves its single-use authorization.
                        if (
                            assist_authorizations is not None
                            and assist_authorizations.task_for_run(context.run_id) is not None
                        ):
                            return assist_task_run_scope(context)
                        return background_task_run_scope(context)

                composition = build_browser_agent(
                    runtime_config,
                    model=agent_model,
                    mcp_catalog=mcp_catalog,
                    mcp_tools=None if mcp_runtime is None else mcp_runtime.catalog,
                    mcp_server_enabled=first_party_mcp_enabled,
                    personal_memory_client_factory=build_personal_memory_client,
                    personal_memory_proposal_service_factory=(
                        build_personal_memory_proposal_executor
                    ),
                    task_context_factory=build_personal_task_context_factory(),
                    task_input_reader_factory=build_personal_task_input_reader,
                    task_run_scope_factory=task_run_scope_factory,
                    assist_task_context_factory=assist_task_context_factory,
                    assist_task_input_reader=assist_task_input_reader,
                    assist_task_store=assist_store,
                    personal_memory_type_versions=_personal_type_versions(runtime_services),
                    personal_memory_type_definitions=_personal_type_definitions(runtime_services),
                    library_sync_reconciler=LibrarySyncReconciler(runtime_services.collection_sync),
                    local_write_reconciler=LocalWriteReconciler(runtime_services.repositories),
                    message_reference_resolver=CatalogMediaReferenceResolver(
                        runtime_services.catalog
                    ),
                    message_attachment_resolver=(
                        None
                        if runtime_services.attachments is None
                        else ManagedAttachmentReferenceResolver(runtime_services.attachments)
                    ),
                    debug_capture_enabled=agent_debug_capture_enabled,
                    web_retrieval_deployments=runtime_services.web_retrieval_deployments,
                    settings_grants=runtime_services.settings_grants,
                    trial=runtime_services.trial,
                    harness_pool=harness_pool,
                )
                agent_composition = composition
                _app.state.agent_composition = composition
                _app.state.agent_sessions = None if composition is None else composition.sessions
                if composition is not None and agent_inspector is None:
                    from harness_host.run_inspector import RunInspectorService

                    agent_inspector = RunInspectorService(
                        authorizer=composition.sessions,
                        reader=composition.journal,
                        captures=composition.debug_capture,
                        lifecycle=composition.lifecycle,
                        cursor_key=cursor_signing_key,
                    )
                _app.state.agent_inspector = agent_inspector
                if (
                    assist_store is not None
                    and assist_authorizations is not None
                    and composition is not None
                ):
                    assist_services = AssistServices(
                        inference=AssistInferenceService(
                            model=composition.model, store=assist_store
                        ),
                        tasks=AssistTaskService(
                            store=assist_store,
                            journal=composition.journal,
                            authorizations=assist_authorizations,
                        ),
                        model=composition.model,
                    )
                    assist_state["services"] = assist_services
            if composition is not None:
                await composition.startup()
                if trial_disconnect_watcher is not None:

                    async def _cancel_disconnected_trial(
                        actor: Any, session_id: str, run_id: str
                    ) -> None:
                        from harness_core.contracts.execution import (
                            TERMINAL_RUN_STATUSES,
                            RunStatus,
                        )

                        view = await composition.sessions.get_run_view(actor, session_id, run_id)
                        if (
                            view.state is not None
                            and view.state.status not in TERMINAL_RUN_STATUSES
                            and view.state.status
                            not in {RunStatus.WAITING_APPROVAL, RunStatus.WAITING_INPUT}
                        ):
                            await composition.sessions.cancel_run(
                                actor,
                                run_id,
                                session_id=session_id,
                                command_id=f"trial-disconnect-{run_id}",
                                expected_state_version=view.state.state_version,
                            )
                            run_guard.release_run(run_id)

                    trial_disconnect_watcher.bind_cancel(_cancel_disconnected_trial)
                if runtime_config.conversation_retention_days > 0:
                    from otakuneko_backend.retention_cleanup import SessionRetentionCleaner

                    cleaner = SessionRetentionCleaner(
                        retention_days=runtime_config.conversation_retention_days,
                        sessions=composition.sessions,
                        transcript=composition.transcript,
                        journal=composition.journal,
                        catalog_store=getattr(composition, "catalog_store", None),
                        assist_store=assist_store,
                        business_database=runtime_services.repositories.database,
                        attachments=runtime_services.attachments,
                    )

                    async def _retention_loop() -> None:
                        while True:
                            with suppress(Exception):
                                await cleaner.run_once()
                            await asyncio.sleep(3600.0)

                    retention_cleanup_task = asyncio.create_task(
                        _retention_loop(), name="cloud-session-retention-cleaner"
                    )
                if (
                    runtime_config.personal_background_learning_enabled
                    and composition.background_runtime_available
                ):
                    personal_learning_task = asyncio.create_task(
                        _serve_personal_incremental(
                            composition=composition,
                            services=runtime_services,
                            background_model_authorizations=background_model_authorizations,
                        ),
                        name="personal-incremental-coordinator",
                    )
                    personal_learning_task.add_done_callback(_log_personal_learning_task_exit)
            if assist_store is not None:
                # A restart cannot resume an in-flight single inference: record it as
                # interrupted instead of leaving a forever-dispatching row.
                await assist_store.mark_unfinished_interrupted(
                    now=utc_now().isoformat().replace("+00:00", "Z")
                )
            if mcp_runtime is not None:
                await mcp_runtime.sync_watchers()
                mcp_refresh_task = asyncio.create_task(_mcp_refresh_loop(mcp_runtime))
            yield
        finally:
            assist_state.pop("services", None)
            assist_services = None
            if retention_cleanup_task is not None:
                retention_cleanup_task.cancel()
                with suppress(asyncio.CancelledError):
                    await retention_cleanup_task
            if trial_disconnect_watcher is not None:
                await trial_disconnect_watcher.aclose()
            if personal_learning_task is not None:
                personal_learning_task.cancel()
                with suppress(asyncio.CancelledError):
                    await personal_learning_task
            if mcp_refresh_task is not None:
                mcp_refresh_task.cancel()
                with suppress(asyncio.CancelledError):
                    await mcp_refresh_task
            if mcp_runtime is not None:
                await mcp_runtime.notifications.aclose()
            if internal_http_client is not None:
                await internal_http_client.aclose()
            if provider_http_client is not None:
                await provider_http_client.aclose()
            await runtime_services.archive_datasets.aclose()
            if composition is not None:
                await composition.aclose()
            if assist_store is not None:
                assist_store.close()
            if harness_pool is not None:
                harness_pool.close()
            close_database = getattr(runtime_services.repositories.database, "close", None)
            if callable(close_database):
                close_database()

    def build_personal_memory_client(sessions: SessionService) -> Any:
        """Compose Personal reads over the business database and owned Session API."""

        from harness_adapters.memory.personal_client import (
            PersonalMemoryClient,
            SessionPersonalTranscriptClient,
        )
        from harness_application.identity import AuthenticatedIdentity
        from otakuneko_backend.personal_context import (
            RuntimePersonalAccessAuthority,
            personal_context_from_execution,
        )
        from otakuneko_backend.personal_memory_tools import BlockingBrowserPersonalSourceAuthority
        from otakuneko_personal.retrieval import PersonalRetrievalService

        def identity_from_personal_context(context: Any) -> AuthenticatedIdentity:
            return AuthenticatedIdentity(
                principal_id=context.actor_ref,
                principal_kind="user",
                authorization_subject_ref=context.subject_ref,
                delegation_ref=context.delegation_ref,
                tenant_id=context.tenant_id,
                roles=frozenset({"user"}),
                scopes=context.scopes,
                capability_allowlist=frozenset(),
                policy_version="backend-personal-memory-read-v1",
            )

        transcript = SessionPersonalTranscriptClient(sessions, identity_from_personal_context)
        retrieval = PersonalRetrievalService(
            runtime_services.personal_search,
            runtime_services.personal_search,
            transcript,
            access_authority=RuntimePersonalAccessAuthority(runtime_services.repositories),
            source_authority=BlockingBrowserPersonalSourceAuthority(transcript),
        )
        return PersonalMemoryClient(retrieval, personal_context_from_execution)

    def build_personal_memory_proposal_executor(sessions: SessionService, task_queries: Any) -> Any:
        """Compose the model proposal tool with current settings and Session evidence."""

        from harness_adapters.memory.personal_client import SessionPersonalTranscriptClient
        from harness_adapters.personal_memory import PersonalMemoryProposalAdapter
        from harness_application.identity import AuthenticatedIdentity
        from harness_core.contracts.execution import ExecutionContext
        from otakuneko_backend.personal_context import (
            RuntimePersonalAccessAuthority,
            personal_builtin_type_bootstrap_context,
            personal_context_from_execution,
        )
        from otakuneko_backend.personal_memory_tools import (
            BlockingBrowserPersonalSourceAuthority,
            BrowserPersonalProposalAuthority,
            PersonalTaskProposalAuthority,
        )
        from otakuneko_personal.service import PersonalMemoryService
        from otakuneko_personal.tool import PersonalMemoryProposalToolService
        from otakuneko_personal_infrastructure.repository import PersonalRepository

        def identity_from_personal_context(context: Any) -> AuthenticatedIdentity:
            return AuthenticatedIdentity(
                principal_id=context.actor_ref,
                principal_kind="user",
                authorization_subject_ref=context.subject_ref,
                delegation_ref=context.delegation_ref,
                tenant_id=context.tenant_id,
                roles=frozenset({"user"}),
                scopes=context.scopes,
                capability_allowlist=frozenset(),
                policy_version="backend-personal-memory-write-v1",
            )

        repository = PersonalRepository(runtime_services.personal_learning.database)
        transcript = SessionPersonalTranscriptClient(sessions, identity_from_personal_context)
        memory_service = PersonalMemoryService(
            repository,
            source_authority=BlockingBrowserPersonalSourceAuthority(transcript),
        )
        memory_service.register_builtin_types(personal_builtin_type_bootstrap_context())

        class ExecutionPersonalContextAuthority:
            def trusted_personal_context(self, execution_context: object) -> Any:
                if not isinstance(execution_context, ExecutionContext):
                    raise PersonalAccessDenied("Personal writes require a trusted Run")
                return personal_context_from_execution(execution_context)

        proposal_authority = BrowserPersonalProposalAuthority(
            repository,
            runtime_services.personal_learning_settings,
            transcript,
            RuntimePersonalAccessAuthority(runtime_services.repositories),
        )

        task_proposal_authority = PersonalTaskProposalAuthority(
            repository,
            runtime_services.personal_learning,
            task_queries,
            RuntimePersonalAccessAuthority(runtime_services.repositories),
        )

        class CurrentRunProposalAuthority:
            async def authorize_proposal(
                self, execution_context: object, context: Any, proposal: Any
            ) -> Any:
                if (
                    isinstance(execution_context, ExecutionContext)
                    and execution_context.run_kind == "task"
                ):
                    return await task_proposal_authority.authorize_proposal(
                        execution_context, context, proposal
                    )
                return await proposal_authority.authorize_proposal(
                    execution_context, context, proposal
                )

        service = PersonalMemoryProposalToolService(
            memory_service,
            ExecutionPersonalContextAuthority(),
            proposal_authority=CurrentRunProposalAuthority(),
        )
        return PersonalMemoryProposalAdapter(
            service, type_versions=dict(repository.list_type_versions())
        )

    def build_personal_task_input_reader(sessions: SessionService) -> Any:
        """Read only the frozen task evidence through the authenticated Session API."""

        from harness_adapters.memory.personal_client import (
            SessionPersonalTranscriptClient,
        )
        from harness_adapters.personal_task_query import (
            CompositePersonalTaskTranscriptReader,
            PersonalTaskInputReader,
        )
        from harness_application.identity import AuthenticatedIdentity
        from otakuneko_backend.personal_task_input import (
            AccountSnapshotContentReader,
            AccountSnapshotTaskReader,
        )
        from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
        from otakuneko_personal.account_snapshot_evidence import (
            ACCOUNT_SNAPSHOT_OWNER_SERVICE,
        )

        def identity_from_personal_context(context: Any) -> AuthenticatedIdentity:
            return AuthenticatedIdentity(
                principal_id=context.actor_ref,
                principal_kind="user",
                authorization_subject_ref=context.subject_ref,
                delegation_ref=context.delegation_ref,
                tenant_id=context.tenant_id,
                roles=frozenset({"user"}),
                scopes=context.scopes,
                capability_allowlist=frozenset(),
                policy_version="backend-personal-task-input-v1",
            )

        transcript = CompositePersonalTaskTranscriptReader(
            {
                "session": SessionPersonalTranscriptClient(
                    sessions, identity_from_personal_context
                ),
                ACCOUNT_SNAPSHOT_OWNER_SERVICE: AccountSnapshotTaskReader(
                    AccountSnapshotContentReader(AccountSyncStore(runtime_services.repositories))
                ),
            }
        )
        return PersonalTaskInputReader(
            learning=runtime_services.personal_learning,
            transcript=transcript,
        )

    def build_personal_task_context_factory() -> Any:
        """Bind Task Query authority to a live user and current Personal authorization."""

        from dataclasses import replace as dataclass_replace

        from harness_adapters.personal_task_query import (
            PERSONAL_ANALYSIS_PROFILE_ID,
            PERSONAL_ANALYSIS_PROFILE_VERSION,
            PERSONAL_DREAMING_PROFILE_ID,
            PERSONAL_DREAMING_PROFILE_VERSION,
            PERSONAL_LANE_SCOPES,
            PERSONAL_TASK_PRODUCER_ID,
            task_run_scopes,
        )
        from harness_core.contracts.execution import ExecutionContext
        from otakuneko_backend.personal_context import personal_context
        from otakuneko_personal.coordinator import AnalysisTaskCoordinator

        class _TaskStartOnlySubmitter:
            async def submit(self, context: Any, dispatch: Any) -> Any:
                raise AssertionError("task-start authorization must not submit another query")

        async def create_context(authority: Any, start: Any, run_id: str) -> Any:
            profile_versions = {
                PERSONAL_ANALYSIS_PROFILE_ID: PERSONAL_ANALYSIS_PROFILE_VERSION,
                PERSONAL_DREAMING_PROFILE_ID: PERSONAL_DREAMING_PROFILE_VERSION,
            }
            if (
                authority.producer_id != PERSONAL_TASK_PRODUCER_ID
                or authority.principal_kind != "user"
                or profile_versions.get(start.profile_id) != start.profile_version
                or start.input_ref.get("kind") != "personal_analysis_task"
            ):
                return None
            task_id = start.input_ref.get("ref")
            if not isinstance(task_id, str):
                return None
            try:
                subject_ref = authority.authorization_subject_ref or authority.principal_id
                if background_model_authorizations is None:
                    return None
                model_grant = background_model_authorizations.get(authority.tenant_id, subject_ref)
                if model_grant is not None and start.reasoning != model_grant[2]:
                    return None
                current = runtime_services.identity.context_for_internal_principal(
                    authority.principal_id,
                    authority.tenant_id,
                    delegation_ref=authority.delegation_ref,
                )
                trusted = personal_context(current, request_id=run_id)
                task = runtime_services.personal_learning.get_task(
                    current.tenant_id,
                    current.authorization_subject_ref or current.principal_id,
                    task_id,
                )
                if (
                    task is None
                    or authority.authorization_version != str(task.authorization_version)
                    or task.workflow_profile_ref != start.profile_id
                    or task.workflow_profile_version != 1
                ):
                    return None
                trusted = dataclass_replace(
                    trusted,
                    authorization_ref=task.authorization_ref,
                    authorization_version=task.authorization_version,
                )
                task_scopes = task_run_scopes(task)
                expected_lane = (
                    "personal.learning.dreaming"
                    if start.profile_id == PERSONAL_DREAMING_PROFILE_ID
                    else "personal.learning.incremental"
                )
                if task_scopes is None or expected_lane not in task_scopes:
                    return None
                trusted = dataclass_replace(
                    trusted,
                    scopes=frozenset(trusted.scopes.union(task_scopes)),
                )
                coordinator = AnalysisTaskCoordinator(
                    runtime_services.personal_learning,
                    submitter=_TaskStartOnlySubmitter(),
                )
                if (
                    coordinator.authorize_run_start(
                        trusted,
                        task_id,
                        query_id=start.query_id,
                    )
                    is None
                ):
                    return None
            except (ServiceError, PersonalAccessDenied, InvalidPersonalPayload):
                return None
            return ExecutionContext(
                principal_id=current.principal_id,
                principal_kind="user",
                tenant_id=current.tenant_id,
                roles=frozenset({"user"}),
                scopes=frozenset(
                    current.scopes.difference(PERSONAL_LANE_SCOPES).union(task_scopes)
                ),
                run_id=run_id,
                trace_id=run_id,
                session_id=None,
                capability_allowlist=frozenset({"personal.memory.propose"}),
                policy_version=f"{start.profile_id}-task-v1",
                run_kind="task",
                task_query_id=start.query_id,
                profile_id=start.profile_id,
                profile_version=start.profile_version,
                authorization_subject_ref=(
                    current.authorization_subject_ref or current.principal_id
                ),
                delegation_ref=current.delegation_ref,
                deadline=start.deadline,
            )

        return create_context

    def background_task_run_scope(context: Any) -> Any:
        """Bind the explicitly authorized BYOK model for one Task Run."""
        from harness_adapters.model.credentials import use_model_credential
        from harness_adapters.model.targets import use_model_target
        from harness_core.contracts.execution import ExecutionContext

        if not isinstance(context, ExecutionContext) or context.run_kind != "task":
            return None
        if background_model_authorizations is None:
            return None
        subject_ref = context.authorization_subject_ref or context.principal_id
        grant, grant_generation = background_model_authorizations.snapshot(
            context.tenant_id, subject_ref
        )
        if grant is None:
            return None
        target, credential, _reasoning = grant

        def current_authorized_credential() -> str:
            current, current_generation = background_model_authorizations.snapshot(
                context.tenant_id, subject_ref
            )
            if current != grant or current_generation != grant_generation:
                raise RuntimeError("background model authorization changed during the Run")
            learning_settings = runtime_services.personal_learning.get_settings(
                context.tenant_id, subject_ref
            )
            lane_enabled = learning_settings is not None and (
                learning_settings.dreaming_enabled
                if context.profile_id == "personal.dreaming"
                else learning_settings.incremental_enabled
            )
            if not lane_enabled:
                raise RuntimeError("Personal background learning was disabled during the Run")
            return cast(str, credential)

        @contextmanager
        def bind() -> Any:
            with use_model_target(target), use_model_credential(current_authorized_credential):
                yield

        return bind()

    async def _serve_personal_incremental(
        *,
        composition: BrowserAgentComposition,
        services: BackendServices,
        background_model_authorizations: Any | None,
    ) -> None:
        """Continuously scan bounded owner pages; event progress itself is durable."""
        from dataclasses import replace as dataclass_replace

        from harness_adapters.personal_task_query import PersonalTaskQuerySubmitter
        from harness_core.runtime.task_query import TaskQueryAdmission
        from otakuneko_backend.personal_learning_runtime import (
            PersonalIncrementalCoordinator,
            task_run_outcome_bridge,
        )
        from otakuneko_personal.account_snapshot_evidence import account_snapshot_scope
        from otakuneko_personal.coordinator import AnalysisTaskCoordinator
        from otakuneko_personal.ingestion import HISTORY_SCOPE, EvidenceIngestionService
        from otakuneko_personal.settings import WRITE_SCOPE
        from otakuneko_personal.tasks import AnalysisTaskPlanner
        from otakuneko_personal_infrastructure.source_clients import (
            TranscriptHistoryClient,
            TranscriptOutboxClient,
            TranscriptSourceClient,
        )

        learning = services.personal_learning

        def resolve_reasoning(tenant_id: str, subject_ref: str) -> str | None:
            if background_model_authorizations is None:
                return None
            grant = background_model_authorizations.get(tenant_id, subject_ref)
            return None if grant is None else cast(str, grant[2])

        submitter = PersonalTaskQuerySubmitter(
            TaskQueryAdmission(composition.journal),
            reasoning_resolver=resolve_reasoning,
        )
        task_coordinator = AnalysisTaskCoordinator(learning, submitter)
        planner = AnalysisTaskPlanner(learning, services.personal_learning_settings)
        # @serialized currently erases SQLiteTranscript signatures for mypy.
        transcript_store = cast(Any, composition.transcript)
        transcript_outbox = TranscriptOutboxClient(transcript_store)
        ingestion = EvidenceIngestionService(
            PersonalRepository(learning.database),
            TranscriptSourceClient(transcript_store, access_scope="session:read"),
        )
        outcome_bridge = task_run_outcome_bridge(
            queue=composition.journal,
            journal=composition.journal,
            outcomes=services.personal_task_outcomes,
            learning=learning,
        )
        incremental = PersonalIncrementalCoordinator(
            learning=learning,
            ingestion=ingestion,
            outbox=transcript_outbox,
            task_coordinator=task_coordinator,
            task_planner=planner,
            outcome_bridge=outcome_bridge,
            history=TranscriptHistoryClient(transcript_store),
            snapshot_client=services.account_snapshots,
        )
        lane_scopes = frozenset({"personal.learning.incremental", "personal.learning.dreaming"})
        after: tuple[str, str] | None = None
        while True:
            subjects = learning.list_enabled_subjects(after=after, limit=50)
            if not subjects:
                after = None
                await asyncio.sleep(1.0)
                continue
            after = subjects[-1]
            for tenant_id, subject_ref in subjects:
                try:
                    if (
                        background_model_authorizations is None
                        or not background_model_authorizations.is_authorized(tenant_id, subject_ref)
                    ):
                        continue
                    authenticated = services.identity.context_for_internal_principal(
                        subject_ref,
                        tenant_id,
                        auth_method="personal_incremental_worker",
                    )
                    settings = learning.get_settings(tenant_id, subject_ref)
                    if settings is None or not (
                        settings.incremental_enabled
                        or settings.dreaming_enabled
                        or settings.external_sources_enabled
                    ):
                        continue
                    trusted = personal_context(authenticated)
                    scopes = set(trusted.scopes) - lane_scopes
                    if settings.incremental_enabled:
                        scopes.add("personal.learning.incremental")
                    if settings.dreaming_enabled:
                        scopes.add("personal.learning.dreaming")
                    if settings.historical_lookback_enabled:
                        scopes.add(HISTORY_SCOPE)
                    if settings.external_sources_enabled:
                        scopes.add(account_snapshot_scope(services.account_snapshots.provider))
                    scopes.add("session:read")
                    trusted = dataclass_replace(
                        trusted,
                        authorization_ref=f"personal-background:{tenant_id}:{subject_ref}",
                        scopes=frozenset(scopes),
                    )
                    if WRITE_SCOPE not in trusted.scopes:
                        continue
                    await incremental.process_subject(trusted)
                except (ServiceError, PersonalAccessDenied, InvalidPersonalPayload) as error:
                    # A denied background scan repeats every cycle, so surface it loudly
                    # instead of hiding an ingestion stall behind an INFO-level message.
                    _logger.warning(
                        "Personal background scan denied for subject %s: %s",
                        subject_ref,
                        error,
                    )
                except asyncio.CancelledError:
                    raise
                except Exception:
                    _logger.exception(
                        "Personal Incremental scan failed for subject %s", subject_ref
                    )
            await asyncio.sleep(0.5)

    app = Starlette(
        debug=False,
        routes=routes,
        lifespan=lifespan,
        middleware=[
            Middleware(_SafeErrorMiddleware),
            Middleware(_DrainAdmissionMiddleware, drain_gate=runtime_drain_gate),
            Middleware(
                _TrustedHostMiddleware,
                configured_host=runtime_config.http_host,
                public_origin=runtime_config.public_origin,
            ),
            Middleware(
                _TrustedFrontendMiddleware,
                proxy_secret=runtime_config.frontend_proxy_secret,
            ),
        ],
        exception_handlers={
            ServiceError: _service_error,
            HTTPException: _http_error,
        },
    )
    app.state.backend_config = runtime_config
    app.state.drain_gate = runtime_drain_gate
    app.state.backend_services = runtime_services
    app.state.instance_id = instance_id
    app.state.rate_limiter = rate_limiter
    app.state.account_lifecycle_confirmations = account_lifecycle_confirmations
    app.state.run_guard = run_guard
    app.state.features = features
    app.state.agent_sessions = selected_agent_sessions
    app.state.agent_composition = agent_composition
    app.state.agent_inspector = agent_inspector
    app.state.mcp_runtime = mcp_runtime
    return app


def _create_task_run_approval_routes(
    *,
    sessions: SessionService | None,
    services: BackendServices,
    payload_reader: Callable[[Request], Awaitable[dict[str, Any]]],
) -> list[Route]:
    """Expose the trusted task-Run approval command over authenticated HTTP.

    A task Run has no Session; the durable Task Query record is its identity source.  The
    business host authenticates the caller with the session cookie and a same-origin write
    check, then delegates to the Session service, which revalidates the approval against
    the durable Query authority.  The route is registered only when the harness packages
    are installed, and fails closed (503) when no task-capable Session service is injected.
    """

    from harness_application.sessions.service import SessionAccessDenied
    from harness_core.contracts.approval import ApprovalDecision
    from harness_core.runtime.approval import ApprovalCommandError

    async def task_run_approval(request: Request) -> Response:
        context = _context(request, services)
        if context.principal_kind not in {"user", "system"}:
            raise ServiceError("permission_denied")
        service = sessions
        if service is None:
            return _json_response(
                {"error": {"code": "task_approval_unavailable"}},
                status_code=503,
                headers={"Cache-Control": "no-store"},
            )
        data = await payload_reader(request)
        _only_keys(data, {"schema_version", "command_id", "expected_state_version", "decision"})
        if data.get("schema_version") != "1.0":
            raise ServiceError("invalid_arguments")
        command_id = _required_string(data, "command_id")
        idempotency_key = request.headers.get("idempotency-key", "")
        if not idempotency_key or len(idempotency_key) > 128 or idempotency_key != command_id:
            raise ServiceError("invalid_arguments")
        expected_state_version = _integer(data, "expected_state_version")
        if expected_state_version < 1:
            raise ServiceError("invalid_arguments")
        try:
            decision = ApprovalDecision(_required_string(data, "decision"))
        except ValueError as error:
            raise ServiceError("invalid_arguments") from error
        run_id = request.path_params["run_id"]
        approval_id = request.path_params["approval_id"]
        try:
            receipt = await service.approve_task_run(
                run_id,
                approval_id=approval_id,
                command_id=command_id,
                expected_state_version=expected_state_version,
                decision=decision,
            )
        except SessionAccessDenied as error:
            raise ServiceError("not_found") from error
        except ApprovalCommandError as error:
            raise ServiceError("conflict") from error
        return _json_response(
            {
                "schema_version": "1.0",
                "run_id": receipt.run_id,
                "approval_id": receipt.approval_id,
                "command_id": receipt.command_id,
                "decision": decision.value,
                "status": receipt.status.value,
            },
            headers={"Cache-Control": "no-store"},
        )

    return [
        Route(
            "/api/v2/personal/task-runs/{run_id:str}/approvals/{approval_id:str}",
            task_run_approval,
            methods=["POST"],
        )
    ]


def _query_int(params: Any, name: str, default: int | None = None) -> int:
    value = params.get(name)
    if value is None and default is not None:
        return default
    try:
        return int(value)
    except (TypeError, ValueError) as error:
        raise ServiceError("invalid_arguments") from error


def _query_page(params: Any) -> int:
    try:
        return int(params.get("page", "1"))
    except (TypeError, ValueError):
        raise ServiceError("invalid_page") from None


def _query_bool(value: str | None, default: bool) -> bool:
    if value is None:
        return default
    normalized = value.lower()
    if normalized not in {"true", "false"}:
        raise ServiceError("invalid_arguments")
    return normalized == "true"


def main() -> None:
    import os
    from pathlib import Path

    import uvicorn

    config = BackendConfig.from_env()
    certfile = str(config.http_tls_certfile) if config.http_tls_certfile else None
    keyfile = str(config.http_tls_keyfile) if config.http_tls_keyfile else None
    if os.environ.get("OTAKUNEKO_DEV_RELOAD") == "1":
        from otakuneko_backend.dev_reload import run_dev_reload

        run_dev_reload(
            uvicorn.Config(
                "otakuneko_backend.http_api:create_app",
                host=config.http_host,
                port=config.http_port,
                ssl_certfile=certfile,
                ssl_keyfile=keyfile,
                access_log=False,
                factory=True,
                workers=1,
                timeout_graceful_shutdown=5,
            ),
            Path(__file__).resolve().parents[1],
        )
        return

    if getattr(config, "deployment_mode", "local_single_user") == "server_multi_user":
        drain_seconds = float(os.environ.get("OTAKUNEKO_SHUTDOWN_DRAIN_SECONDS", "20"))
        if drain_seconds < 0:
            raise ValueError("OTAKUNEKO_SHUTDOWN_DRAIN_SECONDS must be non-negative")
        drain_gate = DrainGate()
        app = create_app(config=config, drain_gate=drain_gate)
        server = DrainAwareServer(
            uvicorn.Config(
                app,
                host=config.http_host,
                port=config.http_port,
                ssl_certfile=certfile,
                ssl_keyfile=keyfile,
                access_log=False,
                timeout_graceful_shutdown=int(drain_seconds) + 25,
            ),
            drain_gate=drain_gate,
            drain_seconds=drain_seconds,
        )
        server.run()
        return

    uvicorn.run(
        create_app(config=config),
        host=config.http_host,
        port=config.http_port,
        ssl_certfile=certfile,
        ssl_keyfile=keyfile,
        access_log=False,
    )


if __name__ == "__main__":
    main()
