from __future__ import annotations

import json
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict, replace
from pathlib import Path
from typing import Literal

import pytest

from otakuneko_infrastructure.database import SqliteDatabase
from otakuneko_personal.contracts import (
    Evidence,
    ForgetConstraint,
    MemoryChangeProposal,
    PersistedForgetConstraint,
    PersonalEventCursor,
    PersonalEventProgress,
    PersonalTask,
    SourceRef,
    TrustedPersonalContext,
)
from otakuneko_personal.errors import (
    EvidenceConflict,
    ForgetConflict,
    IdempotencyConflict,
    InvalidPersonalPayload,
    OutOfOrderSourceEvent,
    PersonalAccessDenied,
    SourceConflict,
    UnregisteredPersonalType,
    VersionConflict,
)
from otakuneko_personal.service import PersonalMemoryService
from otakuneko_personal.types import (
    BUILTIN_PERSONAL_TYPES,
    PayloadField,
    PersonalInformationTypeRegistry,
    TrustedPersonalTypeDefinition,
)
from otakuneko_personal_infrastructure.repository import PersonalRepository

FIXTURE_PATH = Path(__file__).parents[1] / "fixtures" / "personal_memory_p1_v1.json"


def _fixture() -> dict[str, object]:
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def _context(fixture: dict[str, object] | None = None) -> TrustedPersonalContext:
    values = (fixture or _fixture())["context"]
    return TrustedPersonalContext(**{**values, "scopes": frozenset(values["scopes"])})


def _repository(path: Path) -> PersonalRepository:
    repository = PersonalRepository(SqliteDatabase(path))
    repository.migrate()
    return repository


class _FixtureSourceAuthority:
    def current_source_version(
        self, context: TrustedPersonalContext, source: SourceRef
    ) -> str | None:
        if (context.tenant_id, context.subject_ref) != (
            source.tenant_id,
            source.subject_ref,
        ):
            return None
        return source.source_version


def _proposal(fixture: dict[str, object], *, operation_key: str = "memory-change-001"):
    memory = fixture["memory"]
    return MemoryChangeProposal(
        schema_version="1.0",
        operation="create",
        memory_id=memory["memory_id"],
        type_id=memory["type_id"],
        type_version=memory["type_version"],
        payload=memory["payload"],
        source_refs=tuple(memory["source_refs"]),
        evidence_refs=tuple(memory["evidence_refs"]),
        applicability=memory["applicability"],
        expected_version=0,
        operation_key=operation_key,
    )


def _service(
    repository: PersonalRepository,
) -> tuple[PersonalMemoryService, TrustedPersonalContext]:
    context = _context()
    registry = PersonalInformationTypeRegistry(BUILTIN_PERSONAL_TYPES)
    service = PersonalMemoryService(
        repository, registry, source_authority=_FixtureSourceAuthority()
    )
    service.register_builtin_types(context)
    for definition in BUILTIN_PERSONAL_TYPES:
        assert repository.get_type(definition.type_id, definition.type_version) == definition
    fixture = _fixture()
    source = SourceRef(**fixture["source"])
    repository.add_source(source)
    repository.add_evidence(Evidence(**fixture["evidence"]))
    return service, context


def _forget_migration_contract(path: Path) -> tuple[set[str], set[str], dict[str, str]]:
    sql = path.read_text(encoding="utf-8")
    table = sql.split("CREATE TABLE personal_forget_constraints (", 1)[1]
    for terminator in ("\n) STRICT;", "\n);"):
        if terminator in table:
            table = table.split(terminator, 1)[0]
            break
    lines = [line.strip().rstrip(",") for line in table.splitlines() if line.strip()]
    fields = {
        line.split(maxsplit=1)[0]: line.lower().replace(" ", "")
        for line in lines
        if not line.startswith(("PRIMARY KEY", "UNIQUE"))
    }
    unique_constraints = {
        line.lower().replace(" ", "") for line in lines if line.startswith("UNIQUE")
    }
    return set(fields), unique_constraints, fields


