"""HTTP ModelGateway for the Chat Completions request and SSE protocol."""

from __future__ import annotations

import base64
import hashlib
import json
import logging
import math
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from io import StringIO
from typing import Any
from urllib.parse import urlsplit

import httpx

from harness_core.contracts.codec import (
    MAX_TOOL_ARGUMENT_BYTES,
    ContractError,
    ContractValidationError,
    check_payload_limit,
    require_int,
    require_non_empty_str,
    to_jsonable,
)
from harness_core.contracts.context import ContextMessage, FilePart, ImagePart, TextPart
from harness_core.contracts.models import (
    MAX_PUBLIC_MODEL_TEXT_DELTA_BYTES,
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelCompleted,
    ModelDecision,
    ModelRequest,
    ModelRequestEvidence,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ModelStreamFailed,
    ModelStreamOpened,
    ModelTextDelta,
    ModelUsage,
    ProviderCapabilities,
    ProviderToolBlockFinalityUnsupported,
    ToolProposal,
    ToolProposalReady,
    UsageAvailability,
)
from harness_core.contracts.reasoning import (
    ProviderContinuation,
    ReasoningConfig,
    ReasoningMode,
)
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_core.ports.models import ModelCapabilityError, ModelGateway

from .attachments import AttachmentContent, AttachmentReadError, current_attachment_reader
from .errors import (
    ProviderAuthenticationError,
    ProviderConfigurationError,
    ProviderContextLengthExceededError,
    ProviderError,
    ProviderProtocolError,
    ProviderRateLimitError,
    ProviderReasoningContinuationError,
    ProviderRequestError,
    ProviderRequestInvalidError,
    ProviderResponseIncompleteError,
    ProviderStreamLimitExceededError,
    ProviderStreamProtocolError,
    ProviderTimeoutError,
    ProviderToolCallError,
    ProviderTransportError,
    ProviderUnavailableError,
    ToolCallErrorReason,
)
from .features import ChatCompletionsFeatureProfile
from .streaming import iter_sse_frames
from .targets import continuation_target_id

LOGGER = logging.getLogger(__name__)

MAX_MODEL_STREAM_CONTENT_BYTES = 8 * 1024 * 1024
MAX_IMAGE_ATTACHMENT_BYTES = 8 * 1024 * 1024
MAX_MODEL_STREAM_FRAMES = 65_536
MAX_MODEL_TOOL_PROPOSALS = 64
THINKING_PROTOCOL = "deepseek.chat_completions.thinking.v1"
MAX_PROVIDER_ERROR_BODY_BYTES = 8 * 1024
REASONING_EFFORT_ALIASES = {
    "minimal": "low",
    "medium": "high",
    "xhigh": "high",
    "ultra": "max",
}
_CONTINUATION_PAYLOAD_KEYS = frozenset({"content", "reasoning_content", "tool_calls"})
_EVIDENCE_REQUEST_PARAMETERS = frozenset(
    {
        "temperature",
        "top_p",
        "stop",
        "seed",
        "frequency_penalty",
        "presence_penalty",
        "reasoning_effort",
        "thinking_mode",
        "parallel_tool_calls",
        "stream_options",
        "max_tokens",
        "max_completion_tokens",
        "response_format",
    }
)
_TOOL_CALL_KEYS = frozenset({"id", "type", "function"})
_TOOL_FUNCTION_KEYS = frozenset({"name", "arguments"})
_ABORTED_FINISH_REASONS = frozenset({"aborted", "insufficient_system_resource"})
CONTEXT_LENGTH_ERROR_CODE = "context_length_exceeded"
_CONTEXT_LENGTH_MESSAGE_MARKERS = (
    "context_length_exceeded",
    "context length",
    "context window",
    "maximum context",
    "prompt is too long",
    "input is too long",
    "too many tokens",
)


def _split_utf8_text(value: str, *, max_bytes: int) -> tuple[str, ...]:
    chunks: list[str] = []
    current: list[str] = []
    current_bytes = 0
    for character in value:
        character_bytes = len(character.encode("utf-8"))
        if current and current_bytes + character_bytes > max_bytes:
            chunks.append("".join(current))
            current.clear()
            current_bytes = 0
        current.append(character)
        current_bytes += character_bytes
    if current:
        chunks.append("".join(current))
    return tuple(chunks)


def _inline_data_url(mime_type: str, data: bytes) -> str:
    return f"data:{mime_type};base64,{base64.b64encode(data).decode('ascii')}"


