"""Ctx-P1 契约类型骨架测试（ADR-0038）。

覆盖枚举冻结值、注入位置→区域派生、``ContextSourceRule`` 默认值与 fail-closed 校验、
``ContextBlock`` 旧字典兼容与 ``to_dict`` 零行为变更、新字段回环，以及上下文序列化
完整性。
"""

from __future__ import annotations

import json
from enum import StrEnum

import pytest

from harness_core.contracts import (
    ContextBlock,
    ContextBuildRequest,
    ContextLifecycleScope,
    ContextSemanticType,
    ContextSnapshot,
    ContextSourceManifest,
    ContextSourceRule,
    ContextUpdatePolicy,
    ContextZone,
    InjectionPoint,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.codec import CURRENT_SCHEMA_VERSION, ContractValidationError

_OLD_BLOCK_DICT: dict[str, object] = {
    "schema_version": CURRENT_SCHEMA_VERSION,
    "role": "user",
    "content": "hello",
    "trust": "untrusted_data",
    "source": {
        "schema_version": CURRENT_SCHEMA_VERSION,
        "kind": "user_input",
        "ref_id": "input-1",
    },
    "token_estimate": 3,
}

# 升级前 ContextBlock.to_dict() 的规范化 JSON 字节基准；Ctx-P1 不得改变它。
_OLD_BLOCK_CANONICAL_JSON = (
    '{"content":"hello","role":"user","schema_version":"1.0",'
    '"source":{"kind":"user_input","ref_id":"input-1","schema_version":"1.0"},'
    '"token_estimate":3,"trust":"untrusted_data"}'
)

_NEW_BLOCK_METADATA: dict[str, object] = {
    "block_id": "block-1",
    "content_version": "sha256:" + "a" * 64,
    "semantic_type": "history",
    "zone": "semi_static",
    "injection_point": "semi_static.before_history",
    "lifecycle": "session",
    "update_policy": "replace",
}


def _enum_values(enum_type: type[StrEnum]) -> set[str]:
    return {member.value for member in enum_type}


def _block() -> ContextBlock:
    return ContextBlock(
        role=MessageRole.USER,
        content="hello",
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="input-1"),
        token_estimate=3,
    )


def _manifest() -> ContextSourceManifest:
    return ContextSourceManifest(
        session_history_version="sha256:" + "1" * 64,
        journal_cursor=7,
        memory_scope_version="sha256:" + "2" * 64,
        visible_tool_definitions_version="sha256:" + "3" * 64,
        policy_template_version="sha256:" + "4" * 64,
        run_budget_version="sha256:" + "5" * 64,
        compaction_policy_version="sha256:" + "6" * 64,
    )


def test_context_zone_values_match_adr_0038() -> None:
    assert _enum_values(ContextZone) == {"static", "semi_static", "dynamic"}


def test_injection_point_values_match_adr_0038() -> None:
    assert _enum_values(InjectionPoint) == {
        "static.system.before",
        "static.system.after",
        "static.tools.extensions",
        "semi_static.before_history",
        "semi_static.after_history",
        "dynamic.before_user_input",
        "dynamic.after_user_input",
        "dynamic.append",
    }
    assert len(InjectionPoint) == 8


@pytest.mark.parametrize(
    ("point", "expected_zone"),
    [
        (InjectionPoint.STATIC_SYSTEM_BEFORE, ContextZone.STATIC),
        (InjectionPoint.STATIC_SYSTEM_AFTER, ContextZone.STATIC),
        (InjectionPoint.STATIC_TOOLS_EXTENSIONS, ContextZone.STATIC),
        (InjectionPoint.SEMI_STATIC_BEFORE_HISTORY, ContextZone.SEMI_STATIC),
        (InjectionPoint.SEMI_STATIC_AFTER_HISTORY, ContextZone.SEMI_STATIC),
        (InjectionPoint.DYNAMIC_BEFORE_USER_INPUT, ContextZone.DYNAMIC),
        (InjectionPoint.DYNAMIC_AFTER_USER_INPUT, ContextZone.DYNAMIC),
        (InjectionPoint.DYNAMIC_APPEND, ContextZone.DYNAMIC),
    ],
)
def test_injection_point_derives_zone(point: InjectionPoint, expected_zone: ContextZone) -> None:
    assert point.zone is expected_zone


def test_lifecycle_scope_values_match_adr_0038() -> None:
    assert _enum_values(ContextLifecycleScope) == {
        "global",
        "profile",
        "session",
        "run",
        "task",
        "call",
    }


