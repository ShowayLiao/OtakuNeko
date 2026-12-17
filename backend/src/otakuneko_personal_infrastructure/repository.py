from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any, Literal, cast
from uuid import uuid4

from otakuneko_infrastructure.database import PostgresDatabase, SqlExecutor, SqliteDatabase
from otakuneko_infrastructure.repository_sets import BaseRepositorySet
from otakuneko_personal.contracts import (
    FORGET_SCOPE_SOURCE,
    FORGET_SPAN_SCOPE_PREFIX,
    Evidence,
    EvidenceVersionRef,
    ForgetApplication,
    ForgetConstraint,
    MemoryChangeProposal,
    MemoryRecord,
    OperationReceipt,
    PersistedForgetConstraint,
    PersonalEventCursor,
    PersonalEventProgress,
    PersonalHistoryCursor,
    PersonalTask,
    SourceRef,
    SourceVersionRef,
    TrustedPersonalContext,
    parse_source_identity,
    source_identity_key,
)
from otakuneko_personal.errors import (
    EvidenceConflict,
    ForgetBlocked,
    ForgetConflict,
    IdempotencyConflict,
    InvalidPersonalPayload,
    OutOfOrderSourceEvent,
    PersonalTypeConflict,
    SourceConflict,
    SourceEventConflict,
    VersionConflict,
)
from otakuneko_personal.retrieval import EvidenceSearchPage
from otakuneko_personal.types import PayloadField, TrustedPersonalTypeDefinition


def _canonical(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _require_read_limit(limit: int) -> None:
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 51:
        raise ValueError("Personal retrieval limit must be 1..51")


def _id_batches(values: tuple[str, ...], size: int = 500) -> tuple[tuple[str, ...], ...]:
    return tuple(values[offset : offset + size] for offset in range(0, len(values), size))


def _type_definition(
    type_id: str,
    type_version: int,
    *,
    owner_service: str,
    schema: list[dict[str, Any]],
    operations: list[str],
    schema_version: str,
) -> TrustedPersonalTypeDefinition:
    return TrustedPersonalTypeDefinition(
        type_id,
        type_version,
        cast(Literal["memory", "goal", "schedule"], owner_service),
        tuple(
            PayloadField(
                item["name"],
                item["type"],
                bool(item["required"]),
                tuple(item.get("allowed_values", ())),
            )
            for item in schema
        ),
        frozenset(operations),
        schema_version,
    )


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


_MAX_EVIDENCE_SEARCH_PAGES = 8


class _ForgetIndex:
    """Effective Forget constraints of one subject resolved into read predicates.

    A constraint only names stable refs. Memory constraints additionally hide
    their evidence rows and the stable source spans of those rows so a new
    source version cannot reintroduce the forgotten range.
    """

    __slots__ = ("memory_ids", "evidence_ids", "type_targets", "source_targets")

    def __init__(self) -> None:
        self.memory_ids: set[str] = set()
        self.evidence_ids: set[str] = set()
        self.type_targets: dict[str, set[str]] = {}
        self.source_targets: dict[str, set[str]] = {}

    @property
    def empty(self) -> bool:
        return not (
            self.memory_ids or self.evidence_ids or self.type_targets or self.source_targets
        )

    def add_span(
        self, owner_service: str, source_kind: str, source_id: str, source_span_ref: str
    ) -> None:
        identity = source_identity_key(owner_service, source_kind, source_id)
        self.source_targets.setdefault(identity, set()).add(source_span_ref)

    def memory_hidden(self, record: MemoryRecord) -> bool:
        if record.memory_id in self.memory_ids:
            return True
        versions = self.type_targets.get(record.type_id)
        return versions is not None and ("*" in versions or str(record.type_version) in versions)

    def evidence_hidden(
        self, *, evidence_id: str, source_span_ref: str, source: SourceRef | None
    ) -> bool:
        if evidence_id in self.evidence_ids:
            return True
        if source is None:
            return False
        return self.span_hidden(source, source_span_ref)

    def source_hidden(self, source: SourceRef) -> bool:
        identity = source_identity_key(source.owner_service, source.source_kind, source.source_id)
        spans = self.source_targets.get(identity)
        return spans is not None and "" in spans

    def identity_hidden(
        self,
        owner_service: str,
        source_kind: str,
        source_id: str,
        *,
        source_span_ref: str | None,
    ) -> bool:
        identity = source_identity_key(owner_service, source_kind, source_id)
        spans = self.source_targets.get(identity)
        if spans is None:
            return False
        return "" in spans or (source_span_ref is not None and source_span_ref in spans)

    def source_blocked(self, source: SourceRef) -> bool:
        """A span constraint conservatively blocks the whole source identity."""
        identity = source_identity_key(source.owner_service, source.source_kind, source.source_id)
        return identity in self.source_targets

    def span_hidden(self, source: SourceRef, source_span_ref: str) -> bool:
        identity = source_identity_key(source.owner_service, source.source_kind, source.source_id)
        spans = self.source_targets.get(identity)
        return spans is not None and ("" in spans or source_span_ref in spans)


def _forget_constraints_tx(
    executor: SqlExecutor, tenant_id: str, subject_ref: str
) -> tuple[PersistedForgetConstraint, ...]:
    rows = executor.execute(
        "SELECT constraint_id,tenant_id,subject_ref,target_kind,target_id,target_version,"
        "scope,operation_key,version,created_at,actor_ref,authorization_ref,"
        "authorization_version,delegation_ref,audit_ref,schema_version "
        "FROM personal_forget_constraints WHERE tenant_id=? AND subject_ref=? "
        "ORDER BY created_at,constraint_id",
        (executor.id_value(tenant_id), executor.id_value(subject_ref)),
    ).fetchall()
    return tuple(_forget_from_row(row) for row in rows)


def _load_forget_index(executor: SqlExecutor, tenant_id: str, subject_ref: str) -> _ForgetIndex:
    index = _ForgetIndex()
    constraints = _forget_constraints_tx(executor, tenant_id, subject_ref)
    if not constraints:
        return index
    evidence_targets: list[str] = []
    for constraint in constraints:
        if constraint.target_kind == "memory":
            index.memory_ids.add(constraint.target_id)
        elif constraint.target_kind == "evidence":
            evidence_targets.append(constraint.target_id)
        elif constraint.target_kind == "type":
            index.type_targets.setdefault(constraint.target_id, set()).add(
                constraint.target_version
            )
        else:
            try:
                owner_service, source_kind, source_id = parse_source_identity(constraint.target_id)
            except ValueError:
                continue
            spans = index.source_targets.setdefault(
                source_identity_key(owner_service, source_kind, source_id), set()
            )
            if constraint.scope == FORGET_SCOPE_SOURCE:
                spans.add("")
            elif constraint.scope.startswith(FORGET_SPAN_SCOPE_PREFIX):
                spans.add(constraint.scope[len(FORGET_SPAN_SCOPE_PREFIX) :])
            else:
                spans.add("")
    # A recorded ForgetConstraint only takes read-path effect once its transition
    # is materialized: `add_forget_constraint` is the audit-only P2 path, while
    # `apply_forget` invalidates the target in the same transaction. Evidence that
    # is still valid therefore keeps its pre-P6 visibility.
    if evidence_targets:
        for batch in _id_batches(tuple(evidence_targets)):
            placeholders = ",".join("?" for _ in batch)
            rows = executor.execute(
                "SELECT evidence_id FROM personal_evidence "
                "WHERE tenant_id=? AND subject_ref=? AND valid_status<>'valid' "
                f"AND evidence_id IN ({placeholders})",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    *(executor.id_value(evidence_id) for evidence_id in batch),
                ),
            ).fetchall()
            index.evidence_ids.update(str(row["evidence_id"]) for row in rows)
    evidence_ids: set[str] = set(index.evidence_ids)
    for batch in _id_batches(tuple(index.memory_ids)):
        placeholders = ",".join("?" for _ in batch)
        rows = executor.execute(
            "SELECT memory_id,evidence_refs_json FROM personal_memories "
            "WHERE tenant_id=? AND subject_ref=? AND memory_id IN "
            f"({placeholders})",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                *(executor.id_value(memory_id) for memory_id in batch),
            ),
        ).fetchall()
        for row in rows:
            evidence_ids.update(
                str(item) for item in executor.json_result(row["evidence_refs_json"])
            )
    for batch in _id_batches(tuple(evidence_ids)):
        placeholders = ",".join("?" for _ in batch)
        rows = executor.execute(
            "SELECT e.evidence_id,e.source_span_ref,s.owner_service,s.source_kind,s.source_id "
            "FROM personal_evidence e JOIN personal_sources s "
            "ON s.tenant_id=e.tenant_id AND s.subject_ref=e.subject_ref "
            "AND s.source_ref_id=e.source_ref_id "
            "WHERE e.tenant_id=? AND e.subject_ref=? AND e.evidence_id IN "
            f"({placeholders})",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                *(executor.id_value(evidence_id) for evidence_id in batch),
            ),
        ).fetchall()
        for row in rows:
            index.add_span(
                str(row["owner_service"]),
                str(row["source_kind"]),
                str(row["source_id"]),
                str(row["source_span_ref"]),
            )
    index.evidence_ids.update(evidence_ids)
    _add_source_evidence_ids(executor, tenant_id, subject_ref, index)
    _add_evidence_memory_ids(executor, tenant_id, subject_ref, index)
    return index


def _add_source_evidence_ids(
    executor: SqlExecutor, tenant_id: str, subject_ref: str, index: _ForgetIndex
) -> None:
    """Resolve forgotten source constraints to the evidence rows they cover.

    A span constraint conservatively covers the whole source identity on the read
    path: an owner-defined span ref cannot always be mapped onto stored evidence
    rows, so the safe fallback is to exclude every row of that identity instead of
    risking re-injection of the forgotten range.
    """

    for identity in index.source_targets:
        try:
            owner_service, source_kind, source_id = parse_source_identity(identity)
        except ValueError:
            continue
        rows = executor.execute(
            "SELECT e.evidence_id FROM personal_evidence e JOIN personal_sources s "
            "ON s.tenant_id=e.tenant_id AND s.subject_ref=e.subject_ref "
            "AND s.source_ref_id=e.source_ref_id "
            "WHERE e.tenant_id=? AND e.subject_ref=? AND s.owner_service=? "
            "AND s.source_kind=? AND s.source_id=?",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                owner_service,
                source_kind,
                source_id,
            ),
        ).fetchall()
        index.evidence_ids.update(str(row["evidence_id"]) for row in rows)


def _add_evidence_memory_ids(
    executor: SqlExecutor, tenant_id: str, subject_ref: str, index: _ForgetIndex
) -> None:
    """Hide memories that cite evidence covered by another forget constraint.

    A forgotten evidence row or source span cannot be re-injected through a
    memory that reuses it, even when the memory itself was created later.
    """

    if not index.evidence_ids:
        return
    rows = executor.execute(
        "SELECT memory_id,evidence_refs_json FROM personal_memories "
        "WHERE tenant_id=? AND subject_ref=?",
        (executor.id_value(tenant_id), executor.id_value(subject_ref)),
    ).fetchall()
    for row in rows:
        refs = {str(item) for item in executor.json_result(row["evidence_refs_json"])}
        if refs & index.evidence_ids:
            index.memory_ids.add(str(row["memory_id"]))


