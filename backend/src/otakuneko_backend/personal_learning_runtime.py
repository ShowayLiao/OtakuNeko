"""Application-side Incremental evidence consumption and task coordination."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import NAMESPACE_URL, uuid5

from harness_adapters.personal_task_query import PersonalTaskOutcomeBridge
from harness_core.contracts.execution import RunResult, RunStatus
from harness_core.contracts.task_query import TaskQueryReceipt
from harness_core.ports.journal import RunJournalPort
from harness_core.ports.task_query import TaskQueryQueuePort
from otakuneko_personal.account_snapshot_evidence import AccountSnapshotEvidenceClient
from otakuneko_personal.contracts import (
    Evidence,
    EvidenceVersionRef,
    PersonalTask,
    SourceRef,
    SourceVersionRef,
    TrustedPersonalContext,
)
from otakuneko_personal.coordinator import AnalysisTaskCoordinator
from otakuneko_personal.errors import EvidenceConflict, PersonalAccessDenied, SourceConflict
from otakuneko_personal.ingestion import (
    HISTORY_SCOPE,
    EvidenceIngestionService,
    PersonalHistoryClient,
    PersonalOutboxClient,
)
from otakuneko_personal.outcomes import RunOutcomeService
from otakuneko_personal.settings import WRITE_SCOPE, normalize_background_budget
from otakuneko_personal.tasks import (
    DEFAULT_ANALYSIS_BUDGET,
    AnalysisTaskPlanner,
    AnalysisTaskRequest,
)
from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

_TASK_NAMESPACE = NAMESPACE_URL
DREAMING_DUE_HOUR_UTC = 3
DREAMING_PROFILE_ID = "personal.dreaming"
DREAMING_PROFILE_VERSION = 1
# Scanning a batch keeps one dead candidate (for example a failed task whose
# retry budget is exhausted) from blocking every later pending evidence.
_PENDING_SCAN_LIMIT = 20
_Clock = Callable[[], datetime]


class PersonalIncrementalCoordinator:
    """Consume committed session events and submit restart-safe bounded tasks."""

    def __init__(
        self,
        *,
        learning: PersonalLearningRepository,
        ingestion: EvidenceIngestionService,
        outbox: PersonalOutboxClient,
        task_coordinator: AnalysisTaskCoordinator,
        task_planner: AnalysisTaskPlanner,
        outcome_bridge: PersonalTaskOutcomeBridge,
        history: PersonalHistoryClient | None = None,
        snapshot_client: AccountSnapshotEvidenceClient | None = None,
        clock: _Clock | None = None,
    ) -> None:
        self._learning = learning
        self._ingestion = ingestion
        self._outbox = outbox
        self._task_coordinator = task_coordinator
        self._task_planner = task_planner
        self._outcome_bridge = outcome_bridge
        self._history = history
        self._snapshot_client = snapshot_client
        self._clock = clock or (lambda: datetime.now(UTC))

    async def process_subject(self, context: TrustedPersonalContext) -> None:
        """Consume one owner's new events, reconcile runs, and admit one pending item."""
        self._ingestion.recover(context, self._outbox, limit=100)
        if self._history is not None and HISTORY_SCOPE in context.scopes:
            settings = self._learning.get_settings(context.tenant_id, context.subject_ref)
            self._ingestion.backfill(
                context,
                self._history,
                limit=50,
                anchor_settings_version=None if settings is None else settings.version,
            )
        if self._snapshot_client is not None and self._snapshot_client.scope in context.scopes:
            self._ingestion.ingest_account_snapshot(context, self._snapshot_client, limit=50)
        await self._reconcile_tasks(context)
        if WRITE_SCOPE not in context.scopes:
            return

        if "personal.learning.incremental" in context.scopes:
            await self._process_incremental(context)
        if "personal.learning.dreaming" in context.scopes:
            await self._process_dreaming(context)

    async def _process_incremental(self, context: TrustedPersonalContext) -> None:
        pending = self._learning.list_pending_analysis_evidence(
            context.tenant_id, context.subject_ref, limit=_PENDING_SCAN_LIMIT
        )
        for evidence, source in pending:
            task_id = str(
                uuid5(
                    _TASK_NAMESPACE,
                    "otakuneko:personal:incremental:v1:"
                    f"{context.tenant_id}:{context.subject_ref}:"
                    f"{evidence.evidence_id}:{evidence.version}",
                )
            )
            task = self._learning.get_task(context.tenant_id, context.subject_ref, task_id)
            if task is None:
                if self._background_slots_left(context) <= 0:
                    # The day's dispatch budget is spent. Planning a task now would
                    # only create an attempt that cannot reach admission before its
                    # one-hour deadline expires.
                    continue
                task = self._plan_incremental_task(context, evidence, source, task_id)
            elif task.status in {"failed", "skipped"}:
                if not self._retry_is_dispatchable(context, task):
                    continue
                task = self._task_coordinator.retry_unfinished(context, task_id)
                if task is None:
                    continue
            elif task.status not in {"queued", "waiting_run"}:
                continue
            if task.linked_query_id is not None:
                return
            try:
                await self._dispatch_or_skip(context, task)
            except PersonalAccessDenied:
                # The switches changed or the slot was consumed between planning
                # and dispatch; leave the task queued for a later scan.
                return
            return

    def _background_slots_left(self, context: TrustedPersonalContext) -> int:
        settings = self._learning.get_settings(context.tenant_id, context.subject_ref)
        if settings is None:
            return 0
        limit = normalize_background_budget(settings.background_budget)["max_runs_per_day"]
        used = self._learning.background_dispatch_count(
            context.tenant_id, context.subject_ref, self._utc_date()
        )
        return max(0, limit - used)

    def _retry_is_dispatchable(self, context: TrustedPersonalContext, task: PersonalTask) -> bool:
        # A failed task usually still holds the day's reservation, so retrying it
        # costs no fresh budget. A released reservation needs a free daily slot.
        if self._learning.has_background_dispatch_reservation(
            context.tenant_id, context.subject_ref, task.task_id
        ):
            return True
        return self._background_slots_left(context) > 0

    def _utc_date(self) -> str:
        return self._clock().astimezone(UTC).date().isoformat()

    def _plan_incremental_task(
        self,
        context: TrustedPersonalContext,
        evidence: Evidence,
        source: SourceRef,
        task_id: str,
    ) -> PersonalTask:
        external_source = source.owner_service != "session"
        required_scopes = {"personal.learning.incremental"}
        if external_source:
            required_scopes.add(source.access_scope)
        request = AnalysisTaskRequest(
            task_kind="incremental_analysis",
            trigger_source="event",
            source_scope=(SourceVersionRef(source.source_ref_id, source.source_version),),
            evidence_refs=(EvidenceVersionRef(evidence.evidence_id, evidence.version),),
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            budget=dict(DEFAULT_ANALYSIS_BUDGET),
            required_scopes=frozenset(required_scopes),
            learning_lane="incremental",
            requires_external_source=external_source,
            task_id=task_id,
            audit_ref=context.audit_ref,
        )
        try:
            return self._task_planner.plan(context, request)
        except Exception:
            # Parallel scanners may both observe the same candidate. Accept only
            # the exact deterministic task another scanner committed.
            task = self._learning.get_task(context.tenant_id, context.subject_ref, task_id)
            if (
                task is None
                or task.exact_evidence_refs != request.evidence_refs
                or task.source_scope != request.source_scope
                or task.authorization_ref != context.authorization_ref
                or task.authorization_version != context.authorization_version
            ):
                raise
            return task

    async def _dispatch_or_skip(self, context: TrustedPersonalContext, task: PersonalTask) -> None:
        try:
            await self._task_coordinator.dispatch(context, task.task_id)
        except (EvidenceConflict, SourceConflict):
            # The frozen evidence is gone: close the task instead of retrying forever
            # and release its reserved dispatch slot for the next candidate.
            if self._task_coordinator.skip_if_evidence_is_stale(context, task.task_id) is None:
                raise

    async def _process_dreaming(self, context: TrustedPersonalContext) -> None:
        now = self._clock().astimezone(UTC)
        if now.hour < DREAMING_DUE_HOUR_UTC:
            return
        settings = self._learning.get_settings(context.tenant_id, context.subject_ref)
        if settings is None or not settings.dreaming_enabled:
            return
        task_id = str(
            uuid5(
                _TASK_NAMESPACE,
                "otakuneko:personal:dreaming:v1:"
                f"{context.tenant_id}:{context.subject_ref}:{now.date().isoformat()}",
            )
        )
        task = self._learning.get_task(context.tenant_id, context.subject_ref, task_id)
        if task is not None:
            if task.status in {"queued", "waiting_run"} and task.linked_query_id is None:
                await self._dispatch_or_skip(context, task)
            return

        limits = normalize_background_budget(settings.background_budget)
        occupied: set[tuple[str, int]] = set()
        cursor: str | None = None
        while True:
            active_tasks, cursor = self._task_planner.list_tasks(context, limit=51, cursor=cursor)
            occupied.update(
                (ref.evidence_id, ref.version)
                for active in active_tasks
                if active.status in {"queued", "waiting_run"}
                for ref in active.exact_evidence_refs
            )
            if cursor is None:
                break
        candidates = self._learning.list_pending_analysis_evidence(
            context.tenant_id,
            context.subject_ref,
            limit=limits["max_evidence_items_per_run"],
        )
        selected = [
            (evidence, source)
            for evidence, source in candidates
            if (evidence.evidence_id, evidence.version) not in occupied
        ][: limits["max_evidence_items_per_run"]]
        if not selected:
            return
        source_refs = {
            source.source_ref_id: SourceVersionRef(source.source_ref_id, source.source_version)
            for _, source in selected
        }
        external_scopes = frozenset(
            source.access_scope for _, source in selected if source.owner_service != "session"
        )
        request = AnalysisTaskRequest(
            task_kind="dreaming_consolidation",
            trigger_source="schedule",
            source_scope=tuple(source_refs[key] for key in sorted(source_refs)),
            evidence_refs=tuple(
                EvidenceVersionRef(evidence.evidence_id, evidence.version)
                for evidence, _ in selected
            ),
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            budget={
                **DEFAULT_ANALYSIS_BUDGET,
                "max_evidence_items_per_run": limits["max_evidence_items_per_run"],
            },
            required_scopes=frozenset({"personal.learning.dreaming"}) | external_scopes,
            learning_lane="dreaming",
            requires_external_source=bool(external_scopes),
            workflow_profile_ref=DREAMING_PROFILE_ID,
            workflow_profile_version=DREAMING_PROFILE_VERSION,
            task_id=task_id,
            audit_ref=context.audit_ref,
        )
        try:
            task = self._task_planner.plan(context, request)
        except Exception:
            # A concurrent scanner may have committed the stable daily task first.
            task = self._learning.get_task(context.tenant_id, context.subject_ref, task_id)
            if (
                task is None
                or task.exact_evidence_refs != request.evidence_refs
                or task.source_scope != request.source_scope
                or task.authorization_ref != context.authorization_ref
                or task.authorization_version != context.authorization_version
            ):
                raise
        if task.status in {"queued", "waiting_run"} and task.linked_query_id is None:
            await self._dispatch_or_skip(context, task)

    async def _reconcile_tasks(self, context: TrustedPersonalContext) -> None:
        tasks, _ = self._task_planner.list_tasks(context, limit=51, status="waiting_run")
        for task in tasks:
            if task.trigger_source != "user" and task.linked_query_id is not None:
                await self._outcome_bridge.reconcile_terminal(context, task.task_id)
        # A queued task can lose its evidence before dispatch (for example when a
        # Session is deleted between planning and this scan); close those instead of
        # leaving them queued forever.
        queued, _ = self._task_planner.list_tasks(context, limit=51, status="queued")
        for task in queued:
            if task.trigger_source != "user" and task.linked_query_id is None:
                self._task_coordinator.skip_if_evidence_is_stale(context, task.task_id)


