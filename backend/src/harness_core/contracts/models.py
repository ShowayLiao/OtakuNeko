"""Model Gateway 契约：模型无关的请求、Decision、流事件与能力声明。

模型只提出 ``final`` 或 ``invoke`` 两种 Decision；Gateway 不执行工具、不签发
权限、不推进 Run。流式工具参数必须完整组装后才能形成提议。
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from .codec import (
    CURRENT_SCHEMA_VERSION,
    MAX_TOOL_ARGUMENT_BYTES,
    ContractValidationError,
    check_payload_limit,
    freeze_json_object,
    reject_unknown_fields,
    require_bool,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_int,
    require_optional_str,
    require_sequence,
    require_supported_version,
    to_jsonable,
    validate_utc_timestamp,
)
from .context import ContextMessage
from .events import assert_safe_public_payload
from .execution import assert_no_authority_fields
from .reasoning import ProviderContinuation, ReasoningCapabilities, ReasoningConfig
from .tools import ToolDefinitionProjection

PROVIDER_FEATURE_NAMES: frozenset[str] = frozenset(
    {
        "tools",
        "stream",
        "structured_output",
        "parallel_tool_calls",
        "image_input",
        "document_input",
    }
)
MAX_PUBLIC_MODEL_TEXT_DELTA_BYTES = 4_096
_MAX_SUPPORTED_DOCUMENT_MIME_TYPES = 8


def _require_document_mime_types(value: object) -> tuple[str, ...]:
    items = tuple(require_sequence(value, "supported_document_mime_types"))
    if len(items) > _MAX_SUPPORTED_DOCUMENT_MIME_TYPES:
        raise ContractValidationError("supported_document_mime_types exceeds the allowed count")
    mime_types: list[str] = []
    for item in items:
        mime_type = require_non_empty_str(item, "supported_document_mime_types[]").casefold()
        if mime_type in mime_types:
            raise ContractValidationError("supported_document_mime_types must be unique")
        mime_types.append(mime_type)
    return tuple(mime_types)


def _validate_public_model_stream_text(text: object) -> None:
    if not isinstance(text, str):
        raise ContractValidationError("text must be a string")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError as error:
        raise ContractValidationError("text must be valid UTF-8") from error
    if size > MAX_PUBLIC_MODEL_TEXT_DELTA_BYTES:
        raise ContractValidationError("text delta exceeds the public byte limit")


class FinishReason(StrEnum):
    STOP = "stop"
    TOOL_PROPOSALS = "tool_proposals"
    LENGTH = "length"
    CONTENT_FILTER = "content_filter"
    ERROR = "error"
    UNKNOWN = "unknown"


class Disposition(StrEnum):
    ANSWERED = "answered"
    REFUSED = "refused"


class DecisionKind(StrEnum):
    FINAL = "final"
    INVOKE = "invoke"


class UsageAvailability(StrEnum):
    AVAILABLE = "available"
    UNAVAILABLE = "unavailable"
    UNKNOWN = "unknown"


class StreamEventKind(StrEnum):
    TEXT_DELTA = "text_delta"
    TOOL_PROPOSAL_DELTA = "tool_proposal_delta"
    COMPLETED = "completed"
    FAILED = "failed"


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolProposal:
    """模型提出的工具调用；参数是不可信数据，不得携带身份字段。"""

    proposal_id: str
    capability_id: str
    capability_version: str
    action_id: str
    arguments: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("proposal_id", "capability_id", "capability_version", "action_id"):
            require_non_empty_str(getattr(self, name), name)
        arguments = require_mapping(self.arguments, "arguments")
        assert_no_authority_fields(arguments, label="tool proposal arguments")
        check_payload_limit(
            arguments, limit=MAX_TOOL_ARGUMENT_BYTES, label="tool proposal arguments"
        )
        object.__setattr__(
            self, "arguments", freeze_json_object(arguments, label="tool proposal arguments")
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "proposal_id": self.proposal_id,
            "capability_id": self.capability_id,
            "capability_version": self.capability_version,
            "action_id": self.action_id,
            "arguments": to_jsonable(self.arguments),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ToolProposal:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "proposal_id",
                "capability_id",
                "capability_version",
                "action_id",
                "arguments",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            proposal_id=data.get("proposal_id"),
            capability_id=data.get("capability_id"),
            capability_version=data.get("capability_version"),
            action_id=data.get("action_id"),
            arguments=require_mapping(data.get("arguments", {}), "arguments"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class FinalAnswer:
    disposition: Disposition
    content: str
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        if not isinstance(self.disposition, Disposition):
            raise ContractValidationError("disposition must be a Disposition")
        if not isinstance(self.content, str):
            raise ContractValidationError("answer content must be a string")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "disposition": self.disposition.value,
            "content": self.content,
        }

    @classmethod
    def from_dict(cls, data: Any) -> FinalAnswer:
        reject_unknown_fields(data, {"schema_version", "disposition", "content"})
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            disposition=Disposition(require_non_empty_str(data.get("disposition"), "disposition")),
            content=data.get("content"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelDecision:
    """受支持的两种语义：``final`` 或 ``invoke``。"""

    kind: DecisionKind
    final: FinalAnswer | None = None
    proposals: tuple[ToolProposal, ...] = ()
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        if not isinstance(self.kind, DecisionKind):
            raise ContractValidationError("kind must be a DecisionKind")
        proposals = require_sequence(self.proposals, "proposals")
        if not all(isinstance(proposal, ToolProposal) for proposal in proposals):
            raise ContractValidationError("proposals must contain ToolProposal")
        object.__setattr__(self, "proposals", tuple(proposals))
        if self.kind is DecisionKind.FINAL:
            if not isinstance(self.final, FinalAnswer):
                raise ContractValidationError("final decision requires FinalAnswer")
            if self.proposals:
                raise ContractValidationError("final decision must not carry proposals")
        else:
            if self.final is not None:
                raise ContractValidationError("invoke decision must not carry a final answer")
            if not self.proposals:
                raise ContractValidationError("invoke decision requires at least one proposal")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "kind": self.kind.value,
            "final": None if self.final is None else self.final.to_dict(),
            "proposals": [proposal.to_dict() for proposal in self.proposals],
        }

    @classmethod
    def from_dict(cls, data: Any) -> ModelDecision:
        reject_unknown_fields(data, {"schema_version", "kind", "final", "proposals"})
        raw_final = data.get("final")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            kind=DecisionKind(require_non_empty_str(data.get("kind"), "kind")),
            final=None
            if raw_final is None
            else FinalAnswer.from_dict(require_mapping(raw_final, "final")),
            proposals=tuple(
                ToolProposal.from_dict(require_mapping(item, "proposal"))
                for item in require_sequence(data.get("proposals", []), "proposals")
            ),
        )


_USAGE_PROVIDER_FIELDS = frozenset(
    {
        "prompt_tokens",
        "completion_tokens",
        "total_tokens",
        "prompt_tokens_details.cached_tokens",
        "prompt_tokens_details.cache_write_tokens",
        "prompt_tokens_details.cache_miss_tokens",
        "prompt_cache_hit_tokens",
        "prompt_cache_miss_tokens",
        "completion_tokens_details.reasoning_tokens",
    }
)
_DERIVED_USAGE_FIELDS = frozenset({"total_tokens"})


def _freeze_provider_usage(value: object) -> Mapping[str, Any]:
    usage = require_mapping(value, "provider_usage")
    if set(usage) - _USAGE_PROVIDER_FIELDS:
        raise ContractValidationError("provider_usage contains fields outside the safe allowlist")
    for name, count in usage.items():
        require_int(count, f"provider_usage.{name}", minimum=0)
    return freeze_json_object(usage, label="provider_usage")


def _require_usage_derived_fields(value: object) -> tuple[str, ...]:
    derived: list[str] = []
    for item in require_sequence(value, "derived_fields"):
        name = require_non_empty_str(item, "derived_fields[]")
        if name not in _DERIVED_USAGE_FIELDS:
            raise ContractValidationError("derived_fields contains an unsupported field")
        derived.append(name)
    return tuple(derived)


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelUsage:
    """未知 usage 保留 ``None``，不得替换为 0。"""

    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cache_miss_tokens: int | None = None
    reasoning_tokens: int | None = None
    cost_usd_micros: int | None = None
    # Provider 明确报告的 total；缺失时为 ``None``。仅当 input/output 都实报且
    # 协议保证可加时才由 Adapter 推导，并在 ``derived_fields`` 中标注。
    total_tokens: int | None = None
    derived_fields: tuple[str, ...] = ()
    # Adapter 白名单内的原始 provider usage 字段（内部证据，不进入公开投影）。
    provider_usage: Mapping[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        require_optional_int(self.input_tokens, "input_tokens", minimum=0)
        require_optional_int(self.output_tokens, "output_tokens", minimum=0)
        require_optional_int(self.cache_read_tokens, "cache_read_tokens", minimum=0)
        require_optional_int(self.cache_write_tokens, "cache_write_tokens", minimum=0)
        require_optional_int(self.cache_miss_tokens, "cache_miss_tokens", minimum=0)
        require_optional_int(self.reasoning_tokens, "reasoning_tokens", minimum=0)
        require_optional_int(self.cost_usd_micros, "cost_usd_micros", minimum=0)
        require_optional_int(self.total_tokens, "total_tokens", minimum=0)
        if self.input_tokens is not None:
            cache_tokens = sum(
                value
                for value in (
                    self.cache_read_tokens,
                    self.cache_write_tokens,
                    self.cache_miss_tokens,
                )
                if value is not None
            )
            if cache_tokens > self.input_tokens:
                raise ContractValidationError("cache token breakdown cannot exceed input_tokens")
        object.__setattr__(
            self, "derived_fields", _require_usage_derived_fields(self.derived_fields)
        )
        object.__setattr__(self, "provider_usage", _freeze_provider_usage(self.provider_usage))

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "cache_read_tokens": self.cache_read_tokens,
            "cache_write_tokens": self.cache_write_tokens,
            "cache_miss_tokens": self.cache_miss_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "cost_usd_micros": self.cost_usd_micros,
        }
        # 新字段按需附带，保持既有 7 键 dict 形状与旧事件兼容。
        if self.total_tokens is not None:
            data["total_tokens"] = self.total_tokens
        if self.derived_fields:
            data["derived_fields"] = list(self.derived_fields)
        if self.provider_usage:
            data["provider_usage"] = to_jsonable(self.provider_usage)
        return data

    def to_public_dict(self) -> dict[str, int]:
        """公开投影只保留可公布的 token 计数；未知字段保持缺省。"""

        data: dict[str, int] = {}
        for name in (
            "input_tokens",
            "output_tokens",
            "total_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "cache_miss_tokens",
        ):
            value = getattr(self, name)
            if value is not None:
                data[name] = value
        return data

    @classmethod
    def from_dict(cls, data: Any) -> ModelUsage:
        reject_unknown_fields(
            data,
            {
                "input_tokens",
                "output_tokens",
                "cache_read_tokens",
                "cache_write_tokens",
                "cache_miss_tokens",
                "reasoning_tokens",
                "cost_usd_micros",
                "total_tokens",
                "derived_fields",
                "provider_usage",
            },
        )
        return cls(
            input_tokens=data.get("input_tokens"),
            output_tokens=data.get("output_tokens"),
            cache_read_tokens=data.get("cache_read_tokens"),
            cache_write_tokens=data.get("cache_write_tokens"),
            cache_miss_tokens=data.get("cache_miss_tokens"),
            reasoning_tokens=data.get("reasoning_tokens"),
            cost_usd_micros=data.get("cost_usd_micros"),
            total_tokens=data.get("total_tokens"),
            derived_fields=tuple(data.get("derived_fields") or ()),
            provider_usage=data.get("provider_usage") or {},
        )


# Evidence parameter names are embedded in Journal event payloads under
# ``request_evidence.request_parameters``, so they must never collide with the
# public payload key-name guard in ``harness_core.contracts.events``. The wire
# ``thinking`` flag is therefore recorded as the normalized ``thinking_mode``.
_EVIDENCE_REQUEST_PARAMETER_NAMES = frozenset(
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
_EVIDENCE_TIMING_CLOCK = "monotonic_perf_counter"
_EVIDENCE_TTFT_DEFINITION = "first_text_refusal_or_tool_increment"
_PROMPT_CACHE_KEY_SCOPES = frozenset({"run", "session"})
_RESPONSE_FORMAT_MODES = frozenset({"json_schema", "json_object"})
_MODEL_REQUEST_EVIDENCE_FIELDS = frozenset(
    {
        "schema_version",
        "request_hash",
        "messages_hash",
        "provider_id",
        "model_id",
        "streaming",
        "system_prompt_hash",
        "tools_hash",
        "output_token_limit",
        "prompt_cache_key_scope",
        "prompt_cache_key_digest",
        "response_format",
        "request_parameters",
        "timing_clock",
        "ttft_definition",
    }
)


def _require_lower_sha256(value: object, name: str) -> str:
    digest = require_non_empty_str(value, name)
    if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
        raise ContractValidationError(f"{name} must be a lowercase sha256 hex digest")
    return digest


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelRequestEvidence:
    """Adapter 在真实传输边界产出的内部请求证据，不进入公开投影。

    ``request_hash`` 必须来自实际发送的线上字节；``messages_hash`` 等分段哈希
    来自同一份渲染结果，用于证明比较的是同一请求内容。
    """

    request_hash: str
    messages_hash: str
    provider_id: str
    model_id: str
    streaming: bool
    system_prompt_hash: str | None = None
    tools_hash: str | None = None
    output_token_limit: int | None = None
    prompt_cache_key_scope: str | None = None
    prompt_cache_key_digest: str | None = None
    response_format: str | None = None
    request_parameters: Mapping[str, Any] = field(default_factory=dict)
    timing_clock: str = _EVIDENCE_TIMING_CLOCK
    ttft_definition: str = _EVIDENCE_TTFT_DEFINITION
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        _require_lower_sha256(self.request_hash, "request_hash")
        _require_lower_sha256(self.messages_hash, "messages_hash")
        for name in ("provider_id", "model_id", "timing_clock", "ttft_definition"):
            require_non_empty_str(getattr(self, name), name)
        require_bool(self.streaming, "streaming")
        if self.system_prompt_hash is not None:
            _require_lower_sha256(self.system_prompt_hash, "system_prompt_hash")
        if self.tools_hash is not None:
            _require_lower_sha256(self.tools_hash, "tools_hash")
        require_optional_int(self.output_token_limit, "output_token_limit", minimum=1)
        if self.prompt_cache_key_scope is not None:
            if self.prompt_cache_key_scope not in _PROMPT_CACHE_KEY_SCOPES:
                raise ContractValidationError("prompt_cache_key_scope is not supported")
            _require_lower_sha256(self.prompt_cache_key_digest, "prompt_cache_key_digest")
        elif self.prompt_cache_key_digest is not None:
            raise ContractValidationError("prompt_cache_key_digest requires a scope")
        if self.response_format is not None and self.response_format not in _RESPONSE_FORMAT_MODES:
            raise ContractValidationError("response_format is not supported")
        parameters = require_mapping(self.request_parameters, "request_parameters")
        if set(parameters) - _EVIDENCE_REQUEST_PARAMETER_NAMES:
            raise ContractValidationError("request_parameters contains unsupported fields")
        object.__setattr__(
            self,
            "request_parameters",
            freeze_json_object(parameters, label="request_parameters"),
        )

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "schema_version": self.schema_version,
            "request_hash": self.request_hash,
            "messages_hash": self.messages_hash,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "streaming": self.streaming,
            "timing_clock": self.timing_clock,
            "ttft_definition": self.ttft_definition,
        }
        if self.system_prompt_hash is not None:
            data["system_prompt_hash"] = self.system_prompt_hash
        if self.tools_hash is not None:
            data["tools_hash"] = self.tools_hash
        if self.output_token_limit is not None:
            data["output_token_limit"] = self.output_token_limit
        if self.prompt_cache_key_scope is not None:
            data["prompt_cache_key_scope"] = self.prompt_cache_key_scope
            data["prompt_cache_key_digest"] = self.prompt_cache_key_digest
        if self.response_format is not None:
            data["response_format"] = self.response_format
        if self.request_parameters:
            data["request_parameters"] = to_jsonable(self.request_parameters)
        return data

    @classmethod
    def from_dict(cls, data: Any) -> ModelRequestEvidence:
        mapping = require_mapping(data, "request_evidence")
        reject_unknown_fields(mapping, set(_MODEL_REQUEST_EVIDENCE_FIELDS))
        return cls(
            schema_version=mapping.get("schema_version", CURRENT_SCHEMA_VERSION),
            request_hash=require_non_empty_str(mapping.get("request_hash"), "request_hash"),
            messages_hash=require_non_empty_str(mapping.get("messages_hash"), "messages_hash"),
            provider_id=require_non_empty_str(mapping.get("provider_id"), "provider_id"),
            model_id=require_non_empty_str(mapping.get("model_id"), "model_id"),
            streaming=require_bool(mapping.get("streaming"), "streaming"),
            system_prompt_hash=require_optional_str(
                mapping.get("system_prompt_hash"), "system_prompt_hash"
            ),
            tools_hash=require_optional_str(mapping.get("tools_hash"), "tools_hash"),
            output_token_limit=require_optional_int(
                mapping.get("output_token_limit"), "output_token_limit", minimum=0
            ),
            prompt_cache_key_scope=require_optional_str(
                mapping.get("prompt_cache_key_scope"), "prompt_cache_key_scope"
            ),
            prompt_cache_key_digest=require_optional_str(
                mapping.get("prompt_cache_key_digest"), "prompt_cache_key_digest"
            ),
            response_format=require_optional_str(mapping.get("response_format"), "response_format"),
            request_parameters=mapping.get("request_parameters") or {},
            timing_clock=mapping.get("timing_clock", _EVIDENCE_TIMING_CLOCK),
            ttft_definition=mapping.get("ttft_definition", _EVIDENCE_TTFT_DEFINITION),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderCapabilities:
    supports_tools: bool
    supports_stream: bool
    supports_structured_output: bool
    # The structured-output wire mode the provider can actually enforce. ``None``
    # keeps the legacy json_schema assumption for providers that never declared one.
    structured_output_mode: Literal["json_schema", "json_object"] | None = None
    supports_parallel_tool_calls: bool
    usage_availability: UsageAvailability
    max_context_tokens: int | None = None
    supports_image_input: bool = False
    supported_document_mime_types: tuple[str, ...] = ()
    reasoning: ReasoningCapabilities = field(default_factory=ReasoningCapabilities)
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in (
            "supports_tools",
            "supports_stream",
            "supports_structured_output",
            "supports_parallel_tool_calls",
            "supports_image_input",
        ):
            require_bool(getattr(self, name), name)
        if not isinstance(self.usage_availability, UsageAvailability):
            raise ContractValidationError("usage_availability must be a UsageAvailability")
        if self.structured_output_mode is not None:
            if self.structured_output_mode not in {"json_schema", "json_object"}:
                raise ContractValidationError(
                    "structured_output_mode must be json_schema or json_object"
                )
            if not self.supports_structured_output:
                raise ContractValidationError(
                    "structured_output_mode requires supports_structured_output"
                )
        require_optional_int(self.max_context_tokens, "max_context_tokens", minimum=1)
        object.__setattr__(
            self,
            "supported_document_mime_types",
            _require_document_mime_types(self.supported_document_mime_types),
        )
        if not isinstance(self.reasoning, ReasoningCapabilities):
            raise ContractValidationError("reasoning must be ReasoningCapabilities")

    @property
    def supported_features(self) -> frozenset[str]:
        features: set[str] = set()
        if self.supports_tools:
            features.add("tools")
        if self.supports_stream:
            features.add("stream")
        if self.supports_structured_output:
            features.add("structured_output")
        if self.supports_parallel_tool_calls:
            features.add("parallel_tool_calls")
        if self.supports_image_input:
            features.add("image_input")
        if self.supported_document_mime_types:
            features.add("document_input")
        return frozenset(features)

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "schema_version": self.schema_version,
            "supports_tools": self.supports_tools,
            "supports_stream": self.supports_stream,
            "supports_structured_output": self.supports_structured_output,
            "supports_parallel_tool_calls": self.supports_parallel_tool_calls,
            "max_context_tokens": self.max_context_tokens,
            "usage_availability": self.usage_availability.value,
            "reasoning": self.reasoning.to_dict(),
        }
        if self.structured_output_mode is not None:
            result["structured_output_mode"] = self.structured_output_mode
        if self.supports_image_input:
            result["supports_image_input"] = True
        if self.supported_document_mime_types:
            result["supported_document_mime_types"] = list(self.supported_document_mime_types)
        return result

    @classmethod
    def from_dict(cls, data: Any) -> ProviderCapabilities:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "supports_tools",
                "supports_stream",
                "supports_structured_output",
                "structured_output_mode",
                "supports_parallel_tool_calls",
                "max_context_tokens",
                "supports_image_input",
                "supported_document_mime_types",
                "usage_availability",
                "reasoning",
            },
        )
        raw_reasoning = data.get("reasoning")
        raw_image = data.get("supports_image_input", False)
        require_bool(raw_image, "supports_image_input")
        raw_mode = data.get("structured_output_mode")
        if raw_mode is not None and raw_mode not in {"json_schema", "json_object"}:
            raise ContractValidationError(
                "structured_output_mode must be json_schema or json_object"
            )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            supports_tools=data.get("supports_tools"),
            supports_stream=data.get("supports_stream"),
            supports_structured_output=data.get("supports_structured_output"),
            structured_output_mode=raw_mode,
            supports_parallel_tool_calls=data.get("supports_parallel_tool_calls"),
            max_context_tokens=data.get("max_context_tokens"),
            supports_image_input=raw_image,
            supported_document_mime_types=_require_document_mime_types(
                data.get("supported_document_mime_types", ())
            ),
            usage_availability=UsageAvailability(
                require_non_empty_str(data.get("usage_availability"), "usage_availability")
            ),
            reasoning=(
                ReasoningCapabilities()
                if raw_reasoning is None
                else ReasoningCapabilities.from_dict(require_mapping(raw_reasoning, "reasoning"))
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelRequest:
    model_call_id: str
    run_id: str
    trace_id: str
    messages: tuple[ContextMessage, ...] = ()
    context_snapshot_ref: str | None = None
    tool_definitions: tuple[ToolDefinitionProjection, ...] = ()
    model_policy: Mapping[str, Any] = field(default_factory=dict)
    required_provider_features: frozenset[str] = frozenset()
    output_reserve_tokens: int = 0
    deadline: str | None = None
    response_schema: Mapping[str, Any] | None = None
    stream: bool = False
    reasoning: ReasoningConfig = field(default_factory=ReasoningConfig)
    continuations: tuple[ProviderContinuation, ...] = field(default=(), compare=False, repr=False)
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("model_call_id", "run_id", "trace_id"):
            require_non_empty_str(getattr(self, name), name)
        if not all(isinstance(message, ContextMessage) for message in self.messages):
            raise ContractValidationError("messages must contain ContextMessage")
        object.__setattr__(self, "messages", tuple(self.messages))
        if self.context_snapshot_ref is not None:
            require_non_empty_str(self.context_snapshot_ref, "context_snapshot_ref")
        if not self.messages and self.context_snapshot_ref is None:
            raise ContractValidationError(
                "model request requires messages or a context_snapshot_ref"
            )
        if not all(
            isinstance(definition, ToolDefinitionProjection) for definition in self.tool_definitions
        ):
            raise ContractValidationError("tool_definitions must contain ToolDefinitionProjection")
        object.__setattr__(self, "tool_definitions", tuple(self.tool_definitions))
        object.__setattr__(
            self,
            "model_policy",
            freeze_json_object(
                require_mapping(self.model_policy, "model_policy"), label="model_policy"
            ),
        )
        features: Any = self.required_provider_features
        if not isinstance(features, (set, frozenset)):
            features = require_sequence(features, "required_provider_features")
        object.__setattr__(
            self,
            "required_provider_features",
            frozenset(require_non_empty_str(feature, "feature") for feature in features),
        )
        unknown = self.required_provider_features - PROVIDER_FEATURE_NAMES
        if unknown:
            raise ContractValidationError(
                f"unknown provider features: {', '.join(sorted(unknown))}"
            )
        require_int(self.output_reserve_tokens, "output_reserve_tokens", minimum=0)
        if self.deadline is not None:
            validate_utc_timestamp(self.deadline, "deadline")
        if self.response_schema is not None:
            object.__setattr__(
                self,
                "response_schema",
                freeze_json_object(self.response_schema, label="response_schema"),
            )
        require_bool(self.stream, "stream")
        if not isinstance(self.reasoning, ReasoningConfig):
            raise ContractValidationError("reasoning must be a ReasoningConfig")
        continuations = tuple(self.continuations)
        if not all(isinstance(item, ProviderContinuation) for item in continuations):
            raise ContractValidationError("continuations must contain ProviderContinuation")
        if len({item.ref for item in continuations}) != len(continuations):
            raise ContractValidationError("continuation refs must be unique")
        object.__setattr__(self, "continuations", continuations)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "model_call_id": self.model_call_id,
            "run_id": self.run_id,
            "trace_id": self.trace_id,
            "context_snapshot_ref": self.context_snapshot_ref,
            "messages": [message.to_dict() for message in self.messages],
            "tool_definitions": [definition.to_dict() for definition in self.tool_definitions],
            "model_policy": to_jsonable(self.model_policy),
            "required_provider_features": sorted(self.required_provider_features),
            "output_reserve_tokens": self.output_reserve_tokens,
            "deadline": self.deadline,
            "response_schema": to_jsonable(self.response_schema),
            "stream": self.stream,
            "reasoning": self.reasoning.to_dict(),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ModelRequest:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "model_call_id",
                "run_id",
                "trace_id",
                "context_snapshot_ref",
                "messages",
                "tool_definitions",
                "model_policy",
                "required_provider_features",
                "output_reserve_tokens",
                "deadline",
                "response_schema",
                "stream",
                "reasoning",
            },
        )
        raw_schema = data.get("response_schema")
        raw_reasoning = data.get("reasoning")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            model_call_id=data.get("model_call_id"),
            run_id=data.get("run_id"),
            trace_id=data.get("trace_id"),
            context_snapshot_ref=require_optional_str(
                data.get("context_snapshot_ref"), "context_snapshot_ref"
            ),
            messages=tuple(
                ContextMessage.from_dict(require_mapping(item, "message"))
                for item in require_sequence(data.get("messages", []), "messages")
            ),
            tool_definitions=tuple(
                ToolDefinitionProjection.from_dict(require_mapping(item, "tool definition"))
                for item in require_sequence(data.get("tool_definitions", []), "tool_definitions")
            ),
            model_policy=require_mapping(data.get("model_policy", {}), "model_policy"),
            required_provider_features=frozenset(
                require_sequence(
                    data.get("required_provider_features", []), "required_provider_features"
                )
            ),
            output_reserve_tokens=data.get("output_reserve_tokens", 0),
            deadline=data.get("deadline"),
            response_schema=(
                None if raw_schema is None else require_mapping(raw_schema, "response_schema")
            ),
            stream=data.get("stream", False),
            reasoning=(
                ReasoningConfig()
                if raw_reasoning is None
                else ReasoningConfig.from_dict(require_mapping(raw_reasoning, "reasoning"))
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelResponse:
    model_call_id: str
    provider_id: str
    model_id: str
    decision: ModelDecision
    finish_reason: FinishReason
    usage: ModelUsage | None = None
    latency_ms: int | None = None
    first_token_latency_ms: int | None = None
    safe_error: str | None = None
    provider_continuation: ProviderContinuation | None = field(
        default=None, compare=False, repr=False
    )
    # 内部请求证据：随调用返回给 Runtime 写入 Journal，不进入 to_dict 或公开投影。
    request_evidence: ModelRequestEvidence | None = field(default=None, compare=False, repr=False)
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("model_call_id", "provider_id", "model_id"):
            require_non_empty_str(getattr(self, name), name)
        if not isinstance(self.decision, ModelDecision):
            raise ContractValidationError("decision must be a ModelDecision")
        if not isinstance(self.finish_reason, FinishReason):
            raise ContractValidationError("finish_reason must be a FinishReason")
        if self.decision.kind is DecisionKind.FINAL:
            allowed = {
                FinishReason.STOP,
                FinishReason.LENGTH,
                FinishReason.CONTENT_FILTER,
                FinishReason.ERROR,
                FinishReason.UNKNOWN,
            }
        else:
            allowed = {FinishReason.TOOL_PROPOSALS}
        if self.finish_reason not in allowed:
            raise ContractValidationError("finish_reason does not match the decision kind")
        if self.usage is not None and not isinstance(self.usage, ModelUsage):
            raise ContractValidationError("usage must be a ModelUsage")
        require_optional_int(self.latency_ms, "latency_ms", minimum=0)
        require_optional_int(self.first_token_latency_ms, "first_token_latency_ms", minimum=0)
        if self.safe_error is not None:
            require_non_empty_str(self.safe_error, "safe_error")
        if self.provider_continuation is not None and not isinstance(
            self.provider_continuation, ProviderContinuation
        ):
            raise ContractValidationError("provider_continuation must be a ProviderContinuation")
        if self.request_evidence is not None and not isinstance(
            self.request_evidence, ModelRequestEvidence
        ):
            raise ContractValidationError("request_evidence must be a ModelRequestEvidence")

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "model_call_id": self.model_call_id,
            "provider_id": self.provider_id,
            "model_id": self.model_id,
            "decision": self.decision.to_dict(),
            "finish_reason": self.finish_reason.value,
            "usage": None if self.usage is None else self.usage.to_dict(),
            "latency_ms": self.latency_ms,
            "first_token_latency_ms": self.first_token_latency_ms,
            "safe_error": self.safe_error,
        }

    @classmethod
    def from_dict(cls, data: Any) -> ModelResponse:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "model_call_id",
                "provider_id",
                "model_id",
                "decision",
                "finish_reason",
                "usage",
                "latency_ms",
                "first_token_latency_ms",
                "safe_error",
            },
        )
        raw_usage = data.get("usage")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            model_call_id=data.get("model_call_id"),
            provider_id=data.get("provider_id"),
            model_id=data.get("model_id"),
            decision=ModelDecision.from_dict(require_mapping(data.get("decision"), "decision")),
            finish_reason=FinishReason(
                require_non_empty_str(data.get("finish_reason"), "finish_reason")
            ),
            usage=None
            if raw_usage is None
            else ModelUsage.from_dict(require_mapping(raw_usage, "usage")),
            latency_ms=data.get("latency_ms"),
            first_token_latency_ms=data.get("first_token_latency_ms"),
            safe_error=require_optional_str(data.get("safe_error"), "safe_error"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelStreamOpened:
    """Internal fact that the provider accepted the streaming response."""

    model_call_id: str
    provider_id: str
    ordered_offset: int

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.provider_id, "provider_id")
        require_int(self.ordered_offset, "ordered_offset", minimum=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class ProviderToolBlockFinalityUnsupported:
    """Internal capability fact: this provider cannot prove per-tool-block closure."""

    model_call_id: str
    provider_id: str
    ordered_offset: int

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.provider_id, "provider_id")
        require_int(self.ordered_offset, "ordered_offset", minimum=0)


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelTextDelta:
    """Temporary model text; it is progress and never a terminal answer."""

    model_call_id: str
    text: str
    ordered_offset: int
    disposition: Disposition | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        _validate_public_model_stream_text(self.text)
        require_int(self.ordered_offset, "ordered_offset", minimum=0)
        if self.disposition is not None and not isinstance(self.disposition, Disposition):
            raise ContractValidationError("disposition must be a Disposition")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelToolCallChunk:
    """Untrusted partial tool-call data, private to the control stream."""

    model_call_id: str
    proposal_index: int
    ordered_offset: int
    provider_tool_id: str | None = None
    tool_name_delta: str = ""
    arguments_delta: str = ""

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_int(self.proposal_index, "proposal_index", minimum=0)
        require_int(self.ordered_offset, "ordered_offset", minimum=0)
        require_optional_str(self.provider_tool_id, "provider_tool_id")
        if not isinstance(self.tool_name_delta, str) or not isinstance(self.arguments_delta, str):
            raise ContractValidationError("tool-call deltas must be strings")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelToolCallBlockClosed:
    """Private protocol marker that a provider tool block can no longer change."""

    model_call_id: str
    proposal_index: int
    ordered_offset: int
    provider_tool_id: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_int(self.proposal_index, "proposal_index", minimum=0)
        require_int(self.ordered_offset, "ordered_offset", minimum=0)
        require_optional_str(self.provider_tool_id, "provider_tool_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class ToolProposalReady:
    """Private complete proposal emitted only after finality and shape validation."""

    model_call_id: str
    proposal_index: int
    proposal: ToolProposal
    ordered_offset: int
    provider_tool_id: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_int(self.proposal_index, "proposal_index", minimum=0)
        if not isinstance(self.proposal, ToolProposal):
            raise ContractValidationError("proposal must be a ToolProposal")
        require_int(self.ordered_offset, "ordered_offset", minimum=0)
        require_optional_str(self.provider_tool_id, "provider_tool_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelCompleted:
    """Private terminal fact carrying the complete normalized response."""

    model_call_id: str
    response: ModelResponse
    ordered_offset: int

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        if not isinstance(self.response, ModelResponse):
            raise ContractValidationError("response must be a ModelResponse")
        if self.response.model_call_id != self.model_call_id:
            raise ContractValidationError("response model_call_id does not match stream")
        if self.response.finish_reason is FinishReason.ERROR:
            raise ContractValidationError("failed model calls must use ModelStreamFailed")
        require_int(self.ordered_offset, "ordered_offset", minimum=0)


_SAFE_MODEL_STREAM_ERROR_CODES = frozenset(
    {
        "model_error",
        "provider_error",
        "provider_request_failed",
        "provider_authentication_failed",
        "provider_rate_limited",
        "provider_timeout",
        "provider_transport_error",
        "provider_unavailable",
        "provider_protocol_error",
        "provider_request_invalid",
        "provider_reasoning_continuation_incomplete",
        "provider_stream_limit_exceeded",
        "provider_stream_protocol_error",
        "provider_tool_call_invalid",
        "provider_response_incomplete",
        "context_length_exceeded",
    }
)


def _is_safe_model_stream_error_code(value: object) -> bool:
    if not isinstance(value, str):
        return False
    if value in _SAFE_MODEL_STREAM_ERROR_CODES:
        return True
    prefix = "provider_http_"
    if not value.startswith(prefix):
        return False
    status = value.removeprefix(prefix)
    return len(status) == 3 and status.isascii() and status.isdigit() and 400 <= int(status) <= 599


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelStreamFailed:
    """Private terminal failure fact with a safe normalized error code."""

    model_call_id: str
    error_code: str
    ordered_offset: int
    limit: str | None = None
    frames: int | None = None
    content_bytes: int | None = None
    request_evidence: ModelRequestEvidence | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.model_call_id, "model_call_id")
        require_non_empty_str(self.error_code, "error_code")
        if self.request_evidence is not None and not isinstance(
            self.request_evidence, ModelRequestEvidence
        ):
            raise ContractValidationError("request_evidence must be a ModelRequestEvidence")
        if not _is_safe_model_stream_error_code(self.error_code):
            raise ContractValidationError("error_code must be a normalized safe model error code")
        require_int(self.ordered_offset, "ordered_offset", minimum=0)
        if self.limit is not None:
            if self.limit not in {"frames", "bytes"}:
                raise ContractValidationError("limit must be 'frames' or 'bytes'")
            require_int(self.frames, "frames", minimum=0)
            require_int(self.content_bytes, "content_bytes", minimum=0)
        elif self.frames is not None or self.content_bytes is not None:
            raise ContractValidationError("stream limit diagnostics require a limit kind")


ModelStreamFact = (
    ModelStreamOpened
    | ProviderToolBlockFinalityUnsupported
    | ModelTextDelta
    | ModelToolCallChunk
    | ModelToolCallBlockClosed
    | ToolProposalReady
    | ModelCompleted
    | ModelStreamFailed
)


@dataclass(frozen=True, slots=True, kw_only=True)
class ModelStreamEvent:
    """Serializable safe projection for ordinary stream consumers."""

    model_call_id: str
    kind: StreamEventKind
    ordered_offset: int
    safe_payload: Mapping[str, Any] = field(default_factory=dict)
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_non_empty_str(self.model_call_id, "model_call_id")
        if not isinstance(self.kind, StreamEventKind):
            raise ContractValidationError("kind must be a StreamEventKind")
        require_int(self.ordered_offset, "ordered_offset", minimum=0)
        payload = require_mapping(self.safe_payload, "safe_payload")
        assert_safe_public_payload(payload, label="stream payload")
        if self.kind is StreamEventKind.TOOL_PROPOSAL_DELTA:
            raise ContractValidationError(
                "tool proposal details are private control facts, not public stream events"
            )
        allowed_fields = {
            StreamEventKind.TEXT_DELTA: {"text", "disposition"},
            StreamEventKind.COMPLETED: {"finish_reason", "usage"},
            StreamEventKind.FAILED: {"error"},
        }[self.kind]
        unexpected_fields = set(payload) - allowed_fields
        if unexpected_fields:
            raise ContractValidationError(
                "stream payload contains fields outside the safe projection"
            )
        if self.kind is StreamEventKind.TEXT_DELTA:
            _validate_public_model_stream_text(payload.get("text"))
            raw_disposition = payload.get("disposition")
            if raw_disposition is not None and raw_disposition not in {
                item.value for item in Disposition
            }:
                raise ContractValidationError("text_delta disposition is invalid")
        elif self.kind is StreamEventKind.COMPLETED:
            if payload.get("finish_reason") not in {
                item.value for item in FinishReason if item is not FinishReason.ERROR
            }:
                raise ContractValidationError("completed event requires a successful finish_reason")
            raw_usage = payload.get("usage")
            if raw_usage is not None:
                ModelUsage.from_dict(require_mapping(raw_usage, "usage"))
        elif not _is_safe_model_stream_error_code(payload.get("error")):
            raise ContractValidationError("failed event requires a normalized safe error code")
        object.__setattr__(
            self, "safe_payload", freeze_json_object(payload, label="stream payload")
        )

    @classmethod
    def project(cls, fact: ModelStreamFact, *, ordered_offset: int) -> ModelStreamEvent | None:
        """Convert only safe progress and terminal metadata to a public event."""

        if isinstance(fact, ModelTextDelta):
            payload: dict[str, Any] = {"text": fact.text}
            if fact.disposition is not None:
                payload["disposition"] = fact.disposition.value
            return cls(
                model_call_id=fact.model_call_id,
                kind=StreamEventKind.TEXT_DELTA,
                ordered_offset=ordered_offset,
                safe_payload=payload,
            )
        if isinstance(fact, ModelCompleted):
            usage = fact.response.usage
            return cls(
                model_call_id=fact.model_call_id,
                kind=StreamEventKind.COMPLETED,
                ordered_offset=ordered_offset,
                safe_payload={
                    "finish_reason": fact.response.finish_reason.value,
                    "usage": None if usage is None else usage.to_public_dict(),
                },
            )
        if isinstance(fact, ModelStreamFailed):
            return cls(
                model_call_id=fact.model_call_id,
                kind=StreamEventKind.FAILED,
                ordered_offset=ordered_offset,
                safe_payload={"error": fact.error_code},
            )
        return None

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "model_call_id": self.model_call_id,
            "kind": self.kind.value,
            "ordered_offset": self.ordered_offset,
            "safe_payload": to_jsonable(self.safe_payload),
        }

    @classmethod
    def from_dict(cls, data: Any) -> ModelStreamEvent:
        reject_unknown_fields(
            data,
            {"schema_version", "model_call_id", "kind", "ordered_offset", "safe_payload"},
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            model_call_id=data.get("model_call_id"),
            kind=StreamEventKind(require_non_empty_str(data.get("kind"), "kind")),
            ordered_offset=data.get("ordered_offset"),
            safe_payload=require_mapping(data.get("safe_payload", {}), "safe_payload"),
        )