class PersonalRepository:
    """Persistent Personal contracts backed by the selected business database."""

    def __init__(self, database: SqliteDatabase | PostgresDatabase) -> None:
        self.database = database

    def migrate(self) -> None:
        # Personal migrations share the business DB's immutable sequential ledger.
        BaseRepositorySet(self.database).migrate()

    def register_type(
        self,
        definition: TrustedPersonalTypeDefinition,
        *,
        context: TrustedPersonalContext,
    ) -> None:
        if not isinstance(definition, TrustedPersonalTypeDefinition):
            raise TypeError("only trusted Personal type definitions can be persisted")
        with self.database.transaction() as executor:
            executor.execute(
                "INSERT INTO personal_information_types(type_id,type_version,owner_service,"
                "payload_schema_json,allowed_operations_json,registered_tenant_id,registered_by,"
                "authorization_ref,authorization_version,audit_ref,registered_at,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(type_id,type_version) DO NOTHING",
                (
                    definition.type_id,
                    definition.type_version,
                    definition.owner_service,
                    executor.json_value(definition.schema_data()),
                    executor.json_value(definition.operations_data()),
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.actor_ref),
                    executor.id_value(context.authorization_ref),
                    context.authorization_version,
                    executor.id_value(context.audit_ref),
                    executor.date_value(context.received_at),
                    definition.schema_version,
                ),
            )
            existing = executor.execute(
                "SELECT owner_service,payload_schema_json,allowed_operations_json,schema_version "
                "FROM personal_information_types WHERE type_id=? AND type_version=?",
                (definition.type_id, definition.type_version),
            ).fetchone()
            if existing is None:
                raise RuntimeError("trusted Personal type registration did not persist")
            if (
                str(existing["owner_service"]) != definition.owner_service
                or executor.json_result(existing["payload_schema_json"]) != definition.schema_data()
                or executor.json_result(existing["allowed_operations_json"])
                != definition.operations_data()
                or str(existing["schema_version"]) != definition.schema_version
            ):
                raise PersonalTypeConflict("a registered type version is immutable")

    def get_type(self, type_id: str, type_version: int) -> TrustedPersonalTypeDefinition | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT owner_service,payload_schema_json,allowed_operations_json,schema_version "
                "FROM personal_information_types WHERE type_id=? AND type_version=?",
                (type_id, type_version),
            ).fetchone()
            if row is None:
                return None
            return _type_definition(
                type_id,
                type_version,
                owner_service=str(row["owner_service"]),
                schema=executor.json_result(row["payload_schema_json"]),
                operations=executor.json_result(row["allowed_operations_json"]),
                schema_version=str(row["schema_version"]),
            )

    def list_type_definitions(self) -> tuple[TrustedPersonalTypeDefinition, ...]:
        """Return every registered Personal type definition with its payload schema."""

        with self.database.transaction() as executor:
            rows = executor.execute(
                "SELECT type_id,type_version,owner_service,payload_schema_json,"
                "allowed_operations_json,schema_version FROM personal_information_types "
                "ORDER BY type_id,type_version"
            ).fetchall()
            return tuple(
                _type_definition(
                    str(row["type_id"]),
                    int(row["type_version"]),
                    owner_service=str(row["owner_service"]),
                    schema=executor.json_result(row["payload_schema_json"]),
                    operations=executor.json_result(row["allowed_operations_json"]),
                    schema_version=str(row["schema_version"]),
                )
                for row in rows
            )

    def list_type_versions(self) -> tuple[tuple[str, int], ...]:
        """Return each registered Personal type with its latest persisted version."""

        with self.database.transaction() as executor:
            rows = executor.execute(
                "SELECT type_id, MAX(type_version) AS type_version "
                "FROM personal_information_types GROUP BY type_id ORDER BY type_id"
            ).fetchall()
        return tuple((str(row["type_id"]), int(row["type_version"])) for row in rows)

    def add_source(self, source: SourceRef) -> SourceRef:
        with self.database.transaction() as executor:
            inserted = executor.execute(
                "INSERT INTO personal_sources(source_ref_id,tenant_id,subject_ref,owner_service,"
                "source_kind,source_id,source_version,access_scope,occurred_at,observed_at,"
                "source_updated_at,audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,owner_service,source_kind,source_id,"
                "source_version) "
                "DO NOTHING",
                (
                    executor.id_value(source.source_ref_id),
                    executor.id_value(source.tenant_id),
                    executor.id_value(source.subject_ref),
                    source.owner_service,
                    source.source_kind,
                    source.source_id,
                    source.source_version,
                    source.access_scope,
                    executor.date_value(source.occurred_at) if source.occurred_at else None,
                    executor.date_value(source.observed_at),
                    executor.date_value(source.source_updated_at)
                    if source.source_updated_at
                    else None,
                    executor.id_value(source.audit_ref),
                    source.schema_version,
                ),
            )
            if inserted.rowcount == 1:
                return source
            row = executor.execute(
                "SELECT source_ref_id,tenant_id,subject_ref,owner_service,source_kind,source_id,"
                "source_version,access_scope,occurred_at,observed_at,source_updated_at,audit_ref,"
                "schema_version FROM personal_sources WHERE tenant_id=? AND subject_ref=? "
                "AND owner_service=? AND source_kind=? AND source_id=? AND source_version=?",
                (
                    executor.id_value(source.tenant_id),
                    executor.id_value(source.subject_ref),
                    source.owner_service,
                    source.source_kind,
                    source.source_id,
                    source.source_version,
                ),
            ).fetchone()
            if row is None:
                raise RuntimeError("source uniqueness conflict did not resolve to a row")
            existing = _source_from_row(row)
            replay = replace(
                source,
                source_ref_id=existing.source_ref_id,
                observed_at=existing.observed_at,
                audit_ref=existing.audit_ref,
            )
            if existing != replay:
                raise SourceConflict("source identity and version are already registered")
            return existing

    @staticmethod
    def _source_tx(
        executor: SqlExecutor, tenant_id: str, subject_ref: str, source_ref_id: str
    ) -> SourceRef | None:
        row = executor.execute(
            "SELECT source_ref_id,tenant_id,subject_ref,owner_service,source_kind,source_id,"
            "source_version,access_scope,occurred_at,observed_at,source_updated_at,audit_ref,"
            "schema_version FROM personal_sources WHERE tenant_id=? AND subject_ref=? "
            "AND source_ref_id=?",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                executor.id_value(source_ref_id),
            ),
        ).fetchone()
        return _source_from_row(row) if row is not None else None

    def get_source(
        self,
        tenant_id: str,
        subject_ref: str,
        source_ref_id: str,
        *,
        include_forgotten: bool = False,
    ) -> SourceRef | None:
        with self.database.transaction() as executor:
            source = self._source_tx(executor, tenant_id, subject_ref, source_ref_id)
            if source is None or include_forgotten:
                return source
            index = _load_forget_index(executor, tenant_id, subject_ref)
            return None if index.source_hidden(source) else source

    def list_sources(
        self,
        tenant_id: str,
        subject_ref: str,
        source_ref_ids: tuple[str, ...],
        *,
        include_forgotten: bool = False,
    ) -> tuple[SourceRef, ...]:
        if not source_ref_ids:
            return ()
        sources: list[SourceRef] = []
        with self.database.transaction() as executor:
            index = (
                _ForgetIndex()
                if include_forgotten
                else _load_forget_index(executor, tenant_id, subject_ref)
            )
            for offset in range(0, len(source_ref_ids), 500):
                batch = source_ref_ids[offset : offset + 500]
                placeholders = ",".join("?" for _ in batch)
                rows = executor.execute(
                    "SELECT source_ref_id,tenant_id,subject_ref,owner_service,source_kind,"
                    "source_id,source_version,access_scope,occurred_at,observed_at,"
                    "source_updated_at,audit_ref,schema_version FROM personal_sources "
                    "WHERE tenant_id=? AND subject_ref=? AND source_ref_id IN "
                    f"({placeholders})",
                    (
                        executor.id_value(tenant_id),
                        executor.id_value(subject_ref),
                        *(executor.id_value(source_ref_id) for source_ref_id in batch),
                    ),
                ).fetchall()
                for row in rows:
                    source = _source_from_row(row)
                    if index.empty or not index.source_hidden(source):
                        sources.append(source)
        return tuple(sources)

    def add_evidence(self, evidence: Evidence) -> Evidence:
        with self.database.transaction() as executor:
            inserted = executor.execute(
                "INSERT INTO personal_evidence(evidence_id,tenant_id,subject_ref,source_ref_id,"
                "source_span_ref,relation,excerpt_or_digest,valid_status,version,registered_at,"
                "audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,source_ref_id,source_span_ref) DO NOTHING",
                (
                    executor.id_value(evidence.evidence_id),
                    executor.id_value(evidence.tenant_id),
                    executor.id_value(evidence.subject_ref),
                    executor.id_value(evidence.source_ref_id),
                    evidence.source_span_ref,
                    evidence.relation,
                    evidence.excerpt_or_digest,
                    evidence.valid_status,
                    evidence.version,
                    executor.date_value(evidence.registered_at),
                    executor.id_value(evidence.audit_ref),
                    evidence.schema_version,
                ),
            )
            if inserted.rowcount == 1:
                return evidence
            row = executor.execute(
                "SELECT evidence_id,tenant_id,subject_ref,source_ref_id,source_span_ref,relation,"
                "excerpt_or_digest,valid_status,version,registered_at,audit_ref,schema_version "
                "FROM personal_evidence WHERE tenant_id=? AND subject_ref=? AND source_ref_id=? "
                "AND source_span_ref=?",
                (
                    executor.id_value(evidence.tenant_id),
                    executor.id_value(evidence.subject_ref),
                    executor.id_value(evidence.source_ref_id),
                    evidence.source_span_ref,
                ),
            ).fetchone()
            if row is None:
                raise RuntimeError("evidence uniqueness conflict did not resolve to a row")
            existing = _evidence_from_row(row)
            replay = replace(
                evidence,
                evidence_id=existing.evidence_id,
                registered_at=existing.registered_at,
                audit_ref=existing.audit_ref,
            )
            if existing != replay:
                raise EvidenceConflict("source span is already registered as evidence")
            return existing

    @staticmethod
    def _evidence_tx(
        executor: SqlExecutor, tenant_id: str, subject_ref: str, evidence_id: str
    ) -> Evidence | None:
        row = executor.execute(
            "SELECT evidence_id,tenant_id,subject_ref,source_ref_id,source_span_ref,relation,"
            "excerpt_or_digest,valid_status,version,registered_at,audit_ref,schema_version "
            "FROM personal_evidence WHERE tenant_id=? AND subject_ref=? AND evidence_id=?",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                executor.id_value(evidence_id),
            ),
        ).fetchone()
        return _evidence_from_row(row) if row is not None else None

    def get_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        evidence_id: str,
        *,
        include_forgotten: bool = False,
    ) -> Evidence | None:
        with self.database.transaction() as executor:
            evidence = self._evidence_tx(executor, tenant_id, subject_ref, evidence_id)
            if evidence is None or include_forgotten:
                return evidence
            index = _load_forget_index(executor, tenant_id, subject_ref)
            if index.empty:
                return evidence
            source = self._source_tx(executor, tenant_id, subject_ref, evidence.source_ref_id)
            if index.evidence_hidden(
                evidence_id=evidence.evidence_id,
                source_span_ref=evidence.source_span_ref,
                source=source,
            ):
                return None
            return evidence

    @staticmethod
    def _evidence_search_raw_tx(
        executor: SqlExecutor,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        after: tuple[str, str] | None,
        fetch: int,
    ) -> tuple[Evidence, ...]:
        conditions = " AND ".join("LOWER(excerpt_or_digest) LIKE ?" for _ in keywords)
        cursor_condition = ""
        cursor_values: tuple[str, ...] = ()
        if after is not None:
            registered_at, evidence_id = after
            if not registered_at or not evidence_id:
                raise ValueError("evidence search cursor values must be non-empty")
            cursor_condition = " AND (registered_at < ? OR (registered_at = ? AND evidence_id > ?))"
            cursor_values = (registered_at, registered_at, evidence_id)
        rows = executor.execute(
            "SELECT evidence_id,tenant_id,subject_ref,source_ref_id,source_span_ref,relation,"
            "excerpt_or_digest,valid_status,version,registered_at,audit_ref,schema_version "
            "FROM personal_evidence WHERE tenant_id=? AND subject_ref=? AND "
            f"{conditions}{cursor_condition} "
            "ORDER BY registered_at DESC,evidence_id ASC LIMIT ?",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                *(f"%{keyword.casefold()}%" for keyword in keywords),
                *cursor_values,
                fetch,
            ),
        ).fetchall()
        return tuple(_evidence_from_row(row) for row in rows)

    def search_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        after: tuple[str, str] | None,
        limit: int,
        include_forgotten: bool = False,
    ) -> EvidenceSearchPage:
        _require_read_limit(limit)
        if not keywords or any(not keyword or len(keyword) > 128 for keyword in keywords):
            return EvidenceSearchPage((), None)
        with self.database.transaction() as executor:
            if include_forgotten:
                rows = self._evidence_search_raw_tx(
                    executor, tenant_id, subject_ref, keywords, after=after, fetch=limit + 1
                )
                items = rows[:limit]
                cursor = (
                    (items[-1].registered_at, items[-1].evidence_id)
                    if len(rows) > limit and items
                    else None
                )
                return EvidenceSearchPage(items, cursor)
            index = _load_forget_index(executor, tenant_id, subject_ref)
            if index.empty:
                rows = self._evidence_search_raw_tx(
                    executor, tenant_id, subject_ref, keywords, after=after, fetch=limit + 1
                )
                items = rows[:limit]
                cursor = (
                    (items[-1].registered_at, items[-1].evidence_id)
                    if len(rows) > limit and items
                    else None
                )
                return EvidenceSearchPage(items, cursor)
            collected: list[Evidence] = []
            cursor_after = after
            next_cursor: tuple[str, str] | None = None
            has_more = False
            for _ in range(_MAX_EVIDENCE_SEARCH_PAGES):
                page = self._evidence_search_raw_tx(
                    executor,
                    tenant_id,
                    subject_ref,
                    keywords,
                    after=cursor_after,
                    fetch=limit + 1,
                )
                if not page:
                    has_more = False
                    break
                for evidence in page:
                    cursor_after = (evidence.registered_at, evidence.evidence_id)
                    source = self._source_tx(
                        executor, tenant_id, subject_ref, evidence.source_ref_id
                    )
                    if index.evidence_hidden(
                        evidence_id=evidence.evidence_id,
                        source_span_ref=evidence.source_span_ref,
                        source=source,
                    ):
                        continue
                    collected.append(evidence)
                    if len(collected) == limit:
                        next_cursor = cursor_after
                    elif len(collected) > limit:
                        collected.pop()
                        has_more = True
                        break
                if has_more:
                    break
                if len(page) < limit + 1:
                    break
            else:
                has_more = True
            if has_more and next_cursor is None:
                next_cursor = cursor_after
            items = tuple(collected[:limit])
            return EvidenceSearchPage(items, next_cursor if has_more and items else None)

    def invalidate_source_version_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        owner_service: str,
        source_kind: str,
        source_id: str,
        source_version: str,
        *,
        audit_ref: str,
    ) -> None:
        with self.database.transaction() as executor:
            executor.execute(
                "UPDATE personal_evidence SET valid_status='invalidated', version=version+1, "
                "audit_ref=? WHERE tenant_id=? AND subject_ref=? AND valid_status<>'invalidated' "
                "AND source_ref_id IN (SELECT source_ref_id FROM personal_sources WHERE "
                "tenant_id=? AND subject_ref=? AND owner_service=? AND source_kind=? AND "
                "source_id=? AND source_version=?)",
                (
                    executor.id_value(audit_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    owner_service,
                    source_kind,
                    source_id,
                    source_version,
                ),
            )

    def invalidate_stale_source_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        owner_service: str,
        source_kind: str,
        source_id: str,
        current_source_version: str,
        *,
        audit_ref: str,
    ) -> None:
        with self.database.transaction() as executor:
            executor.execute(
                "UPDATE personal_evidence SET valid_status='invalidated', version=version+1, "
                "audit_ref=? WHERE tenant_id=? AND subject_ref=? AND valid_status<>'invalidated' "
                "AND source_ref_id IN (SELECT source_ref_id FROM personal_sources WHERE "
                "tenant_id=? AND subject_ref=? AND owner_service=? AND source_kind=? AND "
                "source_id=? AND source_version<>?)",
                (
                    executor.id_value(audit_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    owner_service,
                    source_kind,
                    source_id,
                    current_source_version,
                ),
            )

    def invalidate_account_snapshot_evidence(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        owner_service: str,
        active_binding_ids: tuple[str, ...],
        audit_ref: str,
    ) -> int:
        """Invalidate evidence read from account connections that are no longer current."""

        conditions = ""
        binding_parameters: list[Any] = []
        if active_binding_ids:
            conditions = (
                " AND NOT (" + " OR ".join("source_id LIKE ?" for _ in active_binding_ids) + ")"
            )
            binding_parameters = [f"{binding_id}:%" for binding_id in sorted(active_binding_ids)]
        with self.database.transaction() as executor:
            invalidated = executor.execute(
                "UPDATE personal_evidence SET valid_status='invalidated', "
                "version=version+1, audit_ref=? WHERE tenant_id=? AND subject_ref=? "
                "AND valid_status<>'invalidated' AND source_ref_id IN ("
                "SELECT source_ref_id FROM personal_sources WHERE tenant_id=? "
                "AND subject_ref=? AND owner_service=?" + conditions + ")",
                (
                    executor.id_value(audit_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    owner_service,
                    *binding_parameters,
                ),
            )
            return int(invalidated.rowcount)

    def get_source_event_progress(
        self, tenant_id: str, subject_ref: str, owner_service: str, event_id: str
    ) -> PersonalEventProgress | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT schema_version,tenant_id,subject_ref,owner_service,event_id,source_kind,"
                "source_id,source_version,outbox_sequence,subject_sequence,event_status,evidence_status,"
                "evidence_id,analysis_status,consumed_at,audit_ref "
                "FROM personal_source_event_progress WHERE tenant_id=? AND subject_ref=? "
                "AND owner_service=? AND event_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    owner_service,
                    executor.id_value(event_id),
                ),
            ).fetchone()
            return _event_progress_from_row(row) if row is not None else None

    def get_source_event_cursor(
        self, tenant_id: str, subject_ref: str, owner_service: str
    ) -> PersonalEventCursor | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT tenant_id,subject_ref,owner_service,last_outbox_sequence,"
                "last_subject_sequence,last_event_id,updated_at,audit_ref "
                "FROM personal_source_event_cursors WHERE tenant_id=? AND subject_ref=? "
                "AND owner_service=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    owner_service,
                ),
            ).fetchone()
            return _event_cursor_from_row(row) if row is not None else None

    def initialize_source_event_cursor(self, cursor: PersonalEventCursor) -> None:
        with self.database.transaction() as executor:
            executor.execute(
                "INSERT INTO personal_source_event_cursors(tenant_id,subject_ref,owner_service,"
                "last_outbox_sequence,last_subject_sequence,last_event_id,updated_at,audit_ref,"
                "schema_version) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(tenant_id,subject_ref,"
                "owner_service) DO NOTHING",
                (
                    executor.id_value(cursor.tenant_id),
                    executor.id_value(cursor.subject_ref),
                    cursor.owner_service,
                    cursor.last_outbox_sequence,
                    cursor.last_subject_sequence,
                    executor.id_value(cursor.last_event_id) if cursor.last_event_id else None,
                    executor.date_value(cursor.updated_at),
                    executor.id_value(cursor.audit_ref),
                    "1.0",
                ),
            )

    def record_source_event_progress(self, progress: PersonalEventProgress) -> None:
        self.commit_source_event_progress(progress)

    def commit_source_event_progress(
        self,
        progress: PersonalEventProgress,
        *,
        source: SourceRef | None = None,
        evidence: Evidence | None = None,
        invalidate_source_version: str | None = None,
        invalidate_stale_source_version: str | None = None,
    ) -> Evidence | None:
        if (source is None) != (evidence is None):
            raise ValueError("source and evidence must be supplied together")
        with self.database.transaction() as executor:
            existing = executor.execute(
                "SELECT schema_version,tenant_id,subject_ref,owner_service,event_id,source_kind,"
                "source_id,source_version,outbox_sequence,subject_sequence,event_status,evidence_status,"
                "evidence_id,analysis_status,consumed_at,audit_ref "
                "FROM personal_source_event_progress WHERE tenant_id=? AND subject_ref=? "
                "AND owner_service=? AND event_id=?",
                (
                    executor.id_value(progress.tenant_id),
                    executor.id_value(progress.subject_ref),
                    progress.owner_service,
                    executor.id_value(progress.event_id),
                ),
            ).fetchone()
            if existing is not None:
                persisted = _event_progress_from_row(existing)
                replay = (
                    replace(progress, evidence_id=persisted.evidence_id)
                    if evidence is not None
                    else progress
                )
                if not _same_event_progress(persisted, replay):
                    raise SourceEventConflict("source event progress is immutable")
                if persisted.evidence_id is None:
                    return None
                row = executor.execute(
                    "SELECT evidence_id,tenant_id,subject_ref,source_ref_id,source_span_ref,"
                    "relation,excerpt_or_digest,valid_status,version,registered_at,audit_ref,"
                    "schema_version FROM personal_evidence WHERE tenant_id=? AND subject_ref=? "
                    "AND evidence_id=?",
                    (
                        executor.id_value(progress.tenant_id),
                        executor.id_value(progress.subject_ref),
                        executor.id_value(persisted.evidence_id),
                    ),
                ).fetchone()
                return _evidence_from_row(row) if row is not None else None

            cursor = executor.execute(
                "SELECT last_outbox_sequence,last_subject_sequence FROM "
                "personal_source_event_cursors WHERE tenant_id=? AND subject_ref=? "
                "AND owner_service=?",
                (
                    executor.id_value(progress.tenant_id),
                    executor.id_value(progress.subject_ref),
                    progress.owner_service,
                ),
            ).fetchone()
            expected_subject_sequence = int(cursor["last_subject_sequence"]) + 1 if cursor else 1
            # Deleting a Session drops its committed message events and leaves an
            # invalidation tombstone, so a forward gap may legitimately precede a
            # tombstone. The removed messages never arrive; the cursor skips them.
            skipped_deleted_messages = (
                progress.evidence_status == "invalidated"
                and progress.subject_sequence > expected_subject_sequence
            )
            if (
                not skipped_deleted_messages
                and progress.subject_sequence != expected_subject_sequence
            ) or (
                cursor is not None
                and progress.outbox_sequence <= int(cursor["last_outbox_sequence"])
            ):
                raise OutOfOrderSourceEvent(
                    f"expected subject sequence {expected_subject_sequence}, "
                    f"received {progress.subject_sequence}"
                )
            persisted_progress, persisted_evidence = _persist_event_in_transaction(
                executor,
                progress,
                source=source,
                evidence=evidence,
                invalidate_source_version=invalidate_source_version,
                invalidate_stale_source_version=invalidate_stale_source_version,
            )
            executor.execute(
                "INSERT INTO personal_source_event_cursors(tenant_id,subject_ref,owner_service,"
                "last_outbox_sequence,last_subject_sequence,last_event_id,updated_at,audit_ref,"
                "schema_version) VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(tenant_id,subject_ref,"
                "owner_service) DO UPDATE SET last_outbox_sequence=excluded.last_outbox_sequence,"
                "last_subject_sequence=excluded.last_subject_sequence,last_event_id=excluded.last_event_id,"
                "updated_at=excluded.updated_at,audit_ref=excluded.audit_ref",
                (
                    executor.id_value(persisted_progress.tenant_id),
                    executor.id_value(persisted_progress.subject_ref),
                    persisted_progress.owner_service,
                    persisted_progress.outbox_sequence,
                    persisted_progress.subject_sequence,
                    executor.id_value(persisted_progress.event_id),
                    executor.date_value(persisted_progress.consumed_at),
                    executor.id_value(persisted_progress.audit_ref),
                    persisted_progress.schema_version,
                ),
            )
            return persisted_evidence

    def get_history_cursor(
        self, tenant_id: str, subject_ref: str, owner_service: str
    ) -> PersonalHistoryCursor | None:
        with self.database.transaction() as executor:
            row = _select_history_cursor(executor, tenant_id, subject_ref, owner_service)
            return _history_cursor_from_row(row) if row is not None else None

    def initialize_history_cursor(self, cursor: PersonalHistoryCursor) -> None:
        with self.database.transaction() as executor:
            executor.execute(
                "INSERT INTO personal_history_backfill_cursors(tenant_id,subject_ref,owner_service,"
                "anchor_outbox_sequence,anchor_settings_version,last_outbox_sequence,"
                "last_subject_sequence,last_event_id,updated_at,audit_ref,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(tenant_id,subject_ref,owner_service) "
                "DO NOTHING",
                (
                    executor.id_value(cursor.tenant_id),
                    executor.id_value(cursor.subject_ref),
                    cursor.owner_service,
                    cursor.anchor_outbox_sequence,
                    cursor.anchor_settings_version,
                    cursor.last_outbox_sequence,
                    cursor.last_subject_sequence,
                    executor.id_value(cursor.last_event_id) if cursor.last_event_id else None,
                    executor.date_value(cursor.updated_at),
                    executor.id_value(cursor.audit_ref),
                    "1.0",
                ),
            )

    def commit_history_event_progress(
        self,
        progress: PersonalEventProgress,
        *,
        anchor_outbox_sequence: int,
        source: SourceRef | None = None,
        evidence: Evidence | None = None,
        invalidate_source_version: str | None = None,
        invalidate_stale_source_version: str | None = None,
    ) -> Evidence | None:
        if (source is None) != (evidence is None):
            raise ValueError("source and evidence must be supplied together")
        with self.database.transaction() as executor:
            cursor = _select_history_cursor(
                executor, progress.tenant_id, progress.subject_ref, progress.owner_service
            )
            if cursor is None:
                raise SourceEventConflict("history backfill cursor is not initialized")
            if int(cursor["anchor_outbox_sequence"]) != anchor_outbox_sequence:
                raise SourceEventConflict("history backfill anchor does not match the cursor")
            existing = executor.execute(
                "SELECT schema_version,tenant_id,subject_ref,owner_service,event_id,source_kind,"
                "source_id,source_version,outbox_sequence,subject_sequence,event_status,evidence_status,"
                "evidence_id,analysis_status,consumed_at,audit_ref "
                "FROM personal_source_event_progress WHERE tenant_id=? AND subject_ref=? "
                "AND owner_service=? AND event_id=?",
                (
                    executor.id_value(progress.tenant_id),
                    executor.id_value(progress.subject_ref),
                    progress.owner_service,
                    executor.id_value(progress.event_id),
                ),
            ).fetchone()
            if existing is not None:
                persisted = _event_progress_from_row(existing)
                _advance_history_cursor(
                    executor,
                    persisted,
                    anchor_outbox_sequence=int(cursor["anchor_outbox_sequence"]),
                    anchor_settings_version=int(cursor["anchor_settings_version"]),
                    updated_at=progress.consumed_at,
                    audit_ref=progress.audit_ref,
                )
                if persisted.evidence_id is None:
                    return None
                row = executor.execute(
                    "SELECT evidence_id,tenant_id,subject_ref,source_ref_id,source_span_ref,"
                    "relation,excerpt_or_digest,valid_status,version,registered_at,audit_ref,"
                    "schema_version FROM personal_evidence WHERE tenant_id=? AND subject_ref=? "
                    "AND evidence_id=?",
                    (
                        executor.id_value(progress.tenant_id),
                        executor.id_value(progress.subject_ref),
                        executor.id_value(persisted.evidence_id),
                    ),
                ).fetchone()
                return _evidence_from_row(row) if row is not None else None

            if (
                progress.outbox_sequence <= int(cursor["last_outbox_sequence"])
                or progress.outbox_sequence > anchor_outbox_sequence
            ):
                raise OutOfOrderSourceEvent(
                    f"history backfill expected a sequence after "
                    f"{cursor['last_outbox_sequence']} up to {anchor_outbox_sequence}, "
                    f"received {progress.outbox_sequence}"
                )
            persisted_progress, persisted_evidence = _persist_event_in_transaction(
                executor,
                progress,
                source=source,
                evidence=evidence,
                invalidate_source_version=invalidate_source_version,
                invalidate_stale_source_version=invalidate_stale_source_version,
            )
            _advance_history_cursor(
                executor,
                persisted_progress,
                anchor_outbox_sequence=int(cursor["anchor_outbox_sequence"]),
                anchor_settings_version=int(cursor["anchor_settings_version"]),
                updated_at=persisted_progress.consumed_at,
                audit_ref=persisted_progress.audit_ref,
            )
            return persisted_evidence

    def add_task(self, task: PersonalTask) -> None:
        with self.database.transaction() as executor:
            for source_version_ref in task.source_scope:
                source_row = executor.execute(
                    "SELECT source_version FROM personal_sources WHERE tenant_id=? "
                    "AND subject_ref=? AND source_ref_id=?",
                    (
                        executor.id_value(task.tenant_id),
                        executor.id_value(task.subject_ref),
                        executor.id_value(source_version_ref.source_ref_id),
                    ),
                ).fetchone()
                if (
                    source_row is None
                    or str(source_row["source_version"]) != source_version_ref.source_version
                ):
                    raise SourceConflict(
                        "AnalysisTask references a missing or changed source version"
                    )
            for evidence_version_ref in task.exact_evidence_refs:
                evidence_row = executor.execute(
                    "SELECT version FROM personal_evidence WHERE tenant_id=? AND subject_ref=? "
                    "AND evidence_id=?",
                    (
                        executor.id_value(task.tenant_id),
                        executor.id_value(task.subject_ref),
                        executor.id_value(evidence_version_ref.evidence_id),
                    ),
                ).fetchone()
                if (
                    evidence_row is None
                    or int(evidence_row["version"]) != evidence_version_ref.version
                ):
                    raise EvidenceConflict(
                        "AnalysisTask references a missing or changed evidence version"
                    )
            index = _load_forget_index(executor, task.tenant_id, task.subject_ref)
            if not index.empty:
                for source_version_ref in task.source_scope:
                    source = self._source_tx(
                        executor,
                        task.tenant_id,
                        task.subject_ref,
                        source_version_ref.source_ref_id,
                    )
                    if source is not None and index.source_blocked(source):
                        raise ForgetBlocked("AnalysisTask references a forgotten source")
                for evidence_version_ref in task.exact_evidence_refs:
                    evidence = self._evidence_tx(
                        executor,
                        task.tenant_id,
                        task.subject_ref,
                        evidence_version_ref.evidence_id,
                    )
                    if evidence is None:
                        continue
                    source = self._source_tx(
                        executor,
                        task.tenant_id,
                        task.subject_ref,
                        evidence.source_ref_id,
                    )
                    if index.evidence_hidden(
                        evidence_id=evidence.evidence_id,
                        source_span_ref=evidence.source_span_ref,
                        source=source,
                    ):
                        raise ForgetBlocked("AnalysisTask references forgotten evidence")
            executor.execute(
                "INSERT INTO personal_tasks(task_id,tenant_id,subject_ref,task_kind,"
                "workflow_profile_ref,workflow_profile_version,trigger_source,source_scope_json,"
                "exact_evidence_refs_json,authorization_ref,authorization_version,"
                "budget_snapshot_json,status,attempt,receipt_refs_json,linked_query_id,linked_run_id,"
                "result_ref,version,created_at,updated_at,audit_ref,schema_version) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    executor.id_value(task.task_id),
                    executor.id_value(task.tenant_id),
                    executor.id_value(task.subject_ref),
                    task.task_kind,
                    task.workflow_profile_ref,
                    task.workflow_profile_version,
                    task.trigger_source,
                    executor.json_value(
                        [
                            {
                                "source_ref_id": ref.source_ref_id,
                                "source_version": ref.source_version,
                            }
                            for ref in task.source_scope
                        ]
                    ),
                    executor.json_value(
                        [
                            {"evidence_id": ref.evidence_id, "version": ref.version}
                            for ref in task.exact_evidence_refs
                        ]
                    ),
                    executor.id_value(task.authorization_ref),
                    task.authorization_version,
                    executor.json_value(task.budget_snapshot),
                    task.status,
                    task.attempt,
                    executor.json_value(task.receipt_refs),
                    executor.id_value(task.linked_query_id) if task.linked_query_id else None,
                    executor.id_value(task.linked_run_id) if task.linked_run_id else None,
                    task.result_ref,
                    task.version,
                    executor.date_value(task.created_at),
                    executor.date_value(task.updated_at),
                    executor.id_value(task.audit_ref),
                    task.schema_version,
                ),
            )

    def get_task(self, tenant_id: str, subject_ref: str, task_id: str) -> PersonalTask | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT task_id,tenant_id,subject_ref,task_kind,workflow_profile_ref,"
                "workflow_profile_version,trigger_source,source_scope_json,exact_evidence_refs_json,"
                "authorization_ref,authorization_version,budget_snapshot_json,status,attempt,"
                "receipt_refs_json,linked_query_id,linked_run_id,result_ref,version,created_at,"
                "updated_at,audit_ref,schema_version FROM personal_tasks WHERE tenant_id=? "
                "AND subject_ref=? AND task_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(task_id),
                ),
            ).fetchone()
            return _task_from_row(row, executor) if row is not None else None

    def add_forget_constraint(
        self, context: TrustedPersonalContext, constraint: ForgetConstraint
    ) -> PersistedForgetConstraint:
        if not isinstance(context, TrustedPersonalContext):
            raise TypeError("forget persistence requires a trusted host context")
        persisted = PersistedForgetConstraint(
            schema_version=constraint.schema_version,
            constraint_id=constraint.constraint_id,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            target_kind=constraint.target_kind,
            target_id=constraint.target_id,
            target_version=constraint.target_version,
            scope=constraint.scope,
            operation_key=constraint.operation_key,
            version=constraint.version,
            created_at=context.received_at,
            actor_ref=context.actor_ref,
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            delegation_ref=context.delegation_ref,
            audit_ref=context.audit_ref,
        )
        with self.database.transaction() as executor:
            inserted = executor.execute(
                "INSERT INTO personal_forget_constraints(constraint_id,tenant_id,subject_ref,"
                "target_kind,target_id,target_version,scope,operation_key,version,created_at,"
                "actor_ref,authorization_ref,authorization_version,delegation_ref,audit_ref,"
                "schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(tenant_id,subject_ref,operation_key) "
                "DO NOTHING",
                (
                    executor.id_value(persisted.constraint_id),
                    executor.id_value(persisted.tenant_id),
                    executor.id_value(persisted.subject_ref),
                    persisted.target_kind,
                    persisted.target_id,
                    persisted.target_version,
                    persisted.scope,
                    persisted.operation_key,
                    persisted.version,
                    executor.date_value(persisted.created_at),
                    executor.id_value(persisted.actor_ref),
                    executor.id_value(persisted.authorization_ref),
                    persisted.authorization_version,
                    executor.id_value(persisted.delegation_ref)
                    if persisted.delegation_ref is not None
                    else None,
                    executor.id_value(persisted.audit_ref),
                    persisted.schema_version,
                ),
            )
            if inserted.rowcount == 1:
                return persisted
            row = executor.execute(
                "SELECT constraint_id,tenant_id,subject_ref,target_kind,target_id,target_version,"
                "scope,operation_key,version,created_at,actor_ref,authorization_ref,"
                "authorization_version,delegation_ref,audit_ref,schema_version "
                "FROM personal_forget_constraints "
                "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
                (
                    executor.id_value(persisted.tenant_id),
                    executor.id_value(persisted.subject_ref),
                    persisted.operation_key,
                ),
            ).fetchone()
            if row is None:
                raise ForgetConflict("forget operation key was reused with different content")
            existing = _forget_from_row(row)
            if not _same_forget_request(existing, constraint):
                raise ForgetConflict("forget operation key was reused with different content")
            return existing

    def get_forget_constraint(
        self, tenant_id: str, subject_ref: str, constraint_id: str
    ) -> PersistedForgetConstraint | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT constraint_id,tenant_id,subject_ref,target_kind,target_id,target_version,"
                "scope,operation_key,version,created_at,actor_ref,authorization_ref,"
                "authorization_version,delegation_ref,audit_ref,schema_version "
                "FROM personal_forget_constraints "
                "WHERE tenant_id=? AND subject_ref=? AND constraint_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(constraint_id),
                ),
            ).fetchone()
            return _forget_from_row(row) if row is not None else None

    def get_forget_constraint_by_operation_key(
        self, tenant_id: str, subject_ref: str, operation_key: str
    ) -> PersistedForgetConstraint | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT constraint_id,tenant_id,subject_ref,target_kind,target_id,target_version,"
                "scope,operation_key,version,created_at,actor_ref,authorization_ref,"
                "authorization_version,delegation_ref,audit_ref,schema_version "
                "FROM personal_forget_constraints "
                "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    operation_key,
                ),
            ).fetchone()
            return _forget_from_row(row) if row is not None else None

    def list_forget_constraints(
        self, tenant_id: str, subject_ref: str
    ) -> tuple[PersistedForgetConstraint, ...]:
        with self.database.transaction() as executor:
            return _forget_constraints_tx(executor, tenant_id, subject_ref)

    @staticmethod
    def _insert_forget_constraint_tx(
        executor: SqlExecutor, persisted: PersistedForgetConstraint
    ) -> None:
        inserted = executor.execute(
            "INSERT INTO personal_forget_constraints(constraint_id,tenant_id,subject_ref,"
            "target_kind,target_id,target_version,scope,operation_key,version,created_at,"
            "actor_ref,authorization_ref,authorization_version,delegation_ref,audit_ref,"
            "schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(tenant_id,subject_ref,operation_key) DO NOTHING",
            (
                executor.id_value(persisted.constraint_id),
                executor.id_value(persisted.tenant_id),
                executor.id_value(persisted.subject_ref),
                persisted.target_kind,
                persisted.target_id,
                persisted.target_version,
                persisted.scope,
                persisted.operation_key,
                persisted.version,
                executor.date_value(persisted.created_at),
                executor.id_value(persisted.actor_ref),
                executor.id_value(persisted.authorization_ref),
                persisted.authorization_version,
                executor.id_value(persisted.delegation_ref)
                if persisted.delegation_ref is not None
                else None,
                executor.id_value(persisted.audit_ref),
                persisted.schema_version,
            ),
        )
        if inserted.rowcount != 1:
            raise ForgetConflict("forget operation key was reused with different content")

    def apply_forget(
        self, context: TrustedPersonalContext, constraint: ForgetConstraint
    ) -> ForgetApplication:
        if not isinstance(context, TrustedPersonalContext):
            raise TypeError("forget application requires a trusted host context")
        persisted = PersistedForgetConstraint(
            schema_version=constraint.schema_version,
            constraint_id=constraint.constraint_id,
            tenant_id=context.tenant_id,
            subject_ref=context.subject_ref,
            target_kind=constraint.target_kind,
            target_id=constraint.target_id,
            target_version=constraint.target_version,
            scope=constraint.scope,
            operation_key=constraint.operation_key,
            version=constraint.version,
            created_at=context.received_at,
            actor_ref=context.actor_ref,
            authorization_ref=context.authorization_ref,
            authorization_version=context.authorization_version,
            delegation_ref=context.delegation_ref,
            audit_ref=context.audit_ref,
        )
        with self.database.transaction() as executor:
            replay_row = executor.execute(
                "SELECT constraint_id,tenant_id,subject_ref,target_kind,target_id,target_version,"
                "scope,operation_key,version,created_at,actor_ref,authorization_ref,"
                "authorization_version,delegation_ref,audit_ref,schema_version "
                "FROM personal_forget_constraints "
                "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    constraint.operation_key,
                ),
            ).fetchone()
            if replay_row is not None:
                existing = _forget_from_row(replay_row)
                if not _same_forget_request(existing, constraint):
                    raise ForgetConflict("forget operation key was reused with different content")
                return ForgetApplication(existing, False)
            duplicate_row = executor.execute(
                "SELECT constraint_id,tenant_id,subject_ref,target_kind,target_id,target_version,"
                "scope,operation_key,version,created_at,actor_ref,authorization_ref,"
                "authorization_version,delegation_ref,audit_ref,schema_version "
                "FROM personal_forget_constraints WHERE tenant_id=? AND subject_ref=? "
                "AND target_kind=? AND target_id=? AND target_version=? AND scope=?",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    constraint.target_kind,
                    constraint.target_id,
                    constraint.target_version,
                    constraint.scope,
                ),
            ).fetchone()
            if duplicate_row is not None:
                return ForgetApplication(_forget_from_row(duplicate_row), False)
            self._insert_forget_constraint_tx(executor, persisted)
            revoked, invalidated, cancelled = self._apply_forget_effects_tx(
                executor, context, persisted
            )
            stored_row = executor.execute(
                "SELECT constraint_id,tenant_id,subject_ref,target_kind,target_id,target_version,"
                "scope,operation_key,version,created_at,actor_ref,authorization_ref,"
                "authorization_version,delegation_ref,audit_ref,schema_version "
                "FROM personal_forget_constraints "
                "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    constraint.operation_key,
                ),
            ).fetchone()
            if stored_row is None:
                raise RuntimeError("Personal Forget constraint did not persist")
            return ForgetApplication(
                _forget_from_row(stored_row),
                True,
                tuple(revoked),
                tuple(invalidated),
                tuple(cancelled),
            )

    def _apply_forget_effects_tx(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        constraint: PersistedForgetConstraint,
    ) -> tuple[list[str], list[str], list[str]]:
        revoked: list[str] = []
        invalidated: list[str] = []
        target_version = constraint.target_version
        if constraint.target_kind == "memory":
            row = executor.execute(
                "SELECT version FROM personal_memories WHERE tenant_id=? AND subject_ref=? "
                "AND memory_id=?",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.id_value(constraint.target_id),
                ),
            ).fetchone()
            if row is None:
                raise VersionConflict(current_version=None)
            current_version = int(row["version"])
            if str(current_version) != constraint.target_version:
                raise VersionConflict(current_version=current_version)
            revoked = self._revoke_memories_tx(
                executor,
                context,
                (constraint.target_id,),
                operation_key=constraint.operation_key,
                expected_version=int(constraint.target_version),
            )
        elif constraint.target_kind == "evidence":
            invalidated = self._invalidate_evidence_ids_tx(
                executor, context, (constraint.target_id,)
            )
        elif constraint.target_kind == "source":
            owner_service, source_kind, source_id = parse_source_identity(constraint.target_id)
            span: str | None = None
            if constraint.scope.startswith(FORGET_SPAN_SCOPE_PREFIX):
                span = constraint.scope[len(FORGET_SPAN_SCOPE_PREFIX) :]
            evidence_ids = self._source_evidence_ids_tx(
                executor,
                context,
                owner_service,
                source_kind,
                source_id,
                source_span_ref=span,
            )
            invalidated = self._invalidate_evidence_ids_tx(executor, context, evidence_ids)
        elif constraint.target_kind == "type":
            query = (
                "SELECT memory_id FROM personal_memories WHERE tenant_id=? AND subject_ref=? "
                "AND type_id=? AND status<>'revoked'"
            )
            values: list[Any] = [
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
                constraint.target_id,
            ]
            if target_version != "*":
                query += " AND type_version=?"
                values.append(int(target_version))
            rows = executor.execute(query, tuple(values)).fetchall()
            revoked = self._revoke_memories_tx(
                executor,
                context,
                tuple(str(row["memory_id"]) for row in rows),
                operation_key=constraint.operation_key,
            )
        cancelled = self._cancel_tasks_tx(executor, context)
        return revoked, invalidated, cancelled

    def _revoke_memories_tx(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        memory_ids: tuple[str, ...],
        *,
        operation_key: str,
        expected_version: int | None = None,
    ) -> list[str]:
        revoked: list[str] = []
        now = _utc_now_iso()
        for memory_id in memory_ids:
            row = executor.execute(
                "SELECT version,status FROM personal_memories WHERE tenant_id=? "
                "AND subject_ref=? AND memory_id=?",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.id_value(memory_id),
                ),
            ).fetchone()
            if row is None:
                if expected_version is not None:
                    raise VersionConflict(current_version=None)
                continue
            version = int(row["version"])
            if expected_version is not None and version != expected_version:
                raise VersionConflict(current_version=version)
            if str(row["status"]) == "revoked":
                continue
            updated = executor.execute(
                "UPDATE personal_memories SET status='revoked',version=?,updated_at=?,"
                "audit_ref=? WHERE tenant_id=? AND subject_ref=? AND memory_id=? AND version=?",
                (
                    version + 1,
                    executor.date_value(now),
                    executor.id_value(context.audit_ref),
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.id_value(memory_id),
                    version,
                ),
            )
            if updated.rowcount != 1:
                if expected_version is not None:
                    current = executor.execute(
                        "SELECT version FROM personal_memories WHERE tenant_id=? "
                        "AND subject_ref=? AND memory_id=?",
                        (
                            executor.id_value(context.tenant_id),
                            executor.id_value(context.subject_ref),
                            executor.id_value(memory_id),
                        ),
                    ).fetchone()
                    raise VersionConflict(
                        current_version=int(current["version"]) if current is not None else None
                    )
                continue
            snapshot_key = f"{operation_key}:{memory_id}"
            snapshotted = executor.execute(
                "INSERT INTO personal_memory_versions(memory_id,tenant_id,subject_ref,type_id,"
                "type_version,payload_json,applicability_json,source_refs_json,evidence_refs_json,"
                "verification_state,status,version,created_at,updated_at,audit_ref,actor_ref,"
                "authorization_ref,authorization_version,operation_key,assertion_origin,"
                "validity_json,schema_version) "
                "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
                "applicability_json,source_refs_json,evidence_refs_json,verification_state,status,"
                "version,created_at,updated_at,audit_ref,?,?,?, ?,assertion_origin,"
                "validity_json,'1.0' FROM personal_memories WHERE tenant_id=? AND subject_ref=? "
                "AND memory_id=? AND version=?",
                (
                    executor.id_value(context.actor_ref),
                    executor.id_value(context.authorization_ref),
                    context.authorization_version,
                    snapshot_key,
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.id_value(memory_id),
                    version + 1,
                ),
            )
            if snapshotted.rowcount != 1:
                raise RuntimeError("Personal memory version snapshot did not persist")
            revoked.append(memory_id)
        return revoked

    @staticmethod
    def _invalidate_evidence_ids_tx(
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        evidence_ids: tuple[str, ...],
    ) -> list[str]:
        invalidated: list[str] = []
        for batch in _id_batches(tuple(evidence_ids)):
            placeholders = ",".join("?" for _ in batch)
            rows = executor.execute(
                "SELECT evidence_id FROM personal_evidence WHERE tenant_id=? AND subject_ref=? "
                "AND valid_status<>'invalidated' AND evidence_id IN "
                f"({placeholders})",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    *(executor.id_value(evidence_id) for evidence_id in batch),
                ),
            ).fetchall()
            current = [str(row["evidence_id"]) for row in rows]
            if not current:
                continue
            sub_placeholders = ",".join("?" for _ in current)
            executor.execute(
                "UPDATE personal_evidence SET valid_status='invalidated',version=version+1,"
                "audit_ref=? WHERE tenant_id=? AND subject_ref=? AND evidence_id IN "
                f"({sub_placeholders})",
                (
                    executor.id_value(context.audit_ref),
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    *(executor.id_value(evidence_id) for evidence_id in current),
                ),
            )
            invalidated.extend(current)
        return invalidated

    @staticmethod
    def _source_evidence_ids_tx(
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        owner_service: str,
        source_kind: str,
        source_id: str,
        *,
        source_span_ref: str | None,
    ) -> tuple[str, ...]:
        predicate = (
            "source_ref_id IN (SELECT source_ref_id FROM personal_sources WHERE "
            "tenant_id=? AND subject_ref=? AND owner_service=? AND source_kind=? "
            "AND source_id=?"
        )
        values: list[Any] = [
            executor.id_value(context.tenant_id),
            executor.id_value(context.subject_ref),
            owner_service,
            source_kind,
            source_id,
        ]
        if source_span_ref is not None:
            predicate += " AND source_span_ref=?"
            values.append(source_span_ref)
        predicate += ")"
        rows = executor.execute(
            "SELECT evidence_id FROM personal_evidence WHERE tenant_id=? AND subject_ref=? "
            f"AND valid_status<>'invalidated' AND {predicate}",
            (
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
                *values,
            ),
        ).fetchall()
        return tuple(str(row["evidence_id"]) for row in rows)

    def _cancel_tasks_tx(self, executor: SqlExecutor, context: TrustedPersonalContext) -> list[str]:
        index = _load_forget_index(executor, context.tenant_id, context.subject_ref)
        if index.empty:
            return []
        rows = executor.execute(
            "SELECT task_id,version,source_scope_json,exact_evidence_refs_json "
            "FROM personal_tasks WHERE tenant_id=? AND subject_ref=? "
            "AND status IN ('queued','waiting_authorization')",
            (
                executor.id_value(context.tenant_id),
                executor.id_value(context.subject_ref),
            ),
        ).fetchall()
        cancelled: list[str] = []
        now = _utc_now_iso()
        for row in rows:
            evidence_refs = {
                str(item["evidence_id"])
                for item in executor.json_result(row["exact_evidence_refs_json"])
            }
            hit = bool(evidence_refs & index.evidence_ids)
            if not hit:
                for item in executor.json_result(row["source_scope_json"]):
                    source = self._source_tx(
                        executor,
                        context.tenant_id,
                        context.subject_ref,
                        str(item["source_ref_id"]),
                    )
                    if source is not None and index.source_blocked(source):
                        hit = True
                        break
            if not hit:
                continue
            task_id = str(row["task_id"])
            version = int(row["version"])
            updated = executor.execute(
                "UPDATE personal_tasks SET status='cancelled',version=?,updated_at=?,audit_ref=? "
                "WHERE tenant_id=? AND subject_ref=? AND task_id=? AND version=?",
                (
                    version + 1,
                    executor.date_value(now),
                    executor.id_value(context.audit_ref),
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.id_value(task_id),
                    version,
                ),
            )
            if updated.rowcount == 1:
                cancelled.append(task_id)
        return cancelled

    def is_forgotten_source(
        self,
        tenant_id: str,
        subject_ref: str,
        *,
        owner_service: str,
        source_kind: str,
        source_id: str,
        source_span_ref: str | None,
    ) -> bool:
        with self.database.transaction() as executor:
            index = _load_forget_index(executor, tenant_id, subject_ref)
            if index.empty:
                return False
            return index.identity_hidden(
                owner_service,
                source_kind,
                source_id,
                source_span_ref=source_span_ref,
            )

    def is_forgotten_source_span(
        self, tenant_id: str, subject_ref: str, source_ref_id: str, source_span_ref: str
    ) -> bool:
        with self.database.transaction() as executor:
            index = _load_forget_index(executor, tenant_id, subject_ref)
            if index.empty:
                return False
            source = self._source_tx(executor, tenant_id, subject_ref, source_ref_id)
            if source is None:
                return False
            return index.span_hidden(source, source_span_ref)

    def save_memory(
        self,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
        *,
        request_hash: str,
        verification_state_override: Literal["user_confirmed"] | None = None,
        user_edit: bool = False,
    ) -> OperationReceipt:
        receipt_id = str(uuid4())
        with self.database.transaction() as executor:
            reservation = executor.execute(
                "INSERT INTO personal_operation_receipts(receipt_id,tenant_id,subject_ref,"
                "actor_ref,authorization_ref,authorization_version,operation_key,request_hash,"
                "effect_id,memory_id,"
                "memory_version,submission_status,submitted_at,audit_ref,schema_version) "
                "VALUES(?,?,?,?,?,?,?, ?,NULL,?,NULL,'pending',?,?,'1.0') "
                "ON CONFLICT(tenant_id,subject_ref,operation_key) DO NOTHING",
                (
                    executor.id_value(receipt_id),
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    executor.id_value(context.actor_ref),
                    executor.id_value(context.authorization_ref),
                    context.authorization_version,
                    proposal.operation_key,
                    request_hash,
                    executor.id_value(proposal.memory_id),
                    executor.date_value(context.received_at),
                    executor.id_value(context.audit_ref),
                ),
            )
            if reservation.rowcount == 0:
                existing = executor.execute(
                    "SELECT receipt_id,tenant_id,subject_ref,actor_ref,authorization_ref,"
                    "authorization_version,operation_key,request_hash,effect_id,memory_id,"
                    "memory_version,submission_status,submitted_at,audit_ref,schema_version,"
                    "evidence_refs_json "
                    "FROM personal_operation_receipts WHERE tenant_id=? AND subject_ref=? "
                    "AND operation_key=?",
                    (
                        executor.id_value(context.tenant_id),
                        executor.id_value(context.subject_ref),
                        proposal.operation_key,
                    ),
                ).fetchone()
                if existing is None:
                    raise RuntimeError("operation key reservation did not resolve to a receipt")
                if str(existing["request_hash"]) != request_hash:
                    raise IdempotencyConflict("operation key was reused with different content")
                if str(existing["submission_status"]) != "committed":
                    raise RuntimeError("an incomplete Personal receipt was committed")
                return _receipt_from_row(existing, executor)

            self._require_sources(
                executor, context.tenant_id, context.subject_ref, proposal.source_refs
            )
            self._require_evidence(
                executor, context.tenant_id, context.subject_ref, proposal.evidence_refs
            )
            self._require_targets_not_forgotten(executor, context, proposal)
            if proposal.operation == "create":
                if verification_state_override is not None:
                    raise InvalidPersonalPayload("new memory cannot be confirmed before creation")
                if proposal.expected_version != 0:
                    raise VersionConflict(current_version=None)
                inserted = executor.execute(
                    "INSERT INTO personal_memories(memory_id,tenant_id,subject_ref,type_id,"
                    "type_version,"
                    "payload_json,applicability_json,source_refs_json,evidence_refs_json,"
                    "verification_state,status,version,created_at,updated_at,audit_ref,"
                    "schema_version,assertion_origin,validity_json) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,'active',1,?,?,?,'1.0',?,?) "
                    "ON CONFLICT(tenant_id,subject_ref,memory_id) DO NOTHING",
                    (
                        *_memory_parameters(executor, context, proposal)[:9],
                        "user_confirmed" if user_edit else "unverified",
                        *_memory_parameters(executor, context, proposal)[9:],
                    ),
                )
                if inserted.rowcount != 1:
                    existing_version = _current_memory_version(executor, context, proposal)
                    raise VersionConflict(current_version=existing_version)
                new_version = 1
            elif proposal.operation == "update":
                current_row = executor.execute(
                    "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
                    "applicability_json,source_refs_json,evidence_refs_json,verification_state,"
                    "status,version,created_at,updated_at,audit_ref,schema_version,"
                    "assertion_origin,validity_json FROM personal_memories "
                    "WHERE tenant_id=? AND subject_ref=? AND memory_id=?",
                    (
                        executor.id_value(context.tenant_id),
                        executor.id_value(context.subject_ref),
                        executor.id_value(proposal.memory_id),
                    ),
                ).fetchone()
                current = _memory_from_row(current_row, executor) if current_row else None
                if current is None or current.version != proposal.expected_version:
                    raise VersionConflict(
                        current_version=current.version if current is not None else None
                    )
                if current.status != "active":
                    raise InvalidPersonalPayload("only active memory can be updated")

                has_contradiction = _has_valid_contradiction(
                    executor,
                    context.tenant_id,
                    context.subject_ref,
                    proposal.evidence_refs,
                )
                protected = current.assertion_origin == "user_statement" or (
                    current.verification_state == "user_confirmed"
                )
                effective_proposal = proposal
                if user_edit:
                    if proposal.assertion_origin != "user_statement" or not proposal.evidence_refs:
                        raise InvalidPersonalPayload("user edits require cited user statements")
                    effective_proposal = proposal
                    next_verification_state = "user_confirmed"
                elif (protected or verification_state_override is not None) and has_contradiction:
                    effective_proposal = replace(
                        proposal,
                        type_id=current.type_id,
                        type_version=current.type_version,
                        payload=current.payload,
                        applicability=current.applicability,
                        source_refs=tuple(
                            dict.fromkeys((*current.source_refs, *proposal.source_refs))
                        ),
                        evidence_refs=tuple(
                            dict.fromkeys((*current.evidence_refs, *proposal.evidence_refs))
                        ),
                        assertion_origin=current.assertion_origin
                        if current.assertion_origin != "unclassified"
                        else "model_inference",
                        validity=current.validity,
                    )
                    if (
                        current.type_id == "interest_hypothesis"
                        and effective_proposal.evidence_refs != current.evidence_refs
                    ):
                        preserved_payload = dict(current.payload)
                        preserved_payload["evidence_set_version"] = (
                            int(preserved_payload["evidence_set_version"]) + 1
                        )
                        effective_proposal = replace(effective_proposal, payload=preserved_payload)
                    next_verification_state = "review_required"
                elif protected and (
                    proposal.type_id != current.type_id
                    or proposal.type_version != current.type_version
                    or proposal.payload != current.payload
                    or proposal.applicability != current.applicability
                    or proposal.assertion_origin != current.assertion_origin
                    or proposal.validity != current.validity
                ):
                    raise InvalidPersonalPayload(
                        "a user-stated or confirmed memory cannot be replaced by a model proposal"
                    )
                elif current.verification_state == "review_required":
                    raise InvalidPersonalPayload("memory requires user review before it can change")
                elif current.verification_state == "retracted":
                    raise InvalidPersonalPayload("retracted memory cannot be updated")
                elif verification_state_override is not None:
                    if current.verification_state != "unverified":
                        raise InvalidPersonalPayload(
                            "memory cannot be confirmed in its current state"
                        )
                    next_verification_state = verification_state_override
                else:
                    next_verification_state = current.verification_state

                if (protected or verification_state_override is not None) and has_contradiction:
                    next_verification_state = "review_required"
                _validate_interest_update(current, effective_proposal)
                updated = executor.execute(
                    "UPDATE personal_memories SET type_id=?,type_version=?,payload_json=?,"
                    "applicability_json=?,source_refs_json=?,evidence_refs_json=?,"
                    "verification_state=?,assertion_origin=?,validity_json=?,"
                    "version=version+1,updated_at=?,audit_ref=? "
                    "WHERE tenant_id=? AND subject_ref=? AND memory_id=? AND version=?",
                    (
                        effective_proposal.type_id,
                        effective_proposal.type_version,
                        executor.json_value(effective_proposal.payload),
                        executor.json_value(effective_proposal.applicability),
                        executor.json_value(effective_proposal.source_refs),
                        executor.json_value(effective_proposal.evidence_refs),
                        next_verification_state,
                        effective_proposal.assertion_origin,
                        executor.json_value(effective_proposal.validity),
                        executor.date_value(context.received_at),
                        executor.id_value(context.audit_ref),
                        executor.id_value(context.tenant_id),
                        executor.id_value(context.subject_ref),
                        executor.id_value(proposal.memory_id),
                        proposal.expected_version,
                    ),
                )
                if updated.rowcount != 1:
                    existing_version = _current_memory_version(executor, context, proposal)
                    raise VersionConflict(current_version=existing_version)
                new_version = proposal.expected_version + 1
                proposal = effective_proposal
            else:
                raise ValueError("unsupported Personal memory operation")

            _snapshot_memory_version(
                executor,
                context,
                proposal,
                version=new_version,
            )

            effect_id = f"{proposal.memory_id}:{new_version}"
            executor.execute(
                "UPDATE personal_operation_receipts SET effect_id=?,memory_version=?,"
                "evidence_refs_json=?,submission_status='committed' "
                "WHERE tenant_id=? AND subject_ref=? "
                "AND operation_key=?",
                (
                    effect_id,
                    new_version,
                    executor.json_value(proposal.evidence_refs),
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    proposal.operation_key,
                ),
            )
            result = executor.execute(
                "SELECT receipt_id,tenant_id,subject_ref,actor_ref,authorization_ref,"
                "authorization_version,operation_key,request_hash,effect_id,memory_id,"
                "memory_version,submission_status,submitted_at,audit_ref,schema_version,"
                "evidence_refs_json "
                "FROM personal_operation_receipts WHERE tenant_id=? AND subject_ref=? "
                "AND operation_key=?",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    proposal.operation_key,
                ),
            ).fetchone()
            if result is None:
                raise RuntimeError("Personal memory receipt did not persist")
            return _receipt_from_row(result, executor)

    def get_memory_operation_receipt(
        self, context: TrustedPersonalContext, operation_key: str
    ) -> OperationReceipt | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT receipt_id,tenant_id,subject_ref,actor_ref,authorization_ref,"
                "authorization_version,operation_key,request_hash,effect_id,memory_id,"
                "memory_version,submission_status,submitted_at,audit_ref,schema_version,"
                "evidence_refs_json FROM personal_operation_receipts "
                "WHERE tenant_id=? AND subject_ref=? AND operation_key=?",
                (
                    executor.id_value(context.tenant_id),
                    executor.id_value(context.subject_ref),
                    operation_key,
                ),
            ).fetchone()
            if row is None:
                return None
            if str(row["submission_status"]) != "committed":
                raise RuntimeError("an incomplete Personal receipt was committed")
            return _receipt_from_row(row, executor)

    def get_memory(
        self,
        tenant_id: str,
        subject_ref: str,
        memory_id: str,
        *,
        include_forgotten: bool = False,
    ) -> MemoryRecord | None:
        with self.database.transaction() as executor:
            row = executor.execute(
                "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
                "applicability_json,source_refs_json,evidence_refs_json,verification_state,status,"
                "version,created_at,updated_at,audit_ref,schema_version,assertion_origin,"
                "validity_json FROM personal_memories "
                "WHERE tenant_id=? AND subject_ref=? AND memory_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(memory_id),
                ),
            ).fetchone()
            record = _memory_from_row(row, executor) if row is not None else None
            if record is None or include_forgotten:
                return record
            index = _load_forget_index(executor, tenant_id, subject_ref)
            return None if index.memory_hidden(record) else record

    @staticmethod
    def _visible_memories(
        executor: SqlExecutor,
        tenant_id: str,
        subject_ref: str,
        records: tuple[MemoryRecord, ...],
    ) -> tuple[MemoryRecord, ...]:
        index = _load_forget_index(executor, tenant_id, subject_ref)
        if index.empty:
            return records
        return tuple(record for record in records if not index.memory_hidden(record))

    def list_memories(
        self, tenant_id: str, subject_ref: str, *, limit: int | None = None
    ) -> tuple[MemoryRecord, ...]:
        if limit is not None:
            _require_read_limit(limit)
        with self.database.transaction() as executor:
            rows = executor.execute(
                "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
                "applicability_json,source_refs_json,evidence_refs_json,verification_state,status,"
                "version,created_at,updated_at,audit_ref,schema_version,assertion_origin,"
                "validity_json FROM personal_memories WHERE tenant_id=? AND subject_ref=? "
                "ORDER BY created_at,memory_id" + (" LIMIT ?" if limit is not None else ""),
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    *((limit,) if limit is not None else ()),
                ),
            ).fetchall()
            records = tuple(_memory_from_row(row, executor) for row in rows)
            return self._visible_memories(executor, tenant_id, subject_ref, records)

    def list_memories_by_type(
        self, tenant_id: str, subject_ref: str, type_id: str, *, limit: int
    ) -> tuple[MemoryRecord, ...]:
        _require_read_limit(limit)
        with self.database.transaction() as executor:
            rows = executor.execute(
                "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
                "applicability_json,source_refs_json,evidence_refs_json,verification_state,status,"
                "version,created_at,updated_at,audit_ref,schema_version,assertion_origin,"
                "validity_json FROM personal_memories WHERE tenant_id=? AND subject_ref=? "
                "AND type_id=? ORDER BY updated_at DESC,memory_id LIMIT ?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    type_id,
                    limit,
                ),
            ).fetchall()
            records = tuple(_memory_from_row(row, executor) for row in rows)
            return self._visible_memories(executor, tenant_id, subject_ref, records)

    def search_memories(
        self,
        tenant_id: str,
        subject_ref: str,
        keywords: tuple[str, ...],
        *,
        limit: int,
    ) -> tuple[MemoryRecord, ...]:
        _require_read_limit(limit)
        if not keywords or any(not keyword or len(keyword) > 128 for keyword in keywords):
            return ()
        conditions = " AND ".join(
            "LOWER(type_id || ' ' || payload_json || ' ' || applicability_json) LIKE ?"
            for _ in keywords
        )
        with self.database.transaction() as executor:
            values = (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                *(f"%{keyword.casefold()}%" for keyword in keywords),
                limit,
            )
            rows = executor.execute(
                "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
                "applicability_json,source_refs_json,evidence_refs_json,verification_state,status,"
                "version,created_at,updated_at,audit_ref,schema_version,assertion_origin,"
                "validity_json FROM personal_memories WHERE tenant_id=? AND subject_ref=? AND "
                f"{conditions} ORDER BY created_at,memory_id LIMIT ?",
                values,
            ).fetchall()
            records = tuple(_memory_from_row(row, executor) for row in rows)
            return self._visible_memories(executor, tenant_id, subject_ref, records)

    def list_memory_versions(
        self, tenant_id: str, subject_ref: str, memory_id: str
    ) -> tuple[MemoryRecord, ...]:
        with self.database.transaction() as executor:
            index = _load_forget_index(executor, tenant_id, subject_ref)
            if not index.empty:
                current = executor.execute(
                    "SELECT type_id,type_version FROM personal_memories WHERE tenant_id=? "
                    "AND subject_ref=? AND memory_id=?",
                    (
                        executor.id_value(tenant_id),
                        executor.id_value(subject_ref),
                        executor.id_value(memory_id),
                    ),
                ).fetchone()
                hidden = memory_id in index.memory_ids
                if current is not None:
                    type_versions = index.type_targets.get(str(current["type_id"]))
                    hidden = hidden or (
                        type_versions is not None
                        and (
                            "*" in type_versions
                            or str(int(current["type_version"])) in type_versions
                        )
                    )
                if hidden:
                    return ()
            rows = executor.execute(
                "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
                "applicability_json,source_refs_json,evidence_refs_json,verification_state,status,"
                "version,created_at,updated_at,audit_ref,schema_version,assertion_origin,"
                "validity_json "
                "FROM personal_memory_versions WHERE tenant_id=? AND subject_ref=? "
                "AND memory_id=? ORDER BY version",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(memory_id),
                ),
            ).fetchall()
            return tuple(_memory_from_row(row, executor) for row in rows)

    def _require_targets_not_forgotten(
        self,
        executor: SqlExecutor,
        context: TrustedPersonalContext,
        proposal: MemoryChangeProposal,
    ) -> None:
        index = _load_forget_index(executor, context.tenant_id, context.subject_ref)
        if index.empty:
            return
        if proposal.memory_id in index.memory_ids:
            raise ForgetBlocked("memory is covered by an active Forget constraint")
        type_versions = index.type_targets.get(proposal.type_id)
        if type_versions is not None and (
            "*" in type_versions or str(proposal.type_version) in type_versions
        ):
            raise ForgetBlocked("memory type is covered by an active Forget constraint")

    def _require_sources(
        self,
        executor: SqlExecutor,
        tenant_id: str,
        subject_ref: str,
        source_refs: list[str] | tuple[str, ...],
    ) -> None:
        index = _load_forget_index(executor, tenant_id, subject_ref)
        for source_ref_id in source_refs:
            row = executor.execute(
                "SELECT 1 FROM personal_sources WHERE tenant_id=? AND subject_ref=? "
                "AND source_ref_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(source_ref_id),
                ),
            ).fetchone()
            if row is None:
                raise SourceConflict("memory or task references a source outside its subject scope")
            if index.empty:
                continue
            source = self._source_tx(executor, tenant_id, subject_ref, source_ref_id)
            if source is not None and index.source_hidden(source):
                raise ForgetBlocked("memory proposal or task references a forgotten source")

    def _require_evidence(
        self,
        executor: SqlExecutor,
        tenant_id: str,
        subject_ref: str,
        evidence_refs: list[str] | tuple[str, ...],
    ) -> None:
        index = _load_forget_index(executor, tenant_id, subject_ref)
        for evidence_id in evidence_refs:
            row = executor.execute(
                "SELECT valid_status FROM personal_evidence WHERE tenant_id=? AND subject_ref=? "
                "AND evidence_id=?",
                (
                    executor.id_value(tenant_id),
                    executor.id_value(subject_ref),
                    executor.id_value(evidence_id),
                ),
            ).fetchone()
            if row is None or str(row["valid_status"]) != "valid":
                raise EvidenceConflict("memory proposal references unavailable or invalid evidence")
            if index.empty:
                continue
            evidence = self._evidence_tx(executor, tenant_id, subject_ref, evidence_id)
            if evidence is None:
                continue
            source = self._source_tx(executor, tenant_id, subject_ref, evidence.source_ref_id)
            if index.evidence_hidden(
                evidence_id=evidence.evidence_id,
                source_span_ref=evidence.source_span_ref,
                source=source,
            ):
                raise ForgetBlocked("memory proposal references forgotten evidence")


