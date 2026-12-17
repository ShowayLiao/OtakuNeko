"""Bounded read paths over Personal memories and owner-authorized source data."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Any, Literal, Protocol

from .contracts import Evidence, MemoryRecord, SourceRef, TrustedPersonalContext
from .errors import PersonalAccessDenied
from .ports import MemoryProjectionReader

MAX_KEYWORDS = 8
MAX_KEYWORD_CHARS = 128
MAX_RESULTS = 50
MAX_TOKEN_BUDGET = 20_000
MAX_EXCERPT_CHARS = 1_024
MAX_EXPAND_DEPTH = 2
MAX_EXPAND_FRAGMENTS = 50

READ_SCOPE = "personal.memory.read"
SEARCH_SCOPE = "personal.memory.search"

MemoryVerification = Literal[
    "verified",
    "unverified",
    "expired",
    "revoked",
    "review_required",
    "invalidated",
]
FragmentKind = Literal["memory", "evidence", "source_span", "conversation"]


class InvalidRetrievalQuery(ValueError):
    """Raised when a retrieval query is malformed or exceeds its bounds."""


@dataclass(frozen=True, slots=True)
class RetrievalQuery:
    keywords: tuple[str, ...] = ()
    memory_types: tuple[str, ...] = ()
    limit: int = 20
    token_budget: int = 20_000
    as_of: str | None = None
    schema_version: str = "1.0"

    def __post_init__(self) -> None:
        if not isinstance(self.keywords, (tuple, list)):
            raise InvalidRetrievalQuery("keywords must be a sequence")
        keywords = tuple(
            keyword.strip() if isinstance(keyword, str) else keyword for keyword in self.keywords
        )
        if len(keywords) > MAX_KEYWORDS:
            raise InvalidRetrievalQuery(f"keywords must contain at most {MAX_KEYWORDS} entries")
        for keyword in keywords:
            if not isinstance(keyword, str) or not 1 <= len(keyword) <= MAX_KEYWORD_CHARS:
                raise InvalidRetrievalQuery(
                    f"each keyword must be 1..{MAX_KEYWORD_CHARS} characters"
                )
        if (
            isinstance(self.limit, bool)
            or not isinstance(self.limit, int)
            or not 1 <= self.limit <= MAX_RESULTS
        ):
            raise InvalidRetrievalQuery(f"limit must be 1..{MAX_RESULTS}")
        if (
            isinstance(self.token_budget, bool)
            or not isinstance(self.token_budget, int)
            or not 1 <= self.token_budget <= MAX_TOKEN_BUDGET
        ):
            raise InvalidRetrievalQuery(f"token_budget must be 1..{MAX_TOKEN_BUDGET}")
        if not isinstance(self.memory_types, (tuple, list)):
            raise InvalidRetrievalQuery("memory_types must be a sequence")
        memory_types = tuple(
            type_id.strip() if isinstance(type_id, str) else type_id
            for type_id in self.memory_types
        )
        if any(not isinstance(type_id, str) or not type_id for type_id in memory_types):
            raise InvalidRetrievalQuery("memory_types entries must be non-empty")
        if self.schema_version != "1.0":
            raise InvalidRetrievalQuery("unsupported retrieval query schema_version")
        object.__setattr__(self, "keywords", keywords)
        object.__setattr__(self, "memory_types", memory_types)


@dataclass(frozen=True, slots=True)
class RetrievedFragment:
    kind: FragmentKind
    ref: str
    excerpt: str
    verification: MemoryVerification
    memory_id: str | None = None
    evidence_id: str | None = None
    source_ref_id: str | None = None
    source_span_ref: str | None = None
    source_refs: tuple[str, ...] = ()
    evidence_refs: tuple[str, ...] = ()
    type_id: str | None = None
    version: int | None = None
    occurred_at: str | None = None
    source_kind: str | None = None
    source_version: str | None = None
    role: str | None = None
    valid_until: str | None = None
    depth: int = 0

    def __post_init__(self) -> None:
        if not isinstance(self.excerpt, str):
            raise TypeError("excerpt must be a string")
        if len(self.excerpt) > MAX_EXCERPT_CHARS:
            object.__setattr__(self, "excerpt", self.excerpt[:MAX_EXCERPT_CHARS])


@dataclass(frozen=True, slots=True)
class RetrievalResult:
    fragments: tuple[RetrievedFragment, ...]
    truncated: bool
    query_strategy: str
    retrieval_policy_version: str
    unverified: bool
    warnings: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class EvidenceSearchPage:
    items: tuple[Evidence, ...]
    next_cursor: tuple[str, str] | None

    def __post_init__(self) -> None:
        object.__setattr__(self, "items", tuple(self.items))
        if self.next_cursor is not None and (
            len(self.next_cursor) != 2 or any(not value for value in self.next_cursor)
        ):
            raise ValueError("evidence search cursor must contain registered_at and evidence_id")

    @property
    def has_more(self) -> bool:
        return self.next_cursor is not None


@dataclass(frozen=True, slots=True)
class TranscriptMessageHit:
    session_id: str
    entry_id: str
    role: str
    text: str
    occurred_at: str | None
    source_ref_id: str | None = None
    source_span_ref: str | None = None
    source_version: str | None = None


@dataclass(frozen=True, slots=True)
class TranscriptMessageSearchPage:
    hits: tuple[TranscriptMessageHit, ...]
    truncated: bool = False

    def __post_init__(self) -> None:
        object.__setattr__(self, "hits", tuple(self.hits))


class EvidenceStorePort(Protocol):
    def search_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        after: tuple[str, str] | None,
        limit: int,
    ) -> EvidenceSearchPage: ...

    def get_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        evidence_id: str,
    ) -> Evidence | None: ...


class TranscriptSearchPort(Protocol):
    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None: ...

    async def search_authorized_messages(
        self,
        context: TrustedPersonalContext,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> TranscriptMessageSearchPage: ...

    async def read_authorized_message(
        self,
        context: TrustedPersonalContext,
        session_id: str,
        entry_id: str,
    ) -> TranscriptMessageHit | None: ...

    async def read_authorized_source(
        self,
        context: TrustedPersonalContext,
        source: SourceRef,
        span_ref: str,
    ) -> TranscriptMessageHit | None: ...


class PersonalAccessAuthority(Protocol):
    """Host-owned live check for user and delegation authorization."""

    def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None: ...


class CurrentSourceAuthority(Protocol):
    """Owner-side check returning the current source version, or None if denied."""

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None: ...


def require_consistent_context(context: TrustedPersonalContext) -> None:
    """Reject contexts whose actor/subject/tenant binding is not trustworthy."""

    if not isinstance(context, TrustedPersonalContext):
        raise TypeError("context must be a TrustedPersonalContext")
    if not context.tenant_id or not context.subject_ref or not context.actor_ref:
        raise PersonalAccessDenied("trusted context is missing its identity binding")
    if context.actor_ref != context.subject_ref and not context.delegation_ref:
        raise PersonalAccessDenied("cross-subject access requires a verified delegation reference")
    if context.delegation_ref is not None and not context.authorization_ref:
        raise PersonalAccessDenied("delegated access requires an authorization reference")


class PersonalRetrievalService:
    """Read-only retrieval coordinator over Personal-owned memory state."""

    def __init__(
        self,
        reader: MemoryProjectionReader,
        evidence: EvidenceStorePort,
        transcript: TranscriptSearchPort | None = None,
        *,
        access_authority: PersonalAccessAuthority,
        source_authority: CurrentSourceAuthority | None = None,
        policy_version: str = "personal-retrieval-v1",
    ) -> None:
        self._reader = reader
        self._evidence = evidence
        self._transcript = transcript
        self._access_authority = access_authority
        self._source_authority = source_authority
        self._policy_version = policy_version

    async def reader_query(
        self, context: TrustedPersonalContext, query: RetrievalQuery
    ) -> RetrievalResult:
        self._require_scope(context, READ_SCOPE, require_search=False)
        as_of = _resolve_as_of(query.as_of)
        records, source_truncated = await self._eligible_memories(
            context, query, as_of, lookahead=True
        )
        selected, truncated = _bounded(
            records,
            limit=query.limit,
            token_budget=query.token_budget,
            cost=lambda record: _estimate_tokens(_memory_excerpt(record)),
        )
        fragments = tuple(
            _memory_fragment(
                record,
                memory_id=record.memory_id,
                depth=0,
                verification=self._memory_verification(record),
            )
            for record in selected
        )
        unverified = any(item.verification != "verified" for item in fragments)
        return RetrievalResult(
            fragments=fragments,
            truncated=truncated or source_truncated,
            query_strategy="personal_reader_v1",
            retrieval_policy_version=self._policy_version,
            unverified=unverified,
            warnings=("no_exact_source",) if unverified else (),
        )

    async def search(
        self, context: TrustedPersonalContext, query: RetrievalQuery
    ) -> RetrievalResult:
        self._require_scope(context, SEARCH_SCOPE, require_search=True)
        if not query.keywords:
            raise InvalidRetrievalQuery("search requires at least one keyword")
        as_of = _resolve_as_of(query.as_of)
        records, source_truncated = await self._eligible_memories(
            context, query, as_of, lookahead=True
        )
        memory_candidates = [
            _memory_fragment(
                record,
                memory_id=record.memory_id,
                depth=0,
                verification=self._memory_verification(record),
            )
            for record in records
        ]
        evidence_fragments, evidence_truncated = await self._search_evidence(context, query)
        conversation_truncated = False
        conversation_fragments: list[RetrievedFragment] = []
        if self._transcript is not None:
            conversation_fragments, conversation_truncated = await self._search_conversation(
                context, query
            )
        # search must expose L2/committed conversation details within a bounded
        # limit (personal-memory-learning-v2.md section 6). Verified exact sources
        # alternate with L1 candidates so a saturated L1 quota cannot starve them,
        # while the top L1 result still ranks first.
        exact_fragments: list[RetrievedFragment] = []
        unverified_fragments: list[RetrievedFragment] = []
        for fragment in (*evidence_fragments, *conversation_fragments):
            if fragment.verification == "verified" and fragment.kind in {
                "evidence",
                "conversation",
                "source_span",
            }:
                exact_fragments.append(fragment)
            else:
                unverified_fragments.append(fragment)
        candidates = _interleave_exact_sources(memory_candidates, exact_fragments)
        candidates.extend(unverified_fragments)
        selected, truncated = _bounded(
            candidates,
            limit=query.limit,
            token_budget=query.token_budget,
            cost=lambda fragment: _estimate_tokens(fragment.excerpt),
        )
        exact_source = any(
            fragment.verification == "verified"
            and fragment.kind in {"evidence", "conversation", "source_span"}
            for fragment in selected
        )
        return RetrievalResult(
            fragments=tuple(selected),
            truncated=(
                truncated or source_truncated or evidence_truncated or conversation_truncated
            ),
            query_strategy="personal_search_v1",
            retrieval_policy_version=self._policy_version,
            unverified=not exact_source,
            warnings=() if exact_source else ("no_exact_source",),
        )

    async def expand(
        self,
        context: TrustedPersonalContext,
        ref: str,
        *,
        depth: int = 1,
        token_budget: int = MAX_TOKEN_BUDGET,
    ) -> RetrievalResult:
        self._require_scope(context, READ_SCOPE, require_search=False)
        if (
            isinstance(depth, bool)
            or not isinstance(depth, int)
            or not 0 <= depth <= MAX_EXPAND_DEPTH
        ):
            raise InvalidRetrievalQuery(f"depth must be 0..{MAX_EXPAND_DEPTH}")
        if (
            isinstance(token_budget, bool)
            or not isinstance(token_budget, int)
            or not 1 <= token_budget <= MAX_TOKEN_BUDGET
        ):
            raise InvalidRetrievalQuery(f"token_budget must be 1..{MAX_TOKEN_BUDGET}")
        parsed = _parse_ref(ref)
        records = self._reader.list_l1_bounded(
            context.tenant_id, context.subject_ref, limit=MAX_RESULTS
        )
        by_id = {record.memory_id: record for record in records}
        if parsed[0] == "memory":
            direct = self._reader.get_l1(context.tenant_id, context.subject_ref, parsed[1])
            if direct is not None:
                by_id[direct.memory_id] = direct
        as_of = datetime.now(UTC)
        fragment = await self._reverify(context, parsed, depth=0, records=by_id, as_of=as_of)
        used = _estimate_tokens(fragment.excerpt)
        truncated = False
        if used > token_budget:
            # The root fragment is part of the bounded result and cannot bypass the
            # token budget: clip its excerpt and report the truncation like children.
            fragment = replace(fragment, excerpt=fragment.excerpt[: token_budget * 4])
            used = _estimate_tokens(fragment.excerpt)
            truncated = True
        fragments: list[RetrievedFragment] = [fragment]
        frontier = [fragment]
        while frontier and frontier[0].depth < depth:
            next_frontier: list[RetrievedFragment] = []
            for current in frontier:
                for child_parsed in await self._child_refs(context, current, by_id, as_of):
                    if len(fragments) >= MAX_EXPAND_FRAGMENTS:
                        truncated = True
                        break
                    child = await self._reverify(
                        context,
                        child_parsed,
                        depth=current.depth + 1,
                        records=by_id,
                        as_of=as_of,
                    )
                    cost = _estimate_tokens(child.excerpt)
                    if used + cost > token_budget:
                        truncated = True
                        continue
                    used += cost
                    fragments.append(child)
                    next_frontier.append(child)
                if len(fragments) >= MAX_EXPAND_FRAGMENTS:
                    break
            if truncated and len(fragments) >= MAX_EXPAND_FRAGMENTS:
                break
            frontier = next_frontier
        unverified = any(item.verification != "verified" for item in fragments)
        return RetrievalResult(
            fragments=tuple(fragments),
            truncated=truncated,
            query_strategy="personal_expand_v1",
            retrieval_policy_version=self._policy_version,
            unverified=unverified,
            warnings=("no_exact_source",) if unverified else (),
        )

    def _require_scope(
        self,
        context: TrustedPersonalContext,
        scope: str,
        *,
        require_search: bool,
    ) -> None:
        require_consistent_context(context)
        self._access_authority.ensure_current(context, scope)
        if require_search and not query_has_search_scope(context):
            raise PersonalAccessDenied(f"missing required scope {scope}")
        if scope not in context.scopes:
            raise PersonalAccessDenied(f"missing required scope {scope}")

    async def _eligible_memories(
        self,
        context: TrustedPersonalContext,
        query: RetrievalQuery,
        as_of: datetime,
        *,
        lookahead: bool,
    ) -> tuple[list[MemoryRecord], bool]:
        type_filter = set(query.memory_types)
        keywords = tuple(keyword.casefold() for keyword in query.keywords)
        # The reader port exposes only a bounded row limit (no cursor or filter
        # parameters), so rows hidden by type/keyword/liveness checks are recovered
        # by re-reading a larger deterministic prefix up to a fixed scan cap. This
        # mirrors the bounded scan budget used by evidence search.
        scan_limit = min(query.limit + int(lookahead), MAX_RESULTS + 1)
        scan_cap = MAX_RESULTS + 1
        records = self._read_l1_page(context, query, scan_limit)
        eligible: list[MemoryRecord] = []
        processed = 0
        while True:
            for record in records[processed:]:
                if (
                    (not type_filter or record.type_id in type_filter)
                    and (not keywords or _memory_matches(record, keywords))
                    and await self._memory_is_live(context, record, as_of)
                ):
                    eligible.append(record)
            processed = len(records)
            if len(eligible) > query.limit or len(records) < scan_limit or scan_limit >= scan_cap:
                break
            scan_limit = min(scan_cap, scan_limit * 2)
            records = self._read_l1_page(context, query, scan_limit)
        return eligible, len(records) > query.limit

    def _read_l1_page(
        self, context: TrustedPersonalContext, query: RetrievalQuery, limit: int
    ) -> tuple[MemoryRecord, ...]:
        if query.keywords:
            return self._reader.search_l1(
                context.tenant_id,
                context.subject_ref,
                query.keywords,
                limit=limit,
            )
        return self._reader.list_l1_bounded(context.tenant_id, context.subject_ref, limit=limit)

    async def _memory_is_live(
        self, context: TrustedPersonalContext, record: MemoryRecord, as_of: datetime
    ) -> bool:
        if (
            record.tenant_id != context.tenant_id
            or record.subject_ref != context.subject_ref
            or record.status != "active"
            or record.verification_state not in {"unverified", "user_confirmed"}
            or _is_expired(record.validity, as_of)
        ):
            return False
        evidence_statuses = self._reader.evidence_statuses(
            context.tenant_id, context.subject_ref, tuple(record.evidence_refs)
        )
        source_ids = tuple(record.source_refs)
        sources = (
            self._reader.sources_by_ids(context.tenant_id, context.subject_ref, source_ids)
            if source_ids
            else {}
        )
        if any(source_id not in sources for source_id in source_ids):
            return False
        if source_ids and self._source_authority is None and self._transcript is None:
            return False
        for source in sources.values():
            if await self._current_source_version(context, source) != source.source_version:
                return False
        for evidence_id in record.evidence_refs:
            row = self._evidence.get_evidence(context.tenant_id, context.subject_ref, evidence_id)
            if (
                evidence_statuses.get(evidence_id) != "valid"
                or row is None
                or row.valid_status != "valid"
                or row.source_ref_id not in record.source_refs
            ):
                return False
        return True

    @staticmethod
    def _memory_verification(record: MemoryRecord) -> MemoryVerification:
        if record.verification_state == "user_confirmed" or record.evidence_refs:
            return "verified"
        return "unverified"

    async def _search_evidence(
        self, context: TrustedPersonalContext, query: RetrievalQuery
    ) -> tuple[list[RetrievedFragment], bool]:
        fragments: list[RetrievedFragment] = []
        scan_budget = min(
            MAX_RESULTS * 4,
            max(query.limit * 4, query.limit + 1),
        )
        page_size = min(query.limit + 1, 20)
        scanned = 0
        cursor: tuple[str, str] | None = None
        truncated = False
        while scanned < scan_budget:
            page = self._evidence.search_evidence(
                context.tenant_id,
                context.subject_ref,
                query.keywords,
                after=cursor,
                limit=min(page_size, scan_budget - scanned),
            )
            scanned += len(page.items)
            source_ids = tuple(dict.fromkeys(row.source_ref_id for row in page.items))
            sources = (
                self._reader.sources_by_ids(context.tenant_id, context.subject_ref, source_ids)
                if source_ids
                else {}
            )
            for row in page.items:
                if (
                    row.tenant_id != context.tenant_id
                    or row.subject_ref != context.subject_ref
                    or row.valid_status != "valid"
                ):
                    continue
                source = sources.get(row.source_ref_id)
                if (
                    source is None
                    or await self._current_source_version(context, source) != source.source_version
                ):
                    continue
                fragments.append(
                    RetrievedFragment(
                        kind="evidence",
                        ref=f"evidence:{row.evidence_id}",
                        excerpt=row.excerpt_or_digest,
                        verification="verified",
                        evidence_id=row.evidence_id,
                        source_ref_id=row.source_ref_id,
                        source_span_ref=row.source_span_ref,
                        version=row.version,
                        source_kind=source.source_kind,
                        source_version=source.source_version,
                    )
                )
            if not page.has_more:
                break
            if len(fragments) > query.limit:
                truncated = True
                break
            cursor = page.next_cursor
        else:
            truncated = True
        if scanned >= scan_budget and page.has_more:
            truncated = True
        return fragments, truncated

    async def _search_conversation(
        self, context: TrustedPersonalContext, query: RetrievalQuery
    ) -> tuple[list[RetrievedFragment], bool]:
        assert self._transcript is not None
        try:
            page = await self._transcript.search_authorized_messages(
                context, query.keywords, limit=min(query.limit + 1, MAX_RESULTS + 1)
            )
        except PersonalAccessDenied:
            # The transcript owner validates its read permission separately from the
            # Personal read scopes. An unavailable transcript only drops conversation
            # candidates for this request; it must not fail authorized L1/L2 reads.
            return [], False
        return [
            RetrievedFragment(
                kind="conversation",
                ref=_conversation_ref(hit.session_id, hit.entry_id),
                excerpt=hit.text,
                verification=(
                    "verified"
                    if hit.role == "user" and hit.source_version is not None
                    else "unverified"
                ),
                source_ref_id=hit.source_ref_id,
                source_span_ref=hit.source_span_ref or hit.entry_id,
                occurred_at=hit.occurred_at,
                source_kind="conversation",
                source_version=hit.source_version,
                role=hit.role,
            )
            for hit in page.hits
            if not self._source_span_is_forgotten(
                context, hit.source_ref_id, hit.source_span_ref or hit.entry_id
            )
        ], page.truncated

    def _source_span_is_forgotten(
        self,
        context: TrustedPersonalContext,
        source_ref_id: str | None,
        source_span_ref: str | None,
    ) -> bool:
        checker = getattr(self._reader, "is_forgotten_source_span", None)
        if checker is None or source_ref_id is None or source_span_ref is None:
            return False
        try:
            return bool(
                checker(context.tenant_id, context.subject_ref, source_ref_id, source_span_ref)
            )
        except PersonalAccessDenied:
            return False

    async def _reverify(
        self,
        context: TrustedPersonalContext,
        parsed: tuple[str, str, str | None],
        *,
        depth: int,
        records: Mapping[str, MemoryRecord],
        as_of: datetime,
    ) -> RetrievedFragment:
        kind, first, second = parsed
        if kind == "memory":
            record = records.get(first)
            if record is None:
                record = self._reader.get_l1(context.tenant_id, context.subject_ref, first)
            if record is None:
                return _memory_fragment(None, memory_id=first, depth=depth)
            if not await self._memory_is_live(context, record, as_of):
                return _memory_fragment(
                    record,
                    memory_id=first,
                    depth=depth,
                    verification=_memory_failure(record, as_of),
                    include_content=False,
                )
            return _memory_fragment(
                record,
                memory_id=first,
                depth=depth,
                verification=self._memory_verification(record),
            )
        if kind == "evidence":
            return await self._reverify_evidence(context, first, depth)
        if kind == "source_span":
            assert second is not None
            return await self._reverify_source_span(context, first, second, depth)
        assert second is not None
        return await self._reverify_conversation(context, first, second, depth)

    async def _reverify_evidence(
        self, context: TrustedPersonalContext, evidence_id: str, depth: int
    ) -> RetrievedFragment:
        row = self._evidence.get_evidence(context.tenant_id, context.subject_ref, evidence_id)
        ref = f"evidence:{evidence_id}"
        if row is None:
            return RetrievedFragment(
                kind="evidence",
                ref=ref,
                excerpt="",
                verification="revoked",
                evidence_id=evidence_id,
                depth=depth,
            )
        sources = self._reader.sources_by_ids(
            context.tenant_id, context.subject_ref, (row.source_ref_id,)
        )
        source = sources.get(row.source_ref_id)
        verification: MemoryVerification = "verified"
        if source is None:
            verification = "revoked"
        elif row.valid_status == "review_required":
            verification = "review_required"
        elif row.valid_status != "valid":
            verification = "invalidated"
        elif await self._current_source_version(context, source) != source.source_version:
            verification = "revoked"
        return RetrievedFragment(
            kind="evidence",
            ref=ref,
            excerpt=row.excerpt_or_digest if verification == "verified" else "",
            verification=verification,
            evidence_id=row.evidence_id,
            source_ref_id=row.source_ref_id,
            source_span_ref=row.source_span_ref,
            version=row.version,
            source_kind=source.source_kind if source is not None else None,
            source_version=source.source_version if source is not None else None,
            depth=depth,
        )

    async def _reverify_source_span(
        self,
        context: TrustedPersonalContext,
        source_ref_id: str,
        span_ref: str,
        depth: int,
    ) -> RetrievedFragment:
        ref = f"source:{source_ref_id}#{span_ref}"
        sources = self._reader.sources_by_ids(
            context.tenant_id, context.subject_ref, (source_ref_id,)
        )
        source = sources.get(source_ref_id)
        if (
            source is None
            or await self._current_source_version(context, source) != source.source_version
        ):
            return RetrievedFragment(
                kind="source_span",
                ref=ref,
                excerpt="",
                verification="revoked",
                source_ref_id=source_ref_id,
                source_span_ref=span_ref,
                depth=depth,
            )
        if self._source_span_is_forgotten(context, source_ref_id, span_ref):
            return RetrievedFragment(
                kind="source_span",
                ref=ref,
                excerpt="",
                verification="revoked",
                source_ref_id=source_ref_id,
                source_span_ref=span_ref,
                source_kind=source.source_kind,
                source_version=source.source_version,
                depth=depth,
            )
        try:
            hit = (
                await self._transcript.read_authorized_source(context, source, span_ref)
                if self._transcript is not None
                else None
            )
        except PersonalAccessDenied:
            hit = None
        if hit is None:
            return RetrievedFragment(
                kind="source_span",
                ref=ref,
                excerpt="",
                verification="revoked",
                source_ref_id=source_ref_id,
                source_span_ref=span_ref,
                source_kind=source.source_kind,
                source_version=source.source_version,
                depth=depth,
            )
        exact = (
            hit.source_ref_id in (None, source_ref_id)
            and hit.source_span_ref in (None, span_ref)
            and hit.source_version == source.source_version
            and hit.role == "user"
        )
        return RetrievedFragment(
            kind="source_span",
            ref=ref,
            excerpt=hit.text if exact else "",
            verification="verified" if exact else "revoked",
            source_ref_id=source_ref_id,
            source_span_ref=span_ref,
            occurred_at=hit.occurred_at,
            source_kind=source.source_kind,
            source_version=source.source_version,
            role=hit.role,
            depth=depth,
        )

    async def _reverify_conversation(
        self,
        context: TrustedPersonalContext,
        session_id: str,
        entry_id: str,
        depth: int,
    ) -> RetrievedFragment:
        ref = _conversation_ref(session_id, entry_id)
        try:
            hit = (
                await self._transcript.read_authorized_message(context, session_id, entry_id)
                if self._transcript is not None
                else None
            )
        except PersonalAccessDenied:
            hit = None
        if hit is None:
            return RetrievedFragment(
                kind="conversation",
                ref=ref,
                excerpt="",
                verification="revoked",
                source_span_ref=entry_id,
                depth=depth,
            )
        if self._source_span_is_forgotten(
            context, hit.source_ref_id, hit.source_span_ref or entry_id
        ):
            return RetrievedFragment(
                kind="conversation",
                ref=ref,
                excerpt="",
                verification="revoked",
                source_ref_id=hit.source_ref_id,
                source_span_ref=hit.source_span_ref or entry_id,
                depth=depth,
            )
        exact = hit.role == "user" and hit.source_version is not None
        return RetrievedFragment(
            kind="conversation",
            ref=ref,
            excerpt=hit.text,
            verification="verified" if exact else "unverified",
            source_ref_id=hit.source_ref_id,
            source_span_ref=hit.source_span_ref or entry_id,
            occurred_at=hit.occurred_at,
            source_kind="conversation",
            source_version=hit.source_version,
            role=hit.role,
            depth=depth,
        )

    async def _child_refs(
        self,
        context: TrustedPersonalContext,
        fragment: RetrievedFragment,
        records: Mapping[str, MemoryRecord],
        as_of: datetime,
    ) -> list[tuple[str, str, str | None]]:
        if fragment.verification != "verified":
            return []
        if fragment.kind == "memory" and fragment.memory_id is not None:
            record = records.get(fragment.memory_id)
            if record is None or not await self._memory_is_live(context, record, as_of):
                return []
            children: list[tuple[str, str, str | None]] = [
                ("evidence", evidence_id, None) for evidence_id in record.evidence_refs
            ]
            children.extend(
                ("source_span", source_id, span_id)
                for source_id, span_id in await self._source_spans(context, record)
            )
            return children
        if fragment.kind == "evidence" and fragment.evidence_id is not None:
            matches = [
                ("memory", memory_id, None)
                for memory_id, record in records.items()
                if fragment.evidence_id in record.evidence_refs
            ]
            eligible: list[tuple[str, str, str | None]] = []
            for _, memory_id, _ in matches:
                if await self._memory_is_live(context, records[memory_id], as_of):
                    eligible.append(("memory", memory_id, None))
            return eligible
        return []

    async def _source_spans(
        self, context: TrustedPersonalContext, record: MemoryRecord
    ) -> list[tuple[str, str]]:
        spans: list[tuple[str, str]] = []
        for evidence_id in record.evidence_refs:
            row = self._evidence.get_evidence(context.tenant_id, context.subject_ref, evidence_id)
            if (
                row is None
                or row.valid_status != "valid"
                or row.source_ref_id not in record.source_refs
            ):
                continue
            sources = self._reader.sources_by_ids(
                context.tenant_id, context.subject_ref, (row.source_ref_id,)
            )
            source = sources.get(row.source_ref_id)
            if (
                source is None
                or await self._current_source_version(context, source) != source.source_version
            ):
                continue
            spans.append((row.source_ref_id, row.source_span_ref))
        return spans

    async def _current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        if (source.tenant_id, source.subject_ref) != (context.tenant_id, context.subject_ref):
            return None
        if source.owner_service == "session" and self._transcript is not None:
            try:
                return await self._transcript.current_source_version(context, source)
            except PersonalAccessDenied:
                # Session-owned source freshness cannot be verified without the
                # transcript read grant; fail closed for this source without aborting
                # the authorized Personal read.
                return None
        if self._source_authority is None:
            return None
        return self._source_authority.current_source_version(context, source)


def query_has_search_scope(context: TrustedPersonalContext) -> bool:
    """Search requires the explicit search scope; read scope is not enough."""

    return SEARCH_SCOPE in context.scopes


def _resolve_as_of(value: str | None) -> datetime:
    if value is None:
        return datetime.now(UTC)
    if not isinstance(value, str):
        raise InvalidRetrievalQuery("as_of must be an ISO-8601 UTC timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise InvalidRetrievalQuery("as_of must be an ISO-8601 UTC timestamp") from error
    if parsed.tzinfo is None or parsed.utcoffset() != UTC.utcoffset(None):
        raise InvalidRetrievalQuery("as_of must be a UTC timestamp")
    return parsed


def _parse_ref(ref: str) -> tuple[str, str, str | None]:
    if not isinstance(ref, str) or not ref or len(ref) > 512:
        raise InvalidRetrievalQuery("ref must be a non-empty bounded string")
    for prefix in ("memory:", "evidence:"):
        if ref.startswith(prefix):
            value = ref[len(prefix) :]
            if not value:
                raise InvalidRetrievalQuery(f"malformed ref {ref!r}")
            return prefix[:-1], value, None
    if ref.startswith("source:"):
        body = ref[len("source:") :]
        source_ref_id, separator, span_ref = body.partition("#")
        if not separator or not source_ref_id or not span_ref:
            raise InvalidRetrievalQuery(f"malformed ref {ref!r}")
        return "source_span", source_ref_id, span_ref
    if ref.startswith("conversation:"):
        body = ref[len("conversation:") :]
        session_id, separator, entry_id = body.partition(":")
        if not separator or not session_id or not entry_id:
            raise InvalidRetrievalQuery(f"malformed ref {ref!r}")
        return "conversation", session_id, entry_id
    raise InvalidRetrievalQuery(f"unknown ref {ref!r}")


def _conversation_ref(session_id: str, entry_id: str) -> str:
    return f"conversation:{session_id}:{entry_id}"


def _memory_fragment(
    record: MemoryRecord | None,
    *,
    memory_id: str,
    depth: int,
    verification: MemoryVerification | None = None,
    include_content: bool = True,
) -> RetrievedFragment:
    if record is None:
        return RetrievedFragment(
            kind="memory",
            ref=f"memory:{memory_id}",
            excerpt="",
            verification="revoked",
            memory_id=memory_id,
            depth=depth,
        )
    state = verification or _memory_failure(record, datetime.now(UTC))
    return RetrievedFragment(
        kind="memory",
        ref=f"memory:{record.memory_id}",
        excerpt=_memory_excerpt(record) if include_content else "",
        verification=state,
        memory_id=record.memory_id,
        type_id=record.type_id,
        version=record.version,
        occurred_at=record.updated_at,
        source_kind=record.assertion_origin,
        source_refs=record.source_refs,
        evidence_refs=record.evidence_refs,
        valid_until=(
            record.validity.get("valid_until") or record.validity.get("fallback_valid_until")
        ),
        depth=depth,
    )


def _memory_failure(record: MemoryRecord, as_of: datetime) -> MemoryVerification:
    if record.status == "expired" or _is_expired(record.validity, as_of):
        return "expired"
    if record.status in {"revoked", "superseded"}:
        return "revoked"
    if record.verification_state in {"review_required", "retracted"}:
        return "review_required"
    return "revoked"


def _memory_excerpt(record: MemoryRecord) -> str:
    statement = record.payload.get("statement") if isinstance(record.payload, Mapping) else None
    if isinstance(statement, str) and statement.strip():
        return statement.strip()[:MAX_EXCERPT_CHARS]
    return json.dumps(
        dict(record.payload), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )[:MAX_EXCERPT_CHARS]


def _memory_matches(record: MemoryRecord, keywords: tuple[str, ...]) -> bool:
    haystack = " ".join(
        (
            record.type_id,
            json.dumps(dict(record.payload), ensure_ascii=False, sort_keys=True),
            json.dumps(dict(record.applicability), ensure_ascii=False, sort_keys=True),
        )
    ).casefold()
    return all(keyword in haystack for keyword in keywords)


def _is_expired(validity: Mapping[str, Any], as_of: datetime) -> bool:
    deadlines: list[datetime] = []
    for key in ("valid_until", "fallback_valid_until"):
        value = validity.get(key)
        if not isinstance(value, str):
            continue
        try:
            deadline = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return True
        if deadline.tzinfo is None or deadline.utcoffset() != UTC.utcoffset(None):
            return True
        deadlines.append(deadline)
    return bool(deadlines and as_of >= min(deadlines))


def _estimate_tokens(text: str) -> int:
    return max(1, len(text) // 4)


def _interleave_exact_sources(
    memories: list[RetrievedFragment], exact_sources: list[RetrievedFragment]
) -> list[RetrievedFragment]:
    """Keep the top L1 result first while guaranteeing exact sources reachable.

    Appending verified evidence/conversation fragments after every L1 candidate
    prevents a saturated L1 quota from hiding the exact L2/source results that
    search is required to discover, and keeps the bounded order deterministic.
    """

    candidates: list[RetrievedFragment] = []
    for index, memory in enumerate(memories):
        candidates.append(memory)
        if index < len(exact_sources):
            candidates.append(exact_sources[index])
    candidates.extend(exact_sources[len(memories) :])
    return candidates


def _bounded(
    items: list[Any],
    *,
    limit: int,
    token_budget: int,
    cost: Any,
) -> tuple[list[Any], bool]:
    selected: list[Any] = []
    used = 0
    truncated = False
    for item in items:
        if len(selected) >= limit:
            truncated = True
            break
        item_cost = cost(item)
        if used + item_cost > token_budget:
            truncated = True
            break
        selected.append(item)
        used += item_cost
    return selected, truncated
