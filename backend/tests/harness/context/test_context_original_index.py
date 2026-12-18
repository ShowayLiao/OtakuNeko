"""Ctx-P5：ContextOriginalIndex 数据契约（可序列化、可校验、确定性）。"""

from __future__ import annotations

import json
from dataclasses import FrozenInstanceError, replace

import pytest

from harness_core.contracts.codec import ContractError, ContractValidationError
from harness_core.contracts.context_index import (
    ContextOriginalIndex,
    ContextOriginalIndexEntry,
)


def _snip_entry(**overrides: object) -> ContextOriginalIndexEntry:
    base: dict[str, object] = {
        "compressed_ref": "snip-v1:run-1:user",
        "original_refs": ("run-1:user",),
        "session_id": "session-1",
        "run_id": "run-1",
        "content_type": "user_input",
        "strategy": "snip",
        "strategy_version": "snip-v1",
        "chain_depth": 0,
        "coverage": "component:user",
        "original_char_count": 4_096,
    }
    base.update(overrides)
    return ContextOriginalIndexEntry(**base)  # type: ignore[arg-type]


def _collapse_entry(**overrides: object) -> ContextOriginalIndexEntry:
    base: dict[str, object] = {
        "compressed_ref": "collapse:0123",
        "original_refs": ("run-1:user", "run-1:assistant"),
        "session_id": "session-1",
        "run_id": "run-1",
        "content_type": "session.history",
        "strategy": "collapse",
        "strategy_version": "collapse-v1",
        "chain_depth": 1,
        "coverage": "history:1,2+memory:memory:pref-1",
        "original_char_count": 12_288,
    }
    base.update(overrides)
    return ContextOriginalIndexEntry(**base)  # type: ignore[arg-type]


def test_snip_and_collapse_entries_round_trip_through_dicts() -> None:
    snip = _snip_entry()
    collapse = _collapse_entry(artifact_ref="artifact:summaries/1")
    for entry in (snip, collapse):
        restored = ContextOriginalIndexEntry.from_dict(entry.to_dict())
        assert restored == entry
        assert json.loads(json.dumps(entry.to_dict())) == entry.to_dict()
        assert entry.to_dict()["schema_version"]


def test_index_round_trip_and_helpers() -> None:
    index = ContextOriginalIndex(
        entries=(
            _snip_entry(),
            _collapse_entry(),
        )
    )
    restored = ContextOriginalIndex.from_dict(index.to_dict())
    assert restored == index
    assert restored.by_ref("snip-v1:run-1:user") == _snip_entry()
    assert restored.by_ref("collapse:1234") is None
    for entry in index.entries:
        assert entry.artifact_ref is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"strategy": "microcompact"},
        {"strategy_version": ""},
        {"chain_depth": 2},
        {"chain_depth": -1},
        {"original_refs": ()},
        {"original_refs": ("run-1:user", "run-1:user")},
        {"session_id": None, "run_id": None},
        {"original_char_count": -1},
        {"compressed_ref": "snip-v1:" + "x" * 200},
        {"artifact_ref": "artifact:summaries/1", "strategy": "snip", "chain_depth": 0},
    ],
)
def test_entry_rejects_invalid_shapes(overrides: dict[str, object]) -> None:
    with pytest.raises(ContractValidationError):
        _snip_entry(**overrides)


def test_entry_rejects_unknown_and_missing_dict_fields() -> None:
    payload = _snip_entry().to_dict()
    with pytest.raises(ContractError):
        ContextOriginalIndexEntry.from_dict({**payload, "future_field": 1})
    payload.pop("coverage")
    with pytest.raises(ContractError):
        ContextOriginalIndexEntry.from_dict(payload)


def test_index_requires_unique_compressed_refs() -> None:
    with pytest.raises(ContractValidationError, match="unique"):
        ContextOriginalIndex(entries=(_snip_entry(), _snip_entry()))
    with pytest.raises(ContractValidationError):
        ContextOriginalIndex(entries=())


def test_entry_is_frozen_and_validates_scope() -> None:
    entry = _snip_entry()
    with pytest.raises(FrozenInstanceError):
        entry.run_id = "other"  # type: ignore[misc]
    assert replace(entry, session_id=None).session_id is None