def _memory_parameters(
    executor: SqlExecutor,
    context: TrustedPersonalContext,
    proposal: MemoryChangeProposal,
) -> tuple[Any, ...]:
    return (
        executor.id_value(proposal.memory_id),
        executor.id_value(context.tenant_id),
        executor.id_value(context.subject_ref),
        proposal.type_id,
        proposal.type_version,
        executor.json_value(proposal.payload),
        executor.json_value(proposal.applicability),
        executor.json_value(proposal.source_refs),
        executor.json_value(proposal.evidence_refs),
        executor.date_value(context.received_at),
        executor.date_value(context.received_at),
        executor.id_value(context.audit_ref),
        proposal.assertion_origin,
        executor.json_value(proposal.validity),
    )


def _snapshot_memory_version(
    executor: SqlExecutor,
    context: TrustedPersonalContext,
    proposal: MemoryChangeProposal,
    *,
    version: int,
) -> None:
    inserted = executor.execute(
        "INSERT INTO personal_memory_versions(memory_id,tenant_id,subject_ref,type_id,type_version,"
        "payload_json,applicability_json,source_refs_json,evidence_refs_json,verification_state,"
        "status,version,created_at,updated_at,audit_ref,actor_ref,authorization_ref,"
        "authorization_version,operation_key,assertion_origin,validity_json,schema_version) "
        "SELECT memory_id,tenant_id,subject_ref,type_id,type_version,payload_json,"
        "applicability_json,source_refs_json,evidence_refs_json,verification_state,status,version,"
        "created_at,updated_at,audit_ref,?,?,?, ?,assertion_origin,validity_json,'1.0' "
        "FROM personal_memories "
        "WHERE tenant_id=? AND subject_ref=? AND memory_id=? AND version=?",
        (
            executor.id_value(context.actor_ref),
            executor.id_value(context.authorization_ref),
            context.authorization_version,
            proposal.operation_key,
            executor.id_value(context.tenant_id),
            executor.id_value(context.subject_ref),
            executor.id_value(proposal.memory_id),
            version,
        ),
    )
    if inserted.rowcount != 1:
        raise RuntimeError("Personal memory version snapshot did not persist")


