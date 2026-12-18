"""Ctx-P5：压缩替代的原始内容索引（只读、可持久化 DTO）。

索引只记录“哪一块原文被哪种确定性压缩替代、覆盖范围与原文规模”，不保存原文
正文。它写入 ``ContextSnapshot.build_metadata["compaction"]["original_index"]``，
不参与 ``ContextBuilder.hash_inputs``，因此不改变模型输入 hash 与协议字段。
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from .codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    JsonValue,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_optional_str,
    require_sequence,
    require_supported_version,
)

_IDENTIFIER_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_CHAIN_DEPTH = 1
_STRATEGIES = frozenset({"snip", "collapse"})
_SCOPE_FIELDS = frozenset({"session_id", "run_id"})
_ENTRY_FIELDS = frozenset(
    {
        "schema_version",
        "compressed_ref",
        "original_refs",
        "scope",
        "content_type",
        "strategy",
        "strategy_version",
        "chain_depth",
        "coverage",
        "original_char_count",
        "artifact_ref",
    }
)
_INDEX_FIELDS = frozenset({"schema_version", "entries"})


def _require_identifier(value: Any, label: str) -> str:
    text = require_non_empty_str(value, label)
    if _IDENTIFIER_PATTERN.fullmatch(text) is None:
        raise ContractValidationError(f"{label} must be a safe identifier")
    return text


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextOriginalIndexEntry:
    """一次确定性压缩替代：``compressed_ref`` 覆盖 ``original_refs``。"""

    compressed_ref: str
    original_refs: tuple[str, ...]
    session_id: str | None
    run_id: str
    content_type: str
    strategy: str
    strategy_version: str
    chain_depth: int
    coverage: str
    original_char_count: int
    artifact_ref: str | None = None
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        _require_identifier(self.compressed_ref, "compressed_ref")
        refs = tuple(self.original_refs)
        if not refs:
            raise ContractValidationError("original_refs must not be empty")
        checked = tuple(_require_identifier(ref, "original_refs") for ref in refs)
        if len(set(checked)) != len(checked):
            raise ContractValidationError("original_refs must be unique")
        object.__setattr__(self, "original_refs", checked)
        if self.session_id is not None:
            require_non_empty_str(self.session_id, "session_id")
        require_non_empty_str(self.run_id, "run_id")
        _require_identifier(self.content_type, "content_type")
        strategy = require_non_empty_str(self.strategy, "strategy")
        if strategy not in _STRATEGIES:
            raise ContractValidationError("strategy must be one of: collapse, snip")
        _require_identifier(self.strategy_version, "strategy_version")
        require_int(self.chain_depth, "chain_depth", minimum=0, maximum=_MAX_CHAIN_DEPTH)
        require_non_empty_str(self.coverage, "coverage")
        require_int(self.original_char_count, "original_char_count", minimum=0)
        if self.artifact_ref is not None:
            if strategy != "collapse":
                raise ContractValidationError(
                    "artifact_ref is only valid for a collapse index entry"
                )
            require_non_empty_str(self.artifact_ref, "artifact_ref")

    def to_dict(self) -> dict[str, JsonValue]:
        payload: dict[str, JsonValue] = {
            "schema_version": self.schema_version,
            "compressed_ref": self.compressed_ref,
            "original_refs": list(self.original_refs),
            "scope": {"session_id": self.session_id, "run_id": self.run_id},
            "content_type": self.content_type,
            "strategy": self.strategy,
            "strategy_version": self.strategy_version,
            "chain_depth": self.chain_depth,
            "coverage": self.coverage,
            "original_char_count": self.original_char_count,
        }
        if self.artifact_ref is not None:
            payload["artifact_ref"] = self.artifact_ref
        return payload

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextOriginalIndexEntry:
        raw = require_mapping(data, "context original index entry")
        reject_unknown_fields(raw, _ENTRY_FIELDS)
        scope = require_mapping(raw.get("scope"), "scope")
        reject_unknown_fields(scope, _SCOPE_FIELDS)
        return cls(
            compressed_ref=require_non_empty_str(raw.get("compressed_ref"), "compressed_ref"),
            original_refs=require_sequence(raw.get("original_refs"), "original_refs"),
            session_id=require_optional_str(scope.get("session_id"), "scope.session_id"),
            run_id=require_non_empty_str(scope.get("run_id"), "scope.run_id"),
            content_type=require_non_empty_str(raw.get("content_type"), "content_type"),
            strategy=require_non_empty_str(raw.get("strategy"), "strategy"),
            strategy_version=require_non_empty_str(raw.get("strategy_version"), "strategy_version"),
            chain_depth=require_int(raw.get("chain_depth"), "chain_depth"),
            coverage=require_non_empty_str(raw.get("coverage"), "coverage"),
            original_char_count=require_int(raw.get("original_char_count"), "original_char_count"),
            artifact_ref=require_optional_str(raw.get("artifact_ref"), "artifact_ref"),
            schema_version=require_supported_version(raw.get("schema_version")),
        )


@dataclass(frozen=True, slots=True, kw_only=True)
class ContextOriginalIndex:
    """一次构建产出的全部替代索引；``compressed_ref`` 全局唯一。"""

    entries: tuple[ContextOriginalIndexEntry, ...]
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        entries = tuple(self.entries)
        if not entries:
            raise ContractValidationError("entries must not be empty")
        if not all(isinstance(entry, ContextOriginalIndexEntry) for entry in entries):
            raise ContractValidationError("entries must contain ContextOriginalIndexEntry")
        refs = [entry.compressed_ref for entry in entries]
        if len(set(refs)) != len(refs):
            raise ContractValidationError("compressed_ref must be unique within one index")
        object.__setattr__(self, "entries", entries)

    def by_ref(self, compressed_ref: str) -> ContextOriginalIndexEntry | None:
        for entry in self.entries:
            if entry.compressed_ref == compressed_ref:
                return entry
        return None

    def to_dict(self) -> dict[str, JsonValue]:
        return {
            "schema_version": self.schema_version,
            "entries": [entry.to_dict() for entry in self.entries],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> ContextOriginalIndex:
        raw = require_mapping(data, "context original index")
        reject_unknown_fields(raw, _INDEX_FIELDS)
        entries = require_sequence(raw.get("entries"), "entries")
        return cls(
            entries=tuple(
                ContextOriginalIndexEntry.from_dict(require_mapping(entry, "entries"))
                for entry in entries
            ),
            schema_version=require_supported_version(
                raw.get("schema_version", CURRENT_SCHEMA_VERSION)
            ),
        )


__all__ = [
    "ContextOriginalIndex",
    "ContextOriginalIndexEntry",
]
