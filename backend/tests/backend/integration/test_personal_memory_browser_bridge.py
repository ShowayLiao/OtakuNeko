from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from uuid import uuid4

import pytest
from tests.harness.support import make_context

from harness_adapters.personal_memory import personal_memory_proposal_definition
from harness_core.contracts.execution import ExecutionContext
from harness_core.policy.authorization import PolicyDecision, ToolPolicy
from otakuneko_backend.personal_context import personal_context_from_execution
from otakuneko_backend.personal_memory_tools import (
    BrowserPersonalProposalAuthority,
    PersonalLearningConsentPolicy,
)
from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import SourceRef, TrustedPersonalContext
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.settings import LearningSettingsService
from otakuneko_personal.tool import PersonalMemoryProposalToolService
from otakuneko_personal_infrastructure.repository import PersonalRepository
from otakuneko_personal_infrastructure.task_repository import PersonalLearningRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


@pytest.mark.parametrize(
    ("approval_bypassed", "scopes", "expected"),
    [
        (False, frozenset({"personal.memory.write"}), PolicyDecision.require_approval()),
        (True, frozenset({"personal.memory.write"}), PolicyDecision.allow()),
        (True, frozenset(), PolicyDecision.deny("missing_scope")),
    ],
)
def test_personal_consent_policy_preserves_conversation_authorization(
    approval_bypassed: bool, scopes: frozenset[str], expected: PolicyDecision
) -> None:
    definition = personal_memory_proposal_definition()
    context = make_context(capability_allowlist=(definition.capability_id,), scopes=scopes)
    policy = PersonalLearningConsentPolicy(ToolPolicy())

    assert policy.authorize(definition, context, approval_bypassed=approval_bypassed) == expected


class _CurrentAccess:
    def ensure_current(self, context: TrustedPersonalContext, scope: str) -> None:
        assert context.subject_ref
        assert scope == "personal.memory.write"


class _Transcript:
    def __init__(self, text: str) -> None:
        self.text = text
        self.entry_id = "run-browser-remember:user"
        self.source_version = "sha256:current-user-message"
        self.occurred_at = datetime.now(UTC).isoformat().replace("+00:00", "Z")

    async def read_authorized_message(
        self, context: TrustedPersonalContext, session_id: str, entry_id: str
    ) -> Any:
        assert session_id == "session-browser-remember"
        if entry_id != self.entry_id:
            return None
        return SimpleNamespace(
            entry_id=self.entry_id,
            role="user",
            text=self.text,
            source_version=self.source_version,
            occurred_at=self.occurred_at,
        )

    async def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        return self.source_version if source.source_id == self.entry_id else None


def test_online_off_allows_only_explicit_current_message_through_personal_tool(
    tmp_path: Path,
) -> None:
    async def scenario() -> None:
        fixture: dict[str, Any] = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))
        context_data = dict(fixture["context"])
        context_data["actor_ref"] = context_data["subject_ref"]
        context_data["scopes"] = frozenset(context_data["scopes"]) | {
            "personal.learning.read",
            "personal.learning.write",
        }
        trusted = TrustedPersonalContext(**context_data)
        database = SqliteDatabase(tmp_path / "personal-browser-bridge.sqlite3")
        repository = PersonalRepository(database)
        repository.migrate()
        learning = LearningSettingsService(PersonalLearningRepository(database))
        settings = learning.get_or_initialize(trusted)
        learning.update(
            trusted,
            expected_version=settings.version,
            changes={"online_enabled": False},
            operation_key="disable-online-for-explicit-write",
        )
        transcript = _Transcript("Please remember that I prefer concise answers.")

        class SourceAuthority:
            def current_source_version(
                self, context: TrustedPersonalContext, source: SourceRef
            ) -> str | None:
                if source.source_id == transcript.entry_id:
                    return transcript.source_version
                return None

        memory = PersonalMemoryService(repository, source_authority=SourceAuthority())
        memory.register_builtin_types(trusted)

        class ContextAuthority:
            def trusted_personal_context(self, execution_context: object) -> TrustedPersonalContext:
                if not isinstance(execution_context, ExecutionContext):
                    raise PermissionError("trusted ExecutionContext required")
                return personal_context_from_execution(execution_context)

        proposal_authority = BrowserPersonalProposalAuthority(
            repository,
            learning,
            transcript,  # type: ignore[arg-type]
            _CurrentAccess(),  # type: ignore[arg-type]
        )
        tool = PersonalMemoryProposalToolService(
            memory,
            ContextAuthority(),
            proposal_authority=proposal_authority,
        )
        execution = ExecutionContext(
            principal_id=trusted.actor_ref,
            principal_kind="user",
            authorization_subject_ref=trusted.subject_ref,
            tenant_id=trusted.tenant_id,
            roles=frozenset({"user"}),
            scopes=trusted.scopes | {"personal.memory.write"},
            run_id="run-browser-remember",
            trace_id="trace-browser-remember",
            session_id="session-browser-remember",
            capability_allowlist=frozenset({"personal.memory.propose"}),
            policy_version="browser-personal-test-v1",
        )
        proposal = {
            "operation": "create",
            "memory_id": str(uuid4()),
            "type_id": "preference",
            "type_version": 1,
            "payload": {"topic": "response style", "preference": "concise answers"},
            "source_refs": ["model-source-spoof"],
            "evidence_refs": ["model-evidence-spoof"],
            "applicability": {},
            "expected_version": 0,
            "operation_key": "browser-explicit-operation",
        }

        receipt = await tool.apply_agent_proposal(execution, proposal)
        record = repository.get_memory(
            trusted.tenant_id, trusted.subject_ref, str(proposal["memory_id"])
        )
        assert receipt["memory_version"] == 1
        assert record is not None and record.assertion_origin == "user_statement"
        assert len(record.source_refs) == 1 and "model-source-spoof" not in record.source_refs
        source = repository.get_source(
            trusted.tenant_id, trusted.subject_ref, record.source_refs[0]
        )
        assert source is not None and source.source_id == transcript.entry_id

        transcript.text = "I prefer concise answers."  # no explicit authorization
        execution = ExecutionContext(
            principal_id=trusted.actor_ref,
            principal_kind="user",
            authorization_subject_ref=trusted.subject_ref,
            tenant_id=trusted.tenant_id,
            roles=frozenset({"user"}),
            scopes=trusted.scopes | {"personal.memory.write"},
            run_id="run-browser-remember",
            trace_id="trace-browser-remember",
            session_id="session-browser-remember",
            capability_allowlist=frozenset({"personal.memory.propose"}),
            policy_version="browser-personal-test-v1",
        )
        with pytest.raises(PermissionError):
            await tool.apply_agent_proposal(
                execution,
                {**proposal, "memory_id": str(uuid4()), "operation_key": "no-intent"},
            )

    asyncio.run(scenario())
