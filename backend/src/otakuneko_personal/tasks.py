from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from otakuneko_personal.contracts import (
    EvidenceVersionRef,
    PersonalTask,
    SourceVersionRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import (
    EvidenceConflict,
    InvalidPersonalPayload,
    PersonalAccessDenied,
    SourceConflict,
)
from otakuneko_personal.learning_contracts import (
    LEARNING_SETTINGS_SCHEMA_VERSION,
    LearningSettings,
)
from otakuneko_personal.settings import (
    DEFAULT_BACKGROUND_BUDGET,
    READ_SCOPE,
    WRITE_SCOPE,
    default_settings,
    normalize_background_budget,
    require_scope,
    utc_now,
)

if TYPE_CHECKING:
    from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

TASK_READ_SCOPE = "personal.task.read"
TERMINAL_TASK_STATUSES = frozenset({"succeeded", "failed", "cancelled", "skipped"})
DEFAULT_TASK_LIMIT = 20
MAX_TASK_LIMIT = 51
MAX_TASK_ATTEMPTS = 5


@dataclass(frozen=True, slots=True)
class AnalysisTaskRequest:
    task_kind: str
    trigger_source: Literal["user", "event", "schedule"]
    source_scope: tuple[SourceVersionRef, ...]
    evidence_refs: tuple[EvidenceVersionRef, ...]
    authorization_ref: str
    authorization_version: int
    budget: dict[str, object]
    required_scopes: frozenset[str] = frozenset()
    learning_lane: Literal["incremental", "dreaming"] = "incremental"
    requires_historical_lookback: bool = False
    requires_external_source: bool = False
    workflow_profile_ref: str = "personal.analysis"
    workflow_profile_version: int = 1
    task_id: str | None = None
    audit_ref: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "source_scope", tuple(self.source_scope))
        object.__setattr__(self, "evidence_refs", tuple(self.evidence_refs))
        object.__setattr__(self, "budget", dict(self.budget))
        if self.trigger_source not in {"user", "event", "schedule"}:
            raise InvalidPersonalPayload("unsupported analysis task trigger source")
        if self.learning_lane not in {"incremental", "dreaming"}:
            raise InvalidPersonalPayload("unsupported learning lane")
        if not self.task_kind.strip():
            raise InvalidPersonalPayload("task_kind must not be empty")
        if self.authorization_version < 1 or self.workflow_profile_version < 1:
            raise InvalidPersonalPayload("task versions must be positive")
        if not self.source_scope or not self.evidence_refs:
            raise InvalidPersonalPayload("an analysis task requires exact source and evidence refs")


def encode_task_cursor(task: PersonalTask) -> str:
    raw = json.dumps(
        {"created_at": task.created_at, "task_id": task.task_id},
        separators=(",", ":"),
    ).encode("utf-8")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_task_cursor(cursor: str) -> tuple[str, str]:
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        value = json.loads(raw)
        created_at = value["created_at"]
        task_id = value["task_id"]
    except (ValueError, KeyError, TypeError, json.JSONDecodeError) as error:
        raise InvalidPersonalPayload("invalid analysis task cursor") from error
    if not isinstance(created_at, str) or not isinstance(task_id, str):
        raise InvalidPersonalPayload("invalid analysis task cursor")
    return created_at, task_id


