"""Explicit, trusted feature declarations for Chat Completions endpoints."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from harness_core.contracts.codec import ContractValidationError, require_int, require_non_empty_str
from harness_core.contracts.models import ProviderCapabilities, UsageAvailability
from harness_core.contracts.reasoning import (
    REASONING_EFFORT_PATTERN,
    ReasoningCapabilities,
    ReasoningMode,
)

MODEL_POLICY_PARAMETERS = frozenset(
    {
        "temperature",
        "top_p",
        "stop",
        "seed",
        "frequency_penalty",
        "presence_penalty",
        "reasoning_effort",
    }
)


@dataclass(frozen=True, slots=True)
class ChatCompletionsFeatureProfile:
    """Capabilities declared by trusted endpoint configuration, never model output."""

    supports_tools: bool = False
    supports_stream: bool = False
    supports_structured_output: bool = False
    supports_parallel_tool_calls: bool = False
    supports_parallel_tool_calls_parameter: bool = True
    supports_prompt_cache_key: bool = False
    usage_availability: UsageAvailability = UsageAvailability.UNKNOWN
    max_context_tokens: int | None = None
    max_output_tokens_parameter: Literal["max_completion_tokens", "max_tokens"] = (
        "max_completion_tokens"
    )
    system_role: Literal["system", "developer"] = "system"
    structured_output_mode: Literal["json_schema", "json_object"] = "json_schema"
    supported_model_parameters: frozenset[str] = frozenset()
    reasoning_protocol: str | None = None
    supports_reasoning: bool = False
    reasoning_supported_modes: frozenset[ReasoningMode] = frozenset()
    reasoning_default_mode: ReasoningMode = ReasoningMode.DISABLED
    reasoning_efforts: tuple[str, ...] = ()
    reasoning_requires_continuation_with_tools: bool = True
    supports_public_reasoning_summary: bool = False
    supports_image_input: bool = False
    supported_document_mime_types: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for name in (
            "supports_tools",
            "supports_stream",
            "supports_structured_output",
            "supports_parallel_tool_calls",
            "supports_parallel_tool_calls_parameter",
            "supports_prompt_cache_key",
            "supports_reasoning",
            "reasoning_requires_continuation_with_tools",
            "supports_public_reasoning_summary",
            "supports_image_input",
        ):
            if not isinstance(getattr(self, name), bool):
                raise ContractValidationError(f"{name} must be a boolean")
        if not isinstance(self.usage_availability, UsageAvailability):
            raise ContractValidationError("usage_availability must be UsageAvailability")
        if self.max_context_tokens is not None:
            require_int(self.max_context_tokens, "max_context_tokens", minimum=1)
        if self.max_output_tokens_parameter not in {"max_completion_tokens", "max_tokens"}:
            raise ContractValidationError("unsupported max output token parameter")
        if self.system_role not in {"system", "developer"}:
            raise ContractValidationError("system_role must be system or developer")
        if self.structured_output_mode not in {"json_schema", "json_object"}:
            raise ContractValidationError("unsupported structured output mode")
        parameters = frozenset(self.supported_model_parameters)
        unknown = parameters - MODEL_POLICY_PARAMETERS
        if unknown:
            raise ContractValidationError(
                f"unsupported model policy parameters: {', '.join(sorted(unknown))}"
            )
        object.__setattr__(self, "supported_model_parameters", parameters)
        self._validate_reasoning()

    def _validate_reasoning(self) -> None:
        if self.reasoning_protocol is not None:
            require_non_empty_str(self.reasoning_protocol, "reasoning_protocol")
        modes = frozenset(self.reasoning_supported_modes)
        if not all(isinstance(mode, ReasoningMode) for mode in modes):
            raise ContractValidationError(
                "reasoning_supported_modes must contain ReasoningMode values"
            )
        object.__setattr__(self, "reasoning_supported_modes", modes)
        if not isinstance(self.reasoning_default_mode, ReasoningMode):
            raise ContractValidationError("reasoning_default_mode must be a ReasoningMode")
        efforts = tuple(self.reasoning_efforts)
        if len(set(efforts)) != len(efforts):
            raise ContractValidationError("reasoning_efforts must be unique")
        for effort in efforts:
            if not isinstance(effort, str) or REASONING_EFFORT_PATTERN.fullmatch(effort) is None:
                raise ContractValidationError(
                    "reasoning_efforts must be safe lowercase effort tokens"
                )
        object.__setattr__(self, "reasoning_efforts", efforts)
        if self.supports_reasoning:
            if self.reasoning_protocol is None:
                raise ContractValidationError("supports_reasoning requires reasoning_protocol")
            if not modes:
                raise ContractValidationError(
                    "supports_reasoning requires reasoning_supported_modes"
                )
            if ReasoningMode.AUTO not in modes:
                raise ContractValidationError("reasoning_supported_modes must include auto")
            if self.reasoning_default_mode is ReasoningMode.AUTO:
                raise ContractValidationError(
                    "reasoning_default_mode must be concrete when auto is supported"
                )
            if self.reasoning_default_mode not in modes:
                raise ContractValidationError(
                    "reasoning_default_mode must be one of reasoning_supported_modes"
                )
        else:
            if modes:
                raise ContractValidationError(
                    "reasoning_supported_modes require supports_reasoning"
                )
            if self.reasoning_default_mode is not ReasoningMode.DISABLED:
                raise ContractValidationError("unsupported reasoning defaults to disabled")
            if efforts:
                raise ContractValidationError("reasoning_efforts require supports_reasoning")

    @property
    def capabilities(self) -> ProviderCapabilities:
        supported = self.supports_reasoning
        return ProviderCapabilities(
            supports_tools=self.supports_tools,
            supports_stream=self.supports_stream,
            supports_structured_output=self.supports_structured_output,
            structured_output_mode=(
                self.structured_output_mode if self.supports_structured_output else None
            ),
            supports_parallel_tool_calls=self.supports_parallel_tool_calls,
            usage_availability=self.usage_availability,
            max_context_tokens=self.max_context_tokens,
            supports_image_input=self.supports_image_input,
            supported_document_mime_types=self.supported_document_mime_types,
            reasoning=ReasoningCapabilities(
                supported=supported,
                supported_modes=self.reasoning_supported_modes if supported else frozenset(),
                default_mode=(self.reasoning_default_mode if supported else ReasoningMode.DISABLED),
                supports_effort=supported and bool(self.reasoning_efforts),
                supported_efforts=self.reasoning_efforts if supported else (),
                supports_public_reasoning_summary=self.supports_public_reasoning_summary,
                continuation_protocol=self.reasoning_protocol,
                requires_continuation_with_tools=(
                    supported and self.reasoning_requires_continuation_with_tools
                ),
            ),
        )


__all__ = ["ChatCompletionsFeatureProfile", "MODEL_POLICY_PARAMETERS"]
