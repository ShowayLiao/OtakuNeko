"""Session-owned summary, deterministic term index, and bounded transcript search."""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from harness_core.contracts.codec import ContractValidationError, digest_json
from harness_core.contracts.context import (
    DERIVED_CONTEXT_MESSAGE_PREFIX,
    SESSION_HISTORY_PROJECTION_POLICY_VERSION,
    ContextMessage,
    ContextSummaryBinding,
    ContextSummaryRequest,
    MessageRole,
    SessionHistoryEntryProjection,
    SessionHistoryProjection,
    SessionHistoryRepresentation,
    SourceKind,
    SourceRef,
    TrustLabel,
    validate_session_history_projection,
)
from harness_core.contracts.reasoning import ProviderContinuation

from .transcript import (
    TranscriptEntry,
    TranscriptIndex,
    TranscriptIndexTerm,
    TranscriptStore,
    TranscriptSummary,
)

_TOKEN = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff]+", re.IGNORECASE)
_MAX_INDEX_TERMS_IN_CONTEXT = 256
_MAX_SEARCH_RESULTS = 10
_MAX_SEARCH_QUERY_CHARS = 500
_MAX_SNIPPET_CHARS = 600
_MAX_EXPAND_CHARS = 4_000
_RETRACTION_MARKER = re.compile(
    r"(?i)(?:撤回|作废|更正|retract|withdrawn|withdraw|supersede|superseded|revoke|revoked)"
)
_OLD_REFERENCE_MARKER = re.compile(
    r"(?i)(?:旧|原|之前|此前|以前|作废|old|previous|prior|earlier|withdrawn|revoked|superseded)"
)
_CLAUSE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
_CODE_VALUE_RE = re.compile(r"([A-Za-z]+|[\u4e00-\u9fff]+)-(\d+)")
_QUOTED_VALUE_RES = (
    re.compile(r"`([^`\n]{2,64})`"),
    re.compile(r"“([^”\n]{2,64})”"),
    re.compile(r"「([^」\n]{2,64})」"),
)
_RETRACTED_VALUE_MARKERS = (
    "旧发布口令",
    "旧口令",
    "旧来源",
    "旧码",
    "旧值",
    "旧称",
    "旧名",
    "原",
    "旧",
)


@dataclass(frozen=True, slots=True, kw_only=True)
class SessionProjection:
    messages: tuple[ContextMessage, ...]
    summary_request: ContextSummaryRequest | None
    continuations: Mapping[str, ProviderContinuation] = field(default_factory=dict)
    history_projection: SessionHistoryProjection | None = None
    base_projection_version: int = 0
    summary_coverage: tuple[ContextMessage, ...] = ()
    persisted_summary: ContextSummaryBinding | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptSearchResult:
    entry_ref: str
    role: str
    snippet: str


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptExpansion:
    entry_ref: str
    role: str
    text: str
    offset: int
    next_offset: int | None
    total_chars: int
    source_version: str
    content_digest: str


