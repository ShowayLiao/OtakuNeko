from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from uuid import uuid4

from otakuneko_infrastructure.database import PostgresDatabase, SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    EvidenceVersionRef,
    PersonalTask,
    SourceRef,
    SourceVersionRef,
    TrustedPersonalContext,
)
from otakuneko_personal.coordinator import (
    AnalysisTaskCoordinator,
    AnalysisTaskDispatch,
    TaskQuerySubmission,
    TaskSubmissionUnknown,
)
from otakuneko_personal.outcomes import RunOutcomeService
from otakuneko_personal.settings import LearningSettingsService
from otakuneko_personal.tasks import AnalysisTaskPlanner, AnalysisTaskRequest
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "personal_memory_p1_v1.json"

DEFAULT_SCOPES = frozenset(
    {"personal.learning.read", "personal.learning.write", "personal.task.read"}
)


def fixture() -> dict[str, Any]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))  # type: ignore[no-any-return]


def context(
    *,
    scopes: frozenset[str] = DEFAULT_SCOPES,
    delegation_ref: str | None = None,
    actor_ref: str | None = None,
) -> TrustedPersonalContext:
    base = fixture()["context"]
    return TrustedPersonalContext(
        actor_ref=actor_ref or str(base["actor_ref"]),
        tenant_id=str(base["tenant_id"]),
        subject_ref=str(base["subject_ref"]),
        authorization_ref=str(base["authorization_ref"]),
        authorization_version=int(base["authorization_version"]),
        scopes=frozenset(scopes),
        audit_ref=str(base["audit_ref"]),
        received_at=str(base["received_at"]),
        delegation_ref=delegation_ref,
    )


def seed(database: SqliteDatabase | PostgresDatabase) -> tuple[SourceRef, tuple[Evidence, ...]]:
    repository = PersonalRepository(database)
    repository.migrate()
    source = SourceRef(**fixture()["source"])
    repository.add_source(source)
    evidence = _evidence(source)
    extra = _evidence(source, ordinal=2)
    repository.add_evidence(evidence)
    repository.add_evidence(extra)
    return source, (evidence, extra)


def _evidence(source: SourceRef, *, ordinal: int = 1) -> Evidence:
    value = dict(fixture()["evidence"])
    value["evidence_id"] = f"50000000-0000-4000-8000-{ordinal:012d}"
    value["source_span_ref"] = f"entry-{ordinal:03d}"
    value["source_ref_id"] = source.source_ref_id
    return Evidence(**value)


def learning(
    database: SqliteDatabase | PostgresDatabase,
) -> tuple[
    PersonalLearningRepository,
    LearningSettingsService,
    AnalysisTaskPlanner,
    RunOutcomeService,
]:
    repository = PersonalLearningRepository(database)
    settings = LearningSettingsService(repository)
    planner = AnalysisTaskPlanner(repository, settings)
    outcomes = RunOutcomeService(repository)
    return repository, settings, planner, outcomes


def evidence_refs(*evidence: Evidence) -> tuple[EvidenceVersionRef, ...]:
    return tuple(EvidenceVersionRef(item.evidence_id, item.version) for item in evidence)


def make_task(
    planner: AnalysisTaskPlanner,
    trusted: TrustedPersonalContext,
    source: SourceRef,
    evidence: tuple[Evidence, ...],
    *,
    trigger_source: str = "user",
    lane: str = "incremental",
    required_scopes: frozenset[str] = frozenset(),
    requires_historical_lookback: bool = False,
    requires_external_source: bool = False,
) -> PersonalTask:
    request = AnalysisTaskRequest(
        task_kind="analysis",
        trigger_source=trigger_source,  # type: ignore[arg-type]
        source_scope=(SourceVersionRef(source.source_ref_id, source.source_version),),
        evidence_refs=evidence_refs(*evidence),
        authorization_ref=trusted.authorization_ref,
        authorization_version=trusted.authorization_version,
        budget={"max_evidence_items_per_run": 20},
        required_scopes=required_scopes,
        learning_lane=lane,  # type: ignore[arg-type]
        requires_historical_lookback=requires_historical_lookback,
        requires_external_source=requires_external_source,
    )
    return planner.plan(trusted, request)


class FakeSubmitter:
    def __init__(self, *, unknown_first: bool = False) -> None:
        self.unknown_first = unknown_first
        self.submissions: list[AnalysisTaskDispatch] = []
        self.query_ids: list[str] = []

    async def submit(
        self, trusted: TrustedPersonalContext, dispatch: AnalysisTaskDispatch
    ) -> TaskQuerySubmission:
        self.submissions.append(dispatch)
        if self.unknown_first and len(self.submissions) == 1:
            raise TaskSubmissionUnknown("submission outcome is unknown")
        query_id = str(uuid4())
        self.query_ids.append(query_id)
        return TaskQuerySubmission(query_id=query_id, status="accepted")


def coordinator(
    repository: PersonalLearningRepository, submitter: FakeSubmitter
) -> AnalysisTaskCoordinator:
    return AnalysisTaskCoordinator(repository, submitter)