def _current_memory_version(
    executor: SqlExecutor,
    context: TrustedPersonalContext,
    proposal: MemoryChangeProposal,
) -> int | None:
    row = executor.execute(
        "SELECT version FROM personal_memories WHERE tenant_id=? AND subject_ref=? AND memory_id=?",
        (
            executor.id_value(context.tenant_id),
            executor.id_value(context.subject_ref),
            executor.id_value(proposal.memory_id),
        ),
    ).fetchone()
    return int(row["version"]) if row is not None else None


def _has_valid_contradiction(
    executor: SqlExecutor,
    tenant_id: str,
    subject_ref: str,
    evidence_refs: tuple[str, ...],
) -> bool:
    for evidence_id in evidence_refs:
        row = executor.execute(
            "SELECT 1 FROM personal_evidence WHERE tenant_id=? AND subject_ref=? "
            "AND evidence_id=? AND relation='contradict' AND valid_status='valid'",
            (
                executor.id_value(tenant_id),
                executor.id_value(subject_ref),
                executor.id_value(evidence_id),
            ),
        ).fetchone()
        if row is not None:
            return True
    return False


def _validate_interest_update(current: MemoryRecord, proposal: MemoryChangeProposal) -> None:
    if current.type_id != "interest_hypothesis" or proposal.type_id != "interest_hypothesis":
        return
    current_level = current.payload.get("confidence_level")
    next_level = proposal.payload.get("confidence_level")
    current_set_version = current.payload.get("evidence_set_version")
    next_set_version = proposal.payload.get("evidence_set_version")
    evidence_changed = (
        current.source_refs != proposal.source_refs
        or current.evidence_refs != proposal.evidence_refs
    )
    if not isinstance(current_set_version, int) or isinstance(current_set_version, bool):
        raise InvalidPersonalPayload("stored InterestHypothesis has invalid evidence set version")
    if not isinstance(next_set_version, int) or isinstance(next_set_version, bool):
        raise InvalidPersonalPayload("InterestHypothesis evidence set version must be an integer")
    if not evidence_changed and (
        current_level != next_level or current_set_version != next_set_version
    ):
        raise InvalidPersonalPayload(
            "InterestHypothesis confidence can change only with its evidence set"
        )
    if evidence_changed and next_set_version != current_set_version + 1:
        raise InvalidPersonalPayload(
            "InterestHypothesis evidence set version must advance exactly once"
        )


