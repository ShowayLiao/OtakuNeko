"""Managed-trial model routing, preflight, and quota-enforcing gateway wrapper."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
from collections.abc import AsyncIterator, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any
from uuid import uuid4

import httpx

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsModelGateway,
)
from harness_adapters.model.features import ChatCompletionsFeatureProfile
from harness_adapters.model.targets import ModelTarget, normalize_model_endpoint
from harness_core.context.tokens import TokenEstimator
from harness_core.contracts.models import (
    ModelCompleted,
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ModelStreamFailed,
    ModelUsage,
    ProviderCapabilities,
    UsageAvailability,
)
from harness_core.contracts.reasoning import ReasoningConfig, ReasoningMode
from harness_core.ports.models import ModelCapabilityError, ModelGateway, ModelRejectedError
from harness_host.model_injection import DEEPSEEK_THINKING_PROTOCOL
from harness_host.model_probe import (
    PROBE_CONNECT_TIMEOUT_SECONDS,
    PROBE_TIMEOUT_SECONDS,
    ModelProbeError,
)
from otakuneko_services.contracts import ServiceError
from otakuneko_services.trial import TrialProfile, TrialService

logger = logging.getLogger(__name__)

TRIAL_MODEL_MAX_CONTEXT_TOKENS = 262_144

_TRIAL_PROBE_PROMPT = "ping"
_TRIAL_PROBE_MAX_TOKENS = 8
_TRIAL_PROBE_ESTIMATE_INPUT_TOKENS = 16
_TRIAL_AUTH_FAILURE_STATUSES = frozenset({401, 403})
_TRIAL_MODEL_UNAVAILABLE_STATUSES = frozenset({400, 404, 422})


@dataclass(frozen=True, slots=True)
class TrialCallContext:
    user_id: str
    profile: TrialProfile


_trial_context: ContextVar[TrialCallContext | None] = ContextVar(
    "managed_trial_context", default=None
)


def current_trial_context() -> TrialCallContext | None:
    return _trial_context.get()


@contextmanager
def use_trial_context(context: TrialCallContext | None) -> Iterator[None]:
    token = _trial_context.set(context)
    try:
        yield
    finally:
        _trial_context.reset(token)


def clear_trial_context() -> None:
    _trial_context.set(None)


def trial_profile_feature_profile(profile: TrialProfile) -> ChatCompletionsFeatureProfile:
    """Expose no user-selectable reasoning. Only the upstream gateway applies policy."""

    return ChatCompletionsFeatureProfile(
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
        supports_parallel_tool_calls=True,
        usage_availability=UsageAvailability.AVAILABLE,
        max_context_tokens=TRIAL_MODEL_MAX_CONTEXT_TOKENS,
        max_output_tokens_parameter="max_tokens",
        structured_output_mode="json_object",
        reasoning_protocol=None,
        supports_reasoning=False,
        reasoning_supported_modes=frozenset(),
        reasoning_default_mode=ReasoningMode.DISABLED,
    )


async def trial_preflight(service: TrialService | None, user_id: str) -> TrialCallContext:
    """Validate binding, account state, pause, and profile before any Run exists."""

    if service is None or not service.settings.max_codes_per_user:
        raise ServiceError("trial_service_disabled")
    status = await asyncio.to_thread(service.status, user_id)
    if not status.get("service_enabled"):
        raise ServiceError("trial_service_disabled")
    if not status.get("bound"):
        raise ServiceError("trial_not_bound")
    if status.get("paused"):
        raise ServiceError("trial_service_paused")
    if status.get("status") == "suspended":
        raise ServiceError("trial_account_suspended")
    if status.get("status") != "active":
        raise ServiceError("trial_quota_exhausted")
    profile_id = status.get("profile")
    profile = service.profiles.get(str(profile_id))
    if profile is None:
        raise ServiceError("trial_profile_unavailable")
    return TrialCallContext(user_id=user_id, profile=profile)


async def _safe_trial_lifecycle(
    trial: TrialService, operation: str, ledger_id: str, **kwargs: Any
) -> None:
    try:
        method = getattr(trial, operation)
        await asyncio.to_thread(method, ledger_id, **kwargs)
    except Exception as error:
        logger.error(
            "trial ledger %s failed for %s: %s", operation, ledger_id, type(error).__name__
        )


async def _settle_or_pending_trial_usage(
    trial: TrialService | None, ledger_id: str, usage: ModelUsage | None
) -> None:
    if trial is None:
        return
    if usage is None or usage.output_tokens is None:
        await _safe_trial_lifecycle(trial, "mark_pending", ledger_id)
        return
    try:
        kwargs: dict[str, int | None] = {"output_tokens": int(usage.output_tokens)}
        read = usage.cache_read_tokens
        miss = usage.cache_miss_tokens
        input_tokens = usage.input_tokens
        if read is None and miss is None:
            if input_tokens is None:
                await _safe_trial_lifecycle(trial, "mark_pending", ledger_id)
                return
            kwargs["input_tokens"] = int(input_tokens)
        else:
            if input_tokens is not None:
                if miss is None:
                    miss = max(0, int(input_tokens) - int(read or 0))
                if read is None:
                    read = max(0, int(input_tokens) - int(miss))
            if read is None or miss is None:
                await _safe_trial_lifecycle(trial, "mark_pending", ledger_id)
                return
            kwargs["cache_read_tokens"] = int(read)
            kwargs["cache_miss_tokens"] = int(miss)
        if "input_tokens" in kwargs:
            await asyncio.to_thread(
                trial.settle,
                ledger_id,
                output_tokens=int(kwargs["output_tokens"] or 0),
                input_tokens=int(kwargs["input_tokens"] or 0),
            )
        else:
            await asyncio.to_thread(
                trial.settle,
                ledger_id,
                output_tokens=int(kwargs["output_tokens"] or 0),
                cache_read_tokens=int(kwargs["cache_read_tokens"] or 0),
                cache_miss_tokens=int(kwargs["cache_miss_tokens"] or 0),
            )
    except Exception as error:
        logger.warning("trial settlement pending for %s: %s", ledger_id, type(error).__name__)
        await _safe_trial_lifecycle(trial, "mark_pending", ledger_id)


def _optional_non_negative_int(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _extract_probe_usage(payload: Mapping[str, Any]) -> ModelUsage | None:
    raw_usage = payload.get("usage")
    if not isinstance(raw_usage, Mapping):
        return None
    input_tokens = _optional_non_negative_int(raw_usage.get("prompt_tokens"))
    if input_tokens is None:
        input_tokens = _optional_non_negative_int(raw_usage.get("input_tokens"))
    output_tokens = _optional_non_negative_int(raw_usage.get("completion_tokens"))
    if output_tokens is None:
        output_tokens = _optional_non_negative_int(raw_usage.get("output_tokens"))
    prompt_details = raw_usage.get("prompt_tokens_details")
    prompt_details_map = prompt_details if isinstance(prompt_details, Mapping) else {}
    cache_read = _optional_non_negative_int(prompt_details_map.get("cached_tokens"))
    if cache_read is None:
        cache_read = _optional_non_negative_int(raw_usage.get("prompt_cache_hit_tokens"))
    cache_miss = _optional_non_negative_int(prompt_details_map.get("cache_miss_tokens"))
    if cache_miss is None:
        cache_miss = _optional_non_negative_int(raw_usage.get("prompt_cache_miss_tokens"))
    if output_tokens is None or (
        input_tokens is None and cache_read is None and cache_miss is None
    ):
        return None
    return ModelUsage(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        cache_read_tokens=cache_read,
        cache_miss_tokens=cache_miss,
    )


async def probe_managed_trial(
    service: TrialService | None,
    context: TrialCallContext,
    *,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = PROBE_TIMEOUT_SECONDS,
) -> None:
    """Execute a minimal metered completion probe against the user's bound trial profile.

    Follows RFC-67 §8 / U3: always reserves and settles through the normal trial
    ledger (never bypassing accounting) and never echoes upstream credentials or
    provider response bodies.
    """

    if service is None:
        raise ServiceError("trial_service_disabled")
    target = ModelTarget(
        endpoint_url=context.profile.endpoint,
        model=context.profile.model_name,
        max_context_tokens=TRIAL_MODEL_MAX_CONTEXT_TOKENS,
        max_output_tokens=context.profile.max_output_tokens,
    )
    try:
        reservation = await asyncio.to_thread(
            service.reserve,
            context.user_id,
            None,
            f"trial-probe:{uuid4()}",
            context.profile.profile_id,
            _TRIAL_PROBE_ESTIMATE_INPUT_TOKENS,
        )
    except ServiceError:
        raise
    except Exception as error:  # DB failures fail closed before any outbound call
        logger.warning("trial probe reservation failed closed: %s", type(error).__name__)
        raise ServiceError("trial_ledger_unavailable") from None

    ledger_id = reservation.ledger_id
    payload = {
        "model": target.model,
        "messages": [{"role": "user", "content": _TRIAL_PROBE_PROMPT}],
        "max_tokens": _TRIAL_PROBE_MAX_TOKENS,
        "stream": False,
    }
    if context.profile.reasoning_policy != "off":
        payload["thinking"] = {"type": "enabled"}
        payload["reasoning_effort"] = context.profile.reasoning_policy
    elif target.model.startswith(("deepseek-flash", "deepseek-v")):
        payload["thinking"] = {"type": "disabled"}
    headers = {"Authorization": f"Bearer {context.profile.upstream_api_key}"}

    started = time.perf_counter()
    try:
        client_kwargs: dict[str, Any] = {
            "timeout": httpx.Timeout(timeout, connect=min(timeout, PROBE_CONNECT_TIMEOUT_SECONDS)),
            "follow_redirects": False,
            "trust_env": False,
        }
        if transport is not None:
            client_kwargs["transport"] = transport
        async with httpx.AsyncClient(**client_kwargs) as client:
            response = await client.post(
                target.endpoint_url,
                json=payload,
                headers=headers,
                follow_redirects=False,
            )
    except httpx.ConnectError as error:
        elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
        logger.warning(
            "trial probe failed: profile_id=%s model=%s exc=%s elapsed_ms=%d",
            context.profile.profile_id,
            target.model,
            type(error).__name__,
            elapsed_ms,
        )
        await _safe_trial_lifecycle(service, "release", ledger_id)
        raise ModelProbeError("provider_network_failed", 502) from error
    except (httpx.TimeoutException, httpx.TransportError) as error:
        elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
        logger.warning(
            "trial probe failed: profile_id=%s model=%s exc=%s elapsed_ms=%d",
            context.profile.profile_id,
            target.model,
            type(error).__name__,
            elapsed_ms,
        )
        await _safe_trial_lifecycle(service, "mark_pending", ledger_id)
        raise ModelProbeError("provider_network_failed", 502) from error
    except asyncio.CancelledError:
        await _safe_trial_lifecycle(service, "mark_pending", ledger_id)
        raise
    except Exception:
        await _safe_trial_lifecycle(service, "mark_pending", ledger_id)
        raise

    elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
    if response.status_code in _TRIAL_AUTH_FAILURE_STATUSES:
        logger.warning(
            "trial probe rejected: profile_id=%s model=%s http_status=%d elapsed_ms=%d",
            context.profile.profile_id,
            target.model,
            response.status_code,
            elapsed_ms,
        )
        await _safe_trial_lifecycle(service, "release", ledger_id)
        raise ModelProbeError("provider_authentication_failed", 401)
    if response.status_code in _TRIAL_MODEL_UNAVAILABLE_STATUSES:
        logger.warning(
            "trial probe rejected: profile_id=%s model=%s http_status=%d elapsed_ms=%d",
            context.profile.profile_id,
            target.model,
            response.status_code,
            elapsed_ms,
        )
        await _safe_trial_lifecycle(service, "release", ledger_id)
        raise ModelProbeError("model_not_available", 400)
    if not (200 <= response.status_code < 300):
        logger.warning(
            "trial probe unavailable: profile_id=%s model=%s http_status=%d elapsed_ms=%d",
            context.profile.profile_id,
            target.model,
            response.status_code,
            elapsed_ms,
        )
        await _safe_trial_lifecycle(service, "release", ledger_id)
        raise ModelProbeError("provider_unavailable", 503)

    try:
        body = response.json()
    except ValueError:
        body = None
    if not isinstance(body, Mapping):
        await _safe_trial_lifecycle(service, "mark_pending", ledger_id)
        raise ModelProbeError("model_not_available", 400)
    choices = body.get("choices")
    if not (isinstance(choices, list) and bool(choices)):
        await _safe_trial_lifecycle(service, "mark_pending", ledger_id)
        raise ModelProbeError("model_not_available", 400)

    usage = _extract_probe_usage(body)
    await _settle_or_pending_trial_usage(service, ledger_id, usage)


class ManagedTrialModelGateway(ModelGateway):
    """Route explicit managed-trial calls through reserve/settle; BYOK delegates transparently."""

    def __init__(
        self,
        base: ModelGateway,
        *,
        trial: TrialService | None,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._base = base
        self._trial = trial
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(120.0, connect=10.0),
            follow_redirects=False,
            trust_env=False,
        )
        self._owns_client = client is None
        self._gateways: dict[str, ChatCompletionsModelGateway] = {}
        self._estimator = TokenEstimator.calibrated()

    @property
    def provider_id(self) -> str:
        context = current_trial_context()
        if context is None:
            return self._base.provider_id
        if context.profile.reasoning_policy == "off":
            return f"managed-trial:{context.profile.profile_id}"
        return self._gateway(context.profile).provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        context = current_trial_context()
        if context is None:
            return self._base.capabilities
        if context.profile.reasoning_policy != "off":
            return self._gateway(context.profile).capabilities
        return trial_profile_feature_profile(context.profile).capabilities

    def _gateway(self, profile: TrialProfile) -> ChatCompletionsModelGateway:
        gateway = self._gateways.get(profile.profile_id)
        if gateway is None:
            features = trial_profile_feature_profile(profile)
            if profile.reasoning_policy != "off" or profile.model_name.startswith(
                ("deepseek-flash", "deepseek-v")
            ):
                features = replace(
                    features,
                    reasoning_protocol=DEEPSEEK_THINKING_PROTOCOL,
                    supports_reasoning=True,
                    reasoning_supported_modes=frozenset(ReasoningMode),
                    reasoning_efforts=(profile.reasoning_policy,)
                    if profile.reasoning_policy != "off"
                    else (),
                    reasoning_requires_continuation_with_tools=True,
                )
            gateway = ChatCompletionsModelGateway(
                config=ChatCompletionsConfig(
                    # Match ModelTarget used by the trial probe, including base URLs.
                    endpoint_url=normalize_model_endpoint(profile.endpoint),
                    model=profile.model_name,
                    provider_id=f"managed-trial:{profile.profile_id}",
                    api_key=profile.upstream_api_key,
                    timeout_seconds=120.0,
                ),
                feature_profile=features,
                client=self._client,
            )
            self._gateways[profile.profile_id] = gateway
        return gateway

    def _adjusted_request(self, request: ModelRequest, profile: TrialProfile) -> ModelRequest:
        reserved = request.output_reserve_tokens
        if reserved <= 0 or reserved > profile.max_output_tokens:
            reserved = profile.max_output_tokens
        return replace(
            request,
            reasoning=(
                ReasoningConfig(mode=ReasoningMode.DISABLED)
                if profile.reasoning_policy == "off"
                else ReasoningConfig(mode=ReasoningMode.ENABLED, effort=profile.reasoning_policy)
            ),
            output_reserve_tokens=reserved,
        )

    def _estimate_input_tokens(self, request: ModelRequest) -> int:
        # Count only replayed text in memory, without recording provider payloads.
        replay = {
            item.ref: item.payload.get("reasoning_content")
            for item in request.continuations
            if item.protocol == DEEPSEEK_THINKING_PROTOCOL and item.provider_id == self.provider_id
        }
        tokens = self._estimator.request_wrapper_tokens
        for message in request.messages:
            tokens += self._estimator.message_wrapper_tokens + self._estimator.count(
                message.content
            )
            if message.continuation_ref:
                text = replay.get(message.continuation_ref)
                if isinstance(text, str):
                    tokens += self._estimator.count(text)
            if message.assistant_tool_calls:
                tokens += self._estimator.json(
                    [call.to_dict() for call in message.assistant_tool_calls]
                )
        serialized_tools = [
            definition.to_dict() if hasattr(definition, "to_dict") else definition
            for definition in request.tool_definitions
        ]
        tokens += self._estimator.json(serialized_tools)
        return max(1, tokens + self._estimator.margin(tokens))

    async def _reserve(self, context: TrialCallContext, request: ModelRequest) -> str:
        if self._trial is None:
            raise ServiceError("trial_service_disabled")
        try:
            reservation = await asyncio.to_thread(
                self._trial.reserve,
                context.user_id,
                request.run_id,
                request.model_call_id,
                context.profile.profile_id,
                self._estimate_input_tokens(request),
            )
        except ServiceError as error:
            raise ModelRejectedError(error.code) from None
        except Exception as error:  # DB failures fail closed before any outbound call
            logger.warning("trial reservation failed closed: %s", type(error).__name__)
            raise ModelRejectedError("trial_ledger_unavailable") from None
        return reservation.ledger_id

    async def _safe_lifecycle(self, operation: str, ledger_id: str, **kwargs: Any) -> None:
        assert self._trial is not None
        await _safe_trial_lifecycle(self._trial, operation, ledger_id, **kwargs)

    async def _settle_or_pending(self, ledger_id: str, usage: ModelUsage | None) -> None:
        await _settle_or_pending_trial_usage(self._trial, ledger_id, usage)

    async def infer(self, request: ModelRequest) -> ModelResponse:
        context = current_trial_context()
        if context is None:
            return await self._base.infer(request)
        adjusted = self._adjusted_request(request, context.profile)
        ledger_id = await self._reserve(context, adjusted)
        try:
            response = await self._gateway(context.profile).infer(adjusted)
        except ModelCapabilityError:
            await self._safe_lifecycle("release", ledger_id)
            raise
        except asyncio.CancelledError:
            await self._safe_lifecycle("mark_pending", ledger_id)
            raise
        except Exception:
            await self._safe_lifecycle("mark_pending", ledger_id)
            raise
        await self._settle_or_pending(ledger_id, response.usage)
        return response

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        context = current_trial_context()
        if context is None:
            async for fact in self._base.stream_control(request):
                yield fact
            return
        adjusted = self._adjusted_request(request, context.profile)
        ledger_id = await self._reserve(context, adjusted)
        terminal = False
        yielded = False
        try:
            async for fact in self._gateway(context.profile).stream_control(adjusted):
                if isinstance(fact, ModelCompleted):
                    await self._settle_or_pending(ledger_id, fact.response.usage)
                    terminal = True
                    yield fact
                elif isinstance(fact, ModelStreamFailed):
                    await self._safe_lifecycle("mark_pending", ledger_id)
                    terminal = True
                    yield fact
                else:
                    yielded = True
                    yield fact
        except ModelCapabilityError:
            if not yielded and not terminal:
                await self._safe_lifecycle("release", ledger_id)
            else:
                await self._safe_lifecycle("mark_pending", ledger_id)
            raise
        except (asyncio.CancelledError, GeneratorExit):
            if not terminal:
                await self._safe_lifecycle("mark_pending", ledger_id)
                terminal = True
            raise
        except Exception:
            if not terminal:
                await self._safe_lifecycle("mark_pending", ledger_id)
                terminal = True
            raise
        finally:
            if not terminal:
                with contextlib.suppress(Exception):
                    await self._safe_lifecycle("mark_pending", ledger_id)

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        public_offset = 0
        async for fact in self.stream_control(request):
            event = ModelStreamEvent.project(fact, ordered_offset=public_offset)
            if event is not None:
                yield event
                public_offset += 1

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


@dataclass(slots=True)
class _WatchedTrialRun:
    actor: Any
    session_id: str
    run_id: str
    subscribers: int = 0
    timer: asyncio.Task[None] | None = None


class TrialDisconnectWatcher:
    """Cancel managed-trial Runs that lose every SSE subscriber past the grace period.

    The timer starts on registration (catching clients that disconnect right after
    ``202`` before opening SSE) and restarts whenever the last subscriber leaves.
    Reconnecting before expiry cancels the pending timer. BYOK and local Runs are
    never registered here.
    """

    def __init__(
        self,
        *,
        grace_seconds: float = 30.0,
        cancel_callback: Any | None = None,
    ) -> None:
        if grace_seconds < 0:
            raise ValueError("grace_seconds must be non-negative")
        self._grace_seconds = grace_seconds
        self._cancel_callback = cancel_callback
        self._runs: dict[str, _WatchedTrialRun] = {}
        self._by_session: dict[str, set[str]] = {}
        self._closed = False

    def bind_cancel(self, cancel_callback: Any) -> None:
        self._cancel_callback = cancel_callback

    @property
    def watched_count(self) -> int:
        return len(self._runs)

    def watched_runs_for_session(self, session_id: str) -> tuple[str, ...]:
        return tuple(self._by_session.get(session_id, ()))

    def is_watched(self, run_id: str) -> bool:
        return run_id in self._runs

    def register(self, actor: Any, session_id: str, run_id: str) -> None:
        if self._closed:
            return
        entry = self._runs.get(run_id)
        if entry is None:
            entry = _WatchedTrialRun(actor=actor, session_id=session_id, run_id=run_id)
            self._runs[run_id] = entry
            self._by_session.setdefault(session_id, set()).add(run_id)
        else:
            entry.actor = actor
            entry.session_id = session_id
        if entry.subscribers == 0:
            self._schedule_timer(entry)

    def unregister(self, run_id: str) -> None:
        entry = self._runs.pop(run_id, None)
        if entry is None:
            return
        if entry.timer is not None and not entry.timer.done():
            entry.timer.cancel()
        entry.timer = None
        session_runs = self._by_session.get(entry.session_id)
        if session_runs is not None:
            session_runs.discard(run_id)
            if not session_runs:
                self._by_session.pop(entry.session_id, None)

    @contextmanager
    def subscribe(self, run_id: str) -> Iterator[None]:
        entry = self._runs.get(run_id)
        if entry is None:
            yield
            return
        entry.subscribers += 1
        if entry.timer is not None and not entry.timer.done():
            entry.timer.cancel()
        entry.timer = None
        try:
            yield
        finally:
            current = self._runs.get(run_id)
            if current is not None:
                current.subscribers = max(0, current.subscribers - 1)
                if current.subscribers == 0 and not self._closed:
                    self._schedule_timer(current)

    @contextmanager
    def subscribe_session(self, session_id: str) -> Iterator[None]:
        run_ids = self.watched_runs_for_session(session_id)
        if not run_ids:
            yield
            return
        with contextlib.ExitStack() as stack:
            for run_id in run_ids:
                stack.enter_context(self.subscribe(run_id))
            yield

    def _schedule_timer(self, entry: _WatchedTrialRun) -> None:
        if entry.timer is not None and not entry.timer.done():
            entry.timer.cancel()
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            entry.timer = None
            return
        entry.timer = loop.create_task(self._cancel_after_grace(entry.run_id))

    async def _cancel_after_grace(self, run_id: str) -> None:
        try:
            await asyncio.sleep(self._grace_seconds)
            entry = self._runs.get(run_id)
            if entry is None or entry.subscribers > 0 or self._closed:
                return
            callback = self._cancel_callback
            if callback is None:
                return
            await callback(entry.actor, entry.session_id, entry.run_id)
        except asyncio.CancelledError:
            raise
        except Exception as error:  # pragma: no cover - defensive timer guard
            logger.warning(
                "trial disconnect cancel failed for %s: %s", run_id, type(error).__name__
            )
        finally:
            current = self._runs.get(run_id)
            if current is not None and current.subscribers == 0:
                self.unregister(run_id)

    async def aclose(self) -> None:
        self._closed = True
        timers = [
            entry.timer
            for entry in self._runs.values()
            if entry.timer is not None and not entry.timer.done()
        ]
        self._runs.clear()
        self._by_session.clear()
        for timer in timers:
            timer.cancel()
        for timer in timers:
            with contextlib.suppress(asyncio.CancelledError):
                await timer