@dataclass(frozen=True, slots=True)
class ChatCompletionsConfig:
    endpoint_url: str
    model: str
    provider_id: str
    api_key: str = field(repr=False)
    timeout_seconds: float = 60.0
    max_stream_content_bytes: int = MAX_MODEL_STREAM_CONTENT_BYTES
    max_stream_frames: int = MAX_MODEL_STREAM_FRAMES

    def __post_init__(self) -> None:
        require_non_empty_str(self.endpoint_url, "endpoint_url")
        require_non_empty_str(self.model, "model")
        require_non_empty_str(self.provider_id, "provider_id")
        require_non_empty_str(self.api_key, "api_key")
        parsed = urlsplit(self.endpoint_url)
        if (
            parsed.scheme not in {"http", "https"}
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ContractValidationError("endpoint_url must be an absolute HTTP(S) URL")
        if parsed.scheme != "https" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise ContractValidationError("non-local provider endpoints must use HTTPS")
        if (
            isinstance(self.timeout_seconds, bool)
            or not isinstance(self.timeout_seconds, (int, float))
            or not math.isfinite(self.timeout_seconds)
            or self.timeout_seconds <= 0
        ):
            raise ContractValidationError("timeout_seconds must be a positive finite number")
        for label, value in (
            ("max_stream_content_bytes", self.max_stream_content_bytes),
            ("max_stream_frames", self.max_stream_frames),
        ):
            if isinstance(value, bool) or not isinstance(value, int) or value <= 0:
                raise ContractValidationError(f"{label} must be a positive integer")


@dataclass(frozen=True, slots=True)
class TransportBoundaryObservation:
    """Safe transport-boundary metadata for one provider exchange.

    The adapter only reports what it fetched, handed over, or observed at the
    HTTP boundary. Headers, credentials, prompt text, response bodies and
    reasoning never enter this record.
    """

    phase: str
    model_call_id: str
    run_id: str
    endpoint_host: str
    model: str
    provider_id: str
    streaming: bool
    request_bytes: int | None = None
    request_digest: str | None = None
    response_bytes: int | None = None
    response_digest: str | None = None
    http_status: int | None = None
    stream_frames: int | None = None
    error_category: str | None = None


TransportBoundaryObserver = Callable[[TransportBoundaryObservation], Awaitable[None]]


@dataclass(slots=True)
class _ToolCallBuffer:
    call_id: str | None = None
    name: StringIO = field(default_factory=StringIO)
    arguments: StringIO = field(default_factory=StringIO)
    argument_bytes: int = 0


class ChatCompletionsModelGateway(ModelGateway):
    """Translate standard contracts into one configured Chat Completions endpoint."""

    def __init__(
        self,
        *,
        config: ChatCompletionsConfig,
        feature_profile: ChatCompletionsFeatureProfile,
        client: httpx.AsyncClient,
        observer: TransportBoundaryObserver | None = None,
    ) -> None:
        self._config = config
        self._profile = feature_profile
        self._client = client
        self._observer = observer

    async def _observe(self, observation: TransportBoundaryObservation) -> None:
        """Report one boundary observation; observer failure never affects the call."""

        if self._observer is None:
            return
        try:
            await self._observer(observation)
        except Exception:  # noqa: BLE001 - observation is best-effort diagnostics
            LOGGER.warning("transport boundary observer failed", exc_info=True)

    def _boundary(
        self,
        request: ModelRequest,
        *,
        phase: str,
        streaming: bool,
        **fields: object,
    ) -> TransportBoundaryObservation:
        try:
            endpoint_host = urlsplit(self._config.endpoint_url).netloc
        except ValueError:
            endpoint_host = ""
        return TransportBoundaryObservation(
            phase=phase,
            model_call_id=request.model_call_id,
            run_id=request.run_id,
            endpoint_host=endpoint_host,
            model=self._config.model,
            provider_id=self._config.provider_id,
            streaming=streaming,
            **fields,  # type: ignore[arg-type]
        )

    @staticmethod
    def _encoded(content: object) -> tuple[bytes, str]:
        encoded = json.dumps(
            content,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
            sort_keys=False,
        ).encode("utf-8")
        return encoded, hashlib.sha256(encoded).hexdigest()

    def _request_evidence(
        self,
        payload: Mapping[str, Any],
        digest: str,
        *,
        streaming: bool,
    ) -> ModelRequestEvidence:
        """Derive internal request evidence from the same rendered bytes we send."""

        raw_messages = payload.get("messages")
        messages = raw_messages if isinstance(raw_messages, list) else []
        messages_hash = self._encoded(messages)[1]
        system_prompt_hash: str | None = None
        if (
            messages
            and isinstance(messages[0], dict)
            and messages[0].get("role") == self._profile.system_role
        ):
            system_prompt_hash = self._encoded(messages[0].get("content"))[1]
        raw_tools = payload.get("tools")
        tools_hash = None if not raw_tools else self._encoded(raw_tools)[1]
        raw_output_limit = payload.get(self._profile.max_output_tokens_parameter)
        output_token_limit = (
            raw_output_limit
            if isinstance(raw_output_limit, int) and not isinstance(raw_output_limit, bool)
            else None
        )
        cache_key = payload.get("prompt_cache_key")
        cache_scope: str | None = None
        cache_digest: str | None = None
        if isinstance(cache_key, str) and cache_key:
            cache_scope = "run"
            cache_digest = hashlib.sha256(cache_key.encode("utf-8")).hexdigest()
        raw_response_format = payload.get("response_format")
        response_format: str | None = None
        if isinstance(raw_response_format, dict):
            mode = raw_response_format.get("type")
            if mode in {"json_schema", "json_object"}:
                response_format = mode
        parameters = {
            name: payload[name] for name in _EVIDENCE_REQUEST_PARAMETERS if name in payload
        }
        # The wire ``thinking`` flag cannot be used as an evidence key: Journal
        # event payloads reject that key name, so evidence keeps the normalized
        # mode under ``thinking_mode`` instead.
        thinking = payload.get("thinking")
        if isinstance(thinking, Mapping):
            mode = thinking.get("type")
            if mode in {"enabled", "disabled"}:
                parameters["thinking_mode"] = mode
        return ModelRequestEvidence(
            request_hash=digest,
            messages_hash=messages_hash,
            provider_id=self._config.provider_id,
            model_id=self._config.model,
            streaming=streaming,
            system_prompt_hash=system_prompt_hash,
            tools_hash=tools_hash,
            output_token_limit=output_token_limit,
            prompt_cache_key_scope=cache_scope,
            prompt_cache_key_digest=cache_digest,
            response_format=response_format,
            request_parameters=parameters,
        )

    @property
    def provider_id(self) -> str:
        return continuation_target_id(
            self._config.provider_id,
            self._config.endpoint_url,
            self._config.model,
        )

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._profile.capabilities

    def _request_timeout(self, request: ModelRequest) -> float:
        """Cap one HTTP call by the contract deadline when it is sooner.

        ``ModelRequest.deadline`` is authoritative for the whole model call; the
        configured client timeout is only the default. Refuse immediately when
        the deadline has already passed instead of opening the request.
        """

        if request.deadline is None:
            return self._config.timeout_seconds
        deadline = datetime.fromisoformat(request.deadline.replace("Z", "+00:00"))
        remaining = (deadline - datetime.now(UTC)).total_seconds()
        if remaining <= 0:
            raise ProviderTimeoutError()
        return min(self._config.timeout_seconds, remaining)

    async def infer(self, request: ModelRequest) -> ModelResponse:
        if request.stream:
            raise ModelCapabilityError("streaming requests must use ModelGateway.stream")
        self._validate_features(request, streaming=False)
        payload = await self._payload(request, streaming=False)
        encoded, digest = self._encoded(payload)
        evidence = self._request_evidence(payload, digest, streaming=False)
        await self._observe(
            self._boundary(
                request,
                phase="request_handoff",
                streaming=False,
                request_bytes=len(encoded),
                request_digest=digest,
            )
        )
        started = time.perf_counter()
        try:
            response = await self._client.post(
                self._config.endpoint_url,
                content=encoded,
                headers=self._headers_for_request(streaming=False),
                timeout=self._request_timeout(request),
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            await self._observe(
                self._boundary(request, phase="error", streaming=False, error_category="timeout")
            )
            raise ProviderTimeoutError().with_request_evidence(evidence) from None
        except httpx.TransportError:
            await self._observe(
                self._boundary(request, phase="error", streaming=False, error_category="transport")
            )
            raise ProviderTransportError().with_request_evidence(evidence) from None
        body_bytes = response.content
        await self._observe(
            self._boundary(
                request,
                phase="response_received",
                streaming=False,
                response_bytes=len(body_bytes),
                response_digest=hashlib.sha256(body_bytes).hexdigest(),
                http_status=response.status_code,
            )
        )
        try:
            await self._raise_for_status(response)
            try:
                body = response.json()
            except ValueError:
                # 非 JSON 响应（HTML 网关页等）是协议错误，不得泄漏原始正文。
                raise ProviderProtocolError() from None
        except ProviderError as error:
            await self._observe(
                self._boundary(
                    request,
                    phase="error",
                    streaming=False,
                    http_status=response.status_code,
                    error_category=self._safe_error_code(error),
                )
            )
            raise error.with_request_evidence(evidence) from None
        try:
            decision, finish_reason, continuation_payload = self._decode_response(
                body, request.tool_definitions
            )
            usage = self._decode_usage(body.get("usage"))
            provider_continuation = self._provider_continuation(request, continuation_payload)
        except ProviderToolCallError as error:
            LOGGER.warning(
                "model tool call rejected: code=%s reason=%s",
                error.safe_code,
                error.reason.value,
            )
            raise error.with_request_evidence(evidence) from None
        except ProviderError as error:
            raise error.with_request_evidence(evidence) from None
        except Exception:
            raise ProviderProtocolError().with_request_evidence(evidence) from None
        return ModelResponse(
            model_call_id=request.model_call_id,
            provider_id=self._config.provider_id,
            model_id=self._config.model,
            decision=decision,
            finish_reason=finish_reason,
            usage=usage,
            latency_ms=max(0, round((time.perf_counter() - started) * 1000)),
            provider_continuation=provider_continuation,
            request_evidence=evidence,
        )

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        public_offset = 0
        async for fact in self.stream_control(request):
            event = ModelStreamEvent.project(fact, ordered_offset=public_offset)
            if event is not None:
                yield event
                public_offset += 1

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self._validate_features(request, streaming=True)
        payload = await self._payload(request, streaming=True)
        encoded, digest = self._encoded(payload)
        evidence = self._request_evidence(payload, digest, streaming=True)
        await self._observe(
            self._boundary(
                request,
                phase="request_handoff",
                streaming=True,
                request_bytes=len(encoded),
                request_digest=digest,
            )
        )
        offset = 0
        started = time.perf_counter()
        stream_frames = 0
        content_bytes = 0
        incomplete_reason: str | None = None
        try:
            async with self._client.stream(
                "POST",
                self._config.endpoint_url,
                content=encoded,
                headers=self._headers_for_request(streaming=True),
                timeout=self._request_timeout(request),
                follow_redirects=False,
            ) as http_response:
                await self._raise_for_status(http_response)
                await self._observe(
                    self._boundary(
                        request,
                        phase="response_received",
                        streaming=True,
                        http_status=http_response.status_code,
                    )
                )
                content_type = http_response.headers.get("content-type", "").split(";", 1)[0]
                if content_type.casefold() != "text/event-stream":
                    raise ProviderProtocolError()
                await self._observe(
                    self._boundary(
                        request,
                        phase="stream_started",
                        streaming=True,
                        http_status=http_response.status_code,
                    )
                )

                yield ModelStreamOpened(
                    model_call_id=request.model_call_id,
                    provider_id=self._config.provider_id,
                    ordered_offset=offset,
                )
                offset += 1
                if request.tool_definitions:
                    yield ProviderToolBlockFinalityUnsupported(
                        model_call_id=request.model_call_id,
                        provider_id=self._config.provider_id,
                        ordered_offset=offset,
                    )
                    offset += 1

                calls: dict[int, _ToolCallBuffer] = {}
                finish_reason: str | None = None
                usage: ModelUsage | None = None
                first_token_latency_ms: int | None = None
                content_parts: list[str] = []
                refusal_parts: list[str] = []
                reasoning_parts: list[str] = []
                saw_reasoning = False
                saw_done = False
                async for data in iter_sse_frames(http_response.aiter_lines()):
                    stream_frames += 1
                    if stream_frames > self._config.max_stream_frames:
                        raise ProviderStreamLimitExceededError(
                            limit="frames",
                            frames=stream_frames,
                            content_bytes=content_bytes,
                        )
                    if data == "[DONE]":
                        saw_done = True
                        break
                    chunk = self._decode_stream_json_object(data)
                    if chunk.get("error") is not None:
                        if (
                            _is_context_length_error(chunk["error"])
                            and not content_parts
                            and not refusal_parts
                            and not reasoning_parts
                            and not calls
                        ):
                            raise ProviderContextLengthExceededError()
                        incomplete_reason = "stream_error_chunk"
                        raise ProviderResponseIncompleteError()
                    raw_usage = chunk.get("usage")
                    if raw_usage is not None:
                        usage = self._decode_usage(raw_usage)
                    choices = chunk.get("choices")
                    if not isinstance(choices, list):
                        raise ProviderProtocolError()
                    if not choices:
                        continue
                    if len(choices) != 1 or choices[0].get("index", 0) != 0:
                        raise ProviderProtocolError()
                    choice = choices[0]
                    if not isinstance(choice, dict):
                        raise ProviderProtocolError()
                    delta = choice.get("delta", {})
                    if not isinstance(delta, dict):
                        raise ProviderProtocolError()
                    text = delta.get("content")
                    refusal = delta.get("refusal")
                    if text is not None and not isinstance(text, str):
                        raise ProviderProtocolError()
                    if refusal is not None and not isinstance(refusal, str):
                        raise ProviderProtocolError()
                    reasoning_text = delta.get("reasoning_content")
                    if reasoning_text is not None and not isinstance(reasoning_text, str):
                        raise ProviderProtocolError()
                    if reasoning_text is not None:
                        saw_reasoning = True
                        reasoning_parts.append(reasoning_text)
                        content_bytes += len(reasoning_text.encode("utf-8"))
                    if first_token_latency_ms is None and (
                        text or refusal or delta.get("tool_calls")
                    ):
                        first_token_latency_ms = max(
                            0, round((time.perf_counter() - started) * 1000)
                        )
                    if text:
                        content_parts.append(text)
                        content_bytes += len(text.encode("utf-8"))
                        for text_chunk in _split_utf8_text(
                            text,
                            max_bytes=MAX_PUBLIC_MODEL_TEXT_DELTA_BYTES,
                        ):
                            yield ModelTextDelta(
                                model_call_id=request.model_call_id,
                                text=text_chunk,
                                ordered_offset=offset,
                            )
                            offset += 1
                    if refusal:
                        refusal_parts.append(refusal)
                        content_bytes += len(refusal.encode("utf-8"))
                        for text_chunk in _split_utf8_text(
                            refusal,
                            max_bytes=MAX_PUBLIC_MODEL_TEXT_DELTA_BYTES,
                        ):
                            yield ModelTextDelta(
                                model_call_id=request.model_call_id,
                                text=text_chunk,
                                disposition=Disposition.REFUSED,
                                ordered_offset=offset,
                            )
                            offset += 1
                    content_bytes += self._append_tool_deltas(calls, delta.get("tool_calls"))
                    if content_bytes > self._config.max_stream_content_bytes:
                        raise ProviderStreamLimitExceededError(
                            limit="bytes",
                            frames=stream_frames,
                            content_bytes=content_bytes,
                        )
                    if choice.get("finish_reason") is not None:
                        reason = choice["finish_reason"]
                        if not isinstance(reason, str) or finish_reason is not None:
                            raise ProviderProtocolError()
                        finish_reason = reason

                if not saw_done:
                    incomplete_reason = "missing_done"
                    raise ProviderResponseIncompleteError()
                if finish_reason is None:
                    incomplete_reason = "missing_finish_reason"
                    raise ProviderResponseIncompleteError()
                if finish_reason in _ABORTED_FINISH_REASONS:
                    incomplete_reason = f"aborted_finish_reason={finish_reason}"
                    raise ProviderResponseIncompleteError()
                if finish_reason == "tool_calls":
                    proposals = self._proposals_from_buffers(calls, request.tool_definitions)
                    raw_tool_calls = self._tool_calls_payload(calls)
                    for proposal_index, proposal in enumerate(proposals):
                        yield ToolProposalReady(
                            model_call_id=request.model_call_id,
                            proposal_index=proposal_index,
                            proposal=proposal,
                            provider_tool_id=proposal.proposal_id,
                            ordered_offset=offset,
                        )
                        offset += 1
                    decision = ModelDecision(
                        kind=DecisionKind.INVOKE,
                        proposals=proposals,
                    )
                    normalized_finish_reason = FinishReason.TOOL_PROPOSALS
                elif calls:
                    raise ProviderProtocolError()
                else:
                    raw_tool_calls = []
                    normalized_finish_reason = self._map_finish_reason(finish_reason)
                    disposition = (
                        Disposition.REFUSED
                        if refusal_parts or normalized_finish_reason is FinishReason.CONTENT_FILTER
                        else Disposition.ANSWERED
                    )
                    final_text = "".join(refusal_parts or content_parts)
                    decision = ModelDecision(
                        kind=DecisionKind.FINAL,
                        final=FinalAnswer(disposition=disposition, content=final_text),
                    )

                continuation_payload = {
                    "content": "".join(content_parts),
                    "reasoning_content": ("".join(reasoning_parts) if saw_reasoning else None),
                    "tool_calls": raw_tool_calls,
                }
                provider_continuation = self._provider_continuation(request, continuation_payload)
                response = ModelResponse(
                    model_call_id=request.model_call_id,
                    provider_id=self._config.provider_id,
                    model_id=self._config.model,
                    decision=decision,
                    finish_reason=normalized_finish_reason,
                    usage=usage,
                    latency_ms=max(0, round((time.perf_counter() - started) * 1000)),
                    first_token_latency_ms=first_token_latency_ms,
                    provider_continuation=provider_continuation,
                    request_evidence=evidence,
                )
                await self._observe(
                    self._boundary(
                        request,
                        phase="stream_finished",
                        streaming=True,
                        http_status=http_response.status_code,
                        stream_frames=stream_frames,
                        response_bytes=content_bytes,
                    )
                )
                yield ModelCompleted(
                    model_call_id=request.model_call_id,
                    response=response,
                    ordered_offset=offset,
                )
        except ModelCapabilityError:
            raise
        except Exception as error:
            await self._observe(
                self._boundary(
                    request,
                    phase="error",
                    streaming=True,
                    stream_frames=stream_frames,
                    error_category=self._safe_error_code(error),
                )
            )
            limit: str | None = None
            frames: int | None = None
            limit_content_bytes: int | None = None
            if isinstance(error, ProviderStreamLimitExceededError):
                limit = error.limit
                frames = error.frames
                limit_content_bytes = error.content_bytes
            safe_code = self._safe_error_code(error)
            elapsed_ms = max(0, round((time.perf_counter() - started) * 1000))
            if isinstance(error, ProviderToolCallError):
                # 只记录安全错误码与本地校验原因，不记录 Provider 响应正文。
                LOGGER.warning(
                    "model tool call rejected: code=%s reason=%s",
                    error.safe_code,
                    error.reason.value,
                )
            else:
                LOGGER.warning(
                    "model stream failed: provider_id=%s model_id=%s run_id=%s "
                    "model_call_id=%s error_code=%s exc=%s incomplete_reason=%s "
                    "stream_frames=%d content_bytes=%d elapsed_ms=%d",
                    self._config.provider_id,
                    self._config.model,
                    request.run_id,
                    request.model_call_id,
                    safe_code,
                    type(error).__name__,
                    incomplete_reason or "-",
                    stream_frames,
                    content_bytes,
                    elapsed_ms,
                )
            yield ModelStreamFailed(
                model_call_id=request.model_call_id,
                error_code=safe_code,
                ordered_offset=offset,
                limit=limit,
                frames=frames,
                content_bytes=limit_content_bytes,
                request_evidence=evidence,
            )

    def _validate_features(self, request: ModelRequest, *, streaming: bool) -> None:
        capabilities = self._profile.capabilities
        required = set(request.required_provider_features)
        if request.tool_definitions:
            required.add("tools")
        if request.response_schema is not None:
            required.add("structured_output")
        if streaming:
            required.add("stream")
        unsupported = required - capabilities.supported_features
        if unsupported:
            raise ModelCapabilityError(
                "provider does not support required features: " + ", ".join(sorted(unsupported))
            )
        if "structured_output" in required:
            if (
                request.response_schema is not None
                and self._profile.structured_output_mode == "json_object"
            ):
                raise ModelCapabilityError(
                    "provider profile cannot enforce the requested response schema"
                )
            if (
                request.response_schema is None
                and self._profile.structured_output_mode == "json_schema"
            ):
                raise ModelCapabilityError("json_schema mode requires a response schema")
        unsupported_parameters = (
            set(request.model_policy) - self._profile.supported_model_parameters
        )
        if unsupported_parameters:
            raise ModelCapabilityError(
                "provider profile does not declare model parameters: "
                + ", ".join(sorted(unsupported_parameters))
            )

    async def _payload(self, request: ModelRequest, *, streaming: bool) -> dict[str, Any]:
        continuations = {continuation.ref: continuation for continuation in request.continuations}
        messages = self._merge_leading_system_messages(
            [await self._render_message(message, continuations) for message in request.messages]
        )
        payload: dict[str, Any] = {
            "model": self._config.model,
            "messages": messages,
        }
        if self._profile.supports_prompt_cache_key:
            key_material = f"harness-cache-key-v1:{request.run_id}".encode()
            payload["prompt_cache_key"] = hashlib.sha256(key_material).hexdigest()
        if request.output_reserve_tokens:
            payload[self._profile.max_output_tokens_parameter] = request.output_reserve_tokens
        if request.model_policy:
            payload.update({key: to_jsonable(value) for key, value in request.model_policy.items()})
        self._apply_reasoning(payload, request.reasoning)
        if request.tool_definitions:
            payload["tools"] = self._tools(request.tool_definitions)
            if self._profile.supports_parallel_tool_calls_parameter:
                payload["parallel_tool_calls"] = self._profile.supports_parallel_tool_calls
        if request.response_schema is not None:
            schema = to_jsonable(request.response_schema)
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "response", "strict": True, "schema": schema},
            }
        elif "structured_output" in request.required_provider_features:
            payload["response_format"] = {"type": "json_object"}
        if streaming:
            payload["stream"] = True
            if self._profile.usage_availability is UsageAvailability.AVAILABLE:
                payload["stream_options"] = {"include_usage": True}
        return payload

    def _merge_leading_system_messages(
        self, messages: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Join the leading instruction prefix into one protocol system message.

        Instruction components are separate Snapshot blocks so the Context Engine can
        version each author, but the provider protocol still receives one stable leading
        system message (the historical single-system contract). Only the leading
        contiguous run is merged: dynamic control blocks keep their own position.
        """

        lead = 0
        while lead < len(messages) and messages[lead].get("role") == self._profile.system_role:
            lead += 1
        if lead <= 1:
            return messages
        merged = {
            "role": self._profile.system_role,
            "content": "\n\n".join(str(message.get("content")) for message in messages[:lead]),
        }
        return [merged, *messages[lead:]]

    def _apply_reasoning(
        self,
        payload: dict[str, Any],
        reasoning: ReasoningConfig,
    ) -> None:
        if not self._profile.supports_reasoning:
            if reasoning.mode is ReasoningMode.ENABLED or reasoning.effort is not None:
                raise ProviderConfigurationError()
            return
        if reasoning.mode is ReasoningMode.ENABLED:
            payload["thinking"] = {"type": "enabled"}
        elif reasoning.mode is ReasoningMode.DISABLED:
            payload["thinking"] = {"type": "disabled"}
        if reasoning.effort is not None:
            payload["reasoning_effort"] = self._map_reasoning_effort(reasoning.effort)

    def _map_reasoning_effort(self, effort: str) -> str:
        efforts = self._profile.reasoning_efforts
        if effort in efforts:
            return effort
        alias = REASONING_EFFORT_ALIASES.get(effort)
        if alias is not None and alias in efforts:
            return alias
        raise ProviderConfigurationError()

    async def _render_message(
        self,
        message: ContextMessage,
        continuations: Mapping[str, ProviderContinuation],
    ) -> dict[str, Any]:
        role = message.role.value
        if role == "system":
            return {"role": self._profile.system_role, "content": message.content}
        if role == "user":
            return {"role": "user", "content": await self._render_user_content(message)}
        if role == "assistant":
            return self._render_assistant_message(message, continuations)
        if role == "tool":
            if message.tool_call_id is None:
                raise ProviderToolCallError(ToolCallErrorReason.TOOL_MESSAGE_ID_MISSING)
            return {
                "role": "tool",
                "tool_call_id": message.tool_call_id,
                "content": message.content,
            }
        raise ProviderProtocolError()

    async def _render_user_content(self, message: ContextMessage) -> str | list[dict[str, Any]]:
        if not message.parts:
            # 无附件时保持既有字符串 content，模型请求字节兼容。
            return message.content
        capabilities = self._profile.capabilities
        blocks: list[dict[str, Any]] = [{"type": "text", "text": message.content}]
        for part in message.parts:
            if isinstance(part, TextPart):
                blocks.append({"type": "text", "text": part.text})
            elif isinstance(part, ImagePart):
                blocks.append(await self._render_image_part(part, capabilities))
            elif isinstance(part, FilePart):
                blocks.append(await self._render_file_part(part, capabilities))
            else:
                raise ProviderProtocolError()
        return blocks

    async def _render_image_part(
        self,
        part: ImagePart,
        capabilities: ProviderCapabilities,
    ) -> dict[str, Any]:
        if not capabilities.supports_image_input:
            raise ModelCapabilityError("image_input")
        reader = current_attachment_reader()
        if reader is None:
            raise ModelCapabilityError("image_input")
        content = await reader.read(part.attachment_id)
        self._require_attachment_mime(part.mime_type, content)
        if len(content.data) > MAX_IMAGE_ATTACHMENT_BYTES:
            raise AttachmentReadError("attachment_too_large")
        return {
            "type": "image_url",
            "image_url": {
                "url": _inline_data_url(part.mime_type, content.data),
                "detail": part.detail or "auto",
            },
        }

    async def _render_file_part(
        self,
        part: FilePart,
        capabilities: ProviderCapabilities,
    ) -> dict[str, Any]:
        if part.mime_type not in capabilities.supported_document_mime_types:
            raise ModelCapabilityError("document_input")
        reader = current_attachment_reader()
        if reader is None:
            raise ModelCapabilityError("document_input")
        content = await reader.read(part.attachment_id)
        self._require_attachment_mime(part.mime_type, content)
        return {
            "type": "file",
            "file": {
                "filename": part.filename,
                "file_data": _inline_data_url(part.mime_type, content.data),
            },
        }

    @staticmethod
    def _require_attachment_mime(expected_mime_type: str, content: AttachmentContent) -> None:
        if content.mime_type.casefold() != expected_mime_type:
            raise AttachmentReadError("attachment_mime_mismatch")

    def _render_assistant_message(
        self,
        message: ContextMessage,
        continuations: Mapping[str, ProviderContinuation],
    ) -> dict[str, Any]:
        continuation: ProviderContinuation | None = None
        if message.continuation_ref is not None:
            continuation = continuations.get(message.continuation_ref)
        if continuation is not None and self._is_compatible_continuation(continuation):
            return self._continuation_replay(continuation, message)
        if message.assistant_tool_calls:
            raise ProviderToolCallError(ToolCallErrorReason.ASSISTANT_CALLS_WITHOUT_CONTINUATION)
        return {"role": "assistant", "content": message.content}

    def _is_compatible_continuation(self, continuation: ProviderContinuation) -> bool:
        return (
            self._profile.supports_reasoning
            and self._profile.reasoning_protocol is not None
            and continuation.provider_id == self.provider_id
            and continuation.protocol == self._profile.reasoning_protocol
        )

    def _continuation_replay(
        self,
        continuation: ProviderContinuation,
        message: ContextMessage,
    ) -> dict[str, Any]:
        payload = continuation.payload
        if set(payload) != _CONTINUATION_PAYLOAD_KEYS:
            raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_PAYLOAD_INVALID)
        content = payload["content"]
        reasoning_content = payload["reasoning_content"]
        raw_calls = payload["tool_calls"]
        if not isinstance(content, str):
            raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_PAYLOAD_INVALID)
        if reasoning_content is not None and not isinstance(reasoning_content, str):
            raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_PAYLOAD_INVALID)
        if not isinstance(raw_calls, (list, tuple)):
            raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_PAYLOAD_INVALID)
        replay_calls: list[dict[str, Any]] = []
        for raw in raw_calls:
            if not isinstance(raw, Mapping) or set(raw) != _TOOL_CALL_KEYS:
                raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_CALLS_INVALID)
            call_id = raw["id"]
            if raw["type"] != "function" or not isinstance(call_id, str) or not call_id:
                raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_CALLS_INVALID)
            function = raw["function"]
            if not isinstance(function, Mapping) or set(function) != _TOOL_FUNCTION_KEYS:
                raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_CALLS_INVALID)
            name = function["name"]
            arguments = function["arguments"]
            if not isinstance(name, str) or not name or not isinstance(arguments, str):
                raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_CALLS_INVALID)
            replay_calls.append(
                {
                    "id": call_id,
                    "type": "function",
                    "function": {"name": name, "arguments": arguments},
                }
            )
        expected_ids = tuple(call.call_id for call in message.assistant_tool_calls)
        if expected_ids != tuple(call["id"] for call in replay_calls):
            raise ProviderToolCallError(ToolCallErrorReason.CONTINUATION_PAIRING_MISMATCH)
        rendered: dict[str, Any] = {"role": "assistant", "content": content}
        if reasoning_content is not None:
            rendered["reasoning_content"] = reasoning_content
        if replay_calls:
            rendered["tool_calls"] = replay_calls
        return rendered

    def _provider_continuation(
        self,
        request: ModelRequest,
        payload: Mapping[str, Any],
    ) -> ProviderContinuation | None:
        if not self._reasoning_enabled(request.reasoning):
            return None
        raw_calls = payload["tool_calls"]
        tool_call_ids = tuple(str(call["id"]) for call in raw_calls)
        return ProviderContinuation(
            ref=request.model_call_id,
            provider_id=self.provider_id,
            protocol=THINKING_PROTOCOL,
            payload=payload,
            tool_call_ids=tool_call_ids,
        )

    def _reasoning_enabled(self, reasoning: ReasoningConfig) -> bool:
        if not self._profile.supports_reasoning:
            return False
        if reasoning.mode is ReasoningMode.ENABLED:
            return True
        if reasoning.mode is ReasoningMode.AUTO:
            return self._profile.reasoning_default_mode is ReasoningMode.ENABLED
        return False

    @staticmethod
    def _tools(definitions: Sequence[ToolDefinitionProjection]) -> list[dict[str, Any]]:
        tools: list[dict[str, Any]] = []
        for index, definition in enumerate(definitions):
            tools.append(
                {
                    "type": "function",
                    "function": {
                        "name": f"tool_{index}",
                        "description": definition.description,
                        "parameters": to_jsonable(definition.input_schema),
                    },
                }
            )
        return tools

    def _decode_response(
        self,
        body: Any,
        definitions: Sequence[ToolDefinitionProjection],
    ) -> tuple[ModelDecision, FinishReason, dict[str, Any]]:
        if not isinstance(body, dict):
            raise ProviderProtocolError()
        choices = body.get("choices")
        if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
            raise ProviderProtocolError()
        choice = choices[0]
        message = choice.get("message")
        if not isinstance(message, dict):
            raise ProviderProtocolError()
        raw_finish = choice.get("finish_reason")
        if not isinstance(raw_finish, str):
            raise ProviderProtocolError()
        raw_calls = message.get("tool_calls", [])
        if not isinstance(raw_calls, list):
            raise ProviderProtocolError()
        content = message.get("content")
        if content is not None and not isinstance(content, str):
            raise ProviderProtocolError()
        raw_reasoning = message.get("reasoning_content")
        if raw_reasoning is not None and not isinstance(raw_reasoning, str):
            raise ProviderProtocolError()
        continuation_payload: dict[str, Any] = {
            "content": content if content is not None else "",
            "reasoning_content": raw_reasoning,
            "tool_calls": [],
        }
        if raw_finish == "tool_calls":
            proposals = self._parse_tool_calls(raw_calls, definitions)
            if not proposals:
                raise ProviderToolCallError(ToolCallErrorReason.EMPTY_CALLS)
            continuation_payload["tool_calls"] = self._normalized_tool_calls(raw_calls)
            return (
                ModelDecision(kind=DecisionKind.INVOKE, proposals=proposals),
                FinishReason.TOOL_PROPOSALS,
                continuation_payload,
            )
        if raw_calls:
            raise ProviderProtocolError()
        reason = self._map_finish_reason(raw_finish)
        refusal = message.get("refusal")
        if refusal is not None and not isinstance(refusal, str):
            raise ProviderProtocolError()
        disposition = (
            Disposition.REFUSED
            if refusal or reason is FinishReason.CONTENT_FILTER
            else Disposition.ANSWERED
        )
        text = refusal if refusal else content or ""
        return (
            ModelDecision(
                kind=DecisionKind.FINAL,
                final=FinalAnswer(disposition=disposition, content=text),
            ),
            reason,
            continuation_payload,
        )

    @staticmethod
    def _normalized_tool_calls(raw_calls: Sequence[Any]) -> list[dict[str, Any]]:
        normalized: list[dict[str, Any]] = []
        for raw in raw_calls:
            function = raw["function"]
            normalized.append(
                {
                    "id": raw["id"],
                    "type": "function",
                    "function": {
                        "name": function["name"],
                        "arguments": function["arguments"],
                    },
                }
            )
        return normalized

    def _parse_tool_calls(
        self,
        raw_calls: Sequence[Any],
        definitions: Sequence[ToolDefinitionProjection],
    ) -> tuple[ToolProposal, ...]:
        if not raw_calls or not definitions:
            raise ProviderToolCallError(ToolCallErrorReason.EMPTY_CALLS)
        if len(raw_calls) > 1 and not self._profile.supports_parallel_tool_calls:
            raise ProviderToolCallError(ToolCallErrorReason.PARALLEL_UNSUPPORTED)
        proposals: list[ToolProposal] = []
        seen_ids: set[str] = set()
        for raw in raw_calls:
            if not isinstance(raw, dict):
                raise ProviderToolCallError(ToolCallErrorReason.CALL_NOT_OBJECT)
            call_id = raw.get("id")
            if not isinstance(call_id, str) or not call_id or call_id in seen_ids:
                raise ProviderToolCallError(ToolCallErrorReason.CALL_ID_INVALID)
            seen_ids.add(call_id)
            if raw.get("type", "function") != "function":
                raise ProviderToolCallError(ToolCallErrorReason.CALL_TYPE_INVALID)
            function = raw.get("function")
            if not isinstance(function, dict):
                raise ProviderToolCallError(ToolCallErrorReason.FUNCTION_NOT_OBJECT)
            name = function.get("name")
            if isinstance(name, str):
                name = name.strip()
            if not isinstance(name, str) or not name.startswith("tool_"):
                LOGGER.warning(
                    "provider tool call name invalid: %r (definitions=%d)",
                    name if isinstance(name, str) else type(name).__name__,
                    len(definitions),
                )
                raise ProviderToolCallError(ToolCallErrorReason.NAME_INVALID)
            try:
                definition_index = int(name[5:])
            except ValueError:
                LOGGER.warning(
                    "provider tool call name invalid: %r (definitions=%d)",
                    name,
                    len(definitions),
                )
                raise ProviderToolCallError(ToolCallErrorReason.NAME_INVALID) from None
            if (
                definition_index < 0
                or definition_index >= len(definitions)
                or name != f"tool_{definition_index}"
            ):
                LOGGER.warning(
                    "provider tool call name invalid: %r (definitions=%d)",
                    name,
                    len(definitions),
                )
                raise ProviderToolCallError(ToolCallErrorReason.NAME_INVALID)
            arguments_text = function.get("arguments")
            if not isinstance(arguments_text, str):
                raise ProviderToolCallError(ToolCallErrorReason.ARGUMENTS_NOT_STRING)
            definition = definitions[definition_index]
            # 参数只做结构解析：schema 默认值、边界与策略由 Runtime 的
            # ToolExecutor.prepare() 负责。那里的违规会变成可恢复的 REJECTED
            # 工具结果回灌给模型，而不是让整个 Run 失败。
            try:
                proposals.append(
                    ToolProposal(
                        proposal_id=call_id,
                        capability_id=definition.capability_id,
                        capability_version=definition.capability_version,
                        action_id=definition.action_id,
                        arguments=self._parse_arguments(arguments_text),
                    )
                )
            except ContractError:
                raise ProviderToolCallError(ToolCallErrorReason.ARGUMENTS_UNDELIVERABLE) from None
        return tuple(proposals)

    def _proposals_from_buffers(
        self,
        calls: Mapping[int, _ToolCallBuffer],
        definitions: Sequence[ToolDefinitionProjection],
    ) -> tuple[ToolProposal, ...]:
        if not calls:
            raise ProviderProtocolError()
        return self._parse_tool_calls(self._tool_calls_payload(calls), definitions)

    @staticmethod
    def _tool_calls_payload(calls: Mapping[int, _ToolCallBuffer]) -> list[dict[str, Any]]:
        payload: list[dict[str, Any]] = []
        for index in sorted(calls):
            call = calls[index]
            payload.append(
                {
                    "id": call.call_id,
                    "type": "function",
                    "function": {
                        "name": call.name.getvalue(),
                        "arguments": call.arguments.getvalue(),
                    },
                }
            )
        return payload

    @staticmethod
    def _parse_arguments(value: str) -> Mapping[str, Any]:
        if len(value.encode("utf-8")) > MAX_TOOL_ARGUMENT_BYTES:
            raise ProviderToolCallError(ToolCallErrorReason.ARGUMENTS_TOO_LARGE)
        try:
            parsed = json.loads(value)
        except (ValueError, RecursionError):
            raise ProviderToolCallError(ToolCallErrorReason.ARGUMENTS_INVALID) from None
        if not isinstance(parsed, dict):
            raise ProviderToolCallError(ToolCallErrorReason.ARGUMENTS_INVALID)
        try:
            check_payload_limit(parsed, limit=MAX_TOOL_ARGUMENT_BYTES, label="tool arguments")
        except ContractError:
            raise ProviderToolCallError(ToolCallErrorReason.ARGUMENTS_TOO_LARGE) from None
        return parsed

    def _append_tool_deltas(
        self,
        calls: dict[int, _ToolCallBuffer],
        raw_deltas: Any,
    ) -> int:
        if raw_deltas is None:
            return 0
        if not isinstance(raw_deltas, list):
            raise ProviderToolCallError(ToolCallErrorReason.DELTA_NOT_OBJECT)
        content_bytes = 0
        for delta in raw_deltas:
            if not isinstance(delta, dict):
                raise ProviderToolCallError(ToolCallErrorReason.DELTA_NOT_OBJECT)
            index = delta.get("index")
            try:
                require_int(index, "tool call index", minimum=0)
            except ContractValidationError:
                raise ProviderToolCallError(ToolCallErrorReason.DELTA_INDEX_INVALID) from None
            if index in calls:
                call = calls[index]
            else:
                if index != len(calls) or len(calls) >= MAX_MODEL_TOOL_PROPOSALS:
                    raise ProviderToolCallError(ToolCallErrorReason.DELTA_INDEX_OUT_OF_ORDER)
                call = calls[index] = _ToolCallBuffer()
            call_id = delta.get("id")
            if call_id is not None:
                if not isinstance(call_id, str) or not call_id:
                    raise ProviderToolCallError(ToolCallErrorReason.DELTA_ID_INVALID)
                if call.call_id is not None:
                    if call.call_id != call_id:
                        raise ProviderToolCallError(ToolCallErrorReason.DELTA_ID_CONFLICT)
                elif any(other.call_id == call_id for other in calls.values() if other is not call):
                    raise ProviderToolCallError(ToolCallErrorReason.DELTA_ID_CONFLICT)
                call.call_id = call_id
            elif call.call_id is None:
                raise ProviderToolCallError(ToolCallErrorReason.DELTA_ID_INVALID)
            call_type = delta.get("type")
            if call_type is not None and call_type != "function":
                raise ProviderToolCallError(ToolCallErrorReason.DELTA_TYPE_INVALID)
            function = delta.get("function")
            if function is None:
                function = {}
            if not isinstance(function, dict):
                raise ProviderToolCallError(ToolCallErrorReason.DELTA_FUNCTION_INVALID)
            name = function.get("name")
            arguments = function.get("arguments", "")
            if name is not None:
                if not isinstance(name, str):
                    raise ProviderToolCallError(ToolCallErrorReason.DELTA_FUNCTION_INVALID)
                existing_name = call.name.getvalue()
                if not existing_name:
                    call.name.write(name)
                    content_bytes += len(name.encode("utf-8"))
                elif existing_name != name:
                    raise ProviderToolCallError(ToolCallErrorReason.DELTA_NAME_CONFLICT)
            if not isinstance(arguments, str):
                raise ProviderToolCallError(ToolCallErrorReason.DELTA_ARGUMENTS_INVALID)
            argument_bytes = len(arguments.encode("utf-8"))
            if call.argument_bytes + argument_bytes > MAX_TOOL_ARGUMENT_BYTES:
                raise ProviderToolCallError(ToolCallErrorReason.DELTA_ARGUMENTS_TOO_LARGE)
            call.arguments.write(arguments)
            call.argument_bytes += argument_bytes
            content_bytes += argument_bytes
        return content_bytes

    @staticmethod
    def _decode_usage(raw_usage: Any) -> ModelUsage | None:
        """统一解码流式与非流式 usage；同一字段只计一次，缺失保持未知。"""

        if raw_usage is None:
            return None
        if not isinstance(raw_usage, dict):
            raise ProviderProtocolError()
        prompt_details = raw_usage.get("prompt_tokens_details", {})
        if prompt_details is None:
            prompt_details = {}
        if not isinstance(prompt_details, dict):
            raise ProviderProtocolError()
        completion_details = raw_usage.get("completion_tokens_details", {})
        if completion_details is None:
            completion_details = {}
        if not isinstance(completion_details, dict):
            raise ProviderProtocolError()
        input_tokens = raw_usage.get("prompt_tokens")
        output_tokens = raw_usage.get("completion_tokens")
        total_tokens = raw_usage.get("total_tokens")
        derived_fields: list[str] = []
        if (
            total_tokens is None
            and isinstance(input_tokens, int)
            and not isinstance(input_tokens, bool)
            and isinstance(output_tokens, int)
            and not isinstance(output_tokens, bool)
        ):
            total_tokens = input_tokens + output_tokens
            derived_fields.append("total_tokens")
        cache_read_tokens = prompt_details.get("cached_tokens")
        if cache_read_tokens is None:
            # DeepSeek 在顶层报告缓存命中；与 OpenAI 嵌套字段等义，只取一次。
            cache_read_tokens = raw_usage.get("prompt_cache_hit_tokens")
        cache_miss_tokens = prompt_details.get("cache_miss_tokens")
        if cache_miss_tokens is None:
            cache_miss_tokens = raw_usage.get("prompt_cache_miss_tokens")
        provider_usage = {
            path: value
            for path, value in (
                ("prompt_tokens", input_tokens),
                ("completion_tokens", output_tokens),
                ("total_tokens", raw_usage.get("total_tokens")),
                ("prompt_tokens_details.cached_tokens", prompt_details.get("cached_tokens")),
                (
                    "prompt_tokens_details.cache_write_tokens",
                    prompt_details.get("cache_write_tokens"),
                ),
                (
                    "prompt_tokens_details.cache_miss_tokens",
                    prompt_details.get("cache_miss_tokens"),
                ),
                ("prompt_cache_hit_tokens", raw_usage.get("prompt_cache_hit_tokens")),
                ("prompt_cache_miss_tokens", raw_usage.get("prompt_cache_miss_tokens")),
                (
                    "completion_tokens_details.reasoning_tokens",
                    completion_details.get("reasoning_tokens"),
                ),
            )
            if value is not None
        }
        try:
            return ModelUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cache_read_tokens=cache_read_tokens,
                cache_write_tokens=prompt_details.get("cache_write_tokens"),
                cache_miss_tokens=cache_miss_tokens,
                reasoning_tokens=completion_details.get("reasoning_tokens"),
                cost_usd_micros=raw_usage.get("cost_usd_micros"),
                total_tokens=total_tokens,
                derived_fields=tuple(derived_fields),
                provider_usage=provider_usage,
            )
        except ContractValidationError:
            raise ProviderProtocolError() from None

    @staticmethod
    def _decode_stream_json_object(value: str) -> dict[str, Any]:
        try:
            payload = json.loads(value)
        except Exception:
            raise ProviderStreamProtocolError() from None
        if not isinstance(payload, dict):
            raise ProviderStreamProtocolError()
        return payload

    @staticmethod
    def _map_finish_reason(value: str, *, has_tools: bool = False) -> FinishReason:
        reasons = {
            "stop": FinishReason.STOP,
            "tool_calls": FinishReason.TOOL_PROPOSALS,
            "length": FinishReason.LENGTH,
            "content_filter": FinishReason.CONTENT_FILTER,
        }
        reason = reasons.get(value)
        if reason is None or (reason is FinishReason.TOOL_PROPOSALS and not has_tools):
            raise ProviderProtocolError()
        return reason

    @staticmethod
    def _headers(*, streaming: bool) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if streaming else "application/json",
        }

    def _headers_for_request(self, *, streaming: bool) -> dict[str, str]:
        headers = self._headers(streaming=streaming)
        headers["Authorization"] = f"Bearer {self._config.api_key}"
        return headers

    @staticmethod
    def _safe_error_code(error: Exception) -> str:
        if isinstance(error, ProviderError):
            return error.safe_code
        if isinstance(error, httpx.TimeoutException):
            return ProviderTimeoutError.safe_code
        if isinstance(error, httpx.TransportError):
            return ProviderTransportError.safe_code
        return ProviderProtocolError.safe_code

    async def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status < 400:
            return
        if status in {401, 403}:
            raise ProviderAuthenticationError(status)
        if status == 429:
            raise ProviderRateLimitError(status)
        if status in {408, 504}:
            raise ProviderTimeoutError()
        if status >= 500:
            raise ProviderUnavailableError()
        if status == 400:
            raise self._classify_bad_request(await self._error_body(response))
        raise ProviderRequestError(status)

    @staticmethod
    async def _error_body(response: httpx.Response) -> bytes:
        try:
            if getattr(response, "is_stream_consumed", True):
                return response.content[:MAX_PROVIDER_ERROR_BODY_BYTES]
            chunks: list[bytes] = []
            size = 0
            async for chunk in response.aiter_bytes():
                chunks.append(chunk)
                size += len(chunk)
                if size >= MAX_PROVIDER_ERROR_BODY_BYTES:
                    break
            return b"".join(chunks)[:MAX_PROVIDER_ERROR_BODY_BYTES]
        except Exception:
            return b""

    @staticmethod
    def _classify_bad_request(body: bytes) -> ProviderRequestError:
        message: str | None = None
        error_type: str | None = None
        try:
            parsed = json.loads(body.decode("utf-8", errors="ignore"))
        except Exception:
            parsed = None
        if _is_context_length_error(
            parsed if parsed is not None else body.decode("utf-8", "ignore")
        ):
            return ProviderContextLengthExceededError(400)
        if isinstance(parsed, dict):
            error = parsed.get("error")
            if isinstance(error, dict):
                raw_message = error.get("message")
                raw_type = error.get("type")
                message = raw_message if isinstance(raw_message, str) else None
                error_type = raw_type if isinstance(raw_type, str) else None
        if message is not None:
            folded = message.casefold()
            if "reasoning_content" in folded and "passed back" in folded:
                return ProviderReasoningContinuationError(400)
        if error_type == "invalid_request_error":
            return ProviderRequestInvalidError(400)
        return ProviderRequestError(400)


def _is_context_length_error(value: object) -> bool:
    """Detect an explicit provider context-window overflow marker in an error payload."""

    if isinstance(value, str):
        folded = value.casefold()
        if folded == CONTEXT_LENGTH_ERROR_CODE:
            return True
        return any(marker in folded for marker in _CONTEXT_LENGTH_MESSAGE_MARKERS)
    if isinstance(value, Mapping):
        for key in ("code", "type"):
            marker = value.get(key)
            if isinstance(marker, str) and marker.casefold() == CONTEXT_LENGTH_ERROR_CODE:
                return True
        for key in ("message", "error", "detail"):
            nested = value.get(key)
            if isinstance(nested, (str, Mapping)) and _is_context_length_error(nested):
                return True
    if isinstance(value, (list, tuple)):
        return any(_is_context_length_error(item) for item in value)
    return False


__all__ = [
    "ChatCompletionsConfig",
    "ChatCompletionsFeatureProfile",
    "ChatCompletionsModelGateway",
]