def task_run_outcome_bridge(
    *,
    queue: TaskQueryQueuePort,
    journal: RunJournalPort,
    outcomes: RunOutcomeService,
    learning: PersonalLearningRepository,
) -> PersonalTaskOutcomeBridge:
    """Build an idempotent bridge using the durable Task Query receipt as evidence."""

    def receipt_refs(
        task: PersonalTask,
        receipt: TaskQueryReceipt,
        run_result: RunResult | None,
    ) -> tuple[str, ...]:
        if run_result is None or run_result.status is not RunStatus.SUCCEEDED:
            return ()
        return (f"task-query-receipt:{receipt.query_id}",)

    def analyzed_evidence(
        task: PersonalTask,
        receipt: TaskQueryReceipt,
        run_result: RunResult | None,
    ) -> tuple[EvidenceVersionRef, ...]:
        if run_result is None or run_result.status is not RunStatus.SUCCEEDED:
            return ()
        return task.exact_evidence_refs

    return PersonalTaskOutcomeBridge(
        queue=queue,
        journal=journal,
        outcomes=outcomes,
        learning=learning,
        receipts=receipt_refs,
        analyzed_evidence=analyzed_evidence,
    )


__all__ = ["PersonalIncrementalCoordinator", "task_run_outcome_bridge"]
