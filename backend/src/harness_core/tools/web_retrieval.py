"""Server-owned capability definitions for optional web retrieval.

The Runtime contract for ``web.search`` / ``web.fetch`` is defined here; the
actual network access, provider SDKs, consent enforcement, per-call confirmation
panel, durable attempt records and accounting live outside ``harness_core``
(``WEB-P1``/``WEB-P2``). Keeping the definitions in Core has three benefits:
Registry validation, approval policy matching and the catalog digest all operate
on the same immutable, bounded facts regardless of which Host composes them.

Every call is an externally visible read that may compromise privacy
(browsing is observable, replay is impossible), so the definitions are modeled
as ``EXTERNAL_SIDE_EFFECT`` with ``NO_RETRY`` + ``REQUIRED`` idempotency: a call
that fails after the request left the process becomes ``UNKNOWN_OUTCOME`` and
must be reconciled by a human decision, never re-dispatched blindly.

Contract: ``docs/contracts/web-retrieval-v1.md``.
Decision: ``docs/adr/ADR-0040-web-retrieval-capability-boundary.md``.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any
from urllib.parse import urlsplit

from harness_core.contracts.codec import (
    ContractValidationError,
    require_int,
    require_non_empty_str,
)
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    ReconciliationMode,
    RetryClass,
    RiskClass,
    ToolErrorCategory,
    ToolResult,
)
from harness_core.contracts.web_retrieval import (
    WEB_EXECUTE_SCOPE,
    WEB_RETRIEVAL_APPROVAL_POLICY_REF,
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_RETRIEVAL_CAPABILITY_VERSION,
    WebSourceReference,
)

# --- Server-side execution limits (``WEB-P1`` enforces them) -----------------

MAX_QUERY_CHARS = 400
MAX_SEARCH_RESULTS = 10
MAX_URL_CHARS = 2048
MAX_TITLE_CHARS = 300
MAX_SNIPPET_CHARS = 500
MAX_CONTENT_CHARS = 20_000
MAX_RUN_EXTERNAL_CALLS = 8
"""Hard ceiling of web provider calls one model call may trigger."""

MAX_RUN_FETCH_URLS = 4
"""At most four distinct pages may be fetched by one model call."""

MIN_EXTERNAL_CALL_INTERVAL_SECONDS = 30.0
"""Minimum spacing between two web provider calls of the same Run."""

SEARCH_TIMEOUT_SECONDS = 30.0
FETCH_TIMEOUT_SECONDS = 30.0

MAX_DISPLAY_URL_CHARS = 200

# --- Public source references (``WEB-P4``) -----------------------------------
#
# A model may cite a web result by a short, server-derived ``source_id``. The id
# is a deterministic function of the committed Invocation identity and the
# result ordinal, so it can be re-derived at read time without trusting the
# model, the client or the answer text. It is only meaningful together with the
# Run and Invocation it was derived from.

WEB_SOURCE_ID_PREFIX = "web-"
WEB_SOURCE_ID_DIGEST_CHARS = 16
WEB_SOURCE_ID_MAX_CHARS = len(WEB_SOURCE_ID_PREFIX) + WEB_SOURCE_ID_DIGEST_CHARS
_WEB_SOURCE_TOKEN_RE = re.compile(r"web-[0-9a-f]{16}")

# --- Result size / truncation targets (adapter-owned, contract-frozen) -------

SEARCH_RESULT_FIELD_LIMITS: Mapping[str, int] = MappingProxyType(
    {
        "title": MAX_TITLE_CHARS,
        "snippet": MAX_SNIPPET_CHARS,
        "url": MAX_URL_CHARS,
        "published_at": 40,
        "source_domain": 253,
    }
)
FETCH_CONTENT_MAX_CHARS = MAX_CONTENT_CHARS
FETCH_PREVIEW_MAX_CHARS = 2_000

# --- Error projection --------------------------------------------------------

WEB_ERROR_CATEGORIES: Mapping[str, ToolErrorCategory] = MappingProxyType(
    {
        "web_not_configured": ToolErrorCategory.AUTHORIZATION,
        "web_provider_unavailable": ToolErrorCategory.PROVIDER_ERROR,
        "web_invalid_url": ToolErrorCategory.VALIDATION,
        "web_blocked_target": ToolErrorCategory.AUTHORIZATION,
        "web_unsupported_content_type": ToolErrorCategory.VALIDATION,
        "web_invalid_response": ToolErrorCategory.PROVIDER_ERROR,
        "web_response_too_large": ToolErrorCategory.VALIDATION,
        "web_timeout": ToolErrorCategory.TIMEOUT,
        "web_rate_limited": ToolErrorCategory.PROVIDER_ERROR,
        "web_quota_exhausted": ToolErrorCategory.BUDGET,
        "web_redirect_loop": ToolErrorCategory.PROVIDER_ERROR,
        "web_cancelled": ToolErrorCategory.CANCELLED,
        "web_unknown_outcome": ToolErrorCategory.UNKNOWN_OUTCOME,
    }
)
"""Stable ``web.*`` error codes mapped to the Execution Protocol categories.