def test_update_policy_values_match_adr_0038() -> None:
    assert _enum_values(ContextUpdatePolicy) == {
        "frozen",
        "append",
        "supersede",
        "replace",
        "remove",
    }


def test_semantic_type_values_match_adr_0038() -> None:
    assert _enum_values(ContextSemanticType) == {
        "instruction",
        "tool_definition",
        "history",
        "user_input",
        "reference",
        "tool_exchange",
        "memory",
        "session_summary",
        "session_index",
        "mailbox",
        "context_attachment",
        "runtime_control",
    }


def test_source_rule_defaults_are_minimal_privilege() -> None:
    rule = ContextSourceRule(source_id="memory", semantic_type=ContextSemanticType.MEMORY)

    assert rule.injection_point is InjectionPoint.DYNAMIC_APPEND
    assert rule.injection_point.zone is ContextZone.DYNAMIC
    assert rule.order == 0
    assert rule.lifecycle is ContextLifecycleScope.SESSION
    assert rule.update_policy is ContextUpdatePolicy.APPEND
    assert rule.authority is TrustLabel.UNTRUSTED_DATA
    assert rule.trigger == "always"
    assert rule.compression_policy == "default"
    assert rule.schema_version == CURRENT_SCHEMA_VERSION


def test_source_rule_instruction_authority_is_allowed_only_for_instruction() -> None:
    rule = ContextSourceRule(
        source_id="core.instruction",
        semantic_type=ContextSemanticType.INSTRUCTION,
        injection_point=InjectionPoint.STATIC_SYSTEM_BEFORE,
        lifecycle=ContextLifecycleScope.RUN,
        update_policy=ContextUpdatePolicy.FROZEN,
        authority=TrustLabel.TRUSTED_INSTRUCTION,
        trigger="run_start",
        compression_policy="preserve",
    )
    assert rule.authority is TrustLabel.TRUSTED_INSTRUCTION
    assert rule.injection_point.zone is ContextZone.STATIC


@pytest.mark.parametrize(
    "data",
    [
        {},
        {"source_id": "", "semantic_type": "memory"},
        {"source_id": "   ", "semantic_type": "memory"},
        {"source_id": "bad id!", "semantic_type": "memory"},
        {"source_id": "memory", "semantic_type": "not_a_semantic_type"},
    ],
)
def test_source_rule_from_dict_rejects_invalid_identity(data: dict[str, object]) -> None:
    with pytest.raises((ContractValidationError, ValueError)):
        ContextSourceRule.from_dict(data)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"order": -1},
        {"order": 1001},
        {"order": True},
        {"injection_point": "dynamic.middle"},
        {"lifecycle": "forever"},
        {"update_policy": "merge"},
        {"trigger": "not a code!"},
        {"compression_policy": ""},
    ],
)
def test_source_rule_rejects_invalid_fields(kwargs: dict[str, object]) -> None:
    with pytest.raises((ContractValidationError, ValueError)):
        ContextSourceRule(
            source_id="memory",
            semantic_type=ContextSemanticType.MEMORY,
            **kwargs,
        )


def test_source_rule_rejects_authority_escalation() -> None:
    with pytest.raises(ContractValidationError, match="trusted_instruction"):
        ContextSourceRule(
            source_id="user.input",
            semantic_type=ContextSemanticType.USER_INPUT,
            authority=TrustLabel.TRUSTED_INSTRUCTION,
        )
    with pytest.raises(ContractValidationError, match="TrustLabel"):
        ContextSourceRule(
            source_id="user.input",
            semantic_type=ContextSemanticType.USER_INPUT,
            authority="trusted_instruction",  # type: ignore[arg-type]
        )


def test_source_rule_roundtrip_through_dict() -> None:
    rule = ContextSourceRule(
        source_id="session.history",
        semantic_type=ContextSemanticType.HISTORY,
        injection_point=InjectionPoint.SEMI_STATIC_BEFORE_HISTORY,
        order=40,
        lifecycle=ContextLifecycleScope.SESSION,
        update_policy=ContextUpdatePolicy.APPEND,
        authority=TrustLabel.UNTRUSTED_DATA,
        trigger="every_call",
        compression_policy="compactible",
    )
    assert ContextSourceRule.from_dict(rule.to_dict()) == rule
    minimal = ContextSourceRule.from_dict({"source_id": "memory", "semantic_type": "memory"})
    assert minimal == ContextSourceRule(
        source_id="memory", semantic_type=ContextSemanticType.MEMORY
    )