def _source_from_row(row: Any) -> SourceRef:
    return SourceRef(
        str(row["schema_version"]),
        str(row["tenant_id"]),
        str(row["source_ref_id"]),
        str(row["subject_ref"]),
        str(row["owner_service"]),
        str(row["source_kind"]),
        str(row["source_id"]),
        str(row["source_version"]),
        str(row["access_scope"]),
        _iso(row["occurred_at"]),
        _iso_required(row["observed_at"]),
        _iso(row["source_updated_at"]),
        str(row["audit_ref"]),
    )


def _evidence_from_row(row: Any) -> Evidence:
    return Evidence(
        str(row["schema_version"]),
        str(row["evidence_id"]),
        str(row["tenant_id"]),
        str(row["subject_ref"]),
        str(row["source_ref_id"]),
        str(row["source_span_ref"]),
        cast(Literal["support", "contradict", "context"], str(row["relation"])),
        str(row["excerpt_or_digest"]),
        cast(
            Literal["valid", "review_required", "invalidated"],
            str(row["valid_status"]),
        ),
        int(row["version"]),
        _iso_required(row["registered_at"]),
        str(row["audit_ref"]),
    )


def _memory_from_row(row: Any, executor: SqlExecutor) -> MemoryRecord:
    return MemoryRecord(
        str(row["schema_version"]),
        str(row["memory_id"]),
        str(row["tenant_id"]),
        str(row["subject_ref"]),
        str(row["type_id"]),
        int(row["type_version"]),
        executor.json_result(row["payload_json"]),
        executor.json_result(row["applicability_json"]),
        tuple(executor.json_result(row["source_refs_json"])),
        tuple(executor.json_result(row["evidence_refs_json"])),
        cast(
            Literal["unverified", "user_confirmed", "review_required", "retracted"],
            str(row["verification_state"]),
        ),
        cast(Literal["active", "revoked", "superseded", "expired"], str(row["status"])),
        int(row["version"]),
        _iso_required(row["created_at"]),
        _iso_required(row["updated_at"]),
        str(row["audit_ref"]),
        cast(
            Literal["user_statement", "model_inference", "unclassified"],
            str(row["assertion_origin"]),
        ),
        executor.json_result(row["validity_json"]),
    )


