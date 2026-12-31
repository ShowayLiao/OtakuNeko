"""Browser Agent bridge that binds Personal proposals to the current user message."""

from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Protocol
from uuid import NAMESPACE_URL, uuid5

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.task_query import TaskQueryStatus
from harness_core.contracts.tools import CapabilityDefinition
from harness_core.policy.authorization import PolicyDecision, ToolPolicy
from otakuneko_backend.personal_context import RuntimePersonalAccessAuthority
from otakuneko_personal.contracts import (
    Evidence,
    MemoryChangeProposal,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import PersonalAccessDenied
from otakuneko_personal.ports import PersonalRepository
from otakuneko_personal.proposals import CurrentSourceAuthority
from otakuneko_personal.retrieval import TranscriptSearchPort
from otakuneko_personal.settings import LearningSettingsService
from otakuneko_personal.task_memory import personal_task_memory_id

_EXPLICIT_MEMORY_INTENT = re.compile(
    r"(?:^|[\s，。！？、,:;；])(?:(?:请|麻烦)(?:你|帮我)?|帮我)?"
    r"(?:记住|记一下|记下来|记录一下)(?!了?吗)"
    r"|\b(?:please\s+)?remember\s+(?:that|this|me)\b",
    re.IGNORECASE,
)


class PersonalLearningConsentPolicy(ToolPolicy):
    """Allow only the analysis task to use its persisted lane consent for a proposal."""

    def __init__(self, base: ToolPolicy) -> None:
        self._base = base

    def authorize(
        self,
        definition: CapabilityDefinition,
        context: ExecutionContext,
        *,
        approved: bool = False,
        approval_bypassed: bool = False,
    ) -> PolicyDecision:
        decision = self._base.authorize(
            definition,
            context,
            approved=approved,
            approval_bypassed=approval_bypassed,
        )
        if not decision.approval_required:
            return decision
        lane_scopes = {
            "personal.learning.incremental",
            "personal.learning.dreaming",
        }
        authorized_lanes = lane_scopes.intersection(context.scopes)
        expected_lane = {
            "personal.analysis": "personal.learning.incremental",
            "personal.dreaming": "personal.learning.dreaming",
        }.get(context.profile_id or "")
        if (
            definition.capability_id == "personal.memory.propose"
            and context.run_kind == "task"
            and expected_lane is not None
            and authorized_lanes == {expected_lane}
            and "personal.memory.write" in context.scopes
        ):
            return PolicyDecision.allow()
        return decision


class BrowserPersonalTranscriptClient(TranscriptSearchPort, Protocol):
    pass


class BrowserPersonalProposalAuthority:
    """Require Online consent or a clear directive in the committed current message."""

    def __init__(
        self,
        repository: PersonalRepository,
        settings: LearningSettingsService,
        transcript: BrowserPersonalTranscriptClient,
        access: RuntimePersonalAccessAuthority,
    ) -> None:
        self._repository = repository
        self._settings = settings
        self._transcript = transcript
        self._access = access

    async def authorize_proposal(
        self,
        execution_context: object,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
    ) -> tuple[TrustedPersonalContext, MemoryChangeProposal]:
        if not isinstance(execution_context, ExecutionContext):
            raise PersonalAccessDenied("Personal writes require a trusted Runtime context")
        if execution_context.run_kind != "conversation" or execution_context.session_id is None:
            raise PersonalAccessDenied("Personal proposals require a user conversation Run")
        if (
            context.actor_ref != execution_context.principal_id
            or context.tenant_id != execution_context.tenant_id
            or context.subject_ref
            != (execution_context.authorization_subject_ref or execution_context.principal_id)
        ):
            raise PersonalAccessDenied("Personal context does not match the current Run")

        await asyncio.to_thread(self._access.ensure_current, context, "personal.memory.write")
        settings = await asyncio.to_thread(self._settings.get_or_initialize, context)
        message = await self._current_user_message(execution_context, context)
        explicit = bool(_EXPLICIT_MEMORY_INTENT.search(message.text))
        if not settings.online_enabled and not explicit:
            raise PersonalAccessDenied(
                "Online learning is disabled and the message did not ask to remember",
                code="online_learning_disabled_explicit_intent_required",
            )

        source_id = message.entry_id
        source = SourceRef(
            schema_version="1.0",
            tenant_id=context.tenant_id,
            source_ref_id=_stable_id(
                "personal-source",
                context.tenant_id,
                context.subject_ref,
                source_id,
                message.source_version,
            ),
            subject_ref=context.subject_ref,
            owner_service="session",
            source_kind="conversation_entry",
            source_id=source_id,
            source_version=message.source_version,
            access_scope="session:read",
            occurred_at=message.occurred_at,
            observed_at=_utc_now(),
            source_updated_at=None,
            audit_ref=context.audit_ref,
        )
        current_version = await self._transcript.current_source_version(context, source)
        if current_version is None or current_version != source.source_version:
            raise PersonalAccessDenied(
                "the current message source is unavailable or changed",
                code="memory_source_unavailable",
            )
        source = await asyncio.to_thread(self._repository.add_source, source)
        evidence = await asyncio.to_thread(
            self._repository.add_evidence,
            Evidence(
                schema_version="1.0",
                evidence_id=_stable_id(
                    "personal-evidence",
                    context.tenant_id,
                    context.subject_ref,
                    source.source_ref_id,
                    source.source_version,
                ),
                tenant_id=context.tenant_id,
                subject_ref=context.subject_ref,
                source_ref_id=source.source_ref_id,
                source_span_ref=source_id,
                relation="support",
                excerpt_or_digest="sha256:"
                + hashlib.sha256(message.text.encode("utf-8")).hexdigest(),
                valid_status="valid",
                version=1,
                registered_at=_utc_now(),
                audit_ref=context.audit_ref,
            ),
        )
        scopes = context.scopes
        if explicit:
            scopes = scopes | {"personal.memory.write.user_asserted"}
        return replace(context, scopes=scopes), replace(
            proposal,
            source_refs=(source.source_ref_id,),
            evidence_refs=(evidence.evidence_id,),
        )

    async def _current_user_message(
        self, execution_context: ExecutionContext, context: TrustedPersonalContext
    ) -> Any:
        entry_id = f"{execution_context.run_id}:user"
        hit = await self._transcript.read_authorized_message(
            context,
            execution_context.session_id or "",
            entry_id,
        )
        if hit is None or hit.role != "user" or not hit.text.strip():
            raise PersonalAccessDenied(
                "the committed current user message is unavailable",
                code="memory_source_unavailable",
            )
        return hit


class PersonalTaskProposalAuthority:
    """Bind a background proposal to one consented task's frozen evidence."""

    def __init__(
        self,
        repository: PersonalRepository,
        learning: Any,
        task_queries: Any,
        access: RuntimePersonalAccessAuthority,
    ) -> None:
        self._repository = repository
        self._learning = learning
        self._task_queries = task_queries
        self._access = access

    async def authorize_proposal(
        self,
        execution_context: object,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
    ) -> tuple[TrustedPersonalContext, MemoryChangeProposal]:
        from otakuneko_personal.coordinator import AnalysisTaskCoordinator

        if (
            not isinstance(execution_context, ExecutionContext)
            or execution_context.run_kind != "task"
            or execution_context.profile_id not in {"personal.analysis", "personal.dreaming"}
            or execution_context.task_query_id is None
            or execution_context.principal_kind != "user"
            or execution_context.principal_id != context.actor_ref
            or execution_context.tenant_id != context.tenant_id
            or (execution_context.authorization_subject_ref or execution_context.principal_id)
            != context.subject_ref
        ):
            raise PersonalAccessDenied("Personal background proposal requires a trusted task Run")

        lanes = {
            "personal.learning.incremental": "incremental",
            "personal.learning.dreaming": "dreaming",
        }
        active_lanes = [scope for scope in lanes if scope in execution_context.scopes]
        expected_lane = {
            "personal.analysis": "personal.learning.incremental",
            "personal.dreaming": "personal.learning.dreaming",
        }[execution_context.profile_id]
        if active_lanes != [expected_lane]:
            raise PersonalAccessDenied(
                "Personal task profile does not match its authorized learning lane"
            )
        self._access.ensure_current(context, "personal.memory.write")

        record = await self._task_queries.get_by_id(execution_context.task_query_id)
        if (
            record is None
            or record.receipt.status is not TaskQueryStatus.RUN_BOUND
            or record.receipt.run_id != execution_context.run_id
            or record.request.profile_id != execution_context.profile_id
            or record.request.input_ref.get("kind") != "personal_analysis_task"
            or record.authority.principal_id != context.actor_ref
            or record.authority.principal_kind != "user"
            or record.authority.tenant_id != context.tenant_id
            or record.authority.authorization_subject_ref != context.subject_ref
            or record.authority.delegation_ref != context.delegation_ref
        ):
            raise PersonalAccessDenied("Personal task Query is not bound to the current Run")
        task_id = record.request.input_ref.get("ref")
        if not isinstance(task_id, str):
            raise PersonalAccessDenied("Personal task Query has no stable task reference")
        task = self._learning.get_task(context.tenant_id, context.subject_ref, task_id)
        if (
            task is None
            or task.budget_snapshot.get("personal_learning", {}).get("learning_lane")
            != lanes[active_lanes[0]]
            or task.authorization_version != int(record.authority.authorization_version)
        ):
            raise PersonalAccessDenied("Personal task authorization is no longer current")

        class _NoSubmit:
            async def submit(self, current_context: Any, dispatch: Any) -> Any:
                raise AssertionError("proposal authorization must not submit another Task Query")

        coordinator = AnalysisTaskCoordinator(self._learning, submitter=_NoSubmit())
        current = coordinator.authorize_run_start(
            replace(
                context,
                authorization_ref=task.authorization_ref,
                authorization_version=task.authorization_version,
            ),
            task_id,
            query_id=execution_context.task_query_id,
        )
        if current is None or current.task_id != task_id:
            raise PersonalAccessDenied("Personal task evidence is no longer authorized")

        if proposal.operation != "create" or proposal.type_id not in {
            "personal_fact",
            "preference",
            "habit",
            "interest_hypothesis",
        }:
            raise PersonalAccessDenied("background learning may only create low-impact memories")

        source_refs = tuple(dict.fromkeys(ref.source_ref_id for ref in current.source_scope))
        evidence_refs = tuple(ref.evidence_id for ref in current.exact_evidence_refs)
        if not source_refs or not evidence_refs:
            raise PersonalAccessDenied("Personal task has no frozen evidence to cite")

        return replace(
            context,
            authorization_ref=task.authorization_ref,
            authorization_version=task.authorization_version,
            scopes=frozenset(
                scope for scope in context.scopes if scope != "personal.memory.write.user_asserted"
            ),
        ), replace(
            proposal,
            operation="create",
            memory_id=personal_task_memory_id(task_id),
            source_refs=source_refs,
            evidence_refs=evidence_refs,
            expected_version=0,
            operation_key=f"personal-task-memory:{task_id}",
            assertion_origin="model_inference",
            validity={"validity_basis": "model_inference"},
        )


class BlockingBrowserPersonalSourceAuthority(CurrentSourceAuthority):
    """Recheck the async Session owner from Personal's synchronous commit validator."""

    def __init__(self, transcript: BrowserPersonalTranscriptClient) -> None:
        self._transcript = transcript

    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        if (
            source.owner_service == "otakuneko_personal"
            and source.source_kind == "user_managed_memory"
            and source.tenant_id == context.tenant_id
            and source.subject_ref == context.subject_ref
            and source.access_scope == "personal.memory.write"
        ):
            return source.source_version
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self._transcript.current_source_version(context, source))
        raise RuntimeError("Personal source validation must run outside an event loop")


def _stable_id(prefix: str, *parts: str) -> str:
    return str(uuid5(NAMESPACE_URL, ":".join(("otakuneko", prefix, *parts))))


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


__all__ = [
    "BlockingBrowserPersonalSourceAuthority",
    "BrowserPersonalProposalAuthority",
    "PersonalTaskProposalAuthority",
    "PersonalLearningConsentPolicy",
    "personal_task_memory_id",
]
