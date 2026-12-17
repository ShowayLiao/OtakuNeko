"""Versioned, read-only client that maps Personal results into Core contracts."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any

from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionService
from harness_core.contracts.context import (
    ContextFragment,
    ContextProviderRequest,
    ContextProviderResult,
    SourceKind,
    TrustLabel,
)
from harness_core.contracts.context import (
    SourceRef as CoreSourceRef,
)
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.memory import (
    MemoryKind,
    MemoryQuery,
    MemoryQueryResult,
    MemorySourceKind,
    MemoryStatus,
)
from harness_core.contracts.memory import (
    MemoryRecord as CoreMemoryRecord,
)
from harness_core.ports.context_contributor import ContextContributor
from harness_core.ports.memory import MemoryReader
from otakuneko_personal.contracts import SourceRef, TrustedPersonalContext
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.retrieval import (
    MAX_RESULTS,
    MAX_TOKEN_BUDGET,
    InvalidRetrievalQuery,
    PersonalRetrievalService,
    RetrievalQuery,
    RetrievedFragment,
    TranscriptMessageHit,
    TranscriptMessageSearchPage,
)

PERSONAL_READ_PROTOCOL_VERSION = "personal-memory-read-v1"
_HINT_TERM = re.compile(r"[\w-]+|[\u4e00-\u9fff]+", re.UNICODE)


class PersonalMemoryClient(MemoryReader, ContextContributor):
    """Expose Personal L0 candidates through Reader or ContextFragment contracts."""

    protocol_version = PERSONAL_READ_PROTOCOL_VERSION
    contributor_id = "personal.memory"
    contributor_version = PERSONAL_READ_PROTOCOL_VERSION

    def __init__(
        self,
        retrieval: PersonalRetrievalService,
        context_factory: Callable[[ExecutionContext], TrustedPersonalContext],
    ) -> None:
        self._retrieval = retrieval
        self._context_factory = context_factory

    async def query(self, request: MemoryQuery, context: ExecutionContext) -> MemoryQueryResult:
        if not isinstance(request, MemoryQuery):
            raise TypeError("request must be a MemoryQuery")
        memory_types = _memory_types(request)
        personal_context = self._context_factory(context)
        result = await self._retrieval.reader_query(
            personal_context,
            RetrievalQuery(
                keywords=request.keywords,
                memory_types=memory_types,
                limit=min(request.limit, MAX_RESULTS),
                token_budget=min(request.token_budget or MAX_TOKEN_BUDGET, MAX_TOKEN_BUDGET),
                as_of=request.as_of,
            ),
        )
        records = tuple(
            _core_memory_record(personal_context, fragment)
            for fragment in result.fragments
            if fragment.kind == "memory" and fragment.memory_id is not None
        )
        refs = tuple(dict.fromkeys(ref for record in records for ref in record.source_refs))
        return MemoryQueryResult(
            records=records,
            source_refs=refs,
            query_strategy=result.query_strategy,
            retrieval_policy_version=self.protocol_version,
            truncated=result.truncated,
            warnings=result.warnings,
        )

    async def search_tool(
        self,
        context: ExecutionContext,
        *,
        query: str,
        filters: Mapping[str, Any],
        budget: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        _require_conversation_run(context)
        personal_context = self._context_factory(context)
        memory_types = _search_memory_types(filters)
        keywords = _search_keywords(query)
        try:
            result = await self._retrieval.search(
                personal_context,
                RetrievalQuery(
                    keywords=keywords,
                    memory_types=memory_types,
                    limit=int(budget["max_results"]),
                    token_budget=int(budget["token_budget"]),
                ),
            )
        except PersonalAccessDenied as error:
            raise PermissionError("Personal search is not authorized") from error
        return _retrieval_tool_projection(result)

    async def expand_tool(
        self,
        context: ExecutionContext,
        *,
        ref: str,
        depth: int,
        budget: Mapping[str, Any],
    ) -> Mapping[str, Any]:
        _require_conversation_run(context)
        personal_context = self._context_factory(context)
        try:
            result = await self._retrieval.expand(
                personal_context,
                ref,
                depth=depth,
                token_budget=int(budget["token_budget"]),
            )
        except PersonalAccessDenied as error:
            raise PermissionError("Personal expansion is not authorized") from error
        return _retrieval_tool_projection(result)

    async def contribute(
        self, request: ContextProviderRequest, context: ExecutionContext
    ) -> ContextProviderResult:
        return await self.provide(request, context)

    async def provide(
        self, request: ContextProviderRequest, context: ExecutionContext
    ) -> ContextProviderResult:
        if "memory" not in request.source_allowlist:
            return ContextProviderResult()
        available_tokens = min(
            max(1, request.model_context_limit - request.reserved_output_tokens),
            MAX_TOKEN_BUDGET,
        )
        preference_budget = max(1, available_tokens // 4)
        remaining_tokens = available_tokens - preference_budget
        note_budget = min(remaining_tokens, max(1, available_tokens // 4))
        remaining_tokens -= note_budget
        long_term_budget = remaining_tokens
        personal_context = self._context_factory(context)
        result_fragments: list[ContextFragment] = []
        warnings: list[str] = []
        categories = (
            ("preference", "基本偏好", (), preference_budget, 8),
            ("temporary_note", "临时便签", (), note_budget, 6),
            (
                "long_term",
                "长期记忆",
                _hint_keywords(request.memory_query_hint),
                long_term_budget,
                12,
            ),
        )
        for type_id, label, keywords, token_budget, limit in categories:
            if token_budget < 1:
                continue
            memory_types = (
                ("personal_fact", "habit", "interest_hypothesis")
                if type_id == "long_term"
                else (type_id,)
            )
            result = await self._retrieval.reader_query(
                personal_context,
                RetrievalQuery(
                    keywords=keywords,
                    memory_types=memory_types,
                    limit=min(limit, MAX_RESULTS),
                    token_budget=token_budget,
                ),
            )
            warnings.extend(result.warnings)
            for item in result.fragments:
                if item.kind != "memory" or item.memory_id is None or not item.excerpt:
                    continue
                expiry = (
                    f"，有效至 {item.valid_until}"
                    if type_id == "temporary_note" and item.valid_until
                    else ""
                )
                result_fragments.append(
                    ContextFragment(
                        source=CoreSourceRef(
                            kind=SourceKind.MEMORY,
                            ref_id=f"memory:{item.memory_id}",
                        ),
                        trust=TrustLabel.UNTRUSTED_DATA,
                        content=f"【{label}{expiry}】{item.excerpt}",
                        source_version=str(item.version or 1),
                        expires_at=item.valid_until,
                        truncated=result.truncated,
                    )
                )
        return ContextProviderResult(
            fragments=tuple(result_fragments), warnings=tuple(dict.fromkeys(warnings))
        )


class SessionPersonalTranscriptClient:
    """Versioned Personal-to-Session read client with per-read owner ACL checks."""

    protocol_version = "personal-session-read-v1"

    def __init__(
        self,
        sessions: SessionService,
        identity_factory: Callable[[TrustedPersonalContext], AuthenticatedIdentity],
    ) -> None:
        self._sessions = sessions
        self._identity_factory = identity_factory

    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        if not self._owns_source(context, source):
            return None
        identity = self._identity(context)
        try:
            return await self._sessions.current_source_version(
                identity,
                source_id=source.source_id,
                span_ref=source.source_id,
            )
        except SessionAccessDenied as exc:
            raise PersonalAccessDenied("Session source read is not authorized") from exc

    async def search_authorized_messages(
        self,
        context: TrustedPersonalContext,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> TranscriptMessageSearchPage:
        identity = self._identity(context)
        try:
            page = await self._sessions.search_authorized_messages(
                identity,
                keywords=keywords,
                limit=limit,
            )
        except SessionAccessDenied as exc:
            raise PersonalAccessDenied("Session search is not authorized") from exc
        return TranscriptMessageSearchPage(
            tuple(_personal_hit(hit) for hit in page.hits), truncated=page.truncated
        )

    async def read_authorized_message(
        self,
        context: TrustedPersonalContext,
        session_id: str,
        entry_id: str,
    ) -> TranscriptMessageHit | None:
        try:
            hit = await self._sessions.read_authorized_message(
                self._identity(context),
                session_id=session_id,
                entry_id=entry_id,
            )
        except SessionAccessDenied as exc:
            raise PersonalAccessDenied("Session message read is not authorized") from exc
        return _personal_hit(hit) if hit is not None else None

    async def read_authorized_source(
        self,
        context: TrustedPersonalContext,
        source: SourceRef,
        span_ref: str,
    ) -> TranscriptMessageHit | None:
        if not self._owns_source(context, source):
            return None
        try:
            hit = await self._sessions.read_authorized_source(
                self._identity(context),
                source_id=source.source_id,
                source_version=source.source_version,
                span_ref=span_ref,
            )
        except SessionAccessDenied as exc:
            raise PersonalAccessDenied("Session source read is not authorized") from exc
        return _personal_hit(hit) if hit is not None else None

    @staticmethod
    def _owns_source(context: TrustedPersonalContext, source: SourceRef) -> bool:
        return (
            source.owner_service == "session"
            and source.tenant_id == context.tenant_id
            and source.subject_ref == context.subject_ref
        )

    def _identity(self, context: TrustedPersonalContext) -> AuthenticatedIdentity:
        if "session:read" not in context.scopes:
            raise PersonalAccessDenied("Session read scope is required for transcript retrieval")
        identity = self._identity_factory(context)
        if (
            identity.principal_id != context.actor_ref
            or identity.owner_ref != context.subject_ref
            or identity.tenant_id != context.tenant_id
            or identity.delegation_ref != context.delegation_ref
            or "session:read" not in identity.scopes
        ):
            raise PersonalAccessDenied("Session identity does not match trusted Personal context")
        return identity


def _personal_hit(hit: Any) -> TranscriptMessageHit:
    return TranscriptMessageHit(
        session_id=hit.session_id,
        entry_id=hit.entry_id,
        role=hit.role,
        text=hit.text,
        occurred_at=None,
        source_span_ref=hit.entry_id,
        source_version=hit.source_version,
    )


def _memory_types(request: MemoryQuery) -> tuple[str, ...]:
    if request.subjects or request.tags:
        raise InvalidRetrievalQuery("Personal Reader does not support subjects or tags")
    type_ids: set[str] = set()
    if request.domain is not None and request.domain != "personal":
        type_ids.add(request.domain)
    kind_types = {
        MemoryKind.PREFERENCE: "preference",
        MemoryKind.FACT: "personal_fact",
    }
    unsupported = request.kinds - frozenset(kind_types)
    if unsupported:
        return ("__unsupported_core_memory_kind__",)
    type_ids.update(kind_types[kind] for kind in request.kinds)
    return tuple(sorted(type_ids))


def _core_memory_record(
    context: TrustedPersonalContext, fragment: RetrievedFragment
) -> CoreMemoryRecord:
    assert fragment.memory_id is not None
    explicit = fragment.source_kind == "user_statement"
    source_kind = MemorySourceKind.EXPLICIT if explicit else MemorySourceKind.INFERRED
    kind = MemoryKind.PREFERENCE if fragment.type_id == "preference" else MemoryKind.FACT
    source_refs = tuple(
        dict.fromkeys(
            (
                *(f"personal-source:{item}" for item in fragment.source_refs),
                *(f"personal-evidence:{item}" for item in fragment.evidence_refs),
            )
        )
    )
    observed_at = fragment.occurred_at or context.received_at
    return CoreMemoryRecord(
        memory_id=fragment.memory_id,
        owner_id=context.subject_ref,
        tenant_id=context.tenant_id,
        scope="subject",
        domain="personal",
        kind=kind,
        content=fragment.excerpt,
        source_refs=source_refs,
        source_kind=source_kind,
        observed_at=observed_at,
        updated_at=observed_at,
        status=MemoryStatus.ACTIVE,
        valid_until=fragment.valid_until,
        version=fragment.version or 1,
    )


def _hint_keywords(hint: str | None) -> tuple[str, ...]:
    if hint is None:
        return ()
    matches = _HINT_TERM.findall(hint[:1024])
    return tuple(term[:128] for term in matches[:8] if term)


def _search_keywords(query: str) -> tuple[str, ...]:
    matches = _HINT_TERM.findall(query[:500])
    keywords = tuple(term[:128] for term in matches[:8] if term)
    if not keywords:
        raise InvalidRetrievalQuery("search query must contain at least one keyword")
    return keywords


def _search_memory_types(filters: Mapping[str, Any]) -> tuple[str, ...]:
    if set(filters) - {"memory_types"}:
        raise InvalidRetrievalQuery("unsupported Personal memory search filter")
    values = filters.get("memory_types", ())
    if not isinstance(values, (list, tuple)) or len(values) > 5:
        raise InvalidRetrievalQuery("memory_types must be a bounded list")
    if any(not isinstance(value, str) or not value.strip() for value in values):
        raise InvalidRetrievalQuery("memory_types entries must be non-empty strings")
    return tuple(values)


def _require_conversation_run(context: ExecutionContext) -> None:
    if context.run_kind != "conversation" or context.session_id is None:
        raise PermissionError("Personal interactive retrieval requires a conversation Run")


def _retrieval_tool_projection(result: Any) -> Mapping[str, Any]:
    fragments: list[dict[str, Any]] = []
    for item in result.fragments[:20]:
        fragment: dict[str, Any] = {
            "kind": item.kind,
            "ref": item.ref,
            "excerpt": item.excerpt[:600],
            "verification": item.verification,
            "depth": item.depth,
        }
        for field in (
            "memory_id",
            "evidence_id",
            "source_ref_id",
            "source_span_ref",
            "source_version",
            "role",
        ):
            value = getattr(item, field)
            if value is not None:
                fragment[field] = value
        fragments.append(fragment)
    return {
        "fragments": fragments,
        "truncated": result.truncated or len(result.fragments) > 20,
        "unverified": result.unverified,
        "warnings": list(result.warnings),
        "query_strategy": result.query_strategy,
        "retrieval_policy_version": result.retrieval_policy_version,
    }


__all__ = [
    "PERSONAL_READ_PROTOCOL_VERSION",
    "PersonalMemoryClient",
    "SessionPersonalTranscriptClient",
]