def _task_from_row(row: Any, executor: SqlExecutor) -> PersonalTask:
    return PersonalTask(
        str(row["schema_version"]),
        str(row["task_id"]),
        str(row["tenant_id"]),
        str(row["subject_ref"]),
        str(row["task_kind"]),
        str(row["workflow_profile_ref"]),
        int(row["workflow_profile_version"]),
        cast(Literal["user", "event", "schedule"], str(row["trigger_source"])),
        tuple(SourceVersionRef(**item) for item in executor.json_result(row["source_scope_json"])),
        tuple(
            EvidenceVersionRef(**item)
            for item in executor.json_result(row["exact_evidence_refs_json"])
        ),
        str(row["authorization_ref"]),
        int(row["authorization_version"]),
        executor.json_result(row["budget_snapshot_json"]),
        cast(
            Literal[
                "queued",
                "waiting_authorization",
                "running",
                "waiting_run",
                "succeeded",
                "failed",
                "cancelled",
                "skipped",
            ],
            str(row["status"]),
        ),
        int(row["attempt"]),
        tuple(executor.json_result(row["receipt_refs_json"])),
        str(row["linked_query_id"]) if row["linked_query_id"] is not None else None,
        str(row["linked_run_id"]) if row["linked_run_id"] is not None else None,
        str(row["result_ref"]) if row["result_ref"] is not None else None,
        int(row["version"]),
        _iso_required(row["created_at"]),
        _iso_required(row["updated_at"]),
        str(row["audit_ref"]),
    )


