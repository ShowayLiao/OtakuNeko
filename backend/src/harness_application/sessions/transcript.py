"""应用拥有的原始 Session transcript，与 Runtime events 分开保存。"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
from typing import Any, Literal, Protocol, runtime_checkable
from uuid import NAMESPACE_URL, uuid5

from harness_core.contracts.codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    canonical_json_bytes,
    reject_unknown_fields,
    require_bool,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_sequence,
    require_supported_version,
    validate_digest,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SessionHistoryProjection,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.execution import SessionRef
from harness_core.contracts.genui_output import project_genui_history_content
from harness_core.contracts.message_input import (
    ReferenceItem,
    ReferenceType,
    normalize_reference_items,
    reference_items_to_dict,
)
from harness_core.contracts.protocol_fragments import (
    EMPTY_SANITIZED_ASSISTANT_PLACEHOLDER,
    strip_leaked_protocol_fragments,
)
from harness_core.contracts.rich_output import project_rich_history_content
from harness_core.contracts.rich_output_v3 import project_rich_v3_history_content

#: Display cover URLs keep the media read projection's cap so any cover the
#: catalog can expose also fits a persisted display snapshot.
MAX_DISPLAY_COVER_URL_CHARACTERS = 2048


def require_optional_cover_url(value: object, label: str) -> str | None:
    """Validate an optional display cover URL; ``None`` means "no cover"."""

    if value is None:
        return None
    if not isinstance(value, str):
        raise ContractValidationError(f"{label} must be a string")
    if not value.strip() or "\x00" in value:
        raise ContractValidationError(f"{label} must be non-empty text")
    if len(value) > MAX_DISPLAY_COVER_URL_CHARACTERS:
        raise ContractValidationError(
            f"{label} must be at most {MAX_DISPLAY_COVER_URL_CHARACTERS} characters"
        )
    if any(character < " " or character == "\x7f" for character in value):
        raise ContractValidationError(f"{label} must not contain control characters")
    return value


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptReferenceDisplay:
    """服务端在发送时生成的引用展示快照，不属于客户端可控字段。

    ``available`` 反映生成快照时的可读性；展示快照不参与 Transcript 的语义
    版本（``source_version`` / ``content_digest``），只有引用本身参与。
    """

    reference_id: str
    type: ReferenceType
    title: str | None = None
    subtitle: str | None = None
    #: Optional cover image URL carried for reference chips; absent on legacy
    #: snapshots and whenever the catalog exposes no usable cover.
    cover_url: str | None = None
    available: bool = True
    unavailable_reason: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.reference_id, "display reference_id")
        if not isinstance(self.type, ReferenceType):
            raise ContractValidationError("display type must be a ReferenceType")
        for name in ("title", "subtitle", "unavailable_reason"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, f"display {name}")
        require_optional_cover_url(self.cover_url, "display cover_url")
        require_bool(self.available, "display available")

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "reference_id": self.reference_id,
            "type": self.type.value,
            "available": self.available,
        }
        if self.title is not None:
            data["title"] = self.title
        if self.subtitle is not None:
            data["subtitle"] = self.subtitle
        if self.cover_url is not None:
            data["cover_url"] = self.cover_url
        if self.unavailable_reason is not None:
            data["unavailable_reason"] = self.unavailable_reason
        return data

    @classmethod
    def from_dict(cls, data: Any) -> TranscriptReferenceDisplay:
        values = require_mapping(data, "reference display")
        reject_unknown_fields(
            values,
            {
                "reference_id",
                "type",
                "title",
                "subtitle",
                "cover_url",
                "available",
                "unavailable_reason",
            },
        )
        raw_type = require_non_empty_str(values.get("type"), "reference display type")
        reference_id = require_non_empty_str(
            values.get("reference_id"), "reference display reference_id"
        )
        try:
            reference_type = ReferenceType(raw_type)
        except ValueError:
            raise ContractValidationError(f"unknown reference display type: {raw_type}") from None
        raw_cover_url = values.get("cover_url")
        if isinstance(raw_cover_url, str) and not raw_cover_url.strip():
            # Legacy/sloppy snapshots persisted an empty string for "no cover".
            raw_cover_url = None
        cover_url = require_optional_cover_url(raw_cover_url, "reference display cover_url")
        return cls(
            reference_id=reference_id,
            type=reference_type,
            title=values.get("title"),
            subtitle=values.get("subtitle"),
            cover_url=cover_url,
            available=values.get("available", True),
            unavailable_reason=values.get("unavailable_reason"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptEntry:
    entry_id: str
    run_id: str
    role: MessageRole
    content: str
    schema_version: str = CURRENT_SCHEMA_VERSION
    #: The logical user turn this entry belongs to. Legacy rows leave it unset
    #: and resolve to their own Run id, i.e. an independent single-attempt turn.
    turn_id: str | None = None
    attempt_no: int = 1
    #: Set on the user entry of a retry attempt: the Run it retries.
    retry_of_run_id: str | None = None
    #: Monotonic per-session append position; 0 means "not yet assigned".
    position: int = 0
    #: 单条消息内有序结构化引用；空正文消息仅靠引用成立。
    references: tuple[ReferenceItem, ...] = ()
    #: 服务端生成的展示快照（可为引用的子集）；不参与语义版本。
    display: tuple[TranscriptReferenceDisplay, ...] = ()
    #: 该 Run 启用的 GenUI 输出协议版本；None 表示未启用（历史旧行为 NULL）。
    interactive_ui_version: int | None = None

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("entry_id", "run_id"):
            require_non_empty_str(getattr(self, name), name)
        references = normalize_reference_items(self.references)
        _require_entry_content(self.content, references)
        if self.role not in {MessageRole.USER, MessageRole.ASSISTANT}:
            raise ContractValidationError("transcript entry role must be user or assistant")
        require_int(self.attempt_no, "attempt_no", minimum=1)
        require_int(self.position, "position", minimum=0)
        if self.turn_id is not None:
            require_non_empty_str(self.turn_id, "turn_id")
        if self.retry_of_run_id is not None:
            require_non_empty_str(self.retry_of_run_id, "retry_of_run_id")
            if self.retry_of_run_id == self.run_id:
                raise ContractValidationError("a retry attempt must reference a different run")
        if self.interactive_ui_version is not None:
            require_int(self.interactive_ui_version, "interactive_ui_version", minimum=1)
            if self.role is not MessageRole.ASSISTANT:
                raise ContractValidationError(
                    "only assistant entries may carry interactive_ui_version"
                )
        display = _normalize_reference_display(self.display, references)
        object.__setattr__(self, "references", references)
        object.__setattr__(self, "display", display)

    @property
    def resolved_turn_id(self) -> str:
        return self.turn_id if self.turn_id is not None else self.run_id

    def as_context_message(self) -> ContextMessage:
        return ContextMessage(
            role=self.role,
            content=self.history_content,
            trust=TrustLabel.UNTRUSTED_DATA,
            source=SourceRef(kind=SourceKind.SESSION_HISTORY, ref_id=self.entry_id),
        )

    @property
    def history_content(self) -> str:
        """Deterministic model-facing text for history projection.

        The stored body stays exactly as the user sent it; referenced material is
        summarized from the frozen server-side display snapshot (title/subtitle +
        the user's own per-reference comment). Full source text is deliberately
        not replayed from history: a later Run re-authorizes and re-reads sources
        through the normal read tools instead of reusing a possibly revoked
        snapshot.
        """

        content = self.content
        if self.interactive_ui_version == 3:
            # v3 history projection replaces v3 protocol lines with deterministic
            # summaries while preserving v1/v2 historical projections byte-for-byte.
            content = project_rich_v3_history_content(content)
        elif self.interactive_ui_version == 2:
            # v2 history projection replaces rich protocol lines with deterministic
            # summaries; v1 entries keep their byte-stable placeholder projection.
            content = project_rich_history_content(content)
        elif self.interactive_ui_version is not None:
            content = project_genui_history_content(content)
        if self.role is MessageRole.ASSISTANT:
            # Also sanitize legacy/non-GenUI assistant entries so leaked provider
            # DSML markup or dangling `:::` lines never re-enter model history.
            content = strip_leaked_protocol_fragments(content)
            if not content.strip() and not self.references:
                content = EMPTY_SANITIZED_ASSISTANT_PLACEHOLDER
        if not self.references:
            return content
        summary = "\n".join(self._history_reference_lines())
        return f"{content}\n{summary}" if content else summary

    def _history_reference_lines(self) -> tuple[str, ...]:
        display_by_id = {item.reference_id: item for item in self.display}
        lines: list[str] = []
        for reference in self.references:
            display = display_by_id.get(reference.id)
            line = f"[referenced {reference.type.value}: {reference.id}]"
            if (
                reference.type is ReferenceType.UI_SELECTION
                and display is not None
                and display.subtitle
            ):
                # A GenUI selection is only materialized as a readable
                # projection in the immediate next Run's current input. Keep the
                # selected labels/date in later model-visible history too; other
                # reference types keep their byte-stable title-only form.
                if display.title:
                    line = f"{line} {display.title}：{display.subtitle}"
                else:
                    line = f"{line} {display.subtitle}"
            elif display is not None and display.title:
                line = f"{line} {display.title}"
            if reference.annotation:
                line = f"{line}\nuser comment: {reference.annotation}"
            lines.append(line)
        return tuple(lines)

    @property
    def source_version(self) -> str:
        return _transcript_source_version(self)

    @property
    def content_digest(self) -> str:
        canonical = self.content
        if self.references:
            canonical = f"{canonical}\0{_reference_version_payload(self.references)}"
        return f"sha256:{sha256(canonical.encode('utf-8')).hexdigest()}"


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptAttempt:
    """One admitted execution attempt of a logical user turn."""

    run_id: str
    turn_id: str
    attempt_no: int
    content: str
    retry_of_run_id: str | None = None
    references: tuple[ReferenceItem, ...] = ()

    def __post_init__(self) -> None:
        for name in ("run_id", "turn_id"):
            require_non_empty_str(getattr(self, name), name)
        references = normalize_reference_items(self.references)
        _require_entry_content(self.content, references)
        require_int(self.attempt_no, "attempt_no", minimum=1)
        if self.retry_of_run_id is not None:
            require_non_empty_str(self.retry_of_run_id, "retry_of_run_id")
            if self.retry_of_run_id == self.run_id:
                raise ContractValidationError("a retry attempt must reference a different run")
        object.__setattr__(self, "references", references)


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptOutboxEvent:
    sequence: int
    subject_sequence: int
    event_id: str
    event_type: Literal["conversation.message_committed", "source.invalidated"]
    session_id: str
    tenant_id: str
    subject_ref: str
    source_kind: str
    source_id: str
    source_version: str
    committed_at: str

    def __post_init__(self) -> None:
        require_int(self.sequence, "sequence", minimum=1)
        require_int(self.subject_sequence, "subject_sequence", minimum=1)
        for name in (
            "event_id",
            "session_id",
            "tenant_id",
            "subject_ref",
            "source_kind",
            "source_id",
        ):
            require_non_empty_str(getattr(self, name), name)
        validate_digest(self.source_version, "source_version")
        try:
            timestamp = datetime.fromisoformat(self.committed_at.replace("Z", "+00:00"))
        except ValueError as error:
            raise ContractValidationError("committed_at must be an ISO-8601 timestamp") from error
        if timestamp.tzinfo is None or timestamp.utcoffset() != UTC.utcoffset(timestamp):
            raise ContractValidationError("committed_at must be UTC")


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptOutboxPosition:
    sequence: int
    subject_sequence: int
    event_id: str | None

    def __post_init__(self) -> None:
        require_int(self.sequence, "sequence", minimum=0)
        require_int(self.subject_sequence, "subject_sequence", minimum=0)
        if (self.sequence == 0) != (self.subject_sequence == 0):
            raise ContractValidationError("empty outbox position must have both sequences at zero")
        if self.event_id is not None:
            require_non_empty_str(self.event_id, "event_id")


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptSummary:
    session_id: str
    text: str
    version: int
    source_version: str
    covered_entry_refs: tuple[str, ...]
    model_call_id: str

    def __post_init__(self) -> None:
        for name in ("session_id", "text", "model_call_id"):
            require_non_empty_str(getattr(self, name), name)
        require_int(self.version, "version", minimum=1)
        validate_digest(self.source_version, "source_version")
        refs = tuple(
            require_non_empty_str(ref, "covered_entry_ref") for ref in self.covered_entry_refs
        )
        if not refs or len(set(refs)) != len(refs):
            raise ContractValidationError("summary refs must be non-empty and unique")
        object.__setattr__(self, "covered_entry_refs", refs)


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptIndexTerm:
    term: str
    entry_refs: tuple[str, ...]

    def __post_init__(self) -> None:
        require_non_empty_str(self.term, "term")
        refs = tuple(require_non_empty_str(ref, "entry_ref") for ref in self.entry_refs)
        if not refs or len(set(refs)) != len(refs):
            raise ContractValidationError("index term refs must be non-empty and unique")
        object.__setattr__(self, "entry_refs", refs)


@dataclass(frozen=True, slots=True, kw_only=True)
class TranscriptIndex:
    session_id: str
    version: int
    source_version: str
    covered_entry_refs: tuple[str, ...]
    terms: tuple[TranscriptIndexTerm, ...]

    def __post_init__(self) -> None:
        require_non_empty_str(self.session_id, "session_id")
        require_int(self.version, "version", minimum=1)
        validate_digest(self.source_version, "source_version")
        refs = tuple(
            require_non_empty_str(ref, "covered_entry_ref") for ref in self.covered_entry_refs
        )
        terms = tuple(self.terms)
        if len(set(refs)) != len(refs):
            raise ContractValidationError("index covered refs must be unique")
        if not all(isinstance(term, TranscriptIndexTerm) for term in terms):
            raise ContractValidationError("terms must contain TranscriptIndexTerm")
        if len({term.term for term in terms}) != len(terms):
            raise ContractValidationError("index terms must be unique")
        object.__setattr__(self, "covered_entry_refs", refs)
        object.__setattr__(self, "terms", terms)


class TranscriptConflict(ValueError):
    """A transcript entry id was reused with different content."""


class RetryAttemptConflict(RuntimeError):
    """A retry raced with another attempt: its target is no longer the latest."""


#: A deterministic title never mirrors a technical Session id and stays short
#: enough for the conversation list on a narrow viewport.
FALLBACK_TITLE_CHARACTERS = 24


def fallback_session_title(text: str | None) -> str | None:
    """Deterministic display title derived from the first user message."""

    if text is None:
        return None
    collapsed = " ".join(text.split())
    if not collapsed:
        return None
    if len(collapsed) <= FALLBACK_TITLE_CHARACTERS:
        return collapsed
    return collapsed[: FALLBACK_TITLE_CHARACTERS - 1].rstrip() + "…"


@dataclass(frozen=True, slots=True)
class TranscriptSessionSummary:
    """Persisted listing metadata, allowing legacy rows without a known creation time."""

    session_id: str
    owner_ref: str
    created_at: str | None
    title: str | None = None
    fallback_title: str | None = None


@dataclass(frozen=True, slots=True)
class SessionReadState:
    """Server-side unread projection for one Session.

    ``read_position`` is a monotonic watermark over transcript append positions.
    A Session is unread while it holds assistant entries newer than the watermark.
    """

    session_id: str
    read_position: int
    max_position: int
    unread_count: int
    unread_run_id: str | None = None
    updated_at: str | None = None

    def __post_init__(self) -> None:
        require_non_empty_str(self.session_id, "session_id")
        require_int(self.read_position, "read_position", minimum=0)
        require_int(self.max_position, "max_position", minimum=0)
        require_int(self.unread_count, "unread_count", minimum=0)
        if self.read_position > self.max_position:
            raise ContractValidationError("read watermark cannot exceed the newest entry")

    @property
    def has_unread(self) -> bool:
        return self.unread_count > 0

    def to_dict(self) -> dict[str, object]:
        body: dict[str, object] = {
            "session_id": self.session_id,
            "read_position": self.read_position,
            "max_position": self.max_position,
            "unread_count": self.unread_count,
        }
        if self.unread_run_id is not None:
            body["unread_run_id"] = self.unread_run_id
        if self.updated_at is not None:
            body["read_updated_at"] = self.updated_at
        return body


@dataclass(frozen=True, slots=True)
class AuthorizedTranscriptHit:
    """Session-owned bounded text and current source version for a user read."""

    session_id: str
    entry_id: str
    role: str
    text: str
    source_version: str


@dataclass(frozen=True, slots=True)
class TranscriptSearchPage:
    entries: tuple[tuple[str, TranscriptEntry], ...]
    truncated: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "entries", tuple(self.entries))


@dataclass(frozen=True, slots=True)
class AuthorizedTranscriptSearchPage:
    hits: tuple[AuthorizedTranscriptHit, ...]
    truncated: bool

    def __post_init__(self) -> None:
        object.__setattr__(self, "hits", tuple(self.hits))


def _validate_transcript_search(
    keywords: tuple[str, ...], limit: int, max_sessions: int, max_entries_per_session: int
) -> None:
    if (
        not keywords
        or isinstance(limit, bool)
        or not isinstance(limit, int)
        or not 1 <= limit <= 51
        or isinstance(max_sessions, bool)
        or not isinstance(max_sessions, int)
        or not 1 <= max_sessions <= 50
        or isinstance(max_entries_per_session, bool)
        or not isinstance(max_entries_per_session, int)
        or not 1 <= max_entries_per_session <= 1000
        or any(not isinstance(term, str) or not term or len(term) > 128 for term in keywords)
    ):
        raise ValueError("transcript search is outside its bounded contract")


@runtime_checkable
class TranscriptStore(Protocol):
    def create_session(
        self,
        session_id: str,
        *,
        owner_ref: str,
        tenant_id: str,
        created_at: str | None = None,
        creation_key: str | None = None,
    ) -> None: ...

    def owner(self, session_id: str) -> tuple[str, str] | None: ...

    def session_ids(self) -> tuple[str, ...]: ...

    def list_sessions(
        self, *, owner_ref: str, tenant_id: str
    ) -> tuple[TranscriptSessionSummary, ...]: ...

    def set_session_title(self, session_id: str, title: str) -> None: ...

    def session_title(self, session_id: str) -> str | None: ...

    def set_generated_title(self, session_id: str, title: str) -> bool: ...

    def delete_session(self, session_id: str) -> None: ...

    def search_messages(
        self,
        *,
        owner_ref: str,
        tenant_id: str,
        keywords: tuple[str, ...],
        limit: int,
        max_sessions: int,
        max_entries_per_session: int,
    ) -> TranscriptSearchPage: ...

    def get_owned_entry(
        self, *, owner_ref: str, tenant_id: str, session_id: str, entry_id: str
    ) -> TranscriptEntry | None: ...

    def find_owned_entry(
        self, *, owner_ref: str, tenant_id: str, entry_id: str
    ) -> tuple[str, TranscriptEntry] | None: ...

    def session_for_creation_key(
        self, *, owner_ref: str, tenant_id: str, creation_key: str
    ) -> SessionRef | None: ...

    def append(self, session_id: str, entry: TranscriptEntry) -> None: ...

    def append_committed(
        self,
        session_id: str,
        entry: TranscriptEntry,
        *,
        committed_at: str,
        ensure_title_job: bool = False,
        expected_previous_run_id: str | None = None,
    ) -> TranscriptOutboxEvent: ...

    def attempt_for_run(self, session_id: str, run_id: str) -> TranscriptAttempt | None: ...

    def latest_attempt(self, session_id: str, turn_id: str) -> TranscriptAttempt | None: ...

    def invalidate_source(
        self,
        session_id: str,
        *,
        source_id: str,
        source_version: str,
        invalidated_at: str,
    ) -> TranscriptOutboxEvent: ...

    def list_outbox_events(
        self,
        *,
        after_sequence: int,
        limit: int,
        tenant_id: str | None = None,
        subject_ref: str | None = None,
    ) -> tuple[TranscriptOutboxEvent, ...]: ...

    def outbox_position(self, *, tenant_id: str, subject_ref: str) -> TranscriptOutboxPosition: ...

    def snapshot(self, session_id: str) -> tuple[TranscriptEntry, ...]: ...

    def entries_for_run(self, session_id: str, run_id: str) -> tuple[TranscriptEntry, ...]: ...

    def read_state(
        self, session_id: str, *, tenant_id: str, principal_id: str
    ) -> SessionReadState: ...

    def read_states(
        self, session_ids: tuple[str, ...], *, tenant_id: str, principal_id: str
    ) -> dict[str, SessionReadState]: ...

    def mark_read(
        self,
        session_id: str,
        *,
        tenant_id: str,
        principal_id: str,
        position: int,
        updated_at: str,
    ) -> SessionReadState: ...

    async def mark_read_async(
        self,
        session_id: str,
        *,
        tenant_id: str,
        principal_id: str,
        position: int,
        updated_at: str,
    ) -> SessionReadState: ...

    def load_summary(self, session_id: str) -> TranscriptSummary | None: ...

    def save_summary(self, summary: TranscriptSummary) -> None: ...

    def load_index(self, session_id: str) -> TranscriptIndex | None: ...

    def save_index(self, index: TranscriptIndex) -> None: ...

    def load_history_projection(self, session_id: str) -> SessionHistoryProjection | None: ...

    def save_history_projection(
        self,
        session_id: str,
        projection: SessionHistoryProjection,
        *,
        expected_version: int | None = None,
    ) -> SessionHistoryProjection: ...

    # Async write variants: stores that run SQLite writes on a dedicated thread
    # (SQLiteTranscript) override these; in-memory stores just delegate.
    async def create_session_async(
        self,
        session_id: str,
        *,
        owner_ref: str,
        tenant_id: str,
        created_at: str | None = None,
        creation_key: str | None = None,
    ) -> None: ...

    async def append_async(self, session_id: str, entry: TranscriptEntry) -> None: ...

    async def append_committed_async(
        self,
        session_id: str,
        entry: TranscriptEntry,
        *,
        committed_at: str,
        ensure_title_job: bool = False,
        expected_previous_run_id: str | None = None,
    ) -> TranscriptOutboxEvent: ...

    async def delete_session_async(self, session_id: str) -> None: ...

    async def set_session_title_async(self, session_id: str, title: str) -> None: ...

    async def save_summary_async(self, summary: TranscriptSummary) -> None: ...

    async def save_index_async(self, index: TranscriptIndex) -> None: ...

    async def save_history_projection_async(
        self,
        session_id: str,
        projection: SessionHistoryProjection,
        *,
        expected_version: int | None = None,
    ) -> SessionHistoryProjection: ...


class InMemoryTranscript:
    def __init__(self) -> None:
        from .titles import InMemoryTitleJobStore

        self._entries: dict[str, list[TranscriptEntry]] = {}
        self._by_id: dict[str, dict[str, TranscriptEntry]] = {}
        self._entries_by_owner_and_id: dict[tuple[str, str, str], dict[str, TranscriptEntry]] = {}
        self._owners: dict[str, tuple[str, str]] = {}
        self._sessions_by_owner: dict[tuple[str, str], list[TranscriptSessionSummary]] = {}
        self._created_at: dict[str, str | None] = {}
        self._last_activity_at: dict[str, str | None] = {}
        self._creation_keys: dict[str, str | None] = {}
        self._titles: dict[str, str] = {}
        self._summaries: dict[str, TranscriptSummary] = {}
        self._indexes: dict[str, TranscriptIndex] = {}
        self._history_projections: dict[str, SessionHistoryProjection] = {}
        self._read_state: dict[str, tuple[int, str]] = {}
        self._outbox: list[TranscriptOutboxEvent] = []
        self._outbox_by_id: dict[str, TranscriptOutboxEvent] = {}
        self._subject_sequences: dict[tuple[str, str], int] = {}
        self._outbox_sequence = 0
        self._invalidated_sources: dict[str, set[tuple[str, str]]] = {}
        self.title_jobs = InMemoryTitleJobStore(
            session_ids=lambda: tuple(self._owners),
            eligible=self._title_job_eligible,
        )

    # Async write variants mirror SQLiteTranscript's store-executor wrappers so
    # SessionService can await transcript writes without caring which store it has.
    async def create_session_async(
        self,
        session_id: str,
        *,
        owner_ref: str,
        tenant_id: str,
        created_at: str | None = None,
        creation_key: str | None = None,
    ) -> None:
        self.create_session(
            session_id,
            owner_ref=owner_ref,
            tenant_id=tenant_id,
            created_at=created_at,
            creation_key=creation_key,
        )

    async def append_async(self, session_id: str, entry: TranscriptEntry) -> None:
        self.append(session_id, entry)

    async def append_committed_async(
        self,
        session_id: str,
        entry: TranscriptEntry,
        *,
        committed_at: str,
        ensure_title_job: bool = False,
        expected_previous_run_id: str | None = None,
    ) -> TranscriptOutboxEvent:
        return self.append_committed(
            session_id,
            entry,
            committed_at=committed_at,
            ensure_title_job=ensure_title_job,
            expected_previous_run_id=expected_previous_run_id,
        )

    async def delete_session_async(self, session_id: str) -> None:
        self.delete_session(session_id)

    async def set_session_title_async(self, session_id: str, title: str) -> None:
        self.set_session_title(session_id, title)

    async def save_summary_async(self, summary: TranscriptSummary) -> None:
        self.save_summary(summary)

    async def save_index_async(self, index: TranscriptIndex) -> None:
        self.save_index(index)

    async def save_history_projection_async(
        self,
        session_id: str,
        projection: SessionHistoryProjection,
        *,
        expected_version: int | None = None,
    ) -> SessionHistoryProjection:
        return self.save_history_projection(
            session_id,
            projection,
            expected_version=expected_version,
        )

    def create_session(
        self,
        session_id: str,
        *,
        owner_ref: str,
        tenant_id: str,
        created_at: str | None = None,
        creation_key: str | None = None,
    ) -> None:
        if session_id in self._entries:
            raise ValueError(f"session {session_id!r} already has a transcript")
        self._entries[session_id] = []
        self._by_id[session_id] = {}
        self._owners[session_id] = (owner_ref, tenant_id)
        self._created_at[session_id] = created_at
        self._last_activity_at[session_id] = created_at
        self._creation_keys[session_id] = creation_key
        summary = TranscriptSessionSummary(session_id, owner_ref, created_at)
        sessions = self._sessions_by_owner.setdefault((owner_ref, tenant_id), [])
        sessions.append(summary)
        sessions.sort(
            key=lambda item: (item.created_at is not None, item.created_at or "", item.session_id),
            reverse=True,
        )

    def owner(self, session_id: str) -> tuple[str, str] | None:
        return self._owners.get(session_id)

    def last_activity_at(self, session_id: str) -> str | None:
        """Return the latest committed activity for rolling retention policy."""

        return self._last_activity_at.get(session_id)

    def last_activities(self, session_ids: tuple[str, ...]) -> dict[str, str | None]:
        return {
            session_id: self._last_activity_at.get(session_id)
            for session_id in dict.fromkeys(session_ids)
        }

    def session_ids(self) -> tuple[str, ...]:
        return tuple(self._owners)

    def list_sessions(
        self, *, owner_ref: str, tenant_id: str
    ) -> tuple[TranscriptSessionSummary, ...]:
        sessions = self._sessions_by_owner.get((owner_ref, tenant_id), ())
        return tuple(
            replace(summary, fallback_title=self._fallback_title(summary.session_id))
            for summary in sessions
        )

    def _entry_is_invalidated(self, session_id: str, entry: TranscriptEntry) -> bool:
        return (entry.entry_id, _transcript_source_version(entry)) in (
            self._invalidated_sources.get(session_id, ())
        )

    def _first_user_text(self, session_id: str) -> str | None:
        for entry in self._entries.get(session_id, ()):
            if entry.role is MessageRole.USER:
                return entry.content
        return None

    def _fallback_title(self, session_id: str) -> str | None:
        return fallback_session_title(self._first_user_text(session_id))

    def _title_job_eligible(self, session_id: str) -> bool:
        if session_id in self._titles:
            return False
        roles = {entry.role for entry in self._entries.get(session_id, ())}
        return MessageRole.USER in roles and MessageRole.ASSISTANT in roles

    def session_title(self, session_id: str) -> str | None:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        return self._titles.get(session_id)

    def set_generated_title(self, session_id: str, title: str) -> bool:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        if session_id in self._titles:
            return False
        self.set_session_title(session_id, title)
        return True

    def set_session_title(self, session_id: str, title: str) -> None:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        self._titles[session_id] = title
        owner_ref, tenant_id = self._owners[session_id]
        sessions = self._sessions_by_owner.get((owner_ref, tenant_id), [])
        self._sessions_by_owner[(owner_ref, tenant_id)] = [
            replace(summary, title=title) if summary.session_id == session_id else summary
            for summary in sessions
        ]

    def delete_session(self, session_id: str) -> None:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        invalidated_at = datetime.now(UTC).isoformat()
        for entry in self._entries.get(session_id, ()):
            self.invalidate_source(
                session_id,
                source_id=entry.entry_id,
                source_version=_transcript_source_version(entry),
                invalidated_at=invalidated_at,
            )
        owner_ref, tenant_id = self._owners.pop(session_id)
        self._entries.pop(session_id, None)
        self._by_id.pop(session_id, None)
        self._invalidated_sources.pop(session_id, None)
        self._created_at.pop(session_id, None)
        self._last_activity_at.pop(session_id, None)
        self._creation_keys.pop(session_id, None)
        self._titles.pop(session_id, None)
        self.title_jobs.drop(session_id)
        self._summaries.pop(session_id, None)
        self._indexes.pop(session_id, None)
        self._history_projections.pop(session_id, None)
        sessions = self._sessions_by_owner.get((owner_ref, tenant_id), [])
        self._sessions_by_owner[(owner_ref, tenant_id)] = [
            summary for summary in sessions if summary.session_id != session_id
        ]
        for owner_entry_key, owned_entries in list(self._entries_by_owner_and_id.items()):
            if owned_entries.pop(session_id, None) is not None and not owned_entries:
                del self._entries_by_owner_and_id[owner_entry_key]
        removed = [
            event
            for event in self._outbox
            if event.session_id == session_id
            and event.event_type == "conversation.message_committed"
        ]
        for event in removed:
            self._outbox_by_id.pop(event.event_id, None)
        self._outbox = [
            event
            for event in self._outbox
            if not (
                event.session_id == session_id
                and event.event_type == "conversation.message_committed"
            )
        ]

    def search_messages(
        self,
        *,
        owner_ref: str,
        tenant_id: str,
        keywords: tuple[str, ...],
        limit: int,
        max_sessions: int,
        max_entries_per_session: int,
    ) -> TranscriptSearchPage:
        _validate_transcript_search(keywords, limit, max_sessions, max_entries_per_session)
        sessions = self._sessions_by_owner.get((owner_ref, tenant_id), ())[: max_sessions + 1]
        truncated = len(sessions) > max_sessions
        results: list[tuple[str, TranscriptEntry]] = []
        terms = tuple(term.casefold() for term in keywords)
        for session in sessions[:max_sessions]:
            all_entries = self._entries[session.session_id]
            entries = all_entries[-(max_entries_per_session + 1) :]
            if len(entries) > max_entries_per_session:
                truncated = True
                entries = entries[-max_entries_per_session:]
            for entry in reversed(entries):
                if self._entry_is_invalidated(session.session_id, entry):
                    continue
                if all(term in entry.content.casefold() for term in terms):
                    if len(results) >= limit:
                        return TranscriptSearchPage(tuple(results), True)
                    results.append((session.session_id, entry))
        return TranscriptSearchPage(tuple(results), truncated)

    def get_owned_entry(
        self, *, owner_ref: str, tenant_id: str, session_id: str, entry_id: str
    ) -> TranscriptEntry | None:
        if self.owner(session_id) != (owner_ref, tenant_id):
            return None
        entry = self._by_id.get(session_id, {}).get(entry_id)
        if entry is None or self._entry_is_invalidated(session_id, entry):
            return None
        return entry

    def find_owned_entry(
        self, *, owner_ref: str, tenant_id: str, entry_id: str
    ) -> tuple[str, TranscriptEntry] | None:
        matches = self._entries_by_owner_and_id.get((owner_ref, tenant_id, entry_id), {})
        if len(matches) != 1:
            return None
        session_id, entry = next(iter(matches.items()))
        if self._entry_is_invalidated(session_id, entry):
            return None
        return session_id, entry

    def session_for_creation_key(
        self, *, owner_ref: str, tenant_id: str, creation_key: str
    ) -> SessionRef | None:
        for session_id, owner in self._owners.items():
            if owner == (owner_ref, tenant_id) and self._creation_keys[session_id] == creation_key:
                created_at = self._created_at[session_id]
                if created_at is None:
                    return None
                return SessionRef(
                    session_id=session_id,
                    owner_ref=owner_ref,
                    created_at=created_at,
                )
        return None

    def append(self, session_id: str, entry: TranscriptEntry) -> None:
        if session_id not in self._entries:
            raise KeyError(f"unknown session {session_id!r}")
        existing = self._by_id[session_id].get(entry.entry_id)
        if existing is not None:
            if existing != replace(entry, position=existing.position):
                raise TranscriptConflict(
                    f"transcript entry {entry.entry_id!r} has different content"
                )
            return
        self._by_id[session_id][entry.entry_id] = entry
        if entry.position == 0:
            entry = replace(entry, position=len(self._entries[session_id]) + 1)
            self._by_id[session_id][entry.entry_id] = entry
        self._entries[session_id].append(entry)
        owner_ref, tenant_id = self._owners[session_id]
        owner_entry_key = (owner_ref, tenant_id, entry.entry_id)
        self._entries_by_owner_and_id.setdefault(owner_entry_key, {})[session_id] = entry

    def append_committed(
        self,
        session_id: str,
        entry: TranscriptEntry,
        *,
        committed_at: str,
        ensure_title_job: bool = False,
        expected_previous_run_id: str | None = None,
    ) -> TranscriptOutboxEvent:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        entry = self._resolve_attempt(session_id, entry, expected_previous_run_id)
        self.append(session_id, entry)
        self._last_activity_at[session_id] = committed_at
        owner_ref, tenant_id = self._owners[session_id]
        if ensure_title_job:
            self.title_jobs.ensure(session_id, at=committed_at)
        source_kind = _source_kind(entry)
        source_version = _transcript_source_version(entry)
        event_id = _source_event_id(
            "conversation.message_committed", session_id, entry.entry_id, source_version
        )
        existing = self._outbox_by_id.get(event_id)
        if existing is not None:
            return existing
        subject_key = (tenant_id, owner_ref)
        subject_sequence = self._subject_sequences.get(subject_key, 0) + 1
        self._outbox_sequence += 1
        event = TranscriptOutboxEvent(
            sequence=self._outbox_sequence,
            subject_sequence=subject_sequence,
            event_id=event_id,
            event_type="conversation.message_committed",
            session_id=session_id,
            tenant_id=tenant_id,
            subject_ref=owner_ref,
            source_kind=source_kind,
            source_id=entry.entry_id,
            source_version=source_version,
            committed_at=committed_at,
        )
        self._outbox.append(event)
        self._outbox_by_id[event_id] = event
        self._subject_sequences[subject_key] = subject_sequence
        return event

    def _resolve_attempt(
        self,
        session_id: str,
        entry: TranscriptEntry,
        expected_previous_run_id: str | None,
    ) -> TranscriptEntry:
        if expected_previous_run_id is None:
            return entry
        if entry.role is not MessageRole.USER:
            raise ContractValidationError("a retry attempt entry must be a user entry")
        if entry.turn_id is None:
            raise ContractValidationError("a retry attempt entry must name its turn")
        if entry.retry_of_run_id != expected_previous_run_id:
            raise ContractValidationError("a retry attempt entry must record its retry target")
        existing = self._by_id.get(session_id, {}).get(entry.entry_id)
        if existing is not None:
            if (
                existing.role is not entry.role
                or existing.content != entry.content
                or existing.resolved_turn_id != entry.turn_id
                or existing.references != entry.references
            ):
                raise TranscriptConflict(
                    f"transcript entry {entry.entry_id!r} has different content"
                )
            return existing
        latest = self.latest_attempt(session_id, entry.turn_id)
        if latest is None:
            raise RetryAttemptConflict(
                f"retry target {expected_previous_run_id!r} has no recorded attempt"
            )
        if latest.run_id != expected_previous_run_id:
            raise RetryAttemptConflict("retry target is not the latest attempt of its turn")
        if entry.run_id == expected_previous_run_id:
            raise RetryAttemptConflict("a retry attempt must use a new run id")
        return replace(entry, attempt_no=latest.attempt_no + 1)

    def attempt_for_run(self, session_id: str, run_id: str) -> TranscriptAttempt | None:
        entry = self._by_id.get(session_id, {}).get(f"{run_id}:user")
        if entry is None or entry.role is not MessageRole.USER:
            return None
        return _attempt_from_entry(entry)

    def latest_attempt(self, session_id: str, turn_id: str) -> TranscriptAttempt | None:
        candidates = [
            entry
            for entry in self._entries.get(session_id, ())
            if entry.role is MessageRole.USER
            and entry.resolved_turn_id == turn_id
            and entry.entry_id == f"{entry.run_id}:user"
        ]
        if not candidates:
            return None
        return _attempt_from_entry(max(candidates, key=lambda entry: entry.attempt_no))

    def invalidate_source(
        self,
        session_id: str,
        *,
        source_id: str,
        source_version: str,
        invalidated_at: str,
    ) -> TranscriptOutboxEvent:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        entry = self._by_id[session_id].get(source_id)
        if entry is None:
            raise KeyError(f"unknown transcript source {source_id!r}")
        if _transcript_source_version(entry) != source_version:
            raise TranscriptConflict("transcript source version does not match")
        owner_ref, tenant_id = self._owners[session_id]
        event_id = _source_event_id("source.invalidated", session_id, source_id, source_version)
        self._invalidated_sources.setdefault(session_id, set()).add((source_id, source_version))
        existing = self._outbox_by_id.get(event_id)
        if existing is not None:
            return existing
        subject_key = (tenant_id, owner_ref)
        subject_sequence = self._subject_sequences.get(subject_key, 0) + 1
        self._outbox_sequence += 1
        event = TranscriptOutboxEvent(
            sequence=self._outbox_sequence,
            subject_sequence=subject_sequence,
            event_id=event_id,
            event_type="source.invalidated",
            session_id=session_id,
            tenant_id=tenant_id,
            subject_ref=owner_ref,
            source_kind=_source_kind(entry),
            source_id=source_id,
            source_version=source_version,
            committed_at=invalidated_at,
        )
        self._outbox.append(event)
        self._outbox_by_id[event_id] = event
        self._subject_sequences[subject_key] = subject_sequence
        return event

    def list_outbox_events(
        self,
        *,
        after_sequence: int,
        limit: int,
        tenant_id: str | None = None,
        subject_ref: str | None = None,
    ) -> tuple[TranscriptOutboxEvent, ...]:
        if (tenant_id is None) != (subject_ref is None):
            raise ValueError("tenant_id and subject_ref must be supplied together")
        events = self._outbox
        if tenant_id is not None and subject_ref is not None:
            events = [
                event
                for event in events
                if event.tenant_id == tenant_id and event.subject_ref == subject_ref
            ]
        return tuple(event for event in events if event.sequence > after_sequence)[:limit]

    def outbox_position(self, *, tenant_id: str, subject_ref: str) -> TranscriptOutboxPosition:
        event = next(
            (
                item
                for item in reversed(self._outbox)
                if item.tenant_id == tenant_id and item.subject_ref == subject_ref
            ),
            None,
        )
        return TranscriptOutboxPosition(
            sequence=event.sequence if event is not None else 0,
            subject_sequence=event.subject_sequence if event is not None else 0,
            event_id=event.event_id if event is not None else None,
        )

    def snapshot(self, session_id: str) -> tuple[TranscriptEntry, ...]:
        try:
            entries = self._entries[session_id]
        except KeyError as error:
            raise KeyError(f"unknown session {session_id!r}") from error
        # A revoked source is trimmed from the raw snapshot so no projection,
        # history revalidation or summary can reintroduce the forgotten range.
        return tuple(
            entry for entry in entries if not self._entry_is_invalidated(session_id, entry)
        )

    def snapshot_page(
        self, session_id: str, *, offset: int = 0, limit: int = 20
    ) -> tuple[tuple[TranscriptEntry, ...], bool]:
        if offset < 0 or limit < 1:
            raise ValueError("offset must be non-negative and limit must be positive")
        visible = [
            entry
            for entry in self.snapshot(session_id)
            if entry.role.value in {"user", "assistant"}
        ]
        page = tuple(visible[offset : offset + limit])
        return page, offset + limit < len(visible)

    def user_run_ids(self, session_id: str, run_ids: tuple[str, ...]) -> frozenset[str]:
        wanted = set(run_ids)
        if not wanted:
            return frozenset()
        return frozenset(
            entry.run_id
            for entry in self.snapshot(session_id)
            if entry.role is MessageRole.USER and entry.run_id in wanted
        )

    def assistant_run_ids(self, session_id: str) -> frozenset[str]:
        return frozenset(
            entry.run_id
            for entry in self.snapshot(session_id)
            if entry.entry_id == f"{entry.run_id}:assistant"
        )

    def entries_for_run(self, session_id: str, run_id: str) -> tuple[TranscriptEntry, ...]:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        return tuple(entry for entry in self._entries.get(session_id, ()) if entry.run_id == run_id)

    def read_state(self, session_id: str, *, tenant_id: str, principal_id: str) -> SessionReadState:
        owner_ref, owner_tenant = self._owners.get(session_id, (None, None))
        if owner_ref != principal_id or owner_tenant != tenant_id:
            raise KeyError(f"unknown session {session_id!r}")
        entries = self._entries.get(session_id, ())
        max_position = max((entry.position for entry in entries), default=0)
        read_position, updated_at = self._read_state.get(session_id, (0, None))
        unread = [
            entry
            for entry in entries
            if entry.role is MessageRole.ASSISTANT and entry.position > read_position
        ]
        newest = max(unread, key=lambda entry: entry.position) if unread else None
        return SessionReadState(
            session_id=session_id,
            read_position=read_position,
            max_position=max_position,
            unread_count=len(unread),
            unread_run_id=newest.run_id if newest is not None else None,
            updated_at=updated_at,
        )

    def read_states(
        self, session_ids: tuple[str, ...], *, tenant_id: str, principal_id: str
    ) -> dict[str, SessionReadState]:
        return {
            session_id: self.read_state(session_id, tenant_id=tenant_id, principal_id=principal_id)
            for session_id in dict.fromkeys(session_ids)
        }

    def mark_read(
        self,
        session_id: str,
        *,
        tenant_id: str,
        principal_id: str,
        position: int,
        updated_at: str,
    ) -> SessionReadState:
        require_int(position, "position", minimum=0)
        current = self.read_state(session_id, tenant_id=tenant_id, principal_id=principal_id)
        # The watermark only advances, and only up to content that exists.
        new_position = max(current.read_position, min(position, current.max_position))
        self._read_state[session_id] = (new_position, updated_at)
        return self.read_state(session_id, tenant_id=tenant_id, principal_id=principal_id)

    async def mark_read_async(
        self,
        session_id: str,
        *,
        tenant_id: str,
        principal_id: str,
        position: int,
        updated_at: str,
    ) -> SessionReadState:
        return self.mark_read(
            session_id,
            tenant_id=tenant_id,
            principal_id=principal_id,
            position=position,
            updated_at=updated_at,
        )

    def load_summary(self, session_id: str) -> TranscriptSummary | None:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        return self._summaries.get(session_id)

    def save_summary(self, summary: TranscriptSummary) -> None:
        if summary.session_id not in self._owners:
            raise KeyError(f"unknown session {summary.session_id!r}")
        current = self._summaries.get(summary.session_id)
        if current is not None and summary.version <= current.version:
            if summary == current:
                return
            raise TranscriptConflict("summary version must increase")
        self._summaries[summary.session_id] = summary

    def load_index(self, session_id: str) -> TranscriptIndex | None:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        return self._indexes.get(session_id)

    def save_index(self, index: TranscriptIndex) -> None:
        if index.session_id not in self._owners:
            raise KeyError(f"unknown session {index.session_id!r}")
        current = self._indexes.get(index.session_id)
        if current is not None and index.version < current.version:
            raise TranscriptConflict("index version cannot move backwards")
        self._indexes[index.session_id] = index

    def load_history_projection(self, session_id: str) -> SessionHistoryProjection | None:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        projection = self._history_projections.get(session_id)
        if projection is not None and projection.journal_compact:
            raise ContractValidationError(
                "journal-compact history projection cannot be stored in a Transcript"
            )
        return projection

    def save_history_projection(
        self,
        session_id: str,
        projection: SessionHistoryProjection,
        *,
        expected_version: int | None = None,
    ) -> SessionHistoryProjection:
        if session_id not in self._owners:
            raise KeyError(f"unknown session {session_id!r}")
        if not isinstance(projection, SessionHistoryProjection):
            raise ContractValidationError("projection must be a SessionHistoryProjection")
        if projection.journal_compact:
            raise ContractValidationError(
                "journal-compact history projection cannot be stored in a Transcript"
            )
        current = self._history_projections.get(session_id)
        current_version = 0 if current is None else current.projection_version
        if expected_version is not None and expected_version != current_version:
            raise TranscriptConflict("history projection was superseded by a newer write")
        if current is not None:
            if projection == current:
                return current
            if projection.projection_version <= current.projection_version:
                raise TranscriptConflict("history projection version must increase")
        # Late writes must never replace a newer published projection. The
        # expected-version guard above is the publish boundary; the Session owner
        # only persists derivations of already committed transcript facts.
        self._history_projections[session_id] = projection
        return projection


__all__ = [
    "InMemoryTranscript",
    "RetryAttemptConflict",
    "SessionReadState",
    "TranscriptAttempt",
    "TranscriptConflict",
    "TranscriptEntry",
    "TranscriptIndex",
    "TranscriptIndexTerm",
    "TranscriptOutboxEvent",
    "TranscriptOutboxPosition",
    "TranscriptReferenceDisplay",
    "TranscriptStore",
    "TranscriptSummary",
]


def _attempt_from_entry(entry: TranscriptEntry) -> TranscriptAttempt:
    return TranscriptAttempt(
        run_id=entry.run_id,
        turn_id=entry.resolved_turn_id,
        attempt_no=entry.attempt_no,
        content=entry.content,
        retry_of_run_id=entry.retry_of_run_id,
        references=entry.references,
    )


def _source_kind(entry: TranscriptEntry) -> str:
    return (
        "conversation.user_message"
        if entry.role is MessageRole.USER
        else "conversation.assistant_message"
    )


def _require_entry_content(content: object, references: tuple[ReferenceItem, ...]) -> None:
    """正文必须是非空白字符串；仅当带引用时允许空字符串。"""

    if not isinstance(content, str):
        raise ContractValidationError("content must be a string")
    if content.strip():
        require_non_empty_str(content, "content")
    elif references:
        if content:
            raise ContractValidationError("content must not be whitespace-only")
    else:
        require_non_empty_str(content, "content")


def _normalize_reference_display(
    value: object, references: tuple[ReferenceItem, ...]
) -> tuple[TranscriptReferenceDisplay, ...]:
    if value is None:
        return ()
    items = value if isinstance(value, tuple) else require_sequence(value, "display")
    reference_ids = {item.id for item in references}
    display: list[TranscriptReferenceDisplay] = []
    seen: set[str] = set()
    for item in items:
        if not isinstance(item, TranscriptReferenceDisplay):
            raise ContractValidationError("display must contain TranscriptReferenceDisplay values")
        if item.reference_id not in reference_ids:
            raise ContractValidationError("display reference_id must exist in references")
        if item.reference_id in seen:
            raise ContractValidationError("display reference_id must be unique")
        seen.add(item.reference_id)
        display.append(item)
    return tuple(display)


def _reference_version_payload(references: tuple[ReferenceItem, ...]) -> str:
    """引用规范 JSON：与准入请求指纹使用同一 canonical JSON 编码。"""

    return canonical_json_bytes(reference_items_to_dict(references)).decode("utf-8")


def _transcript_source_version(entry: TranscriptEntry) -> str:
    # 空 references 的旧行必须保持逐字节相同的摘要；非空时把引用规范 JSON
    # 追加到同一 hash 输入，使引用内容/顺序变化都会改变 source_version。
    canonical = f"{entry.schema_version}\0{entry.role.value}\0{entry.content}"
    if entry.references:
        canonical = f"{canonical}\0{_reference_version_payload(entry.references)}"
    return f"sha256:{sha256(canonical.encode('utf-8')).hexdigest()}"


def _source_event_id(event_type: str, session_id: str, source_id: str, version: str) -> str:
    key = f"otakuneko:{event_type}:{session_id}:{source_id}:{version}"
    return str(uuid5(NAMESPACE_URL, key))