def test_old_context_block_dict_remains_compatible() -> None:
    block = ContextBlock.from_dict(_OLD_BLOCK_DICT)

    assert block.block_id is None
    assert block.content_version is None
    assert block.semantic_type is None
    assert block.zone is None
    assert block.injection_point is None
    assert block.lifecycle is None
    assert block.update_policy is None
    assert block.to_dict() == _OLD_BLOCK_DICT


def test_context_block_to_dict_is_byte_identical_to_upgrade_baseline() -> None:
    block = _block()

    assert list(block.to_dict()) == [
        "schema_version",
        "role",
        "content",
        "trust",
        "source",
        "token_estimate",
    ]
    assert json.dumps(block.to_dict(), sort_keys=True, separators=(",", ":")) == (
        _OLD_BLOCK_CANONICAL_JSON
    )


def test_context_block_new_metadata_roundtrips_without_changing_old_output() -> None:
    data = {**_OLD_BLOCK_DICT, **_NEW_BLOCK_METADATA}
    block = ContextBlock.from_dict(data)

    assert block.block_id == "block-1"
    assert block.content_version == "sha256:" + "a" * 64
    assert block.semantic_type is ContextSemanticType.HISTORY
    assert block.zone is ContextZone.SEMI_STATIC
    assert block.injection_point is InjectionPoint.SEMI_STATIC_BEFORE_HISTORY
    assert block.lifecycle is ContextLifecycleScope.SESSION
    assert block.update_policy is ContextUpdatePolicy.REPLACE
    # 新字段是内部元数据，不得进入既有 to_dict 输出。
    assert block.to_dict() == _OLD_BLOCK_DICT


def test_context_block_accepts_explicit_null_metadata() -> None:
    data = {
        **_OLD_BLOCK_DICT,
        "block_id": None,
        "content_version": None,
        "semantic_type": None,
        "zone": None,
        "injection_point": None,
        "lifecycle": None,
        "update_policy": None,
    }
    assert ContextBlock.from_dict(data).to_dict() == _OLD_BLOCK_DICT


@pytest.mark.parametrize(
    "metadata",
    [
        {"block_id": "bad block!"},
        {"content_version": ""},
        {"semantic_type": "bogus"},
        {"zone": "bogus"},
        {"injection_point": "bogus"},
        {"lifecycle": "bogus"},
        {"update_policy": "bogus"},
    ],
)
def test_context_block_rejects_invalid_metadata(metadata: dict[str, object]) -> None:
    with pytest.raises((ContractValidationError, ValueError)):
        ContextBlock.from_dict({**_OLD_BLOCK_DICT, **metadata})


def test_source_kind_values_keep_existing_set_and_add_control_sources() -> None:
    assert SourceKind.MAILBOX.value == "mailbox"
    assert SourceKind.RUNTIME_CONTROL.value == "runtime_control"
    assert {kind.value for kind in SourceKind} == {
        "instruction",
        "user_input",
        "session_history",
        "tool_result",
        "memory",
        "model_output",
        "session_summary",
        "session_index",
        "context_provider",
        "mailbox",
        "runtime_control",
    }


def test_snapshot_serialization_stays_complete_with_new_block_metadata() -> None:
    block = ContextBlock.from_dict({**_OLD_BLOCK_DICT, **_NEW_BLOCK_METADATA})
    snapshot = ContextSnapshot(
        snapshot_id="snapshot-1",
        snapshot_hash="sha256:" + "b" * 64,
        run_id="run-1",
        model_call_id="model-call-1",
        blocks=(block,),
        projected_tool_definitions=(),
        estimated_input_tokens=3,
        reserved_output_tokens=64,
        source_versions=_manifest(),
    )

    restored = ContextSnapshot.from_dict(snapshot.to_dict())

    # 快照序列化仍完整且幂等；组件元数据是内部投影元数据，本批不持久化，
    # 因此恢复后为 None（持久化边界在 Ctx-P6 裁决），但旧字段字节等价。
    assert restored.to_dict() == snapshot.to_dict()
    assert restored.blocks[0].to_dict() == block.to_dict()
    assert restored.blocks[0].semantic_type is None
    assert restored.source_versions is not None
    assert restored.source_versions.to_dict() == snapshot.source_versions.to_dict()


def test_context_build_request_is_retained_as_placeholder() -> None:
    assert ContextBuildRequest.__doc__ is not None
    assert "Ctx-P3" in ContextBuildRequest.__doc__