def test_forget_sqlite_and_postgresql_migrations_share_persisted_contract() -> None:
    backend_root = Path(__file__).parents[3]
    sqlite_fields, sqlite_unique, sqlite_lines = _forget_migration_contract(
        backend_root / "migrations" / "sqlite" / "0008_personal_memory.sql"
    )
    postgres_fields, postgres_unique, postgres_lines = _forget_migration_contract(
        backend_root / "migrations" / "postgresql" / "0007_personal_memory.sql"
    )

    assert sqlite_fields == postgres_fields
    assert {
        "target_version",
        "actor_ref",
        "authorization_ref",
        "authorization_version",
        "delegation_ref",
        "audit_ref",
    } <= sqlite_fields
    expected_unique = {
        "unique(tenant_id,subject_ref,operation_key)",
        "unique(tenant_id,subject_ref,target_kind,target_id,target_version,scope)",
    }
    assert sqlite_unique == postgres_unique == expected_unique
    for field in ("target_version", "authorization_version"):
        assert sqlite_lines[field] == postgres_lines[field]


def test_sqlite_service_persists_memory_and_idempotent_receipt(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service, context = _service(repository)
    proposal = _proposal(fixture)

    first = service.apply(context, proposal)
    replay = service.apply(context, proposal)
    stored = repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id)

    assert first == replay
    assert first.tenant_id == context.tenant_id
    assert first.subject_ref == context.subject_ref
    assert first.actor_ref == context.actor_ref
    assert first.authorization_ref == context.authorization_ref
    assert first.memory_version == 1
    assert stored is not None
    assert stored.tenant_id == context.tenant_id
    assert stored.payload == proposal.payload
    assert stored.version == 1
    history = service.history(context, proposal.memory_id)
    assert [record.version for record in history] == [1]
    assert history[0].status == "active"
    assert history[0].verification_state == "unverified"


def test_model_payload_cannot_register_a_type_or_choose_subject(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service, context = _service(repository)
    proposal = replace(_proposal(fixture), type_id="model_defined")

    with pytest.raises(UnregisteredPersonalType):
        service.apply(context, proposal)
    with pytest.raises(TypeError, match="subject_ref"):
        MemoryChangeProposal(**{**asdict(proposal), "subject_ref": "another-subject"})
    with pytest.raises(TypeError, match="trusted"):
        service.register_trusted_type(context, {"type_id": "model_defined", "type_version": 1})

    assert repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id) is None
    assert repository.get_type("model_defined", 1) is None


