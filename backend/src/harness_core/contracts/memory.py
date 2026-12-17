"""Memory Protocol 契约。

Core 只定义读取边界：``MemoryQuery`` 结构上**没有** owner/tenant 字段，
作用域必须先由受信 ``ExecutionContext`` 注入；提取、合并、纠正、删除与存储
生命周期属于外部 Memory Service。检索默认 Query-first，不依赖向量数据库。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from .codec import (
    CURRENT_SCHEMA_VERSION,
    MAX_MEMORY_CONTENT_BYTES,
    ContractValidationError,
    PayloadTooLargeError,
    reject_unknown_fields,
    require_bool,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_str,
    require_sequence,
    require_supported_version,
    validate_utc_timestamp,
)


class MemoryKind(StrEnum):
    PREFERENCE = "preference"
    FACT = "fact"
    FEEDBACK = "feedback"
    KNOWLEDGE = "knowledge"


class MemoryStatus(StrEnum):
    CANDIDATE = "candidate"
    ACTIVE = "active"
    SUPERSEDED = "superseded"
    EXPIRED = "expired"
    DELETED = "deleted"


class MemorySourceKind(StrEnum):
    EXPLICIT = "explicit"
    INFERRED = "inferred"
    EXTERNAL = "external"


def _str_tuple(value: Any, label: str) -> tuple[str, ...]:
    return tuple(require_non_empty_str(item, label) for item in require_sequence(value, label))


def _str_frozenset(value: Any, label: str) -> frozenset[str]:
    items = value if isinstance(value, (set, frozenset)) else require_sequence(value, label)
    return frozenset(require_non_empty_str(item, label) for item in items)


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryQuery:
    """业务无关查询。结构上不接受 owner/tenant、SQL 或任意过滤表达式。"""

    limit: int = 20
    domain: str | None = None
    kinds: frozenset[MemoryKind] = frozenset()
    subjects: tuple[str, ...] = ()
    tags: frozenset[str] = frozenset()
    keywords: tuple[str, ...] = ()
    as_of: str | None = None
    token_budget: int | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        require_int(self.limit, "limit", minimum=1, maximum=50)
        if self.domain is not None:
            require_non_empty_str(self.domain, "domain")
        kinds: Any = self.kinds
        if not isinstance(kinds, (set, frozenset)):
            kinds = require_sequence(kinds, "kinds")
        for kind in kinds:
            if not isinstance(kind, MemoryKind):
                raise ContractValidationError("kinds must contain MemoryKind")
        object.__setattr__(self, "kinds", frozenset(kinds))
        object.__setattr__(self, "subjects", _str_tuple(self.subjects, "subjects"))
        object.__setattr__(self, "tags", _str_frozenset(self.tags, "tags"))
        object.__setattr__(self, "keywords", _str_tuple(self.keywords, "keywords"))
        if self.as_of is not None:
            validate_utc_timestamp(self.as_of, "as_of")
        if self.token_budget is not None:
            require_int(self.token_budget, "token_budget", minimum=1)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "domain": self.domain,
            "kinds": sorted(kind.value for kind in self.kinds),
            "subjects": list(self.subjects),
            "tags": sorted(self.tags),
            "keywords": list(self.keywords),
            "as_of": self.as_of,
            "limit": self.limit,
            "token_budget": self.token_budget,
        }

    @classmethod
    def from_dict(cls, data: Any) -> MemoryQuery:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "domain",
                "kinds",
                "subjects",
                "tags",
                "keywords",
                "as_of",
                "limit",
                "token_budget",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            domain=require_optional_str(data.get("domain"), "domain"),
            kinds=frozenset(
                MemoryKind(require_non_empty_str(kind, "kind"))
                for kind in require_sequence(data.get("kinds", []), "kinds")
            ),
            subjects=require_sequence(data.get("subjects", []), "subjects"),
            tags=frozenset(require_sequence(data.get("tags", []), "tags")),
            keywords=require_sequence(data.get("keywords", []), "keywords"),
            as_of=data.get("as_of"),
            limit=data.get("limit", 20),
            token_budget=data.get("token_budget"),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryRecord:
    memory_id: str
    owner_id: str
    scope: str
    domain: str
    kind: MemoryKind
    content: str
    source_refs: tuple[str, ...]
    source_kind: MemorySourceKind
    observed_at: str
    updated_at: str
    status: MemoryStatus = MemoryStatus.ACTIVE
    tenant_id: str | None = None
    subjects: tuple[str, ...] = ()
    tags: frozenset[str] = frozenset()
    confidence: float | None = None
    valid_until: str | None = None
    version: int = 1
    supersedes_ref: str | None = None
    retention_policy_ref: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        for name in ("memory_id", "owner_id", "scope", "domain", "content"):
            require_non_empty_str(getattr(self, name), name)
        if not isinstance(self.kind, MemoryKind):
            raise ContractValidationError("kind must be a MemoryKind")
        if not isinstance(self.source_kind, MemorySourceKind):
            raise ContractValidationError("source_kind must be a MemorySourceKind")
        if not isinstance(self.status, MemoryStatus):
            raise ContractValidationError("status must be a MemoryStatus")
        content_size = len(self.content.encode("utf-8"))
        if content_size > MAX_MEMORY_CONTENT_BYTES:
            raise PayloadTooLargeError(
                f"memory content is {content_size} bytes; limit is {MAX_MEMORY_CONTENT_BYTES}"
            )
        object.__setattr__(self, "source_refs", _str_tuple(self.source_refs, "source_refs"))
        object.__setattr__(self, "subjects", _str_tuple(self.subjects, "subjects"))
        object.__setattr__(self, "tags", _str_frozenset(self.tags, "tags"))
        if self.tenant_id is not None:
            require_non_empty_str(self.tenant_id, "tenant_id")
        validate_utc_timestamp(self.observed_at, "observed_at")
        validate_utc_timestamp(self.updated_at, "updated_at")
        if self.valid_until is not None:
            validate_utc_timestamp(self.valid_until, "valid_until")
        if self.confidence is not None and (
            isinstance(self.confidence, bool)
            or not isinstance(self.confidence, (int, float))
            or not 0 <= self.confidence <= 1
        ):
            raise ContractValidationError("confidence must be between 0 and 1")
        require_int(self.version, "version", minimum=1)
        for name in ("supersedes_ref", "retention_policy_ref"):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "memory_id": self.memory_id,
            "owner_id": self.owner_id,
            "tenant_id": self.tenant_id,
            "scope": self.scope,
            "domain": self.domain,
            "kind": self.kind.value,
            "subjects": list(self.subjects),
            "tags": sorted(self.tags),
            "content": self.content,
            "source_refs": list(self.source_refs),
            "source_kind": self.source_kind.value,
            "confidence": self.confidence,
            "observed_at": self.observed_at,
            "updated_at": self.updated_at,
            "valid_until": self.valid_until,
            "status": self.status.value,
            "version": self.version,
            "supersedes_ref": self.supersedes_ref,
            "retention_policy_ref": self.retention_policy_ref,
        }

    @classmethod
    def from_dict(cls, data: Any) -> MemoryRecord:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "memory_id",
                "owner_id",
                "tenant_id",
                "scope",
                "domain",
                "kind",
                "subjects",
                "tags",
                "content",
                "source_refs",
                "source_kind",
                "confidence",
                "observed_at",
                "updated_at",
                "valid_until",
                "status",
                "version",
                "supersedes_ref",
                "retention_policy_ref",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            memory_id=data.get("memory_id"),
            owner_id=data.get("owner_id"),
            tenant_id=require_optional_str(data.get("tenant_id"), "tenant_id"),
            scope=data.get("scope"),
            domain=data.get("domain"),
            kind=MemoryKind(require_non_empty_str(data.get("kind"), "kind")),
            subjects=require_sequence(data.get("subjects", []), "subjects"),
            tags=frozenset(require_sequence(data.get("tags", []), "tags")),
            content=data.get("content"),
            source_refs=require_sequence(data.get("source_refs", []), "source_refs"),
            source_kind=MemorySourceKind(
                require_non_empty_str(data.get("source_kind"), "source_kind")
            ),
            confidence=data.get("confidence"),
            observed_at=data.get("observed_at"),
            updated_at=data.get("updated_at"),
            valid_until=data.get("valid_until"),
            status=MemoryStatus(require_non_empty_str(data.get("status"), "status")),
            version=data.get("version", 1),
            supersedes_ref=require_optional_str(data.get("supersedes_ref"), "supersedes_ref"),
            retention_policy_ref=require_optional_str(
                data.get("retention_policy_ref"), "retention_policy_ref"
            ),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class MemoryQueryResult:
    records: tuple[MemoryRecord, ...]
    source_refs: tuple[str, ...]
    query_strategy: str
    retrieval_policy_version: str
    truncated: bool = False
    warnings: tuple[str, ...] = ()
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        if not all(isinstance(record, MemoryRecord) for record in self.records):
            raise ContractValidationError("records must contain MemoryRecord")
        object.__setattr__(self, "records", tuple(self.records))
        object.__setattr__(self, "source_refs", _str_tuple(self.source_refs, "source_refs"))
        require_non_empty_str(self.query_strategy, "query_strategy")
        require_non_empty_str(self.retrieval_policy_version, "retrieval_policy_version")
        require_bool(self.truncated, "truncated")
        object.__setattr__(
            self,
            "warnings",
            tuple(
                require_non_empty_str(item, "warning")
                for item in require_sequence(self.warnings, "warnings")
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "records": [record.to_dict() for record in self.records],
            "source_refs": list(self.source_refs),
            "query_strategy": self.query_strategy,
            "truncated": self.truncated,
            "warnings": list(self.warnings),
            "retrieval_policy_version": self.retrieval_policy_version,
        }

    @classmethod
    def from_dict(cls, data: Any) -> MemoryQueryResult:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "records",
                "source_refs",
                "query_strategy",
                "truncated",
                "warnings",
                "retrieval_policy_version",
            },
        )
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            records=tuple(
                MemoryRecord.from_dict(require_mapping(item, "memory record"))
                for item in require_sequence(data.get("records", []), "records")
            ),
            source_refs=require_sequence(data.get("source_refs", []), "source_refs"),
            query_strategy=data.get("query_strategy"),
            truncated=data.get("truncated", False),
            warnings=require_sequence(data.get("warnings", []), "warnings"),
            retrieval_policy_version=data.get("retrieval_policy_version"),
        )


__all__ = [
    "MemoryKind",
    "MemoryQuery",
    "MemoryQueryResult",
    "MemoryRecord",
    "MemorySourceKind",
    "MemoryStatus",
]
