"""Safe, provider-neutral failure categories for HTTP model adapters."""

from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from harness_core.contracts.models import ModelRequestEvidence


class ProviderError(RuntimeError):
    safe_code = "provider_error"
    # 内部请求证据：随失败异常交回 Runtime 写入 Journal，不进入公开 payload。
    request_evidence: ModelRequestEvidence | None = None

    def __init__(self) -> None:
        super().__init__(self.safe_code)

    def with_request_evidence(self, evidence: ModelRequestEvidence) -> ProviderError:
        self.request_evidence = evidence
        return self


class ProviderConfigurationError(ProviderError):
    safe_code = "provider_configuration_error"


class ProviderRequestError(ProviderError):
    safe_code = "provider_request_failed"

    def __init__(self, status_code: int) -> None:
        if isinstance(status_code, bool) or not isinstance(status_code, int):
            raise TypeError("status_code must be an integer")
        self.status_code = status_code
        self.safe_code = f"provider_http_{status_code}"
        super().__init__()


class ProviderAuthenticationError(ProviderRequestError):
    safe_code = "provider_authentication_failed"

    def __init__(self, status_code: int) -> None:
        ProviderError.__init__(self)
        self.status_code = status_code


class ProviderRateLimitError(ProviderRequestError):
    safe_code = "provider_rate_limited"

    def __init__(self, status_code: int = 429) -> None:
        ProviderError.__init__(self)
        self.status_code = status_code


class ProviderRequestInvalidError(ProviderRequestError):
    safe_code = "provider_request_invalid"

    def __init__(self, status_code: int) -> None:
        ProviderError.__init__(self)
        self.status_code = status_code


class ProviderContextLengthExceededError(ProviderRequestError):
    """The provider rejected a request because it exceeds the model context window."""

    safe_code = "context_length_exceeded"

    def __init__(self, status_code: int = 400) -> None:
        ProviderError.__init__(self)
        self.status_code = status_code


class ProviderReasoningContinuationError(ProviderRequestError):
    safe_code = "provider_reasoning_continuation_incomplete"

    def __init__(self, status_code: int) -> None:
        ProviderError.__init__(self)
        self.status_code = status_code


class ProviderTimeoutError(ProviderError):
    safe_code = "provider_timeout"


class ProviderTransportError(ProviderError):
    safe_code = "provider_transport_error"


class ProviderUnavailableError(ProviderError):
    safe_code = "provider_unavailable"


class ProviderProtocolError(ProviderError):
    safe_code = "provider_protocol_error"


class ProviderStreamProtocolError(ProviderProtocolError):
    safe_code = "provider_stream_protocol_error"


class ProviderStreamLimitExceededError(ProviderProtocolError):
    """The local adapter stopped a stream that exceeded its bounded budget."""

    safe_code = "provider_stream_limit_exceeded"

    def __init__(self, *, limit: str, frames: int, content_bytes: int) -> None:
        if limit not in {"frames", "bytes"}:
            raise ValueError("limit must be 'frames' or 'bytes'")
        if isinstance(frames, bool) or not isinstance(frames, int) or frames < 0:
            raise ValueError("frames must be a non-negative integer")
        if (
            isinstance(content_bytes, bool)
            or not isinstance(content_bytes, int)
            or content_bytes < 0
        ):
            raise ValueError("content_bytes must be a non-negative integer")
        self.limit = limit
        self.frames = frames
        self.content_bytes = content_bytes
        super().__init__()


class ToolCallErrorReason(StrEnum):
    """Local-only diagnostic labels for :class:`ProviderToolCallError`.

    The reason never leaves the adapter process: failure payloads and events
    carry only ``safe_code``. It exists so operators can tell which structural
    check rejected a provider tool call without persisting provider content.
    """

    EMPTY_CALLS = "empty_calls"
    PARALLEL_UNSUPPORTED = "parallel_unsupported"
    CALL_NOT_OBJECT = "call_not_object"
    CALL_ID_INVALID = "call_id_invalid"
    CALL_TYPE_INVALID = "call_type_invalid"
    FUNCTION_NOT_OBJECT = "function_not_object"
    NAME_INVALID = "name_invalid"
    ARGUMENTS_NOT_STRING = "arguments_not_string"
    ARGUMENTS_INVALID = "arguments_invalid"
    ARGUMENTS_TOO_LARGE = "arguments_too_large"
    ARGUMENTS_UNDELIVERABLE = "arguments_undeliverable"
    DELTA_NOT_OBJECT = "delta_not_object"
    DELTA_INDEX_INVALID = "delta_index_invalid"
    DELTA_INDEX_OUT_OF_ORDER = "delta_index_out_of_order"
    DELTA_ID_INVALID = "delta_id_invalid"
    DELTA_ID_CONFLICT = "delta_id_conflict"
    DELTA_TYPE_INVALID = "delta_type_invalid"
    DELTA_FUNCTION_INVALID = "delta_function_invalid"
    DELTA_NAME_CONFLICT = "delta_name_conflict"
    DELTA_ARGUMENTS_INVALID = "delta_arguments_invalid"
    DELTA_ARGUMENTS_TOO_LARGE = "delta_arguments_too_large"
    TOOL_MESSAGE_ID_MISSING = "tool_message_id_missing"
    ASSISTANT_CALLS_WITHOUT_CONTINUATION = "assistant_calls_without_continuation"
    CONTINUATION_PAYLOAD_INVALID = "continuation_payload_invalid"
    CONTINUATION_CALLS_INVALID = "continuation_calls_invalid"
    CONTINUATION_PAIRING_MISMATCH = "continuation_pairing_mismatch"
    DECODE_CALLS_WITHOUT_TOOL_FINISH = "decode_calls_without_tool_finish"


class ProviderToolCallError(ProviderProtocolError):
    safe_code = "provider_tool_call_invalid"

    def __init__(self, reason: ToolCallErrorReason) -> None:
        super().__init__()
        self.reason = reason


class ProviderResponseIncompleteError(ProviderProtocolError):
    safe_code = "provider_response_incomplete"


__all__ = [
    "ProviderAuthenticationError",
    "ProviderConfigurationError",
    "ProviderContextLengthExceededError",
    "ProviderError",
    "ProviderProtocolError",
    "ProviderRateLimitError",
    "ProviderReasoningContinuationError",
    "ProviderRequestError",
    "ProviderRequestInvalidError",
    "ProviderResponseIncompleteError",
    "ProviderStreamLimitExceededError",
    "ProviderStreamProtocolError",
    "ProviderTimeoutError",
    "ProviderToolCallError",
    "ProviderTransportError",
    "ProviderUnavailableError",
    "ToolCallErrorReason",
]
