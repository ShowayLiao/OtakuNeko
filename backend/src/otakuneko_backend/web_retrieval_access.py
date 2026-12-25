"""Server-side authorization for per-Run web retrieval (§WEB-P2 + WEB-R1).

WEB-R1 moves the deployment decision from environment variables to a persisted,
user-managed configuration:

* the Host-level feature switch (:attr:`BackendConfig.web_retrieval_allowed`),
* the optional principal allowlist
  (:attr:`BackendConfig.web_retrieval_principals`),
* and the persisted :class:`WebRetrievalDeploymentSnapshot` owned by the local
  authorized user (enabled / paused / removed, encrypted provider key, and
  validated parameters).

Narrowing the Run's capability allowlist and scopes happens on the server from
trusted configuration, the persisted snapshot and the already-frozen
``UserInput``; a client can only ask for the feature, never for a wider scope
set. The provider key is decrypted inside the trust boundary only for the
duration of one outbound call and is never copied into the configuration
object, events or logs.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from harness_adapters.web_retrieval import WebRetrievalRuntimeOptions
from harness_core.contracts.events import EventType
from harness_core.contracts.tools import ToolInvocation, ToolStatus
from harness_core.contracts.web_retrieval import (
    WEB_CONFIRM_SCOPE,
    WEB_EXECUTE_SCOPE,
    WEB_RETRIEVAL_CAPABILITY_ID,
    WEB_SOURCE_REFERENCE_VERSION,
    WebRetrievalConfirmationPolicy,
    web_retrieval_granted_scopes,
    web_retrieval_options_from_run_options,
)
from harness_core.tools.web_retrieval import (
    WEB_RETRIEVAL_DEFINITIONS,
    WebCommittedSource,
    resolve_web_source_references,
    web_fetch_display_url,
    web_source_id,
)
from otakuneko_backend.config import BackendConfig
from otakuneko_backend.web_retrieval_deployment import (
    WebRetrievalDeploymentService,
    WebRetrievalOwner,
)
from otakuneko_backend.web_retrieval_settings import (
    WEB_RETRIEVAL_API_KEY_ENV,
    WEB_RETRIEVAL_DISABLED_CODE,
    WEB_RETRIEVAL_NOT_AUTHORIZED_CODE,
    WEB_RETRIEVAL_PAUSED_CODE,
    WEB_RETRIEVAL_UNCONFIGURED_CODE,
    WebRetrievalAuthorizer,
    make_web_retrieval_authorizer,
    web_retrieval_api_key,
    web_retrieval_call_limit,
    web_retrieval_effective_limits,
    web_retrieval_owner_for_context,
    web_retrieval_owner_for_identity,
    web_retrieval_principal_allowed,
    web_retrieval_settings_view,
    web_retrieval_snapshot,
    web_retrieval_unavailable_reason,
)

if TYPE_CHECKING:
    from harness_core.contracts.execution import ExecutionContext, RunRequest
    from harness_core.ports.approval_policy import ApprovalPolicy
    from harness_core.ports.journal import RunJournalPort

WebRetrievalRunScopeResolver = Callable[["ExecutionContext", "RunRequest"], "ExecutionContext"]
"""Narrow a trusted Run context from the frozen per-Run consent."""


def make_web_retrieval_run_scope_resolver(
    config: BackendConfig,
    deployment_service: WebRetrievalDeploymentService | None = None,
) -> WebRetrievalRunScopeResolver:
    """Build the service hook that narrows one Run to the granted web scopes.

    The identity/Profile ``capability_allowlist`` and scope set are the trusted
    upper bound. The resolver can only *remove* from them: a Run whose frozen
    consent is absent or unauthorized, or whose deployment is disabled, paused
    or unconfigured, loses the web capability and scopes. It never adds a
    capability that the trusted upper bound does not already contain.

    Recovery re-runs the resolver with the trusted Session context from the
    caller's identity and the original frozen ``RunRequest``, so a Run whose
    consent is still valid keeps its scopes while a revoked or paused one does
    not — without a backend restart.
    """

    def resolve(context: ExecutionContext, request: RunRequest) -> ExecutionContext:
        options = web_retrieval_options_from_run_options(request.run_options)
        authorized = (
            options is not None
            and web_retrieval_unavailable_reason(
                config,
                principal_id=context.principal_id,
                tenant_id=context.tenant_id,
                principal_kind=context.principal_kind,
                authorization_subject_ref=context.authorization_subject_ref,
                delegation_ref=context.delegation_ref,
                service=deployment_service,
            )
            is None
        )
        granted = web_retrieval_granted_scopes(options, authorized=authorized)
        # Never widen beyond the trusted upper bound.
        if WEB_RETRIEVAL_CAPABILITY_ID not in context.capability_allowlist:
            granted = frozenset()
        granted = granted & context.scopes
        scopes = (context.scopes - {WEB_EXECUTE_SCOPE, WEB_CONFIRM_SCOPE}) | granted
        capabilities = context.capability_allowlist - {WEB_RETRIEVAL_CAPABILITY_ID}
        if granted:
            capabilities = capabilities | {WEB_RETRIEVAL_CAPABILITY_ID}
        if scopes == context.scopes and capabilities == context.capability_allowlist:
            return context
        return replace(context, scopes=scopes, capability_allowlist=capabilities)

    return resolve


def web_retrieval_approval_policies() -> tuple[ApprovalPolicy, ...]:
    """Registered ``approval.policy`` objects owned by the Host.

    The confirmation policy is always registered: it only interprets trusted
    facts for ``web-retrieval`` invocations and abstains everywhere else, so an
    ordinary Run keeps its byte-for-byte routing behavior.
    """

    return (WebRetrievalConfirmationPolicy(),)


def web_retrieval_runtime_options(
    service: WebRetrievalDeploymentService | None,
    owner: WebRetrievalOwner | None,
) -> WebRetrievalRuntimeOptions | None:
    """Decrypt the owner key and parameters for one outbound call.

    The snapshot is re-read per call so pause/remove/replace take effect
    immediately, and an absent, paused, disabled or undecryptable configuration
    yields ``None`` so the executor fails closed with ``web_not_configured``
    instead of silently reusing a stale key.
    """

    if service is None or owner is None:
        return None
    snapshot = service.state(owner, refresh=True)
    if snapshot is None or not snapshot.enabled or not snapshot.credential_configured:
        return None
    api_key = service.resolve_api_key(snapshot)
    if api_key is None:
        return None
    parameters = snapshot.parameters
    return WebRetrievalRuntimeOptions(
        api_key=api_key,
        record_outcome=lambda outcome: service.record_outcome(snapshot, outcome),
        search_timeout_seconds=float(parameters.search_timeout_seconds),
        fetch_timeout_seconds=float(parameters.fetch_timeout_seconds),
        default_search_results=parameters.default_search_results,
        max_response_bytes=parameters.max_response_bytes,
    )


def make_web_retrieval_read_guard(
    config: BackendConfig,
    service: WebRetrievalDeploymentService | None = None,
) -> Callable[[ExecutionContext, ToolInvocation], Awaitable[None]] | None:
    """Re-check authorization before a committed web result is read again.

    A stored result may still reference data captured under the user's web
    retrieval deployment. Reading it again requires the *current* deployment to
    remain authorized, so pausing or removing the configuration revokes later
    reads of previously captured content as well.
    """

    web_capability_ids = frozenset(item.capability_id for item in WEB_RETRIEVAL_DEFINITIONS)

    async def _guard(context: ExecutionContext, invocation: ToolInvocation) -> None:
        if invocation.capability_id not in web_capability_ids:
            return
        if (
            invocation.capability_id not in context.capability_allowlist
            or WEB_EXECUTE_SCOPE not in context.scopes
        ):
            raise PermissionError("web retrieval result read authorization was revoked")
        principal_id = context.principal_id or ""
        if not web_retrieval_principal_allowed(config, principal_id):
            raise PermissionError("web retrieval result read is not authorized")
        reason = web_retrieval_unavailable_reason(
            config,
            principal_id=principal_id,
            tenant_id=context.tenant_id or "local",
            principal_kind=context.principal_kind,
            authorization_subject_ref=context.authorization_subject_ref,
            delegation_ref=context.delegation_ref,
            service=service,
        )
        if reason is not None:
            raise PermissionError(f"web retrieval result read is no longer available: {reason}")

    return _guard


# ---------------------------------------------------------------------------
# WEB-P4: verified citations projected from committed results
# ---------------------------------------------------------------------------

_WEB_SOURCE_ID_TOKEN = re.compile(r"web-[0-9a-f]{16}")
"""Short citation token the model is told to use; the server owns the mapping."""

_WEB_SOURCE_ID_SCAN_LIMIT = 64
"""Upper bound of distinct citations projected for one answer."""


@dataclass(frozen=True, slots=True, kw_only=True)
class WebSourceCitationView:
    """One citation that was verified against this Run's committed results.

    ``source_id``/``url``/``title`` come from the persisted result, never from
    the model text: the model only gets to name the token. ``read`` distinguishes
    a page whose body was fetched from a page that only appeared in search
    results. ``available`` stays ``True`` for projected citations because an
    unverifiable or unavailable source is dropped instead of being presented as
    verified; the projection reports it through ``unresolved`` instead.
    """

    source_id: str
    url: str
    title: str
    read: bool
    available: bool = True

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": WEB_SOURCE_REFERENCE_VERSION,
            "source_id": self.source_id,
            "url": self.url,
            "title": self.title,
            "read": self.read,
            "available": self.available,
        }


@dataclass(frozen=True, slots=True, kw_only=True)
class WebCitationProjection:
    """Verified citations plus the tokens that could not be verified."""

    citations: tuple[WebSourceCitationView, ...] = ()
    unresolved: tuple[str, ...] = ()


WebCitationProjector = Callable[[str], Awaitable[WebCitationProjection]]
"""Project the terminal assistant message of one Run into verified citations."""


def _safe_http_url(value: object) -> str | None:
    if not isinstance(value, str) or len(value) > 2048:
        return None
    if not value.startswith(("https://", "http://")):
        return None
    return web_fetch_display_url(value, max_chars=2048) or None


async def project_run_web_citations(
    journal: RunJournalPort,
    *,
    run_id: str,
) -> WebCitationProjection:
    """Cross-check the final answer's citation tokens against committed results.

    Only results that were actually committed for *this* Run are considered
    sources. A token that names another Run, an uncommitted invocation or an
    invented identifier is reported as unresolved and is never rendered as a
    verified source. The model text is treated as untrusted: URLs and titles
    always come from the persisted ``ToolResult``.
    """

    final = await journal.load_final_answer(run_id)
    if final is None or _WEB_SOURCE_ID_TOKEN.search(final.content) is None:
        return WebCitationProjection()
    events = await journal.list_events(run_id)
    committed: list[WebCommittedSource] = []
    read_sources: set[str] = set()
    invocation_ids = tuple(
        dict.fromkeys(
            event.payload["invocation_id"]
            for event in events
            if event.event_type == EventType.TOOL_INTENT.value
            and event.payload.get("capability_id") == WEB_RETRIEVAL_CAPABILITY_ID
            and isinstance(event.payload.get("invocation_id"), str)
            and event.payload["invocation_id"]
        )
    )
    for invocation_id in invocation_ids:
        invocation = await journal.load_invocation(invocation_id)
        result = await journal.load_result(invocation_id)
        if (
            invocation is None
            or result is None
            or result.status is not ToolStatus.SUCCEEDED
            or result.output is None
        ):
            continue
        if invocation.action_id == "search":
            rows = result.output.get("results")
            if not isinstance(rows, Sequence) or isinstance(rows, (str, bytes)):
                continue
            for ordinal, row in enumerate(rows):
                if not isinstance(row, Mapping):
                    continue
                url = _safe_http_url(row.get("url"))
                if url is None:
                    continue
                title = row.get("title")
                committed.append(
                    WebCommittedSource(
                        run_id=run_id,
                        invocation_id=invocation_id,
                        result_ordinal=ordinal,
                        url=url,
                        title=title if isinstance(title, str) else "",
                    )
                )
        elif invocation.action_id == "fetch":
            url = _safe_http_url(result.output.get("url")) or _safe_http_url(
                invocation.arguments.get("url")
            )
            if url is None:
                continue
            title = result.output.get("title")
            committed.append(
                WebCommittedSource(
                    run_id=run_id,
                    invocation_id=invocation_id,
                    result_ordinal=0,
                    url=url,
                    title=title if isinstance(title, str) else "",
                )
            )
            # A fetch that returned an empty body did not actually read a page:
            # the citation stays visible but must not claim ``read=True``.
            body = result.output.get("content_text")
            if (
                isinstance(body, str)
                and body.strip()
                and (not result.output.get("truncated") or result.artifact_ref)
            ):
                read_sources.add(web_source_id(invocation_id, 0))
    if not committed:
        return WebCitationProjection(unresolved=tuple(_WEB_SOURCE_ID_TOKEN.findall(final.content)))
    references, unresolved = resolve_web_source_references(
        run_id=run_id,
        answer=final.content,
        committed=tuple(committed),
    )
    citations = tuple(
        WebSourceCitationView(
            source_id=reference.source_id,
            url=reference.url,
            title=reference.title,
            read=reference.source_id in read_sources,
        )
        for reference in references[:_WEB_SOURCE_ID_SCAN_LIMIT]
    )
    return WebCitationProjection(citations=citations, unresolved=unresolved)


def make_web_citation_projector(
    journal_getter: Callable[[], RunJournalPort | None],
) -> WebCitationProjector:
    """Bind the projector to the Host's long-lived Journal lazily."""

    async def project(run_id: str) -> WebCitationProjection:
        journal = journal_getter()
        if journal is None:
            return WebCitationProjection()
        return await project_run_web_citations(journal, run_id=run_id)

    return project


__all__ = [
    "WEB_RETRIEVAL_API_KEY_ENV",
    "WEB_RETRIEVAL_DISABLED_CODE",
    "WEB_RETRIEVAL_NOT_AUTHORIZED_CODE",
    "WEB_RETRIEVAL_PAUSED_CODE",
    "WEB_RETRIEVAL_UNCONFIGURED_CODE",
    "WebCitationProjection",
    "WebCitationProjector",
    "WebRetrievalAuthorizer",
    "WebRetrievalRunScopeResolver",
    "WebSourceCitationView",
    "make_web_citation_projector",
    "make_web_retrieval_authorizer",
    "make_web_retrieval_read_guard",
    "make_web_retrieval_run_scope_resolver",
    "project_run_web_citations",
    "web_retrieval_api_key",
    "web_retrieval_approval_policies",
    "web_retrieval_call_limit",
    "web_retrieval_effective_limits",
    "web_retrieval_owner_for_context",
    "web_retrieval_owner_for_identity",
    "web_retrieval_runtime_options",
    "web_retrieval_settings_view",
    "web_retrieval_snapshot",
    "web_retrieval_unavailable_reason",
]
