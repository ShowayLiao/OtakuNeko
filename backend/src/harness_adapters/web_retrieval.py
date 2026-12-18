"""WEB-P1: independent DeepSeek Search/Fetch HTTP client and tool executor.

The adapter owns the provider network boundary for ``web.search`` / ``web.fetch``:

* fixed provider origin ``https://api.deepseek.com`` with an independent Bearer
  secret resolved only at send boundary (never the model gateway configuration);
* response size ceiling, bounded result projection and truncation;
* redirects are rejected instead of followed and every allowed invocation emits
  at most one HTTP request (no automatic retries anywhere);
* post-send transport failures (read/write/stream breaks) become
  ``unknown_outcome`` because the adapter cannot prove whether the provider
  observed the call; pre-send failures (connect/connect-timeout/local rejects)
  stay definite failures with zero billing evidence.

``web_retrieval_billing_status`` projects the only provable billing facts into
``billed`` / ``not_billed`` / ``unknown``; billing fields intentionally stay out
of the frozen ``ToolResult`` data plane (contract ``web-retrieval-v1`` §6).

Contract: ``docs/contracts/web-retrieval-v1.md``; definitions
``harness_core.tools.web_retrieval``; decision ``ADR-0040``.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from ipaddress import IPv4Address, IPv4Network, IPv6Address, ip_address
from types import MappingProxyType
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from harness_core.contracts.artifacts import TOOL_RESULT_READ_CAPABILITY_ID
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    OUTPUT_PROJECTION_VERSION_V2,
    ToolErrorCategory,
    ToolInvocation,
    ToolResult,
    ToolStatus,
)
from harness_core.contracts.web_retrieval import (
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_RETRIEVAL_CAPABILITY_VERSION,
)
from harness_core.ports.artifacts import ToolResultArtifactPort
from harness_core.tools.artifacts import store_artifact
from harness_core.tools.web_retrieval import (
    FETCH_TIMEOUT_SECONDS,
    MAX_CONTENT_CHARS,
    MAX_QUERY_CHARS,
    MAX_SEARCH_RESULTS,
    MAX_SNIPPET_CHARS,
    MAX_TITLE_CHARS,
    MAX_URL_CHARS,
    SEARCH_TIMEOUT_SECONDS,
    web_error_category,
    web_source_id,
)

logger = logging.getLogger(__name__)

WEB_RETRIEVAL_PROVIDER_ID = "deepseek.web_retrieval"
"""Stable provider correlation id for ``ToolResult.provider_correlation``."""

WEB_RETRIEVAL_API_BASE_URL = "https://api.deepseek.com"
SEARCH_PATH = "/v1/tools/search"
FETCH_PATH = "/v1/tools/fetch"
DEFAULT_SEARCH_RESULTS = 5
MAX_WEB_RESPONSE_BYTES = 1_048_576

_MAX_API_KEY_CHARS = 8192
_MAX_PUBLISHED_AT_CHARS = 40
_MAX_SOURCE_DOMAIN_CHARS = 253
_MAX_TCP_PORT = 65_535

_STATUS_ERROR_CODES: Mapping[int, str] = MappingProxyType(
    {
        400: "web_invalid_response",
        401: "web_not_configured",
        402: "web_quota_exhausted",
        403: "web_blocked_target",
        404: "web_provider_unavailable",
        408: "web_timeout",
        413: "web_response_too_large",
        429: "web_rate_limited",
        500: "web_provider_unavailable",
        502: "web_provider_unavailable",
        503: "web_provider_unavailable",
        504: "web_timeout",
    }
)

_BLOCKED_HOSTNAMES = frozenset(
    {
        "metadata.google.internal",
        "metadata",
        "instance-data",
    }
)
_BLOCKED_NETWORKS = (IPv4Network("100.64.0.0/10"),)
_AMBIGUOUS_BILLING_CODES = frozenset(
    {
        "web_invalid_response",
        "web_response_too_large",
    }
)

BillingStatus = Literal["billed", "not_billed", "unknown"]

ApiKeyResolver = Callable[[], str | None]


@dataclass(frozen=True, slots=True, kw_only=True)
class WebRetrievalRuntimeOptions:
    """Trusted per-call overrides resolved at the outbound boundary (§WEB-R1).

    The owner can change the Key, the timeouts and the search breadth without a
    restart. The Host resolves this object from its deployment snapshot right
    before each provider call; a client never supplies these values, and an
    absent field falls back to the frozen adapter defaults.
    """

    api_key: str | None = field(default=None, repr=False)
    record_outcome: Callable[[Mapping[str, Any]], None] | None = field(default=None, repr=False)
    search_timeout_seconds: float | None = None
    fetch_timeout_seconds: float | None = None
    default_search_results: int | None = None
    max_response_bytes: int | None = None

    def __post_init__(self) -> None:
        if self.api_key is not None and (
            not isinstance(self.api_key, str) or not self.api_key.strip()
        ):
            raise ValueError("api_key must be a non-empty string")
        for name in (
            "search_timeout_seconds",
            "fetch_timeout_seconds",
        ):
            value = getattr(self, name)
            if value is None:
                continue
            if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
                raise ValueError(f"{name} must be a positive number")
        if self.default_search_results is not None and (
            isinstance(self.default_search_results, bool)
            or not isinstance(self.default_search_results, int)
            or not 1 <= self.default_search_results <= MAX_SEARCH_RESULTS
        ):
            raise ValueError("default_search_results out of bounds")
        if self.max_response_bytes is not None and (
            isinstance(self.max_response_bytes, bool)
            or not isinstance(self.max_response_bytes, int)
            or self.max_response_bytes <= 0
        ):
            raise ValueError("max_response_bytes must be a positive integer")


RuntimeOptionsResolver = Callable[[], "WebRetrievalRuntimeOptions | None"]
"""Late-bound trusted options; ``None`` keeps the frozen deployment defaults."""

_ACTIVE_RUNTIME_OPTIONS: ContextVar[WebRetrievalRuntimeOptions | None] = ContextVar(
    "web_retrieval_runtime_options", default=None
)


@contextmanager
def web_retrieval_runtime_options_scope(
    options: WebRetrievalRuntimeOptions | None,
) -> Iterator[None]:
    """Bind the trusted per-Run options for the duration of one tool call.

    The Host wraps the inner executor call in this scope, so a shared executor
    never has to guess which Run's owner key and parameters apply. Nested scopes
    restore the previous binding on exit, and ``None`` keeps the settings-level
    fallback intact for tests and non-Run callers.
    """

    token = _ACTIVE_RUNTIME_OPTIONS.set(options)
    try:
        yield
    finally:
        _ACTIVE_RUNTIME_OPTIONS.reset(token)


class WebRetrievalError(Exception):
    """Adapter-local failure carrying a frozen ``web.*`` error code."""

    code: str
    unknown: bool
    effect_started: bool | None
    explicit_rejection: bool

    def __init__(
        self,
        code: str,
        *,
        unknown: bool = False,
        effect_started: bool | None = None,
        explicit_rejection: bool = False,
    ) -> None:
        if unknown:
            code = "web_unknown_outcome"
        web_error_category(code)
        super().__init__(code)
        self.code = code
        self.unknown = unknown
        self.effect_started = effect_started
        self.explicit_rejection = explicit_rejection


@dataclass(frozen=True, slots=True, kw_only=True)
class WebRetrievalSettings:
    """Provider endpoint, deferred secret resolver and adapter safety limits."""

    api_key_resolver: ApiKeyResolver
    base_url: str = WEB_RETRIEVAL_API_BASE_URL
    timeout_seconds: float | None = None
    max_response_bytes: int = MAX_WEB_RESPONSE_BYTES
    runtime_options: RuntimeOptionsResolver | None = None
    """Trusted per-call overrides resolved at send time (§WEB-R1).

    ``api_key_resolver`` remains the deployment-level fallback (environment
    mode); when ``runtime_options`` yields a Key it wins for that call.
    """

    def __post_init__(self) -> None:
        if not callable(self.api_key_resolver):
            raise ValueError("api_key_resolver must be callable")
        if self.runtime_options is not None and not callable(self.runtime_options):
            raise ValueError("runtime_options must be callable")
        base_url = self.base_url.strip()
        try:
            parts = urlsplit(base_url)
        except ValueError as exc:
            raise ValueError("base_url must be a valid URL") from exc
        if (
            parts.scheme != "https"
            or not parts.hostname
            or parts.username is not None
            or parts.password is not None
            or parts.query
            or parts.fragment
            or parts.path not in ("", "/")
        ):
            raise ValueError("base_url must be a fixed https origin")
        object.__setattr__(self, "base_url", base_url.rstrip("/"))
        if self.timeout_seconds is not None:
            if isinstance(self.timeout_seconds, bool) or not isinstance(
                self.timeout_seconds, (int, float)
            ):
                raise ValueError("timeout_seconds must be a positive number")
            if self.timeout_seconds <= 0:
                raise ValueError("timeout_seconds must be a positive number")
        if isinstance(self.max_response_bytes, bool) or not isinstance(
            self.max_response_bytes, int
        ):
            raise ValueError("max_response_bytes must be a positive integer")
        if self.max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be a positive integer")

    @property
    def search_url(self) -> str:
        return f"{self.base_url}{SEARCH_PATH}"

    @property
    def fetch_url(self) -> str:
        return f"{self.base_url}{FETCH_PATH}"


@dataclass(frozen=True, slots=True, kw_only=True)
class WebSearchResult:
    title: str
    url: str
    snippet: str
    published_at: str | None = None
    source_domain: str | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class WebSearchPage:
    results: tuple[WebSearchResult, ...]


@dataclass(frozen=True, slots=True, kw_only=True)
class WebFetchPage:
    url: str
    title: str
    content_text: str
    truncated: bool
    full_content: str = ""
    """Original extracted text before the model-facing projection cap.

    ``WEB-P4`` keeps it only long enough to capture the pre-truncation original
    as a derived Artifact; it is never projected into a ToolResult or an Event.
    """


class WebRetrievalClient:
    """Minimal provider client; inject an ``httpx.AsyncClient`` for tests."""

    def __init__(
        self,
        settings: WebRetrievalSettings,
        *,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._settings = settings
        self._client = (
            client
            if client is not None
            else httpx.AsyncClient(follow_redirects=False, trust_env=False)
        )
        self._owns_client = client is None

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def search(
        self,
        query: str,
        *,
        max_results: int | None = None,
        timeout_seconds: float | None = None,
        options: WebRetrievalRuntimeOptions | None = None,
    ) -> WebSearchPage:
        normalized = _validated_query(query)
        resolved = options if options is not None else self._runtime_options()
        default_count = (
            resolved.default_search_results
            if resolved is not None and resolved.default_search_results is not None
            else DEFAULT_SEARCH_RESULTS
        )
        count = _bounded_search_count(default_count if max_results is None else max_results)
        if resolved is not None and resolved.default_search_results is not None:
            count = min(count, resolved.default_search_results)
        payload = await self._post_json(
            self._settings.search_url,
            {"query": normalized, "count": count, "need_content": False},
            timeout_seconds=self._resolve_timeout(
                timeout_seconds,
                SEARCH_TIMEOUT_SECONDS,
                resolved,
                "search_timeout_seconds",
            ),
            options=resolved,
        )
        return _parse_search_page(payload, count)

    async def fetch(
        self,
        url: str,
        *,
        timeout_seconds: float | None = None,
        options: WebRetrievalRuntimeOptions | None = None,
    ) -> WebFetchPage:
        target = _validated_target(url)
        resolved = options if options is not None else self._runtime_options()
        payload = await self._post_json(
            self._settings.fetch_url,
            {"url": target},
            timeout_seconds=self._resolve_timeout(
                timeout_seconds,
                FETCH_TIMEOUT_SECONDS,
                resolved,
                "fetch_timeout_seconds",
            ),
            options=resolved,
        )
        return _parse_fetch_page(payload, target)

    def _runtime_options(self) -> WebRetrievalRuntimeOptions | None:
        resolver = self._settings.runtime_options
        if resolver is None:
            return None
        try:
            return resolver()
        except Exception:  # pragma: no cover - defensive resolution boundary
            logger.warning("web retrieval runtime options failed to resolve")
            return None

    def _resolve_timeout(
        self,
        override: float | None,
        default: float,
        options: WebRetrievalRuntimeOptions | None,
        field_name: str,
    ) -> float:
        if override is not None:
            return override
        if options is not None:
            candidate = getattr(options, field_name)
            if candidate is not None:
                return float(candidate)
        configured = self._settings.timeout_seconds
        return default if configured is None else configured

    async def _post_json(
        self,
        url: str,
        body: Mapping[str, object],
        *,
        timeout_seconds: float,
        options: WebRetrievalRuntimeOptions | None = None,
    ) -> Mapping[str, Any]:
        headers = {"Authorization": f"Bearer {self._resolve_api_key(options)}"}
        max_bytes = (
            options.max_response_bytes
            if options is not None and options.max_response_bytes is not None
            else self._settings.max_response_bytes
        )
        try:
            async with self._client.stream(
                "POST",
                url,
                json=dict(body),
                headers=headers,
                timeout=httpx.Timeout(timeout_seconds),
                follow_redirects=False,
            ) as response:
                if response.status_code != 200:
                    raise WebRetrievalError(
                        _status_error_code(response.status_code),
                        # A 429 is an explicit provider refusal even though the
                        # request left this process: known failure, quota spent.
                        explicit_rejection=response.status_code == 429,
                    )
                return await _read_bounded_json(response, max_bytes)
        except WebRetrievalError:
            raise
        except httpx.HTTPError as exc:
            raise _transport_error(exc) from exc

    def _resolve_api_key(self, options: WebRetrievalRuntimeOptions | None = None) -> str:
        try:
            raw = (
                options.api_key
                if options is not None and options.api_key is not None
                else self._settings.api_key_resolver()
            )
        except Exception as exc:
            raise WebRetrievalError("web_not_configured", effect_started=False) from exc
        if not isinstance(raw, str):
            raise WebRetrievalError("web_not_configured", effect_started=False)
        api_key = raw.strip()
        if not api_key or len(api_key) > _MAX_API_KEY_CHARS:
            raise WebRetrievalError("web_not_configured", effect_started=False)
        if any(ord(character) < 32 or ord(character) == 127 for character in api_key):
            raise WebRetrievalError("web_not_configured", effect_started=False)
        return api_key


_ARTIFACT_MEDIA_TYPE_TEXT = "text/plain; charset=utf-8"


@dataclass(frozen=True, slots=True, kw_only=True)
class _DispatchOutcome:
    """Tool output plus the pre-projection original, when one was dropped."""

    output: Mapping[str, Any]
    captured_content: str | None = None


class WebRetrievalToolExecutor:
    """``ToolExecutionPort`` projection of the provider client."""

    def __init__(
        self,
        client: WebRetrievalClient,
        *,
        now: Callable[[], datetime] | None = None,
        artifacts: ToolResultArtifactPort | None = None,
        runtime_options: RuntimeOptionsResolver | None = None,
    ) -> None:
        self._client = client
        self._now = now if now is not None else _utc_now
        self._artifacts = artifacts
        self._runtime_options = runtime_options

    def bind_artifact_store(self, artifacts: ToolResultArtifactPort | None) -> None:
        """Late-bind the Journal artifact store composed after the tool bundle."""

        self._artifacts = artifacts

    async def aclose(self) -> None:
        await self._client.aclose()

    async def invoke(
        self,
        invocation: ToolInvocation,
        context: ExecutionContext,
    ) -> ToolResult:
        del context
        started = time.perf_counter()
        try:
            outcome = await self._dispatch(invocation)
        except WebRetrievalError as error:
            return self._failure(invocation, error, started)
        except Exception:
            logger.warning("web retrieval adapter failed unexpectedly")
            return self._failure(
                invocation,
                WebRetrievalError("web_invalid_response"),
                started,
            )
        output, artifact_fields = await self._capture_original(invocation, outcome)
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        logger.debug(
            "web retrieval completed action=%s status=succeeded latency_ms=%d",
            invocation.action_id,
            latency_ms,
        )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=ToolStatus.SUCCEEDED,
            attempt=invocation.attempt,
            output=output,
            output_projection_version=OUTPUT_PROJECTION_VERSION_V2,
            latency_ms=latency_ms,
            artifact_ref=artifact_fields.get("artifact_ref"),
            artifact_bytes=artifact_fields.get("artifact_bytes"),
            artifact_preview=artifact_fields.get("artifact_preview"),
            artifact_error=artifact_fields.get("artifact_error"),
        )

    async def _capture_original(
        self,
        invocation: ToolInvocation,
        outcome: _DispatchOutcome,
    ) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
        """Capture the pre-truncation original as a derived Artifact.

        The model-facing projection stays bounded; the full text is only kept so
        ``tool_result.read`` can page it under the same authorization. A failed
        capture reports a safe ``artifact_error`` instead of pretending the
        original survived, and never blocks the tool result.
        """

        if outcome.captured_content is None:
            return outcome.output, {}
        fields = await store_artifact(
            self._artifacts,
            run_id=invocation.run_id,
            invocation_id=invocation.invocation_id,
            tenant_id=invocation.trusted_tenant_id,
            principal_id=invocation.trusted_principal_id,
            content=outcome.captured_content,
            capture_reason="adapter_truncated",
            media_type=_ARTIFACT_MEDIA_TYPE_TEXT,
        )
        if "artifact_ref" not in fields:
            return outcome.output, fields
        read_back = {
            "capability_id": TOOL_RESULT_READ_CAPABILITY_ID,
            "invocation_id": invocation.invocation_id,
            "total_chars": len(outcome.captured_content),
            "total_bytes": fields.get("artifact_bytes"),
        }
        return {**outcome.output, "read_back": read_back}, fields

    def _call_options(self) -> WebRetrievalRuntimeOptions | None:
        scoped = _ACTIVE_RUNTIME_OPTIONS.get()
        if scoped is not None:
            return scoped
        resolver = self._runtime_options
        if resolver is None:
            return self._client._runtime_options()
        try:
            return resolver()
        except Exception:  # pragma: no cover - defensive resolution boundary
            logger.warning("web retrieval runtime options failed to resolve")
            return None

    async def _dispatch(self, invocation: ToolInvocation) -> _DispatchOutcome:
        if (
            invocation.capability_id != WEB_RETRIEVAL_CAPABILITY_ID
            or invocation.capability_version != WEB_RETRIEVAL_CAPABILITY_VERSION
        ):
            raise WebRetrievalError("web_invalid_response")
        options = self._call_options()
        arguments = invocation.arguments
        if invocation.action_id == "search":
            query = _validated_query(arguments.get("query"))
            max_results = arguments.get("max_results")
            if max_results is None and options is not None:
                max_results = options.default_search_results
            count = _bounded_search_count(max_results)
            search_page = await self._client.search(query, max_results=count, options=options)
            output = _search_output(search_page, query, self._timestamp())
            return _DispatchOutcome(
                output=self._with_search_source_ids(invocation, output),
            )
        if invocation.action_id == "fetch":
            target = _validated_target(arguments.get("url"))
            fetch_page = await self._client.fetch(target, options=options)
            output = {
                **_fetch_output(fetch_page, self._timestamp()),
                "source_id": web_source_id(invocation.invocation_id, 0),
            }
            return _DispatchOutcome(
                output=output,
                captured_content=fetch_page.full_content or None,
            )
        raise WebRetrievalError("web_invalid_response")

    @staticmethod
    def _with_search_source_ids(
        invocation: ToolInvocation,
        output: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        rows = output.get("results")
        if not isinstance(rows, list):
            return output
        decorated: list[Any] = []
        for ordinal, row in enumerate(rows):
            if not isinstance(row, Mapping):
                decorated.append(row)
                continue
            decorated.append({**row, "source_id": web_source_id(invocation.invocation_id, ordinal)})
        return {**output, "results": decorated}

    def _timestamp(self) -> str:
        moment = self._now()
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return moment.astimezone(UTC).isoformat().replace("+00:00", "Z")

    def _failure(
        self,
        invocation: ToolInvocation,
        error: WebRetrievalError,
        started: float,
    ) -> ToolResult:
        latency_ms = max(0, int((time.perf_counter() - started) * 1000))
        logger.debug(
            "web retrieval completed action=%s status=%s error_code=%s latency_ms=%d",
            invocation.action_id,
            "unknown_outcome" if error.unknown else "failed",
            error.code,
            latency_ms,
        )
        if error.unknown:
            return ToolResult(
                invocation_id=invocation.invocation_id,
                status=ToolStatus.UNKNOWN_OUTCOME,
                effect_started=True,
                attempt=invocation.attempt,
                error_category=ToolErrorCategory.UNKNOWN_OUTCOME,
                error_code=error.code,
                retryable=False,
                latency_ms=latency_ms,
            )
        category = web_error_category(error.code)
        status = (
            ToolStatus.CANCELLED if category is ToolErrorCategory.CANCELLED else ToolStatus.FAILED
        )
        return ToolResult(
            invocation_id=invocation.invocation_id,
            status=status,
            attempt=invocation.attempt,
            error_category=category,
            error_code=error.code,
            retryable=False,
            latency_ms=latency_ms,
            effect_started=error.effect_started is not False,
            explicit_rejection=True if error.explicit_rejection else None,
        )


def build_web_retrieval_executor(
    settings: WebRetrievalSettings,
    *,
    client: WebRetrievalClient | None = None,
    now: Callable[[], datetime] | None = None,
    artifacts: ToolResultArtifactPort | None = None,
    runtime_options: RuntimeOptionsResolver | None = None,
) -> WebRetrievalToolExecutor:
    """Compose the WEB-P1 executor; the Host late-binds its Journal store."""

    resolved_client = client if client is not None else WebRetrievalClient(settings)
    return WebRetrievalToolExecutor(
        resolved_client,
        now=now,
        artifacts=artifacts,
        runtime_options=runtime_options,
    )


def web_retrieval_billing_status(result: ToolResult) -> BillingStatus:
    """Project provable billing facts; never claim ``free`` without evidence.

    A provider round trip that completed is evidence of a call, but an empty or
    fully filtered payload cannot prove whether the provider charged for it, so
    those outcomes stay ``unknown`` (§WEB-R1 filtered/empty fixes). A definite
    pre-send failure carries ``effect_started=False`` and is provably unbilled.
    """

    if result.status is ToolStatus.UNKNOWN_OUTCOME:
        return "unknown"
    if result.status is ToolStatus.SUCCEEDED:
        output = result.output
        if output is None:
            return "unknown"
        results = output.get("results")
        if results is not None:
            return "billed" if results else "unknown"
        content_text = output.get("content_text")
        if isinstance(content_text, str) and content_text.strip():
            return "billed"
        return "unknown"
    if result.effect_started is False:
        return "not_billed"
    if result.error_code in _AMBIGUOUS_BILLING_CODES:
        return "unknown"
    return "not_billed"


def _utc_now() -> datetime:
    return datetime.now(UTC)


def _validated_query(raw: object) -> str:
    if not isinstance(raw, str):
        raise WebRetrievalError("web_invalid_response", effect_started=False)
    query = raw.strip()
    if not query or len(query) > MAX_QUERY_CHARS:
        raise WebRetrievalError("web_invalid_response", effect_started=False)
    return query


def _bounded_search_count(raw: object) -> int:
    if raw is None:
        return DEFAULT_SEARCH_RESULTS
    if isinstance(raw, bool) or not isinstance(raw, int):
        raise WebRetrievalError("web_invalid_response", effect_started=False)
    return max(1, min(raw, MAX_SEARCH_RESULTS))


def _validated_target(raw: object) -> str:
    if not isinstance(raw, str):
        raise WebRetrievalError("web_invalid_url", effect_started=False)
    target = raw
    if target != target.strip():
        raise WebRetrievalError("web_invalid_url", effect_started=False)
    if not 8 <= len(target) <= MAX_URL_CHARS:
        raise WebRetrievalError("web_invalid_url", effect_started=False)
    try:
        parts = urlsplit(target)
        hostname = parts.hostname
        port = parts.port
    except ValueError as exc:
        raise WebRetrievalError("web_invalid_url", effect_started=False) from exc
    if parts.scheme.lower() not in ("http", "https") or not hostname:
        raise WebRetrievalError("web_invalid_url", effect_started=False)
    if parts.username is not None or parts.password is not None:
        raise WebRetrievalError("web_blocked_target", effect_started=False)
    if port is not None and not 0 < port <= _MAX_TCP_PORT:
        raise WebRetrievalError("web_invalid_url", effect_started=False)
    if _is_blocked_target(hostname.lower().rstrip(".")):
        raise WebRetrievalError("web_blocked_target", effect_started=False)
    return target


def _is_blocked_target(host: str) -> bool:
    if not host:
        return True
    if host in _BLOCKED_HOSTNAMES:
        return True
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        address = ip_address(host)
    except ValueError:
        return False
    if isinstance(address, IPv6Address) and address.ipv4_mapped is not None:
        address = address.ipv4_mapped
    if isinstance(address, IPv4Address) and any(
        address in network for network in _BLOCKED_NETWORKS
    ):
        return True
    if (
        address.is_loopback
        or address.is_private
        or address.is_link_local
        or address.is_reserved
        or address.is_multicast
        or address.is_unspecified
    ):
        return True
    return isinstance(address, IPv6Address) and address.is_site_local


def _status_error_code(status: int) -> str:
    known = _STATUS_ERROR_CODES.get(status)
    if known is not None:
        return known
    if 300 <= status < 400:
        return "web_redirect_loop"
    if status >= 500:
        return "web_provider_unavailable"
    return "web_invalid_response"


def _transport_error(error: httpx.HTTPError) -> WebRetrievalError:
    """Classify transport failures by whether the request could have been sent.

    ``effect_started=False`` is a trusted pre-send fact: the connection could not
    be established, so the provider cannot have observed the call. Mid-flight
    failures (``ReadTimeout``/``WriteError``/``ReadError``) stay ambiguous and
    surface as ``web_unknown_outcome`` for the Runtime's reconciliation path.
    """

    if isinstance(error, httpx.ConnectTimeout):
        return WebRetrievalError("web_timeout", effect_started=False)
    if isinstance(
        error,
        (
            httpx.ConnectError,
            httpx.PoolTimeout,
            httpx.ProxyError,
            httpx.UnsupportedProtocol,
        ),
    ):
        return WebRetrievalError("web_provider_unavailable", effect_started=False)
    if isinstance(error, httpx.LocalProtocolError):
        return WebRetrievalError("web_invalid_response", effect_started=False)
    return WebRetrievalError("web_unknown_outcome", unknown=True)


async def _read_bounded_json(
    response: httpx.Response,
    max_bytes: int,
) -> Mapping[str, Any]:
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise WebRetrievalError("web_response_too_large")
        chunks.append(chunk)
    try:
        payload = json.loads(b"".join(chunks))
    except (json.JSONDecodeError, UnicodeDecodeError):
        raise WebRetrievalError("web_invalid_response") from None
    if not isinstance(payload, Mapping):
        raise WebRetrievalError("web_invalid_response")
    return payload


def _parse_search_page(payload: Mapping[str, Any], count: int) -> WebSearchPage:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise WebRetrievalError("web_invalid_response")
    results: list[WebSearchResult] = []
    for raw in raw_results:
        parsed = _parse_search_result(raw)
        if parsed is None:
            continue
        results.append(parsed)
        if len(results) >= count:
            break
    return WebSearchPage(results=tuple(results))


def _parse_search_result(raw: object) -> WebSearchResult | None:
    if not isinstance(raw, Mapping):
        return None
    url = _normalized_result_url(raw.get("url"))
    if url is None:
        return None
    parsed_url = urlsplit(url)
    host = (parsed_url.hostname or "").lower()
    source_domain = _bounded(host, _MAX_SOURCE_DOMAIN_CHARS) or None
    title = (
        _provider_text(raw.get("title"))
        or _provider_text(raw.get("site_name"))
        or host
        or "untitled"
    )
    snippet = _provider_text(raw.get("snippet")) or _provider_text(raw.get("summary"))
    published_at = _provider_text(raw.get("date"))
    return WebSearchResult(
        title=_bounded(title, MAX_TITLE_CHARS),
        url=url,
        snippet=_bounded(snippet, MAX_SNIPPET_CHARS),
        published_at=(
            None if not published_at else _bounded(published_at, _MAX_PUBLISHED_AT_CHARS)
        ),
        source_domain=source_domain,
    )


def _parse_fetch_page(payload: Mapping[str, Any], url: str) -> WebFetchPage:
    raw_content = payload.get("content")
    if not isinstance(raw_content, str):
        raise WebRetrievalError("web_invalid_response")
    title = _provider_text(payload.get("title"))
    return WebFetchPage(
        url=url,
        title=_bounded(title, MAX_TITLE_CHARS),
        content_text=raw_content[:MAX_CONTENT_CHARS],
        truncated=len(raw_content) > MAX_CONTENT_CHARS,
        full_content=raw_content if len(raw_content) > MAX_CONTENT_CHARS else "",
    )


def _normalized_result_url(raw: object) -> str | None:
    if not isinstance(raw, str):
        return None
    candidate = raw.strip()
    if not candidate or len(candidate) > MAX_URL_CHARS:
        return None
    try:
        parts = urlsplit(candidate)
        _ = parts.port
    except ValueError:
        return None
    if parts.scheme.lower() not in ("http", "https") or not parts.hostname:
        return None
    if parts.username is not None or parts.password is not None:
        return None
    if _is_blocked_target(parts.hostname.lower().rstrip(".")):
        return None
    return candidate


def _provider_text(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return value.strip()


def _bounded(value: str, limit: int) -> str:
    return value[:limit]


def _search_output(
    page: WebSearchPage,
    query: str,
    fetched_at: str,
) -> Mapping[str, Any]:
    results: list[dict[str, Any]] = []
    for index, item in enumerate(page.results):
        result: dict[str, Any] = {
            "position": index + 1,
            "title": item.title,
            "url": item.url,
            "snippet": item.snippet,
        }
        if item.published_at is not None:
            result["published_at"] = item.published_at
        if item.source_domain is not None:
            result["source_domain"] = item.source_domain
        results.append(result)
    return {"query": query, "results": results, "fetched_at": fetched_at}


def _fetch_output(page: WebFetchPage, fetched_at: str) -> Mapping[str, Any]:
    output: dict[str, Any] = {
        "url": page.url,
        "final_url": page.url,
        "content_text": page.content_text,
        "truncated": page.truncated,
        "fetched_at": fetched_at,
    }
    if page.title:
        output["title"] = page.title
    return output


__all__ = [
    "BillingStatus",
    "DEFAULT_SEARCH_RESULTS",
    "FETCH_PATH",
    "MAX_WEB_RESPONSE_BYTES",
    "SEARCH_PATH",
    "WEB_RETRIEVAL_API_BASE_URL",
    "WEB_RETRIEVAL_PROVIDER_ID",
    "WebFetchPage",
    "WebRetrievalClient",
    "WebRetrievalError",
    "WebRetrievalSettings",
    "WebRetrievalToolExecutor",
    "WebSearchPage",
    "WebSearchResult",
    "build_web_retrieval_executor",
    "web_retrieval_billing_status",
]