class SessionContextProjection:
    def __init__(self, transcript: TranscriptStore) -> None:
        self._transcript = transcript

    def project(
        self,
        session_id: str,
        entries: tuple[TranscriptEntry, ...],
        continuations: Mapping[str, ProviderContinuation] | None = None,
        *,
        authorization_version: str = "",
    ) -> SessionProjection:
        catalog = {} if continuations is None else dict(continuations)
        retraction = self._retraction_plan(entries)
        excluded_ids = frozenset() if retraction is None else retraction[0]
        trigger_id = None if retraction is None else retraction[1]
        retracted_values = () if retraction is None else retraction[2]
        summary = self._transcript.load_summary(session_id)
        if summary is not None and retracted_values:
            covered = set(summary.covered_entry_refs)
            summary_entries_for_check = tuple(
                entry for entry in entries if entry.entry_id in covered
            )
            if self._contains_any(summary.text, retracted_values) or any(
                self._contains_any(entry.history_content, retracted_values)
                or self._contains_any(entry.content, retracted_values)
                for entry in summary_entries_for_check
            ):
                summary = None
        persisted_summary = (
            None
            if summary is None
            else ContextSummaryBinding(
                version=summary.version,
                source_version=summary.source_version,
                entry_refs=summary.covered_entry_refs,
                model_call_id=summary.model_call_id,
                digest=digest_json(summary.text),
            )
        )
        index = self._current_index(session_id, entries)
        previous_projection = self._transcript.load_history_projection(session_id)
        entry_ids = {entry.entry_id for entry in entries}
        summary_entry_refs = set() if summary is None else set(summary.covered_entry_refs)
        summary_entries = tuple(entry for entry in entries if entry.entry_id in summary_entry_refs)
        summary_is_current = (
            summary is not None
            and summary_entry_refs <= entry_ids
            and len(summary_entries) == len(summary_entry_refs)
            and summary.source_version == self._summary_coverage_version(summary_entries)
        )
        summary_refs = summary_entry_refs if summary_is_current else set()
        if summary is not None and summary_refs:
            # Search keeps raw terms. The model sees only projected history.
            visible_terms: dict[str, list[str]] = {}
            for entry in summary_entries:
                for term in set(self._terms(entry.history_content)):
                    visible_terms.setdefault(term, []).append(entry.entry_id)
            index = TranscriptIndex(
                session_id=session_id,
                version=summary.version,
                source_version=summary.source_version,
                covered_entry_refs=summary.covered_entry_refs,
                terms=tuple(
                    TranscriptIndexTerm(term=term, entry_refs=tuple(refs))
                    for term, refs in sorted(visible_terms.items())
                ),
            )
        # ADR-0032: summarization is budget-driven in the Runtime. The projection
        # injects the current summary plus every raw entry it does not cover and
        # never asks for a new summary just because the history grew. A cached
        # summary that no longer matches its covered entries is dropped, and the
        # corrected raw history is projected instead.
        projected_entries = (
            tuple(entry for entry in entries if entry.entry_id not in summary_refs)
            if summary_is_current
            else entries
        )

        messages: list[ContextMessage] = []
        if summary is not None and summary_refs:
            messages.append(
                self._derived_message(
                    SourceKind.SESSION_SUMMARY,
                    f"summary:{session_id}:{summary.version}",
                    {
                        "version": summary.version,
                        "text": summary.text,
                        "covered_entry_refs": list(summary.covered_entry_refs),
                        "source_version": summary.source_version,
                        "model_call_id": summary.model_call_id,
                        "digest": digest_json(summary.text),
                    },
                )
            )
        # ADR-0032：索引是摘要的辅助索引，只在存在有效摘要时注入；短会话不再
        # 因为全量投影而额外携带约 256 个词项。
        if index.terms and summary_refs:
            messages.append(
                self._derived_message(
                    SourceKind.SESSION_INDEX,
                    f"index:{session_id}:{index.version}",
                    {
                        "terms": [
                            {"term": term.term, "entry_refs": list(term.entry_refs)}
                            for term in index.terms[:_MAX_INDEX_TERMS_IN_CONTEXT]
                        ],
                        "source_version": index.source_version,
                    },
                )
            )
        for entry in projected_entries:
            if entry.entry_id in excluded_ids:
                continue
            message = self._entry_message(entry)
            if entry.entry_id == trigger_id and retracted_values:
                message = replace(
                    message,
                    content=self._redact_text(message.content, retracted_values),
                )
            messages.append(message)

        summary_request: ContextSummaryRequest | None = None

        served_refs: list[str] = []
        if summary is not None and summary_refs:
            served_refs.append(f"summary:{session_id}:{summary.version}")
            if index.terms:
                served_refs.append(f"index:{session_id}:{index.version}")
        served_refs.extend(
            entry.entry_id for entry in projected_entries if entry.entry_id not in excluded_ids
        )
        history_projection = self._history_projection(
            session_id,
            entries,
            summary=summary if summary_refs else None,
            served_refs=tuple(served_refs),
            authorization_version=authorization_version,
            previous=previous_projection,
            excluded_ids=excluded_ids,
            force_rebuild=retraction is not None,
        )
        if history_projection is not None:
            self.validate_projection_against_entries(session_id, history_projection, entries)
            validate_session_history_projection(history_projection, tuple(messages))

        projected_continuations: dict[str, ProviderContinuation] = {}
        for message in messages:
            ref = message.continuation_ref
            if ref is not None and ref in catalog:
                projected_continuations[ref] = catalog[ref]
        return SessionProjection(
            messages=tuple(messages),
            summary_request=summary_request,
            continuations=projected_continuations,
            history_projection=history_projection,
            base_projection_version=(
                0 if previous_projection is None else previous_projection.projection_version
            ),
            summary_coverage=(
                tuple(entry.as_context_message() for entry in summary_entries)
                if summary_refs
                else ()
            ),
            persisted_summary=persisted_summary,
        )

    def _history_projection(
        self,
        session_id: str,
        entries: tuple[TranscriptEntry, ...],
        *,
        summary: TranscriptSummary | None,
        served_refs: tuple[str, ...],
        authorization_version: str,
        previous: SessionHistoryProjection | None,
        excluded_ids: frozenset[str] = frozenset(),
        force_rebuild: bool = False,
    ) -> SessionHistoryProjection:
        """Bind the served history to committed entry versions without bodies.

        The projection separates the stable baseline (Session + authorization +
        policy), the full-history audit digest, and one binding per served entry.
        Appending new committed turns keeps the baseline and projects only the new
        tail; a changed authorization, summary, or entry version forces a rebuild.
        """

        policy_version = SESSION_HISTORY_PROJECTION_POLICY_VERSION
        baseline_version = digest_json(
            {
                "schema": "session-history-baseline-v1",
                "session_id": session_id,
                "authorization_version": authorization_version,
                "policy_version": policy_version,
            }
        )
        covered_refs = set() if summary is None else set(summary.covered_entry_refs)
        summary_version = None if summary is None else summary.version
        summary_ref = None if summary is None else f"summary:{session_id}:{summary.version}"
        summary_digest = None if summary is None else summary.source_version
        # Covered entries are represented by the derived summary; their version
        # binding travels through summary_digest. Only raw served entries and
        # explicitly excluded entries carry per-entry projections.
        raw_entries = tuple(entry for entry in entries if entry.entry_id not in covered_refs)
        reuse_prefix = 0
        if (
            previous is not None
            and not force_rebuild
            and not previous.journal_compact
            and previous.policy_version == policy_version
            and previous.baseline_version == baseline_version
            and previous.summary_version == summary_version
            and previous.summary_ref == summary_ref
            and previous.summary_digest == summary_digest
            and len(previous.entries) <= len(raw_entries)
            and all(
                prior.entry_ref == current.entry_id
                for prior, current in zip(previous.entries, raw_entries, strict=False)
            )
        ):
            # Reuse only the verified unchanged prefix. Every reused entry is
            # checked against the authoritative Transcript version and digest;
            # authorization/policy/summary changes or an order/content mismatch
            # rebuild from the first unverified position onward.
            for prior, current in zip(previous.entries, raw_entries, strict=False):
                if (
                    prior.source_kind is SourceKind.SESSION_HISTORY
                    and prior.source_version == current.source_version
                    and prior.content_digest == current.content_digest
                    and prior.representation is SessionHistoryRepresentation.RAW
                ):
                    reuse_prefix += 1
                else:
                    break
        entry_projections = [
            *(previous.entries[:reuse_prefix] if previous is not None else ()),
            *(
                SessionHistoryEntryProjection(
                    entry_ref=entry.entry_id,
                    source_kind=SourceKind.SESSION_HISTORY,
                    source_version=entry.source_version,
                    content_digest=entry.content_digest,
                    representation=(
                        SessionHistoryRepresentation.EXCLUDED
                        if entry.entry_id in excluded_ids
                        else SessionHistoryRepresentation.RAW
                    ),
                )
                for entry in raw_entries[reuse_prefix:]
            ),
        ]
        session_history_version = digest_json(
            [
                {
                    "entry_ref": entry.entry_id,
                    "source_version": entry.source_version,
                    "content_digest": entry.content_digest,
                }
                for entry in entries
            ]
        )
        change_reason, projection_version = self._projection_change(
            previous,
            baseline_version=baseline_version,
            policy_version=policy_version,
            session_history_version=session_history_version,
            summary=(summary_version, summary_ref, summary_digest),
            entries=tuple(entry_projections),
            served_refs=served_refs,
        )
        raw_entry_refs = tuple(
            entry.entry_id
            for entry in entries
            if entry.entry_id not in covered_refs and entry.entry_id not in excluded_ids
        )
        excluded_entry_refs = tuple(
            entry.entry_id
            for entry in entries
            if entry.entry_id not in covered_refs and entry.entry_id in excluded_ids
        )
        return SessionHistoryProjection(
            baseline_version=baseline_version,
            policy_version=policy_version,
            projection_version=projection_version,
            journal_cursor=len(entries),
            session_history_version=session_history_version,
            entries=tuple(entry_projections),
            served_refs=served_refs,
            retained_refs=raw_entry_refs,
            excluded_refs=excluded_entry_refs,
            summary_version=summary_version,
            summary_ref=summary_ref,
            summary_digest=summary_digest,
            change_reason=change_reason,
        )

    @staticmethod
    def _contains_any(text: str, values: tuple[str, ...]) -> bool:
        folded = text.casefold()
        return any(value.casefold() in folded for value in values)

    @staticmethod
    def _redact_text(text: str, values: tuple[str, ...]) -> str:
        redacted = text
        for value in sorted(values, key=len, reverse=True):
            redacted = re.sub(re.escape(value), "[已撤回]", redacted, flags=re.IGNORECASE)
        return redacted

    @staticmethod
    def _retracted_values(text: str) -> tuple[str, ...]:
        if not _RETRACTION_MARKER.search(text) or not _OLD_REFERENCE_MARKER.search(text):
            return ()
        values: list[str] = []
        for clause in _CLAUSE_SPLIT.split(text):
            if not clause.strip():
                continue
            if not (_RETRACTION_MARKER.search(clause) or _OLD_REFERENCE_MARKER.search(clause)):
                continue
            for prefix, digits in _CODE_VALUE_RE.findall(clause):
                normalized = prefix
                if re.search(r"[\u4e00-\u9fff]", normalized):
                    for marker in _RETRACTED_VALUE_MARKERS:
                        index = normalized.rfind(marker)
                        if index >= 0:
                            candidate = normalized[index + len(marker) :]
                            if candidate:
                                normalized = candidate
                            break
                candidate_value = f"{normalized}-{digits}"
                if candidate_value and candidate_value not in values:
                    values.append(candidate_value)
            for pattern in _QUOTED_VALUE_RES:
                for match in pattern.findall(clause):
                    if match and match not in values:
                        values.append(match)
        return tuple(values)

    @staticmethod
    def _retraction_plan(
        entries: tuple[TranscriptEntry, ...],
    ) -> tuple[frozenset[str], str, tuple[str, ...]] | None:
        """Project explicit correction/withdrawal of earlier identifiers out of served history.

        The raw Transcript remains authoritative and untouched. For an explicit
        user correction that withdraws identifying values, entries containing
        those values are represented as EXCLUDED, and the correction message
        itself is served with the withdrawn values redacted so a retraction
        cannot re-expose the values it withdrew.
        """

        for trigger in reversed(entries):
            if trigger.role is not MessageRole.USER:
                continue
            values = SessionContextProjection._retracted_values(trigger.content)
            if not values:
                continue
            excluded = frozenset(
                entry.entry_id
                for entry in entries
                if entry.entry_id != trigger.entry_id
                and (
                    SessionContextProjection._contains_any(entry.content, values)
                    or SessionContextProjection._contains_any(entry.history_content, values)
                )
            )
            return excluded, trigger.entry_id, values
        return None

    @staticmethod
    def validate_projection_against_entries(
        session_id: str,
        projection: SessionHistoryProjection,
        entries: tuple[TranscriptEntry, ...],
    ) -> None:
        """Authoritative check that projection bindings match Transcript versions.

        The Builder can verify only ref ordering; this layer owns the Transcript
        source_version and content_digest comparison used before reuse/publish.
        """

        if projection.journal_compact:
            raise ContractValidationError(
                "journal-compact history projections cannot be persisted or served"
            )
        if projection.summary_ref is not None and not projection.summary_ref.startswith(
            f"summary:{session_id}:"
        ):
            raise ContractValidationError("history projection summary belongs to another session")
        by_ref = {entry.entry_id: entry for entry in entries}
        position_by_ref = {entry.entry_id: index for index, entry in enumerate(entries)}
        positions: list[int] = []
        for projected in projection.entries:
            entry = by_ref.get(projected.entry_ref)
            if (
                entry is None
                or projected.source_kind is not SourceKind.SESSION_HISTORY
                or projected.source_version != entry.source_version
                or projected.content_digest != entry.content_digest
            ):
                raise ContractValidationError(
                    "history projection entry does not match the committed transcript"
                )
            positions.append(position_by_ref[projected.entry_ref])
        if positions != sorted(positions):
            raise ContractValidationError("history projection entries must follow transcript order")
        if projection.summary_version is None and tuple(
            entry.entry_ref for entry in projection.entries
        ) != tuple(entry.entry_id for entry in entries):
            raise ContractValidationError(
                "history projection without a summary must cover every transcript entry in order"
            )

    @staticmethod
    def _projection_change(
        previous: SessionHistoryProjection | None,
        *,
        baseline_version: str,
        policy_version: str,
        session_history_version: str,
        summary: tuple[int | None, str | None, str | None],
        entries: tuple[SessionHistoryEntryProjection, ...],
        served_refs: tuple[str, ...],
    ) -> tuple[str, int]:
        if previous is None:
            return "initial", 1
        next_version = previous.projection_version + 1
        if previous.policy_version != policy_version:
            return "policy_change", next_version
        if previous.baseline_version != baseline_version:
            return "authorization_change", next_version
        previous_summary = (
            previous.summary_version,
            previous.summary_ref,
            previous.summary_digest,
        )
        if previous_summary != summary:
            return "summary_change", next_version
        previous_refs = tuple(entry.entry_ref for entry in previous.entries)
        current_refs = tuple(entry.entry_ref for entry in entries)
        if previous_refs != current_refs[: len(previous_refs)]:
            if len(set(previous_refs) & set(current_refs)) == len(previous_refs):
                return "order_change", next_version
            if set(current_refs) < set(previous_refs):
                return "branch_change", next_version
            return "branch_change", next_version
        previous_by_ref = {entry.entry_ref: entry for entry in previous.entries}
        for current in entries[: len(previous.entries)]:
            prior = previous_by_ref[current.entry_ref]
            if (
                prior.source_version != current.source_version
                or prior.content_digest != current.content_digest
            ):
                return "content_change", next_version
        if previous.session_history_version == session_history_version:
            if previous.served_refs != served_refs:
                return "retained_change", next_version
            return "no_change", previous.projection_version
        if len(current_refs) > len(previous_refs):
            return "append", next_version
        return "retained_change", next_version

    def save_summary(
        self,
        session_id: str,
        request: ContextSummaryRequest,
        *,
        text: str,
        model_call_id: str,
    ) -> None:
        self._transcript.save_summary(
            TranscriptSummary(
                session_id=session_id,
                text=text,
                version=request.summary_version,
                source_version=request.source_version,
                covered_entry_refs=request.entry_refs,
                model_call_id=model_call_id,
            )
        )

    def search(
        self,
        session_id: str,
        entries: tuple[TranscriptEntry, ...],
        *,
        query: str,
        limit: int,
    ) -> tuple[TranscriptSearchResult, ...]:
        if not query.strip() or len(query) > _MAX_SEARCH_QUERY_CHARS:
            raise ValueError("query is empty or outside the supported length")
        if not 1 <= limit <= _MAX_SEARCH_RESULTS:
            raise ValueError("limit is outside the supported range")
        index = self._current_index(session_id, entries)
        query_terms = set(self._terms(query))
        single_cjk_char = query.strip().casefold()
        if len(single_cjk_char) != 1 or not self._is_cjk_character(single_cjk_char):
            single_cjk_char = ""
        if not query_terms and not single_cjk_char:
            return ()
        matched_refs = {
            ref for term in index.terms if term.term in query_terms for ref in term.entry_refs
        }
        if single_cjk_char:
            matched_refs.update(
                entry.entry_id for entry in entries if single_cjk_char in entry.content.casefold()
            )
        results: list[TranscriptSearchResult] = []
        for entry in reversed(entries):
            if entry.entry_id not in matched_refs:
                continue
            entry_terms = set(self._terms(entry.content))
            matched_terms = tuple(sorted(term for term in query_terms if term in entry_terms))
            if single_cjk_char and single_cjk_char in entry.content.casefold():
                matched_terms = (*matched_terms, single_cjk_char)
            results.append(
                TranscriptSearchResult(
                    entry_ref=entry.entry_id,
                    role=entry.role.value,
                    snippet=self._snippet(entry.content, matched_terms),
                )
            )
            if len(results) == limit:
                break
        return tuple(results)

    def _current_index(
        self,
        session_id: str,
        entries: tuple[TranscriptEntry, ...],
    ) -> TranscriptIndex:
        source_version = self._entries_version(entries)
        current = self._transcript.load_index(session_id)
        if current is not None and current.source_version == source_version:
            return current
        term_refs: dict[str, list[str]] = {}
        start = 0
        if current is not None and len(current.covered_entry_refs) < len(entries):
            prefix = entries[: len(current.covered_entry_refs)]
            if (
                tuple(entry.entry_id for entry in prefix) == current.covered_entry_refs
                and self._entries_version(prefix) == current.source_version
            ):
                term_refs = {term.term: list(term.entry_refs) for term in current.terms}
                start = len(prefix)
        for entry in entries[start:]:
            for term in set(self._terms(entry.content)):
                term_refs.setdefault(term, []).append(entry.entry_id)
        index = TranscriptIndex(
            session_id=session_id,
            version=1 if current is None else current.version + 1,
            source_version=source_version,
            covered_entry_refs=tuple(entry.entry_id for entry in entries),
            terms=tuple(
                TranscriptIndexTerm(term=term, entry_refs=tuple(refs))
                for term, refs in sorted(term_refs.items())
            ),
        )
        self._transcript.save_index(index)
        return index

    def expand(
        self,
        session_id: str,
        entries: tuple[TranscriptEntry, ...],
        *,
        entry_ref: str,
        offset: int,
        limit: int,
    ) -> TranscriptExpansion | None:
        """Return one authorized-by-caller raw slice with provenance.

        Authorization and ownership checks stay in the application service; this
        method only guarantees a bounded, versioned view of an existing entry.
        """

        if not entry_ref:
            raise ValueError("entry_ref must be a non-empty string")
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("offset must be a non-negative integer")
        if not isinstance(limit, int) or isinstance(limit, bool):
            raise ValueError("limit must be an integer")
        if not 1 <= limit <= _MAX_EXPAND_CHARS:
            raise ValueError("limit must be between 1 and the expansion bound")
        entry = next((item for item in entries if item.entry_id == entry_ref), None)
        if entry is None:
            return None
        content = entry.content
        start = min(offset, len(content))
        text = content[start : start + limit]
        end = start + len(text)
        return TranscriptExpansion(
            entry_ref=entry.entry_id,
            role=entry.role.value,
            text=text,
            offset=start,
            next_offset=end if end < len(content) else None,
            total_chars=len(content),
            source_version=entry.source_version,
            content_digest=entry.content_digest,
        )

    @staticmethod
    def _entries_version(entries: tuple[TranscriptEntry, ...]) -> str:
        """Hash raw stored entry identity for the transcript search index cache.

        Search terms are built from the stored content; keep this raw-content
        version separate from summary coverage, which binds the model-visible
        history content including reference/rich projections.
        """

        return digest_json(
            [
                {
                    "entry_id": entry.entry_id,
                    "role": entry.role.value,
                    "content_digest": digest_json(entry.content),
                }
                for entry in entries
            ]
        )

    @staticmethod
    def _summary_coverage_version(entries: tuple[TranscriptEntry, ...]) -> str:
        """Hash the model-visible identity of a covered summary source range.

        Runtime hashes ContextMessage.content, which is entry.history_content
        here, so reference summaries and rich/GenUI projections must be included
        on both sides. Run/attempt metadata is excluded.
        """

        return digest_json(
            [
                {
                    "entry_id": entry.entry_id,
                    "role": entry.role.value,
                    "content_digest": digest_json(entry.history_content),
                }
                for entry in entries
            ]
        )

    @staticmethod
    def _derived_message(kind: SourceKind, ref_id: str, value: dict[str, object]) -> ContextMessage:
        return ContextMessage(
            role=MessageRole.USER,
            content=(
                DERIVED_CONTEXT_MESSAGE_PREFIX
                + json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            ),
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=kind, ref_id=ref_id),
        )

    @staticmethod
    def _entry_message(entry: TranscriptEntry) -> ContextMessage:
        message = entry.as_context_message()
        if entry.role is not MessageRole.ASSISTANT:
            return message
        return replace(message, continuation_ref=entry.entry_id)

    @staticmethod
    def _terms(text: str) -> tuple[str, ...]:
        terms: list[str] = []
        for token in _TOKEN.findall(text.casefold()):
            if all(SessionContextProjection._is_cjk_character(char) for char in token):
                terms.extend(token[index : index + 2] for index in range(len(token) - 1))
            else:
                terms.append(token)
        return tuple(terms)

    @staticmethod
    def _is_cjk_character(value: str) -> bool:
        return len(value) == 1 and "\u4e00" <= value <= "\u9fff"

    @staticmethod
    def _snippet(content: str, matching_terms: tuple[str, ...]) -> str:
        normalized_content = content.casefold()
        matches = tuple(
            (position, term)
            for term in matching_terms
            if (position := normalized_content.find(term.casefold())) >= 0
        )
        if matches:
            start, matched_term = min(matches)
            match_length = len(matched_term)
        else:
            start = 0
            match_length = 0
        core_limit = _MAX_SNIPPET_CHARS - 2
        left = max(0, start - min(_MAX_SNIPPET_CHARS // 4, core_limit - match_length))
        if start + match_length > left + core_limit:
            left = start + match_length - core_limit
        left = min(left, max(0, len(content) - core_limit))
        right = min(len(content), left + core_limit)
        snippet = content[left:right]
        if left:
            snippet = "…" + snippet
        if right < len(content):
            snippet += "…"
        return snippet


__all__ = [
    "SessionContextProjection",
    "SessionProjection",
    "TranscriptExpansion",
    "TranscriptSearchResult",
]
