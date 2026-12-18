"""Trusted external model injection for the local Host.

The API key is read from the process environment at startup, is held only in
memory by the adapter, and is never written to HostConfig, SQLite, events,
traces or logs. Every model call resolves the current run credential; a future
frontend transport can set that credential per Run without changing Core.
"""

from __future__ import annotations

import math
import os
import re
from collections.abc import AsyncIterator, Mapping
from dataclasses import dataclass, field, replace
from urllib.parse import urlsplit

import httpx

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
    TransportBoundaryObserver,
)
from harness_adapters.model.credentials import current_model_credential
from harness_adapters.model.errors import ProviderAuthenticationError
from harness_adapters.model.targets import continuation_target_id, current_model_target
from harness_core.contracts.models import (
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ProviderCapabilities,
    UsageAvailability,
)
from harness_core.contracts.reasoning import ReasoningConfig, ReasoningMode
from harness_core.ports.models import ModelGateway

DEEPSEEK_THINKING_PROTOCOL = "deepseek.chat_completions.thinking.v1"
DEEPSEEK_REASONING_EFFORTS = ("low", "high", "max")

ENDPOINT_ENV = "HARNESS_MODEL_ENDPOINT"
MODEL_ENV = "HARNESS_MODEL_NAME"
PROVIDER_ENV = "HARNESS_MODEL_PROVIDER"
API_KEY_ENV = "HARNESS_MODEL_API_KEY"
TOOLS_ENV = "HARNESS_MODEL_SUPPORTS_TOOLS"
STREAM_ENV = "HARNESS_MODEL_SUPPORTS_STREAM"
STRUCTURED_ENV = "HARNESS_MODEL_SUPPORTS_STRUCTURED_OUTPUT"
CONTEXT_ENV = "HARNESS_MODEL_MAX_CONTEXT_TOKENS"
TIMEOUT_ENV = "HARNESS_MODEL_TIMEOUT_SECONDS"
REASONING_MODE_ENV = "HARNESS_MODEL_REASONING_MODE"
REASONING_EFFORT_ENV = "HARNESS_MODEL_REASONING_EFFORT"
REASONING_PROTOCOL_ENV = "HARNESS_MODEL_REASONING_PROTOCOL"
IMAGE_INPUT_ENV = "HARNESS_MODEL_SUPPORTS_IMAGE_INPUT"
DOCUMENT_MIME_TYPES_ENV = "HARNESS_MODEL_DOCUMENT_MIME_TYPES"

MAX_DOCUMENT_MIME_TYPES = 8
_DOCUMENT_MIME_PATTERN = re.compile(
    r"^[a-z0-9][a-z0-9!#$&^_.+-]{0,63}/[a-z0-9][a-z0-9!#$&^_.+-]{0,63}$"
)


class HostModelConfigError(ValueError):
    """External model configuration is incomplete; messages never include values."""


def _environment_proxy() -> str | None:
    for name in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _default_http_client() -> httpx.AsyncClient:
    """Build the async client without failing on malformed ambient proxy settings.

    ``httpx`` parses environment proxies eagerly; on some Windows hosts a ``NO_PROXY``
    entry such as ``[::1]`` raises ``httpx.InvalidURL``.  Falling back to a client
    that keeps the configured proxy but skips environment parsing keeps the Host
    usable instead of failing at startup.
    """

    try:
        return httpx.AsyncClient()
    except httpx.InvalidURL:
        try:
            return httpx.AsyncClient(proxy=_environment_proxy(), trust_env=False)
        except (httpx.InvalidURL, ValueError):
            return httpx.AsyncClient(trust_env=False)


@dataclass(frozen=True, slots=True)
class ExternalModelSettings:
    endpoint_url: str
    model: str
    provider_id: str
    api_key: str = field(repr=False)
    supports_tools: bool = True
    supports_stream: bool = False
    supports_structured_output: bool = True
    max_context_tokens: int | None = None
    timeout_seconds: float = 60.0
    reasoning_mode: ReasoningMode = ReasoningMode.AUTO
    reasoning_effort: str | None = None
    reasoning_protocol: str | None = None
    supports_image_input: bool = False
    supported_document_mime_types: tuple[str, ...] = ()

    @property
    def reasoning(self) -> ReasoningConfig:
        return ReasoningConfig(mode=self.reasoning_mode, effort=self.reasoning_effort)