``UNKNOWN_OUTCOME`` is deliberately excluded from ``ToolErrorCategory`` values
that a failed call may report with a definite outcome; it is only produced when
the adapter cannot prove whether the request left the process.
"""


def web_error_category(code: str) -> ToolErrorCategory:
    """Return the protocol category for a ``web.*`` adapter error code."""

    try:
        return WEB_ERROR_CATEGORIES[code]
    except KeyError:  # pragma: no cover - adapter bug, not user input
        raise ValueError(f"unknown web retrieval error code: {code}") from None


# --- Bounded schemas ---------------------------------------------------------

SEARCH_RESULT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "position": {"type": "integer", "minimum": 1},
        "title": {"type": "string", "minLength": 1, "maxLength": MAX_TITLE_CHARS},
        "url": {"type": "string", "minLength": 1, "maxLength": MAX_URL_CHARS},
        "snippet": {"type": "string", "maxLength": MAX_SNIPPET_CHARS},
        "published_at": {"type": "string", "maxLength": 40},
        "source_domain": {"type": "string", "maxLength": 253},
        # ``WEB-P4``: stable server-derived citation id for this result row.
        "source_id": {"type": "string", "maxLength": WEB_SOURCE_ID_MAX_CHARS},
    },
    "required": ["position", "title", "url", "snippet"],
    "additionalProperties": False,
}

_SEARCH_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_CHARS},
        "max_results": {"type": "integer", "minimum": 1, "maximum": MAX_SEARCH_RESULTS},
    },
    "required": ["query"],
    "additionalProperties": False,
}

_SEARCH_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {"type": "string", "minLength": 1, "maxLength": MAX_QUERY_CHARS},
        "results": {"type": "array", "items": SEARCH_RESULT_SCHEMA},
        "fetched_at": {"type": "string", "minLength": 1, "maxLength": 40},
    },
    "required": ["query", "results", "fetched_at"],
    "additionalProperties": False,
}

_FETCH_INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "minLength": 8, "maxLength": MAX_URL_CHARS},
    },
    "required": ["url"],
    "additionalProperties": False,
}

_FETCH_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "url": {"type": "string", "minLength": 1, "maxLength": MAX_URL_CHARS},
        "final_url": {"type": "string", "minLength": 1, "maxLength": MAX_URL_CHARS},
        "title": {"type": "string", "maxLength": MAX_TITLE_CHARS},
        "published_at": {"type": "string", "maxLength": 40},
        "content_text": {"type": "string", "maxLength": MAX_CONTENT_CHARS},
        "truncated": {"type": "boolean"},
        "fetched_at": {"type": "string", "minLength": 1, "maxLength": 40},
        # ``WEB-P4``: stable citation id and bounded read-back hint for the
        # captured original when the projection dropped part of the page.
        "source_id": {"type": "string", "maxLength": WEB_SOURCE_ID_MAX_CHARS},
        "read_back": {
            "type": "object",
            "properties": {
                "capability_id": {"type": "string"},
                "invocation_id": {"type": "string"},
                "total_chars": {"type": "integer", "minimum": 0},
                "total_bytes": {"type": "integer", "minimum": 0},
            },
            "required": ["capability_id", "invocation_id", "total_chars", "total_bytes"],
            "additionalProperties": False,
        },
    },
    "required": ["url", "final_url", "content_text", "truncated", "fetched_at"],
    "additionalProperties": False,
}


# --- Capability definitions --------------------------------------------------


def web_search_definition() -> CapabilityDefinition:
    """``web.search``: one search provider query."""

    return CapabilityDefinition(
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id="search",
        description=(
            "Search the public web and return at most a few bounded results. "
            "Use only when the user's request needs current external information. "
            "Cite a result by its returned source_id; do not invent urls."
        ),
        input_schema=_SEARCH_INPUT_SCHEMA,
        output_schema=_SEARCH_OUTPUT_SCHEMA,
        effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
        risk_class=RiskClass.MEDIUM,
        permission_requirements=(WEB_EXECUTE_SCOPE,),
        timeout_seconds=SEARCH_TIMEOUT_SECONDS,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref=WEB_RETRIEVAL_APPROVAL_POLICY_REF,
        reconciliation_mode=ReconciliationMode.MANUAL,
    )


def web_fetch_definition() -> CapabilityDefinition:
    """``web.fetch``: fetch and clean one page the user asked to inspect."""

    return CapabilityDefinition(
        capability_id=WEB_RETRIEVAL_CAPABILITY_ID,
        capability_version=WEB_RETRIEVAL_CAPABILITY_VERSION,
        action_id="fetch",
        description=(
            "Fetch one public web page and return its cleaned main text with the "
            "final URL and an explicit truncation flag. When the text is truncated "
            "the result carries an artifact and a bounded read_back hint; read more "
            "with tool_result.read instead of assuming the missing text. Cite the "
            "page by its returned source_id."
        ),
        input_schema=_FETCH_INPUT_SCHEMA,
        output_schema=_FETCH_OUTPUT_SCHEMA,
        effect_class=EffectClass.EXTERNAL_SIDE_EFFECT,
        risk_class=RiskClass.MEDIUM,
        permission_requirements=(WEB_EXECUTE_SCOPE,),
        timeout_seconds=FETCH_TIMEOUT_SECONDS,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
        approval_policy_ref=WEB_RETRIEVAL_APPROVAL_POLICY_REF,
        reconciliation_mode=ReconciliationMode.MANUAL,
    )


WEB_SEARCH_DEFINITION = web_search_definition()
WEB_FETCH_DEFINITION = web_fetch_definition()
WEB_RETRIEVAL_DEFINITIONS: tuple[CapabilityDefinition, ...] = (
    WEB_SEARCH_DEFINITION,
    WEB_FETCH_DEFINITION,
)


def web_retrieval_definitions() -> tuple[CapabilityDefinition, ...]:
    """Fresh tuple copy so composed registries never share mutable state."""

    return WEB_RETRIEVAL_DEFINITIONS


# --- Display projections (need no authority, shown to a human) ---------------


def web_fetch_display_url(url: str, *, max_chars: int = MAX_DISPLAY_URL_CHARS) -> str:
    """Sanitized URL for confirmation panels, logs and progress text.

    Userinfo, query string and fragment are stripped because they may carry
    credentials or private tokens; the scheme/host/path shape is enough for a
    human to judge the request.
    """

    if not isinstance(url, str):
        raise TypeError("url must be a string")
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    if not parts.scheme or not parts.hostname:
        return ""
    host = parts.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    try:
        port = parts.port
    except ValueError:
        return ""
    netloc = host if port is None else f"{host}:{port}"
    display = f"{parts.scheme.lower()}://{netloc}{parts.path or '/'}"
    if len(display) > max_chars:
        display = display[: max_chars - 3] + "..."
    return display


# --- Source reference derivation and resolution (``WEB-P4``) -----------------


def web_source_id(invocation_id: str, result_ordinal: int) -> str:
    """Derive the stable short citation id of one committed web result."""

    identifier = require_non_empty_str(invocation_id, "invocation_id")
    ordinal = require_int(result_ordinal, "result_ordinal", minimum=0)
    digest = hashlib.sha256(f"{identifier}\x1f{ordinal}".encode()).hexdigest()
    return f"{WEB_SOURCE_ID_PREFIX}{digest[:WEB_SOURCE_ID_DIGEST_CHARS]}"


@dataclass(frozen=True, slots=True, kw_only=True)
class WebCommittedSource:
    """One web result fact read back from the Journal for citation checking.

    ``run_id``/``invocation_id``/``result_ordinal`` are the committed identity the
    reference is bound to; ``url``/``title`` are the stored facts a projection
    may show. The short ``source_id`` is never trusted from an answer.
    """

    run_id: str
    invocation_id: str
    result_ordinal: int
    url: str
    title: str = ""

    def __post_init__(self) -> None:
        require_non_empty_str(self.run_id, "run_id")
        require_non_empty_str(self.invocation_id, "invocation_id")
        require_int(self.result_ordinal, "result_ordinal", minimum=0)
        require_non_empty_str(self.url, "url")

    @property
    def source_id(self) -> str:
        return web_source_id(self.invocation_id, self.result_ordinal)


def resolve_web_source_references(
    *,
    run_id: str,
    answer: str,
    committed: Iterable[WebCommittedSource],
) -> tuple[tuple[WebSourceReference, ...], tuple[str, ...]]:
    """Resolve ``source_id`` tokens in a final answer against committed results.

    Returns the verified references in first-citation order (deduplicated) and
    the tokens that do not resolve to a committed web result of the same Run.
    URL and title always come from the committed result, never from the answer,
    so a model cannot fabricate a verified source by inventing a URL.
    """

    require_non_empty_str(run_id, "run_id")
    if not isinstance(answer, str):
        raise ContractValidationError("answer must be a string")
    index: dict[str, WebCommittedSource] = {}
    seen: set[str] = set()
    for source in committed:
        if not isinstance(source, WebCommittedSource):
            raise ContractValidationError("committed web source must be WebCommittedSource")
        if source.run_id != run_id:
            raise ContractValidationError("committed web source belongs to another Run")
        identifier = source.source_id
        if identifier not in seen:
            seen.add(identifier)
            index[identifier] = source
    verified: list[WebSourceReference] = []
    unresolved: list[str] = []
    resolved: set[str] = set()
    rejected: set[str] = set()
    for token in _WEB_SOURCE_TOKEN_RE.findall(answer):
        if token in resolved or token in rejected:
            continue
        committed_source = index.get(token)
        if committed_source is None:
            rejected.add(token)
            unresolved.append(token)
            continue
        try:
            reference = WebSourceReference(
                source_id=token,
                run_id=committed_source.run_id,
                invocation_id=committed_source.invocation_id,
                result_ordinal=committed_source.result_ordinal,
                url=committed_source.url,
                title=committed_source.title,
            )
        except ContractValidationError:
            rejected.add(token)
            unresolved.append(token)
            continue
        resolved.add(token)
        verified.append(reference)
    return tuple(verified), tuple(unresolved)


def web_result_facts(result: ToolResult) -> dict[str, object]:
    """Bounded, non-sensitive facts about one committed web result (``WEB-P4``).

    The Inspector may show what one web call produced without exposing the
    query, full URL, page body or anything the model wrote: only short source
    ids, result/domain counts and the read-back/truncation flags are derived
    here. Unknown or malformed fields are dropped instead of being relayed.
    """

    output = result.output if isinstance(result.output, Mapping) else {}
    facts: dict[str, object] = {}
    source_ids: list[str] = []
    domains: list[str] = []
    ordinal = 0
    rows = output.get("results")
    if isinstance(rows, Sequence) and not isinstance(rows, (str, bytes)):
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            identifier = row.get("source_id")
            if isinstance(identifier, str) and _WEB_SOURCE_TOKEN_RE.fullmatch(identifier):
                source_ids.append(identifier)
            host = _safe_host(row.get("url"))
            if host is not None and host not in domains:
                domains.append(host)
            ordinal += 1
    identifier = output.get("source_id")
    if isinstance(identifier, str) and _WEB_SOURCE_TOKEN_RE.fullmatch(identifier):
        source_ids.append(identifier)
    host = _safe_host(output.get("url"))
    if host is not None and host not in domains:
        domains.append(host)
    if source_ids:
        facts["source_count"] = len(source_ids)
        facts["source_ids"] = source_ids[:8]
    if domains:
        facts["domains"] = domains[:8]
    if isinstance(output.get("truncated"), bool):
        facts["truncated"] = output["truncated"]
    read_back = output.get("read_back")
    if isinstance(read_back, bool):
        facts["read_back"] = read_back
    elif isinstance(read_back, Mapping):
        facts["read_back"] = True
    artifact_ref = result.artifact_ref if isinstance(result.artifact_ref, str) else None
    if not artifact_ref:
        candidate = output.get("artifact_ref")
        artifact_ref = candidate if isinstance(candidate, str) else None
    if artifact_ref:
        facts["artifact_ref"] = artifact_ref[:128]
    return facts


def _safe_host(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        parsed = urlsplit(value)
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        return None
    host = parsed.hostname.lower()
    return host[:120] if host else None


__all__ = [
    "FETCH_CONTENT_MAX_CHARS",
    "FETCH_PREVIEW_MAX_CHARS",
    "FETCH_TIMEOUT_SECONDS",
    "MAX_CONTENT_CHARS",
    "MAX_DISPLAY_URL_CHARS",
    "MAX_QUERY_CHARS",
    "MAX_RUN_EXTERNAL_CALLS",
    "MAX_RUN_FETCH_URLS",
    "MAX_SEARCH_RESULTS",
    "MAX_SNIPPET_CHARS",
    "MAX_TITLE_CHARS",
    "MAX_URL_CHARS",
    "MIN_EXTERNAL_CALL_INTERVAL_SECONDS",
    "SEARCH_TIMEOUT_SECONDS",
    "WEB_ERROR_CATEGORIES",
    "WEB_FETCH_DEFINITION",
    "WEB_RETRIEVAL_DEFINITIONS",
    "WEB_SEARCH_DEFINITION",
    "WEB_SOURCE_ID_DIGEST_CHARS",
    "WEB_SOURCE_ID_MAX_CHARS",
    "WEB_SOURCE_ID_PREFIX",
    "WebCommittedSource",
    "resolve_web_source_references",
    "web_error_category",
    "web_fetch_definition",
    "web_fetch_display_url",
    "web_result_facts",
    "web_retrieval_definitions",
    "web_search_definition",
    "web_source_id",
]