def _receipt_from_row(row: Any, executor: SqlExecutor) -> OperationReceipt:
    return OperationReceipt(
        str(row["schema_version"]),
        str(row["receipt_id"]),
        str(row["tenant_id"]),
        str(row["subject_ref"]),
        str(row["actor_ref"]),
        str(row["authorization_ref"]),
        int(row["authorization_version"]),
        str(row["operation_key"]),
        str(row["request_hash"]),
        str(row["effect_id"]),
        str(row["memory_id"]),
        int(row["memory_version"]),
        cast(Literal["committed"], str(row["submission_status"])),
        _iso_required(row["submitted_at"]),
        str(row["audit_ref"]),
        tuple(executor.json_result(row["evidence_refs_json"])),
    )


def _same_forget_request(
    persisted: PersistedForgetConstraint, constraint: ForgetConstraint
) -> bool:
    return (
        persisted.schema_version == constraint.schema_version
        and persisted.constraint_id == constraint.constraint_id
        and persisted.target_kind == constraint.target_kind
        and persisted.target_id == constraint.target_id
        and persisted.target_version == constraint.target_version
        and persisted.scope == constraint.scope
        and persisted.operation_key == constraint.operation_key
        and persisted.version == constraint.version
    )


def _forget_from_row(row: Any) -> PersistedForgetConstraint:
    return PersistedForgetConstraint(
        schema_version=str(row["schema_version"]),
        constraint_id=str(row["constraint_id"]),
        tenant_id=str(row["tenant_id"]),
        subject_ref=str(row["subject_ref"]),
        target_kind=cast(Literal["memory", "evidence", "source", "type"], str(row["target_kind"])),
        target_id=str(row["target_id"]),
        target_version=str(row["target_version"]),
        scope=str(row["scope"]),
        operation_key=str(row["operation_key"]),
        version=int(row["version"]),
        created_at=_iso_required(row["created_at"]),
        actor_ref=str(row["actor_ref"]),
        authorization_ref=str(row["authorization_ref"]),
        authorization_version=int(row["authorization_version"]),
        delegation_ref=str(row["delegation_ref"]) if row["delegation_ref"] is not None else None,
        audit_ref=str(row["audit_ref"]),
    )