def test_builtin_types_require_trusted_bootstrap_before_memory_writes(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service = PersonalMemoryService(repository, source_authority=_FixtureSourceAuthority())
    context = _context()
    proposal = _proposal(fixture)
    repository.add_source(SourceRef(**fixture["source"]))
    repository.add_evidence(Evidence(**fixture["evidence"]))

    with pytest.raises(UnregisteredPersonalType):
        service.apply(context, proposal)

    no_type_scope = replace(context, scopes=context.scopes - {"personal.types.manage"})
    with pytest.raises(PersonalAccessDenied):
        service.register_builtin_types(no_type_scope)

    service.register_builtin_types(context)
    receipt = service.apply(context, proposal)

    assert receipt.memory_id == proposal.memory_id


def test_persisted_custom_memory_type_is_available_after_service_restart(tmp_path: Path) -> None:
    fixture = _fixture()
    database_path = tmp_path / "personal.sqlite3"
    repository = _repository(database_path)
    service_a, context = _service(repository)
    custom_type = TrustedPersonalTypeDefinition(
        type_id="custom_memory",
        type_version=1,
        owner_service="memory",
        payload_schema=(PayloadField("statement", "string"),),
        allowed_operations=frozenset({"create"}),
    )
    service_a.register_trusted_type(context, custom_type)

    restarted_repository = _repository(database_path)
    service_b = PersonalMemoryService(
        restarted_repository, source_authority=_FixtureSourceAuthority()
    )
    proposal = replace(
        _proposal(fixture),
        type_id=custom_type.type_id,
        type_version=custom_type.type_version,
        payload={"statement": "A persisted custom type."},
        operation_key="custom-memory-after-restart",
    )

    receipt = service_b.apply(context, proposal)
    stored = restarted_repository.get_memory(
        context.tenant_id, context.subject_ref, proposal.memory_id
    )

    assert (
        restarted_repository.get_type(custom_type.type_id, custom_type.type_version) == custom_type
    )
    assert receipt.memory_id == proposal.memory_id
    assert stored is not None and stored.type_id == custom_type.type_id

    unregistered = replace(
        proposal,
        memory_id="60000000-0000-4000-8000-000000000003",
        type_id="not_persisted",
        operation_key="unregistered-memory-type",
    )
    with pytest.raises(UnregisteredPersonalType):
        service_b.apply(context, unregistered)


def test_context_subject_controls_source_access_and_memory_storage(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service, context = _service(repository)
    other_subject_context = replace(
        context,
        subject_ref="10000000-0000-4000-8000-000000000002",
    )

    with pytest.raises(SourceConflict, match="subject scope"):
        service.apply(other_subject_context, _proposal(fixture))
    assert (
        repository.get_memory(
            other_subject_context.tenant_id,
            other_subject_context.subject_ref,
            fixture["memory"]["memory_id"],
        )
        is None
    )


def test_memory_write_requires_host_context_and_scope(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service, context = _service(repository)
    proposal = _proposal(fixture)
    no_scope = replace(context, scopes=frozenset())

    with pytest.raises(PersonalAccessDenied):
        service.apply(no_scope, proposal)
    with pytest.raises(PersonalAccessDenied):
        service.history(no_scope, proposal.memory_id)
    with pytest.raises(TypeError, match="trusted host context"):
        service.apply({"subject_ref": context.subject_ref}, proposal)
    assert repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id) is None


@pytest.mark.parametrize("owner_service", ("goal", "schedule"))
def test_memory_service_rejects_types_owned_by_goal_or_schedule(
    tmp_path: Path, owner_service: Literal["goal", "schedule"]
) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service, context = _service(repository)
    owned_type = TrustedPersonalTypeDefinition(
        type_id=f"{owner_service}_plan",
        type_version=1,
        owner_service=owner_service,
        payload_schema=(PayloadField("statement", "string"),),
        allowed_operations=frozenset({"create"}),
    )
    service.register_trusted_type(context, owned_type)
    proposal = replace(
        _proposal(fixture),
        type_id=owned_type.type_id,
        type_version=owned_type.type_version,
        payload={"statement": "Synthetic goal."},
    )

    with pytest.raises(InvalidPersonalPayload, match="not memory"):
        service.apply(context, proposal)

    assert repository.get_memory(context.tenant_id, context.subject_ref, proposal.memory_id) is None


def test_forget_constraint_binds_target_version_and_trusted_audit_context(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    context = _context()
    constraint = ForgetConstraint(**fixture["forget_constraint"])
    service = PersonalMemoryService(repository)

    persisted = service.record_forget_constraint(context, constraint)
    replay_context = replace(
        context,
        actor_ref="20000000-0000-4000-8000-000000000002",
        authorization_ref="21000000-0000-4000-8000-000000000002",
        authorization_version=2,
        audit_ref="40000000-0000-4000-8000-000000000008",
        received_at="2026-11-01T00:00:06Z",
    )
    replayed = service.record_forget_constraint(replay_context, constraint)
    with pytest.raises(ForgetConflict):
        service.record_forget_constraint(replay_context, replace(constraint, target_version="2"))

    assert isinstance(persisted, PersistedForgetConstraint)
    assert replayed == persisted
    assert persisted.tenant_id == context.tenant_id
    assert persisted.subject_ref == context.subject_ref
    assert persisted.actor_ref == context.actor_ref
    assert persisted.authorization_ref == context.authorization_ref
    assert persisted.authorization_version == context.authorization_version
    assert persisted.delegation_ref == context.delegation_ref
    assert persisted.audit_ref == context.audit_ref
    assert persisted.created_at == context.received_at
    assert persisted.target_version == "1"
    assert (
        repository.get_forget_constraint(
            context.tenant_id, context.subject_ref, constraint.constraint_id
        )
        == persisted
    )

    no_forget_scope = replace(context, scopes=context.scopes - {"personal.memory.forget"})
    denied = replace(
        constraint,
        constraint_id="90000000-0000-4000-8000-000000000002",
        operation_key="forget-denied",
    )
    with pytest.raises(PersonalAccessDenied):
        service.record_forget_constraint(no_forget_scope, denied)
    assert (
        repository.get_forget_constraint(
            context.tenant_id, context.subject_ref, denied.constraint_id
        )
        is None
    )

    for forbidden_field in (
        "tenant_id",
        "subject_ref",
        "actor_ref",
        "authorization_ref",
        "authorization_version",
        "delegation_ref",
        "audit_ref",
        "created_at",
    ):
        with pytest.raises(TypeError, match=forbidden_field):
            ForgetConstraint(
                **{**fixture["forget_constraint"], forbidden_field: "request-controlled"}
            )


def test_same_operation_key_with_different_content_is_rejected(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service, context = _service(repository)
    proposal = _proposal(fixture)
    service.apply(context, proposal)

    changed = replace(proposal, payload={"statement": "Different content."})
    with pytest.raises(IdempotencyConflict):
        service.apply(context, changed)


def test_sqlite_compare_and_swap_allows_only_one_concurrent_update(tmp_path: Path) -> None:
    fixture = _fixture()
    repository = _repository(tmp_path / "personal.sqlite3")
    service, context = _service(repository)
    original = _proposal(fixture)
    service.apply(context, original)
    start = threading.Barrier(2)

    def update(index: int) -> str:
        proposal = replace(
            original,
            operation="update",
            payload={"statement": f"Concurrent update {index}."},
            expected_version=1,
            operation_key=f"memory-update-{index}",
        )
        start.wait()
        try:
            service.apply(context, proposal)
        except VersionConflict:
            return "conflict"
        return "committed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(update, (0, 1)))

    stored = repository.get_memory(context.tenant_id, context.subject_ref, original.memory_id)
    history = service.history(context, original.memory_id)
    assert sorted(results) == ["committed", "conflict"]
    assert stored is not None and stored.version == 2
    assert [record.version for record in history] == [1, 2]
    assert history[0].payload == original.payload
    assert history[0].status == "active"
    assert history[0].verification_state == "unverified"


def test_source_unique_key_and_personal_records_survive_repository_restart(
    tmp_path: Path,
) -> None:
    fixture = _fixture()
    database_path = tmp_path / "personal.sqlite3"
    repository = _repository(database_path)
    source = SourceRef(**fixture["source"])
    evidence = Evidence(**fixture["evidence"])
    task = PersonalTask(**fixture["task"])
    forget = ForgetConstraint(**fixture["forget_constraint"])
    repository.add_source(source)
    repository.add_evidence(evidence)
    with pytest.raises(EvidenceConflict, match="changed evidence version"):
        repository.add_task(
            replace(task, exact_evidence_refs=(replace(task.exact_evidence_refs[0], version=2),))
        )
    repository.add_task(task)
    persisted_forget = repository.add_forget_constraint(_context(), forget)

    duplicate_source = replace(
        source,
        source_ref_id="30000000-0000-4000-8000-000000000002",
        observed_at="2026-11-01T00:00:08Z",
        audit_ref="40000000-0000-4000-8000-000000000009",
    )
    assert repository.add_source(duplicate_source) == source

    duplicate_evidence = replace(
        evidence,
        evidence_id="50000000-0000-4000-8000-000000000002",
        registered_at="2026-11-01T00:00:08Z",
        audit_ref="40000000-0000-4000-8000-000000000009",
    )
    assert repository.add_evidence(duplicate_evidence) == evidence

    with pytest.raises(SourceConflict):
        repository.add_source(replace(source, access_scope="changed-scope"))
    with pytest.raises(EvidenceConflict):
        repository.add_evidence(replace(evidence, excerpt_or_digest="changed digest"))

    restarted = _repository(database_path)
    assert (
        restarted.get_source(source.tenant_id, source.subject_ref, source.source_ref_id) == source
    )
    assert (
        restarted.get_evidence(evidence.tenant_id, evidence.subject_ref, evidence.evidence_id)
        == evidence
    )
    assert restarted.get_task(task.tenant_id, task.subject_ref, task.task_id) == task
    assert (
        restarted.get_forget_constraint(
            persisted_forget.tenant_id, persisted_forget.subject_ref, forget.constraint_id
        )
        == persisted_forget
    )


def test_personal_postgresql_repository_contract(isolated_postgres_repository_set) -> None:
    fixture = _fixture()
    repository = PersonalRepository(isolated_postgres_repository_set.database)
    repository.migrate()
    service, context = _service(repository)
    proposal = _proposal(fixture)

    receipt = service.apply(context, proposal)
    assert service.apply(context, proposal) == receipt
    with pytest.raises(IdempotencyConflict):
        service.apply(context, replace(proposal, payload={"statement": "Different content."}))

    start = threading.Barrier(2)

    def update(index: int) -> str:
        update_proposal = replace(
            proposal,
            operation="update",
            payload={"statement": f"PostgreSQL update {index}."},
            expected_version=1,
            operation_key=f"pg-memory-update-{index}",
        )
        start.wait()
        try:
            service.apply(context, update_proposal)
        except VersionConflict:
            return "conflict"
        return "committed"

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(update, (0, 1)))

    source = SourceRef(**fixture["source"])
    evidence = Evidence(**fixture["evidence"])
    task = PersonalTask(**fixture["task"])
    forget = ForgetConstraint(**fixture["forget_constraint"])
    duplicate_source = replace(
        source,
        source_ref_id="30000000-0000-4000-8000-000000000002",
        observed_at="2026-11-01T00:00:08Z",
        audit_ref="40000000-0000-4000-8000-000000000009",
    )
    assert repository.add_source(duplicate_source) == source
    duplicate_evidence = replace(
        evidence,
        evidence_id="50000000-0000-4000-8000-000000000002",
        registered_at="2026-11-01T00:00:08Z",
        audit_ref="40000000-0000-4000-8000-000000000009",
    )
    assert repository.add_evidence(duplicate_evidence) == evidence
    repository.add_task(task)
    persisted_forget = repository.add_forget_constraint(context, forget)

    restarted = PersonalRepository(isolated_postgres_repository_set.database)
    restarted.migrate()
    stored = restarted.get_memory(context.tenant_id, context.subject_ref, receipt.memory_id)

    assert sorted(results) == ["committed", "conflict"]
    assert stored is not None and stored.version == 2
    history = service.history(context, proposal.memory_id)
    assert [record.version for record in history] == [1, 2]
    assert (
        restarted.get_source(source.tenant_id, source.subject_ref, source.source_ref_id) == source
    )
    assert (
        restarted.get_evidence(evidence.tenant_id, evidence.subject_ref, evidence.evidence_id)
        == evidence
    )
    assert restarted.get_task(task.tenant_id, task.subject_ref, task.task_id) == task
    assert (
        restarted.get_forget_constraint(
            persisted_forget.tenant_id, persisted_forget.subject_ref, forget.constraint_id
        )
        == persisted_forget
    )
    event_id = "80000000-0000-4000-8000-000000000001"
    repository.initialize_source_event_cursor(
        PersonalEventCursor(
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            owner_service="session",
            last_outbox_sequence=0,
            last_subject_sequence=0,
            last_event_id=None,
            updated_at="2026-11-01T00:00:10Z",
            audit_ref=context.audit_ref,
        )
    )
    progress = PersonalEventProgress(
        schema_version="1.0",
        tenant_id=context.tenant_id,
        subject_ref=context.subject_ref,
        owner_service="session",
        event_id=event_id,
        source_kind="conversation.user_message",
        source_id="run-pg:user",
        source_version="sha256:" + "a" * 64,
        outbox_sequence=11,
        subject_sequence=1,
        evidence_status="learning_disabled",
        evidence_id=None,
        analysis_status="not_applicable",
        consumed_at="2026-11-01T00:00:11Z",
        audit_ref=context.audit_ref,
    )
    repository.record_source_event_progress(progress)
    assert (
        repository.get_source_event_progress(
            context.tenant_id, context.subject_ref, "session", event_id
        )
        == progress
    )
    cursor = repository.get_source_event_cursor(context.tenant_id, context.subject_ref, "session")
    assert cursor is not None and cursor.last_outbox_sequence == 11
    with pytest.raises(OutOfOrderSourceEvent):
        repository.record_source_event_progress(
            replace(
                progress,
                event_id="80000000-0000-4000-8000-000000000002",
                outbox_sequence=13,
                subject_sequence=3,
            )
        )

    with isolated_postgres_repository_set.database.transaction() as executor:
        migrations = executor.execute(
            "SELECT version,name FROM schema_migrations ORDER BY version"
        ).fetchall()
    versions = {int(row["version"]): row["name"] for row in migrations}
    assert versions.get(8) == "0008_personal_event_ingestion.sql"
    assert max(versions) >= 8
