"""Freeze authorized, committed Session history without modifying the transcript."""

from collections.abc import Mapping
from dataclasses import dataclass, field, replace

from harness_application.sessions.transcript import TranscriptEntry, TranscriptStore
from harness_core.contracts.context import ContextMessage, MessageRole
from harness_core.contracts.execution import TERMINAL_RUN_STATUSES
from harness_core.contracts.reasoning import ProviderContinuation
from harness_core.contracts.session import CommandActor
from harness_core.ports.admission import RunAdmissionPort
from harness_core.ports.journal import RunJournalPort


class HistoryReferenceUnavailable(RuntimeError):
    """A frozen Transcript reference is missing or no longer committed."""


@dataclass(frozen=True, slots=True)
class SessionHistorySnapshot:
    version: int
    refs: tuple[str, ...]
    messages: tuple[ContextMessage, ...]
    continuations: Mapping[str, ProviderContinuation] = field(default_factory=dict)


class SessionHistoryReader:
    def __init__(
        self, transcript: TranscriptStore, journal: RunJournalPort, admission: RunAdmissionPort
    ) -> None:
        self._transcript = transcript
        self._journal = journal
        self._admission = admission

    async def read(
        self,
        actor: CommandActor,
        *,
        exclude_run_id: str,
        exclude_turn_id: str | None = None,
    ) -> tuple[ContextMessage, ...]:
        return (
            await self.snapshot(
                actor,
                exclude_run_id=exclude_run_id,
                exclude_turn_id=exclude_turn_id,
            )
        ).messages

    async def snapshot(
        self,
        actor: CommandActor,
        *,
        exclude_run_id: str,
        exclude_turn_id: str | None = None,
    ) -> SessionHistorySnapshot:
        session_id = actor.require_session_id()
        self._require_owner(actor, session_id)
        committed = await self._committed_runs(actor, exclude_run_id=exclude_run_id)
        entries = self._transcript.snapshot(session_id)
        selected = self._logical_turns(
            tuple(entry for entry in entries if entry.run_id in committed),
            exclude_turn_id=exclude_turn_id,
        )
        return await self._snapshot(selected, version=len(entries))

    @staticmethod
    def _logical_turns(
        entries: tuple[TranscriptEntry, ...],
        *,
        exclude_turn_id: str | None,
    ) -> tuple[TranscriptEntry, ...]:
        """Keep every logical turn once, represented by its latest attempt.

        Entries arrive in transcript position order, so a turn's place in the
        conversation is its first appearance; a retry appends a new attempt but
        never moves the turn or replays an older attempt into the model context.
        """

        turns: dict[str, list[TranscriptEntry]] = {}
        for entry in entries:
            turns.setdefault(entry.resolved_turn_id, []).append(entry)
        selected: list[TranscriptEntry] = []
        for turn_id, turn_entries in turns.items():
            if turn_id == exclude_turn_id:
                continue
            latest_attempt = max(entry.attempt_no for entry in turn_entries)
            selected.extend(entry for entry in turn_entries if entry.attempt_no == latest_attempt)
        return tuple(selected)

    async def read_refs(
        self, actor: CommandActor, refs: tuple[str, ...]
    ) -> tuple[ContextMessage, ...]:
        return (await self.snapshot_refs(actor, refs)).messages

    async def snapshot_refs(
        self, actor: CommandActor, refs: tuple[str, ...]
    ) -> SessionHistorySnapshot:
        session_id = actor.require_session_id()
        self._require_owner(actor, session_id)
        committed = await self._committed_runs(actor)
        by_id = {entry.entry_id: entry for entry in self._transcript.snapshot(session_id)}
        try:
            entries = tuple(by_id[ref] for ref in refs)
        except KeyError as error:
            raise HistoryReferenceUnavailable("a frozen history entry is missing") from error
        if any(entry.run_id not in committed for entry in entries):
            raise HistoryReferenceUnavailable("a frozen history entry is not committed")
        return await self._snapshot(entries, version=len(by_id))

    async def verify_refs(
        self,
        actor: CommandActor,
        refs: tuple[str, ...],
        expected: tuple[ContextMessage, ...],
    ) -> None:
        """Re-read only frozen references and reject changed content before model use."""

        current = (await self.snapshot_refs(actor, refs)).messages
        if current != expected:
            raise HistoryReferenceUnavailable("a frozen history entry changed")

    def _require_owner(self, actor: CommandActor, session_id: str) -> None:
        if self._transcript.owner(session_id) != (actor.owner_ref, actor.tenant_id):
            raise PermissionError("history is outside the actor's scope")

    async def _committed_runs(
        self, actor: CommandActor, *, exclude_run_id: str | None = None
    ) -> set[str]:
        committed: set[str] = set()
        for run_id in await self._admission.list_run_ids(actor):
            if run_id == exclude_run_id:
                continue
            state = await self._journal.load_run(run_id)
            if state is not None and state.status in TERMINAL_RUN_STATUSES:
                committed.add(run_id)
        return committed

    async def _snapshot(
        self, entries: tuple[TranscriptEntry, ...], *, version: int
    ) -> SessionHistorySnapshot:
        return SessionHistorySnapshot(
            version=version,
            refs=tuple(entry.entry_id for entry in entries),
            messages=tuple(self._history_message(entry) for entry in entries),
            continuations=await self._continuations(entries),
        )

    async def _continuations(
        self, entries: tuple[TranscriptEntry, ...]
    ) -> dict[str, ProviderContinuation]:
        resolved: dict[str, ProviderContinuation] = {}
        by_run: dict[str, ProviderContinuation | None] = {}
        for entry in entries:
            if entry.role is not MessageRole.ASSISTANT:
                continue
            if entry.run_id not in by_run:
                record = await self._journal.load_latest_provider_continuation(entry.run_id)
                by_run[entry.run_id] = None if record is None else record.continuation
            continuation = by_run[entry.run_id]
            if continuation is None:
                continue
            # Runtime bindings are keyed by the history message ref and require the
            # continuation ref to match that key, so the persisted provider ref is
            # rebound to the deterministic transcript entry ref.
            resolved[entry.entry_id] = replace(
                continuation,
                ref=entry.entry_id,
                payload_digest=None,
            )
        return resolved

    @staticmethod
    def _history_message(entry: TranscriptEntry) -> ContextMessage:
        message = entry.as_context_message()
        if entry.role is not MessageRole.ASSISTANT:
            return message
        return replace(message, continuation_ref=entry.entry_id)