class InjectedModelGateway(ModelGateway):
    """Resolve credential and model target per model call, then delegate.

    The browser supplies its endpoint with every Run, so adapter capabilities that
    depend on the provider protocol (DeepSeek thinking and its continuation replay)
    are derived from the resolved target instead of the startup placeholder.
    """

    def __init__(
        self,
        settings: ExternalModelSettings,
        *,
        client: httpx.AsyncClient | None = None,
        observer: TransportBoundaryObserver | None = None,
    ) -> None:
        self._settings = settings
        self._observer = observer
        self._client = client if client is not None else _default_http_client()
        self._owns_client = client is None
        self._default_credential = settings.api_key
        self._profiles: dict[str, ChatCompletionsFeatureProfile] = {}

    @property
    def provider_id(self) -> str:
        target = current_model_target()
        endpoint_url = target.endpoint_url if target is not None else self._settings.endpoint_url
        model = target.model if target is not None else self._settings.model
        return continuation_target_id(self._settings.provider_id, endpoint_url, model)

    def _profile(self) -> ChatCompletionsFeatureProfile:
        target = current_model_target()
        endpoint_url = target.endpoint_url if target is not None else self._settings.endpoint_url
        profile = self._profiles.get(endpoint_url)
        if profile is None:
            profile = _build_profile(self._settings, endpoint_url)
            self._profiles[endpoint_url] = profile
        return profile

    @property
    def capabilities(self) -> ProviderCapabilities:
        interface = self._profile().capabilities
        target = current_model_target()
        if target is None or target.max_context_tokens is None:
            return interface
        # A Run may declare the provider's real window (BYOK endpoints have no
        # discovery); it wins over the startup configuration for that Run.
        return replace(interface, max_context_tokens=target.max_context_tokens)

    def _credential(self) -> str:
        credential = current_model_credential() or self._default_credential
        if not credential:
            raise ProviderAuthenticationError(401)
        return credential

    def _gateway(self) -> ChatCompletionsModelGateway:
        target = current_model_target()
        config = ChatCompletionsConfig(
            endpoint_url=target.endpoint_url if target is not None else self._settings.endpoint_url,
            model=target.model if target is not None else self._settings.model,
            provider_id=self._settings.provider_id,
            api_key=self._credential(),
            timeout_seconds=self._settings.timeout_seconds,
        )
        return ChatCompletionsModelGateway(
            config=config,
            feature_profile=self._profile(),
            client=self._client,
            observer=self._observer,
        )

    async def infer(self, request: ModelRequest) -> ModelResponse:
        return await self._gateway().infer(request)

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        async for fact in self._gateway().stream_control(request):
            yield fact

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        async for event in self._gateway().stream(request):
            yield event

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()