class AnalysisTaskPlanner:
    """Freeze an exact evidence range into a durable AnalysisTask."""

    def __init__(
        self,
        repository: PersonalLearningRepository,
        settings_service: object | None = None,
    ) -> None:
        self._repository = repository
        self._settings_service = settings_service

    def plan(self, context: TrustedPersonalContext, request: AnalysisTaskRequest) -> PersonalTask:
        require_scope(context, WRITE_SCOPE)
        if request.authorization_ref and request.authorization_ref != context.authorization_ref:
            raise PersonalAccessDenied("analysis authorization does not match the trusted context")
        if request.authorization_version != context.authorization_version:
            raise PersonalAccessDenied("analysis authorization version is stale")
        missing = request.required_scopes - context.scopes
        if missing:
            raise PersonalAccessDenied(
                "delegation cannot exceed granted learning scopes: " + ", ".join(sorted(missing))
            )
        settings = self._settings(context)
        if request.requires_historical_lookback and not settings.historical_lookback_enabled:
            raise PersonalAccessDenied("historical lookback requires separate authorization")
        if request.requires_external_source and not settings.external_sources_enabled:
            raise PersonalAccessDenied("external-source learning is disabled")
        if request.learning_lane == "dreaming":
            if not settings.dreaming_enabled:
                raise PersonalAccessDenied("dreaming learning is disabled")
        elif request.trigger_source != "user" and not settings.incremental_enabled:
            raise PersonalAccessDenied("incremental learning is disabled")

        try:
            background_budget = normalize_background_budget(settings.background_budget)
        except InvalidPersonalPayload as error:
            raise PersonalAccessDenied("stored background budget is invalid") from error
        max_evidence = background_budget["max_evidence_items_per_run"]
        if len(request.evidence_refs) > max_evidence:
            raise InvalidPersonalPayload(
                f"analysis task exceeds the {max_evidence}-evidence per-run limit"
            )

        for evidence_ref in request.evidence_refs:
            evidence = self._repository.get_evidence(
                context.tenant_id, context.subject_ref, evidence_ref.evidence_id
            )
            if evidence is None or evidence.version != evidence_ref.version:
                raise EvidenceConflict(
                    "analysis task references a missing or changed evidence version"
                )
        for source_ref in request.source_scope:
            source = self._repository.get_source(
                context.tenant_id, context.subject_ref, source_ref.source_ref_id
            )
            if source is None or source.source_version != source_ref.source_version:
                raise SourceConflict("analysis task references a missing or changed source version")

        now = utc_now()
        budget_snapshot = dict(request.budget)
        requested_evidence_limit = budget_snapshot.get("max_evidence_items_per_run")
        if isinstance(requested_evidence_limit, int) and not isinstance(
            requested_evidence_limit, bool
        ):
            budget_snapshot["max_evidence_items_per_run"] = min(
                requested_evidence_limit, max_evidence
            )
        else:
            budget_snapshot["max_evidence_items_per_run"] = max_evidence
        budget_snapshot["max_runs_per_day"] = background_budget["max_runs_per_day"]
        budget_snapshot["personal_learning"] = {
            "settings_version": settings.version,
            "learning_lane": request.learning_lane,
            "trigger_source": request.trigger_source,
            "requires_historical_lookback": request.requires_historical_lookback,
            "requires_external_source": request.requires_external_source,
            "required_scopes": sorted(request.required_scopes),
            "background": request.trigger_source != "user",
        }
        task = PersonalTask(
            schema_version="1.0",
            task_id=request.task_id or str(uuid4()),
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            task_kind=request.task_kind,
            workflow_profile_ref=request.workflow_profile_ref,
            workflow_profile_version=request.workflow_profile_version,
            trigger_source=request.trigger_source,
            source_scope=request.source_scope,
            exact_evidence_refs=request.evidence_refs,
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            budget_snapshot=budget_snapshot,
            status="queued",
            attempt=1,
            receipt_refs=(),
            linked_query_id=None,
            linked_run_id=None,
            result_ref=None,
            version=1,
            created_at=now,
            updated_at=now,
            audit_ref=request.audit_ref or context.audit_ref,
        )
        self._repository.add_task(task)
        return task

    def list_tasks(
        self,
        context: TrustedPersonalContext,
        *,
        limit: int = DEFAULT_TASK_LIMIT,
        cursor: str | None = None,
        status: str | None = None,
    ) -> tuple[tuple[PersonalTask, ...], str | None]:
        require_scope(context, TASK_READ_SCOPE)
        if isinstance(limit, bool) or not 1 <= limit <= MAX_TASK_LIMIT:
            raise InvalidPersonalPayload("limit must be between 1 and 51")
        position = decode_task_cursor(cursor) if cursor is not None else None
        return self._repository.list_tasks(
            context.tenant_id,
            context.subject_ref,
            limit=limit,
            position=position,
            status=status,
        )

    def count_tasks(
        self,
        context: TrustedPersonalContext,
        *,
        status: str | None = None,
    ) -> int:
        require_scope(context, TASK_READ_SCOPE)
        return self._repository.count_tasks(
            context.tenant_id,
            context.subject_ref,
            status=status,
        )

    def get_task(self, context: TrustedPersonalContext, task_id: str) -> PersonalTask | None:
        require_scope(context, TASK_READ_SCOPE)
        return self._repository.get_task(context.tenant_id, context.subject_ref, task_id)

    def _settings(self, context: TrustedPersonalContext) -> LearningSettings:
        existing = self._repository.get_settings(context.tenant_id, context.subject_ref)
        if existing is not None:
            return existing
        if self._settings_service is not None:
            get_or_initialize = getattr(self._settings_service, "get_or_initialize", None)
            if callable(get_or_initialize):
                try:
                    return get_or_initialize(context)  # type: ignore[no-any-return]
                except PersonalAccessDenied:
                    pass
        return default_settings(
            context,
            is_new_user=False,
            informed=False,
            now=utc_now(),
        )


# Keep the default budget importable for callers that build AnalysisTaskRequest.
DEFAULT_ANALYSIS_BUDGET = dict(DEFAULT_BACKGROUND_BUDGET)
DEFAULT_SETTINGS_SCHEMA_VERSION = LEARNING_SETTINGS_SCHEMA_VERSION
DEFAULT_READ_SCOPE = READ_SCOPE
