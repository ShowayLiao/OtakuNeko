"""HTTP surface for independent inference and background tool tasks.

Two explicit entry points, fixed at schema version ``1.0``:

* ``POST /api/v2/agent/infer``  - one server-purposed model inference, no Run.
* ``POST /api/v2/agent/tasks``  - durable Task Query + frozen input; ``202``.
* ``GET  /api/v2/agent/tasks/{task_id}`` - committed Run result projection.

Both POSTs require the login identity, the trusted credential channel, the exact
server-authorized model endpoint catalog and an ``Idempotency-Key``.  Only the
two POSTs accept ``X-Model-Credential``; the read-only task query accepts no
model credential at all.

Purposes and their source loaders are registered by the owning application
(``otakuneko_backend.assist_purposes``); this module only maps HTTP to the
generic engine.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any

from starlette.requests import Request
from starlette.responses import JSONResponse, Response
from starlette.routing import Route

from harness_adapters.model.credentials import use_model_credential
from harness_adapters.model.targets import (
    ModelTarget,
    model_target_from_payload,
    use_model_target,
)
from harness_application.assist import (
    ASSIST_ENTRY_INFER,
    ASSIST_ENTRY_TASKS,
    ASSIST_MAX_BODY_BYTES,
    ASSIST_SCHEMA_VERSION,
    AssistError,
    AssistInferenceService,
    AssistPurpose,
    AssistPurposeRegistry,
    optional_style,
    require_idempotency_key,
    require_media_id,
    require_model_target_fields,
    require_tool_capabilities,
)
from harness_application.identity import AuthenticatedIdentity
from harness_core.contracts.context import ContextFragment
from harness_core.contracts.reasoning import (
    ReasoningSelection,
    ReasoningSelectionInvalid,
    parse_reasoning_selection,
    selection_supported,
)
from harness_core.ports.models import ModelGateway
from otakuneko_backend.agent_http_api import _error, _exception_response
from otakuneko_backend.assist_tasks import AssistTaskService
from otakuneko_backend.trial_model import (
    TRIAL_MODEL_MAX_CONTEXT_TOKENS,
    trial_preflight,
    use_trial_context,
)
from otakuneko_services.contracts import ServiceError

logger = logging.getLogger(__name__)

IdentityResolver = Callable[[Request], AuthenticatedIdentity]
PayloadReader = Callable[[Request], Awaitable[dict[str, Any]]]
CredentialChannel = Callable[[Request], bool]
SourceAssembler = Callable[
    [Request, AssistPurpose, str], Awaitable[Sequence[ContextFragment] | None]
]

_INFER_BODY_KEYS = frozenset({"schema_version", "purpose", "input", "model", "reasoning"})
_TASK_BODY_KEYS = frozenset(
    {"schema_version", "purpose", "input", "model", "reasoning", "tool_capability_ids"}
)
_TOOL_FIELDS = frozenset({"tool_capability_ids", "tools", "tool_ids"})
_INFER_INPUT_KEYS = frozenset({"media_id", "style"})
_STYLE_INPUT_FIELDS = frozenset({"style"})
_TASK_INPUT_KEYS = frozenset({"media_id"})
_TASK_STATUS_URL = "/api/v2/agent/tasks/{task_id}"
_NO_STORE = {"Cache-Control": "no-store"}


@dataclass(frozen=True, slots=True)
class AssistServices:
    """Late-bound services; ``None`` until the browser composition starts."""

    inference: AssistInferenceService
    tasks: AssistTaskService
    model: ModelGateway


def _error_body(error: AssistError) -> dict[str, Any]:
    detail: dict[str, Any] = {"code": error.code}
    if error.invocation_id is not None:
        detail["invocation_id"] = error.invocation_id
    if error.task_id is not None:
        detail["task_id"] = error.task_id
    if error.task_status is not None:
        detail["status"] = error.task_status
    return {"error": detail}


def _assist_response(error: AssistError) -> JSONResponse:
    return JSONResponse(_error_body(error), status_code=error.status_code)


def _json_size(payload: dict[str, Any]) -> int:
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _require_body(payload: dict[str, Any], allowed: frozenset[str]) -> None:
    if _json_size(payload) > ASSIST_MAX_BODY_BYTES:
        raise AssistError("invalid_request", 413)
    if set(payload) - allowed:
        raise AssistError("invalid_request", 400)


def _require_schema_version(payload: dict[str, Any]) -> None:
    if payload.get("schema_version") != ASSIST_SCHEMA_VERSION:
        raise AssistError("invalid_request", 400)


def _request_model_target(
    payload: dict[str, Any], authorized_endpoints: frozenset[str]
) -> ModelTarget:
    model = payload.get("model")
    if not isinstance(model, dict):
        raise AssistError("invalid_request", 400)
    require_model_target_fields(model.get("name"), model.get("endpoint"))
    target = model_target_from_payload(model)
    if target.endpoint_url not in authorized_endpoints:
        # Server decides the catalog; a browser cannot point at an arbitrary host.
        raise AssistError("model_target_unauthorized", 400)
    return target


def _request_model_credential(request: Request, credential_channel: CredentialChannel) -> str:
    if not credential_channel(request):
        raise AssistError("secure_transport_required", 403)
    credential = request.headers.get("x-model-credential", "").strip()
    if not credential:
        raise AssistError("authentication_required", 401)
    return credential


def _idempotency_key(request: Request) -> str:
    return require_idempotency_key(request.headers.get("idempotency-key"))


def _reasoning(
    payload: dict[str, Any], model: ModelGateway, target: ModelTarget
) -> ReasoningSelection:
    raw = payload.get("reasoning")
    selection: ReasoningSelection | None
    if raw is None:
        # Server default: the browser omits the field to accept the server choice.
        selection = ReasoningSelection.AUTO
    else:
        try:
            selection = parse_reasoning_selection(raw)
        except ReasoningSelectionInvalid:
            raise AssistError("reasoning_invalid", 400) from None
        if selection is None:
            raise AssistError("reasoning_invalid", 400)
    with use_model_target(target):
        capabilities = model.capabilities.reasoning
    if not selection_supported(selection, capabilities):
        raise AssistError("reasoning_unsupported", 400)
    return selection


def create_assist_routes(
    *,
    identity: IdentityResolver,
    payload_reader: PayloadReader,
    writes_enabled: bool,
    credential_channel: CredentialChannel,
    model_endpoints: tuple[str, ...],
    services: Callable[[], AssistServices | None],
    purposes: AssistPurposeRegistry,
    sources: SourceAssembler,
    unavailable_code: str = "agent_unavailable",
    trial_service: Any | None = None,
) -> list[Route]:
    authorized_endpoints = frozenset(
        ModelTarget(endpoint_url=endpoint, model="authorized-endpoint").endpoint_url
        for endpoint in model_endpoints
    )

    def _services() -> AssistServices:
        current = services()
        if current is None:
            raise AssistError(unavailable_code, 503)
        return current

    def _require_writes() -> None:
        if not writes_enabled:
            raise AssistError("agent_writes_unavailable", 503)

    def _model_mode(payload: dict[str, Any]) -> str:
        model = payload.get("model")
        if not isinstance(model, dict) or "mode" not in model:
            return "byok"
        if model.get("mode") == "managed_trial" and set(model) == {"mode"}:
            return "managed_trial"
        raise AssistError("invalid_request", 400)

    def _enforce_rate(
        request: Request, actor: AuthenticatedIdentity, bucket: str, limit: int
    ) -> None:
        limiter = getattr(request.app.state, "rate_limiter", None)
        if limiter is None:
            return
        decision = limiter.check(bucket, actor.principal_id, limit=limit)
        if not decision.allowed:
            raise ServiceError("rate_limited", retry_after_seconds=decision.retry_after_seconds)

    async def _managed_context(
        request: Request, actor: AuthenticatedIdentity
    ) -> tuple[Any, ModelTarget]:
        if not credential_channel(request):
            raise AssistError("secure_transport_required", 403)
        if request.headers.get("x-model-credential", "").strip():
            raise AssistError("invalid_request", 400)
        _enforce_rate(request, actor, "agent_trial", 6)
        context = await trial_preflight(trial_service, actor.principal_id)
        target = ModelTarget(
            endpoint_url=context.profile.endpoint,
            model=context.profile.model_name,
            max_context_tokens=TRIAL_MODEL_MAX_CONTEXT_TOKENS,
            max_output_tokens=context.profile.max_output_tokens,
        )
        return context, target

    async def _infer(request: Request) -> Response:
        try:
            actor = identity(request)
            _require_writes()
            payload: Any = await payload_reader(request)
            if not isinstance(payload, dict):
                return _error("invalid_request", 400)
            _require_body(payload, _INFER_BODY_KEYS)
            if set(payload) & _TOOL_FIELDS:
                return _error("invalid_request", 400)
            _require_schema_version(payload)
            purpose = purposes.resolve(payload.get("purpose"), ASSIST_ENTRY_INFER)
            if purpose is None:
                return _error("invalid_request", 400)
            raw_input = payload.get("input")
            if not isinstance(raw_input, dict) or set(raw_input) - _INFER_INPUT_KEYS:
                return _error("invalid_request", 400)
            media_id = require_media_id(raw_input.get("media_id"))
            style = optional_style(raw_input.get("style"))
            if style is not None and not purpose.allows_style:
                return _error("invalid_request", 400)
            key = _idempotency_key(request)
            if _model_mode(payload) == "managed_trial":
                trial_context, target = await _managed_context(request, actor)
                with use_trial_context(trial_context), use_model_target(target):
                    selection = ReasoningSelection(trial_context.profile.reasoning_policy)
                    outcome = await _services().inference.infer(
                        identity=actor,
                        purpose=purpose,
                        media_id=media_id,
                        style=style,
                        model_name=target.model,
                        model_endpoint=target.endpoint_url,
                        reasoning=selection,
                        idempotency_key=key,
                        source_loader=lambda selected, media: sources(request, selected, media),
                    )
            else:
                target = _request_model_target(payload, authorized_endpoints)
                _enforce_rate(request, actor, "agent_byok", 20)
                credential = _request_model_credential(request, credential_channel)
                selection = _reasoning(payload, _services().model, target)
                with use_model_target(target), use_model_credential(credential):
                    outcome = await _services().inference.infer(
                        identity=actor,
                        purpose=purpose,
                        media_id=media_id,
                        style=style,
                        model_name=target.model,
                        model_endpoint=target.endpoint_url,
                        reasoning=selection,
                        idempotency_key=key,
                        source_loader=lambda selected, media: sources(request, selected, media),
                    )
            body: dict[str, Any] = {
                "schema_version": ASSIST_SCHEMA_VERSION,
                "invocation_id": outcome.invocation_id,
                "output": dict(outcome.output or {}),
            }
            if outcome.usage is not None:
                body["usage"] = dict(outcome.usage)
            return JSONResponse(body, status_code=200, headers=_NO_STORE)
        except AssistError as error:
            return _assist_response(error)
        except Exception as error:  # noqa: BLE001 - mapped to a safe error envelope
            logger.exception("assist route failed")
            return _exception_response(error)

    async def _submit_task(request: Request) -> Response:
        try:
            actor = identity(request)
            _require_writes()
            payload: Any = await payload_reader(request)
            if not isinstance(payload, dict):
                return _error("invalid_request", 400)
            _require_body(payload, _TASK_BODY_KEYS)
            _require_schema_version(payload)
            purpose = purposes.resolve(payload.get("purpose"), ASSIST_ENTRY_TASKS)
            if purpose is None:
                return _error("invalid_request", 400)
            raw_input = payload.get("input")
            if not isinstance(raw_input, dict) or set(raw_input) - _TASK_INPUT_KEYS:
                return _error("invalid_request", 400)
            media_id = require_media_id(raw_input.get("media_id"))
            tool_capability_ids = require_tool_capabilities(payload.get("tool_capability_ids"))
            key = _idempotency_key(request)
            if _model_mode(payload) == "managed_trial":
                trial_context, target = await _managed_context(request, actor)
                with use_trial_context(trial_context), use_model_target(target):
                    selection = ReasoningSelection(trial_context.profile.reasoning_policy)
                    submission = await _services().tasks.submit(
                        identity=actor,
                        purpose=purpose,
                        media_id=media_id,
                        tool_capability_ids=tool_capability_ids,
                        target=target,
                        credential="",
                        reasoning=selection,
                        idempotency_key=key,
                        trial_context=trial_context,
                    )
            else:
                target = _request_model_target(payload, authorized_endpoints)
                _enforce_rate(request, actor, "agent_byok", 20)
                credential = _request_model_credential(request, credential_channel)
                selection = _reasoning(payload, _services().model, target)
                submission = await _services().tasks.submit(
                    identity=actor,
                    purpose=purpose,
                    media_id=media_id,
                    tool_capability_ids=tool_capability_ids,
                    target=target,
                    credential=credential,
                    reasoning=selection,
                    idempotency_key=key,
                )
            body = {
                "schema_version": ASSIST_SCHEMA_VERSION,
                "task_id": submission.task_id,
                "status": submission.status,
                "status_url": _TASK_STATUS_URL.format(task_id=submission.task_id),
            }
            if submission.run_id is not None:
                body["run_id"] = submission.run_id
            return JSONResponse(
                body,
                status_code=202,
                headers={
                    **_NO_STORE,
                    "Location": _TASK_STATUS_URL.format(task_id=submission.task_id),
                },
            )
        except AssistError as error:
            return _assist_response(error)
        except Exception as error:  # noqa: BLE001 - mapped to a safe error envelope
            logger.exception("assist route failed")
            return _exception_response(error)

    async def _task_status(request: Request) -> Response:
        try:
            actor = identity(request)
            status = await _services().tasks.status(
                identity=actor,
                task_id=request.path_params["task_id"],
            )
        except AssistError as error:
            return _assist_response(error)
        except Exception as error:  # noqa: BLE001 - mapped to a safe error envelope
            logger.exception("assist route failed")
            return _exception_response(error)
        if status is None:
            # Forbidden and nonexistent task queries are indistinguishable.
            return _error("not_found", 404)
        body: dict[str, Any] = {
            "schema_version": ASSIST_SCHEMA_VERSION,
            "task_id": status.task_id,
            "status": status.status,
        }
        if status.run_id is not None:
            body["run_id"] = status.run_id
        if status.output is not None and status.status == "succeeded":
            body["output"] = dict(status.output)
        if status.safe_error_code is not None:
            body["safe_error_code"] = status.safe_error_code
        return JSONResponse(body, status_code=200, headers=_NO_STORE)

    return [
        Route("/api/v2/agent/infer", _infer, methods=["POST"]),
        Route("/api/v2/agent/tasks", _submit_task, methods=["POST"]),
        Route("/api/v2/agent/tasks/{task_id}", _task_status, methods=["GET"]),
    ]


__all__ = ["AssistServices", "create_assist_routes"]