def load_external_model_settings(
    environ: Mapping[str, str] | None = None,
) -> ExternalModelSettings | None:
    """Return settings if an external injection is requested, else None."""

    env = os.environ if environ is None else environ
    requested = any(env.get(key) for key in (ENDPOINT_ENV, MODEL_ENV, API_KEY_ENV))
    if not requested:
        return None
    endpoint = env.get(ENDPOINT_ENV, "").strip()
    model = env.get(MODEL_ENV, "").strip()
    api_key = env.get(API_KEY_ENV, "").strip()
    if not endpoint or not model or not api_key:
        raise HostModelConfigError("external model injection requires endpoint, name and API key")
    _validate_endpoint(endpoint)
    provider_id = env.get(PROVIDER_ENV, "external").strip() or "external"
    timeout = _positive_float(env.get(TIMEOUT_ENV), TIMEOUT_ENV)
    max_context = _optional_positive_int(env.get(CONTEXT_ENV), CONTEXT_ENV)
    return ExternalModelSettings(
        endpoint_url=endpoint,
        model=model,
        provider_id=provider_id,
        api_key=api_key,
        supports_tools=_bool_env(env.get(TOOLS_ENV), TOOLS_ENV, True),
        supports_stream=_bool_env(env.get(STREAM_ENV), STREAM_ENV, False),
        supports_structured_output=_bool_env(env.get(STRUCTURED_ENV), STRUCTURED_ENV, True),
        max_context_tokens=max_context,
        timeout_seconds=timeout,
        reasoning_mode=_reasoning_mode_env(env.get(REASONING_MODE_ENV)),
        reasoning_effort=_optional_str_env(env.get(REASONING_EFFORT_ENV), REASONING_EFFORT_ENV),
        reasoning_protocol=_optional_str_env(
            env.get(REASONING_PROTOCOL_ENV), REASONING_PROTOCOL_ENV
        ),
        supports_image_input=_bool_env(env.get(IMAGE_INPUT_ENV), IMAGE_INPUT_ENV, False),
        supported_document_mime_types=_document_mime_types_env(
            env.get(DOCUMENT_MIME_TYPES_ENV), DOCUMENT_MIME_TYPES_ENV
        ),
    )


def build_external_model(
    settings: ExternalModelSettings,
    *,
    client: httpx.AsyncClient | None = None,
    observer: TransportBoundaryObserver | None = None,
) -> InjectedModelGateway:
    if (
        settings.reasoning_mode is ReasoningMode.ENABLED
        and _reasoning_protocol(settings, settings.endpoint_url) is None
    ):
        raise HostModelConfigError(
            "enabled reasoning requires a declared HARNESS_MODEL_REASONING_PROTOCOL "
            "or a DeepSeek endpoint"
        )
    return InjectedModelGateway(settings, client=client, observer=observer)


def _build_profile(
    settings: ExternalModelSettings,
    endpoint_url: str,
) -> ChatCompletionsFeatureProfile:
    reasoning_protocol = _reasoning_protocol(settings, endpoint_url)
    deepseek = reasoning_protocol == DEEPSEEK_THINKING_PROTOCOL
    return ChatCompletionsFeatureProfile(
        supports_tools=settings.supports_tools,
        supports_stream=settings.supports_stream,
        supports_structured_output=settings.supports_structured_output,
        # DeepSeek exposes only generic JSON mode (``response_format`` object),
        # never strict json_schema. Derive it from the endpoint so a BYOK Run
        # declares the mode the provider can actually enforce.
        structured_output_mode=(
            "json_object" if _is_deepseek_endpoint(endpoint_url) else "json_schema"
        ),
        # DeepSeek ignores ``parallel_tool_calls: false`` and may return several
        # proposals in one response; the Runtime executes them as independent
        # invocations, so declare the capability the provider actually has.
        supports_parallel_tool_calls=deepseek,
        # DeepSeek 的流式终帧总是携带 usage；其余配置保持 UNKNOWN（fail-closed，
        # 不向未验证的 provider 发送 stream_options）。
        usage_availability=(UsageAvailability.AVAILABLE if deepseek else UsageAvailability.UNKNOWN),
        max_context_tokens=settings.max_context_tokens,
        reasoning_protocol=reasoning_protocol,
        supports_reasoning=reasoning_protocol is not None,
        reasoning_supported_modes=(
            frozenset({ReasoningMode.AUTO, ReasoningMode.ENABLED, ReasoningMode.DISABLED})
            if reasoning_protocol is not None
            else frozenset()
        ),
        reasoning_default_mode=(
            ReasoningMode.ENABLED if reasoning_protocol is not None else ReasoningMode.DISABLED
        ),
        reasoning_efforts=(DEEPSEEK_REASONING_EFFORTS if deepseek else ()),
        reasoning_requires_continuation_with_tools=True,
        max_output_tokens_parameter=("max_tokens" if deepseek else "max_completion_tokens"),
        supports_image_input=settings.supports_image_input,
        supported_document_mime_types=settings.supported_document_mime_types,
    )