def _event_progress_from_row(row: Any) -> PersonalEventProgress:
    return PersonalEventProgress(
        schema_version=str(row["schema_version"]),
        tenant_id=str(row["tenant_id"]),
        subject_ref=str(row["subject_ref"]),
        owner_service=str(row["owner_service"]),
        event_id=str(row["event_id"]),
        source_kind=str(row["source_kind"]),
        source_id=str(row["source_id"]),
        source_version=str(row["source_version"]),
        outbox_sequence=int(row["outbox_sequence"]),
        subject_sequence=int(row["subject_sequence"]),
        evidence_status=cast(
            Literal[
                "registered",
                "not_applicable",
                "learning_disabled",
                "source_unavailable",
                "source_version_changed",
                "invalidated",
            ],
            str(row["evidence_status"]),
        ),
        evidence_id=str(row["evidence_id"]) if row["evidence_id"] is not None else None,
        analysis_status=cast(
            Literal["pending", "complete", "not_applicable"], str(row["analysis_status"])
        ),
        consumed_at=_iso_required(row["consumed_at"]),
        audit_ref=str(row["audit_ref"]),
        event_status=cast(Literal["consumed"], str(row["event_status"])),
    )


def _event_cursor_from_row(row: Any) -> PersonalEventCursor:
    return PersonalEventCursor(
        tenant_id=str(row["tenant_id"]),
        subject_ref=str(row["subject_ref"]),
        owner_service=str(row["owner_service"]),
        last_outbox_sequence=int(row["last_outbox_sequence"]),
        last_subject_sequence=int(row["last_subject_sequence"]),
        last_event_id=str(row["last_event_id"]) if row["last_event_id"] is not None else None,
        updated_at=_iso_required(row["updated_at"]),
        audit_ref=str(row["audit_ref"]),
    )


def _select_history_cursor(
    executor: SqlExecutor, tenant_id: str, subject_ref: str, owner_service: str
) -> Any:
    return executor.execute(
        "SELECT tenant_id,subject_ref,owner_service,anchor_outbox_sequence,anchor_settings_version,"
        "last_outbox_sequence,last_subject_sequence,last_event_id,updated_at,audit_ref "
        "FROM personal_history_backfill_cursors WHERE tenant_id=? AND subject_ref=? "
        "AND owner_service=?",
        (
            executor.id_value(tenant_id),
            executor.id_value(subject_ref),
            owner_service,
        ),
    ).fetchone()


def _history_cursor_from_row(row: Any) -> PersonalHistoryCursor:
    return PersonalHistoryCursor(
        tenant_id=str(row["tenant_id"]),
        subject_ref=str(row["subject_ref"]),
        owner_service=str(row["owner_service"]),
        anchor_outbox_sequence=int(row["anchor_outbox_sequence"]),
        anchor_settings_version=int(row["anchor_settings_version"]),
        last_outbox_sequence=int(row["last_outbox_sequence"]),
        last_subject_sequence=int(row["last_subject_sequence"]),
        last_event_id=str(row["last_event_id"]) if row["last_event_id"] is not None else None,
        updated_at=_iso_required(row["updated_at"]),
        audit_ref=str(row["audit_ref"]),
    )


def _advance_history_cursor(
    executor: SqlExecutor,
    position: PersonalEventProgress,
    *,
    anchor_outbox_sequence: int,
    anchor_settings_version: int,
    updated_at: str,
    audit_ref: str,
) -> None:
    executor.execute(
        "INSERT INTO personal_history_backfill_cursors(tenant_id,subject_ref,owner_service,"
        "anchor_outbox_sequence,anchor_settings_version,last_outbox_sequence,last_subject_sequence,"
        "last_event_id,updated_at,audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(tenant_id,subject_ref,owner_service) DO UPDATE SET "
        "last_outbox_sequence=excluded.last_outbox_sequence,"
        "last_subject_sequence=excluded.last_subject_sequence,"
        "last_event_id=excluded.last_event_id,updated_at=excluded.updated_at,"
        "audit_ref=excluded.audit_ref",
        (
            executor.id_value(position.tenant_id),
            executor.id_value(position.subject_ref),
            position.owner_service,
            anchor_outbox_sequence,
            anchor_settings_version,
            position.outbox_sequence,
            position.subject_sequence,
            executor.id_value(position.event_id),
            executor.date_value(updated_at),
            executor.id_value(audit_ref),
            position.schema_version,
        ),
    )


def _persist_event_in_transaction(
    executor: SqlExecutor,
    progress: PersonalEventProgress,
    *,
    source: SourceRef | None,
    evidence: Evidence | None,
    invalidate_source_version: str | None,
    invalidate_stale_source_version: str | None,
) -> tuple[PersonalEventProgress, Evidence | None]:
    persisted_source = _add_source_in_transaction(executor, source) if source else None
    persisted_evidence = None
    if evidence is not None and persisted_source is not None:
        persisted_evidence = _add_evidence_in_transaction(
            executor, replace(evidence, source_ref_id=persisted_source.source_ref_id)
        )
        progress = replace(progress, evidence_id=persisted_evidence.evidence_id)
    if invalidate_source_version is not None:
        _invalidate_source_version_evidence_in_transaction(
            executor, progress, invalidate_source_version
        )
    if invalidate_stale_source_version is not None:
        _invalidate_stale_source_evidence_in_transaction(
            executor, progress, invalidate_stale_source_version
        )
    executor.execute(
        "INSERT INTO personal_source_event_progress(schema_version,tenant_id,subject_ref,"
        "owner_service,event_id,source_kind,source_id,source_version,outbox_sequence,"
        "subject_sequence,event_status,evidence_status,evidence_id,analysis_status,"
        "consumed_at,audit_ref) VALUES(?,?,?,?,?,?,?,?,?,?,'consumed',?,?,?,?,?)",
        (
            progress.schema_version,
            executor.id_value(progress.tenant_id),
            executor.id_value(progress.subject_ref),
            progress.owner_service,
            executor.id_value(progress.event_id),
            progress.source_kind,
            progress.source_id,
            progress.source_version,
            progress.outbox_sequence,
            progress.subject_sequence,
            progress.evidence_status,
            executor.id_value(progress.evidence_id) if progress.evidence_id else None,
            progress.analysis_status,
            executor.date_value(progress.consumed_at),
            executor.id_value(progress.audit_ref),
        ),
    )
    return progress, persisted_evidence


def _add_source_in_transaction(executor: SqlExecutor, source: SourceRef) -> SourceRef:
    executor.execute(
        "INSERT INTO personal_sources(source_ref_id,tenant_id,subject_ref,owner_service,"
        "source_kind,source_id,source_version,access_scope,occurred_at,observed_at,"
        "source_updated_at,audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(tenant_id,subject_ref,owner_service,source_kind,source_id,source_version) "
        "DO NOTHING",
        (
            executor.id_value(source.source_ref_id),
            executor.id_value(source.tenant_id),
            executor.id_value(source.subject_ref),
            source.owner_service,
            source.source_kind,
            source.source_id,
            source.source_version,
            source.access_scope,
            executor.date_value(source.occurred_at) if source.occurred_at else None,
            executor.date_value(source.observed_at),
            executor.date_value(source.source_updated_at) if source.source_updated_at else None,
            executor.id_value(source.audit_ref),
            source.schema_version,
        ),
    )
    row = executor.execute(
        "SELECT source_ref_id,tenant_id,subject_ref,owner_service,source_kind,source_id,"
        "source_version,access_scope,occurred_at,observed_at,source_updated_at,audit_ref,"
        "schema_version FROM personal_sources WHERE tenant_id=? AND subject_ref=? "
        "AND owner_service=? AND source_kind=? AND source_id=? AND source_version=?",
        (
            executor.id_value(source.tenant_id),
            executor.id_value(source.subject_ref),
            source.owner_service,
            source.source_kind,
            source.source_id,
            source.source_version,
        ),
    ).fetchone()
    if row is None:
        raise RuntimeError("source uniqueness conflict did not resolve to a row")
    existing = _source_from_row(row)
    replay = replace(
        source,
        source_ref_id=existing.source_ref_id,
        observed_at=existing.observed_at,
        audit_ref=existing.audit_ref,
    )
    if existing != replay:
        raise SourceConflict("source identity and version are already registered")
    return existing


def _add_evidence_in_transaction(executor: SqlExecutor, evidence: Evidence) -> Evidence:
    inserted = executor.execute(
        "INSERT INTO personal_evidence(evidence_id,tenant_id,subject_ref,source_ref_id,"
        "source_span_ref,relation,excerpt_or_digest,valid_status,version,registered_at,"
        "audit_ref,schema_version) VALUES(?,?,?,?,?,?,?,?,?,?,?,?) "
        "ON CONFLICT(tenant_id,subject_ref,source_ref_id,source_span_ref) DO NOTHING",
        (
            executor.id_value(evidence.evidence_id),
            executor.id_value(evidence.tenant_id),
            executor.id_value(evidence.subject_ref),
            executor.id_value(evidence.source_ref_id),
            evidence.source_span_ref,
            evidence.relation,
            evidence.excerpt_or_digest,
            evidence.valid_status,
            evidence.version,
            executor.date_value(evidence.registered_at),
            executor.id_value(evidence.audit_ref),
            evidence.schema_version,
        ),
    )
    if inserted.rowcount == 1:
        return evidence
    row = executor.execute(
        "SELECT evidence_id,tenant_id,subject_ref,source_ref_id,source_span_ref,relation,"
        "excerpt_or_digest,valid_status,version,registered_at,audit_ref,schema_version "
        "FROM personal_evidence WHERE tenant_id=? AND subject_ref=? AND source_ref_id=? "
        "AND source_span_ref=?",
        (
            executor.id_value(evidence.tenant_id),
            executor.id_value(evidence.subject_ref),
            executor.id_value(evidence.source_ref_id),
            evidence.source_span_ref,
        ),
    ).fetchone()
    if row is None:
        raise RuntimeError("evidence uniqueness conflict did not resolve to a row")
    existing = _evidence_from_row(row)
    replay = replace(
        evidence,
        evidence_id=existing.evidence_id,
        registered_at=existing.registered_at,
        audit_ref=existing.audit_ref,
    )
    if existing != replay:
        raise EvidenceConflict("source span is already registered as evidence")
    return existing


def _invalidate_source_version_evidence_in_transaction(
    executor: SqlExecutor, progress: PersonalEventProgress, source_version: str
) -> None:
    executor.execute(
        "UPDATE personal_evidence SET valid_status='invalidated',version=version+1,audit_ref=? "
        "WHERE tenant_id=? AND subject_ref=? AND valid_status<>'invalidated' AND source_ref_id "
        "IN (SELECT source_ref_id FROM personal_sources WHERE tenant_id=? AND subject_ref=? "
        "AND owner_service=? AND source_kind=? AND source_id=? AND source_version=?)",
        (
            executor.id_value(progress.audit_ref),
            executor.id_value(progress.tenant_id),
            executor.id_value(progress.subject_ref),
            executor.id_value(progress.tenant_id),
            executor.id_value(progress.subject_ref),
            progress.owner_service,
            progress.source_kind,
            progress.source_id,
            source_version,
        ),
    )


def _invalidate_stale_source_evidence_in_transaction(
    executor: SqlExecutor, progress: PersonalEventProgress, current_source_version: str
) -> None:
    executor.execute(
        "UPDATE personal_evidence SET valid_status='invalidated',version=version+1,audit_ref=? "
        "WHERE tenant_id=? AND subject_ref=? AND valid_status<>'invalidated' AND source_ref_id "
        "IN (SELECT source_ref_id FROM personal_sources WHERE tenant_id=? AND subject_ref=? "
        "AND owner_service=? AND source_kind=? AND source_id=? AND source_version<>?)",
        (
            executor.id_value(progress.audit_ref),
            executor.id_value(progress.tenant_id),
            executor.id_value(progress.subject_ref),
            executor.id_value(progress.tenant_id),
            executor.id_value(progress.subject_ref),
            progress.owner_service,
            progress.source_kind,
            progress.source_id,
            current_source_version,
        ),
    )


def _same_event_progress(persisted: PersonalEventProgress, replay: PersonalEventProgress) -> bool:
    return (
        persisted.schema_version == replay.schema_version
        and persisted.tenant_id == replay.tenant_id
        and persisted.subject_ref == replay.subject_ref
        and persisted.owner_service == replay.owner_service
        and persisted.event_id == replay.event_id
        and persisted.source_kind == replay.source_kind
        and persisted.source_id == replay.source_id
        and persisted.source_version == replay.source_version
        and persisted.outbox_sequence == replay.outbox_sequence
        and persisted.subject_sequence == replay.subject_sequence
        and persisted.evidence_status == replay.evidence_status
        and persisted.evidence_id == replay.evidence_id
        and persisted.analysis_status == replay.analysis_status
        and persisted.event_status == replay.event_status
    )


def _iso(value: Any) -> str | None:
    if value is None:
        return None
    return _iso_required(value)


def _iso_required(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat().replace("+00:00", "Z")
    text = str(value)
    return text[:-6] + "Z" if text.endswith("+00:00") else text