def _reasoning_protocol(settings: ExternalModelSettings, endpoint_url: str) -> str | None:
    if settings.reasoning_protocol is not None:
        return settings.reasoning_protocol
    if settings.reasoning_mode is ReasoningMode.DISABLED:
        return None
    if _is_deepseek_endpoint(endpoint_url):
        return DEEPSEEK_THINKING_PROTOCOL
    return None


def _is_deepseek_endpoint(endpoint_url: str) -> bool:
    hostname = (urlsplit(endpoint_url).hostname or "").casefold()
    return hostname == "api.deepseek.com" or hostname.endswith(".deepseek.com")


def _reasoning_mode_env(raw: str | None) -> ReasoningMode:
    if raw is None:
        return ReasoningMode.AUTO
    normalized = raw.strip().casefold()
    try:
        return ReasoningMode(normalized)
    except ValueError as error:
        raise HostModelConfigError(
            f"{REASONING_MODE_ENV} must be auto, enabled or disabled"
        ) from error


def _optional_str_env(raw: str | None, name: str) -> str | None:
    if raw is None:
        return None
    value = raw.strip()
    return value or None


def _validate_endpoint(endpoint: str) -> None:
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise HostModelConfigError("model endpoint must be an absolute HTTP(S) URL")
    if parsed.scheme != "https" and parsed.hostname not in {
        "localhost",
        "127.0.0.1",
        "::1",
    }:
        raise HostModelConfigError("non-local model endpoint must use HTTPS")


def _bool_env(raw: str | None, name: str, default: bool) -> bool:
    if raw is None:
        return default
    normalized = raw.strip().casefold()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise HostModelConfigError(f"{name} must be a boolean")


def _document_mime_types_env(raw: str | None, name: str) -> tuple[str, ...]:
    if raw is None:
        return ()
    values: list[str] = []
    for item in raw.split(","):
        mime_type = item.strip().casefold()
        if not mime_type:
            continue
        if _DOCUMENT_MIME_PATTERN.fullmatch(mime_type) is None:
            raise HostModelConfigError(f"{name} must be comma-separated MIME types")
        if mime_type not in values:
            values.append(mime_type)
    if len(values) > MAX_DOCUMENT_MIME_TYPES:
        raise HostModelConfigError(f"{name} accepts at most {MAX_DOCUMENT_MIME_TYPES} MIME types")
    return tuple(values)


def _positive_float(raw: str | None, name: str) -> float:
    if raw is None:
        return 60.0
    try:
        value = float(raw)
    except ValueError as error:
        raise HostModelConfigError(f"{name} must be a positive number") from error
    if not math.isfinite(value) or value <= 0:
        raise HostModelConfigError(f"{name} must be a positive number")
    return value


def _optional_positive_int(raw: str | None, name: str) -> int | None:
    if raw is None:
        return None
    try:
        value = int(raw)
    except ValueError as error:
        raise HostModelConfigError(f"{name} must be a positive integer") from error
    if value <= 0:
        raise HostModelConfigError(f"{name} must be a positive integer")
    return value


__all__ = [
    "API_KEY_ENV",
    "CONTEXT_ENV",
    "DEEPSEEK_REASONING_EFFORTS",
    "DEEPSEEK_THINKING_PROTOCOL",
    "DOCUMENT_MIME_TYPES_ENV",
    "ENDPOINT_ENV",
    "ExternalModelSettings",
    "HostModelConfigError",
    "IMAGE_INPUT_ENV",
    "InjectedModelGateway",
    "MAX_DOCUMENT_MIME_TYPES",
    "MODEL_ENV",
    "PROVIDER_ENV",
    "REASONING_EFFORT_ENV",
    "REASONING_MODE_ENV",
    "REASONING_PROTOCOL_ENV",
    "STREAM_ENV",
    "STRUCTURED_ENV",
    "TIMEOUT_ENV",
    "TOOLS_ENV",
    "build_external_model",
    "load_external_model_settings",
]
