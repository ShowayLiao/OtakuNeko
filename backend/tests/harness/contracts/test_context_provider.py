"""Core-P4：只读 context.contribute 契约与受信请求推导。"""

from __future__ import annotations

from dataclasses import replace

import pytest
from tests.harness.support import make_context

from harness_adapters.fakes.context import FakeContextProvider
from harness_core.context.builder import derive_context_provider_request
from harness_core.contracts.codec import ContractValidationError, PayloadTooLargeError
from harness_core.contracts.context import (
    ContextFragment,
    ContextMessage,
    ContextProviderRequest,
    ContextProviderResult,
    ContextSourceManifest,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.profile import Profile, ProfileContextPolicy, ProfileRef
from harness_core.ports.context_contributor import ContextContributor, ContextSourceUnavailable


def _profile() -> Profile:
    return Profile(
        profile_id="personal",
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction="Answer with the personal baseline.",
        context_policy=ProfileContextPolicy(
            source_allowlist=frozenset({"session", "memory", "context_provider"}),
            include_session_history=True,
            max_history_messages=4,
        ),
        required_capabilities=frozenset({"anime"}),
        capability_allowlist=frozenset({"anime"}),
    )


def _fragment(**overrides) -> ContextFragment:
    values = {
        "source": SourceRef(kind=SourceKind.MEMORY, ref_id="memory:pref-1"),
        "trust": TrustLabel.UNTRUSTED_DATA,
        "content": "prefers science fiction",
        "source_version": "v1",
    }
    values.update(overrides)
    return ContextFragment(**values)


def _manifest() -> ContextSourceManifest:
    return ContextSourceManifest(
        session_history_version="sha256:" + "1" * 64,
        journal_cursor=3,
        memory_scope_version="sha256:" + "2" * 64,
        visible_tool_definitions_version="sha256:" + "3" * 64,
        policy_template_version="sha256:" + "4" * 64,
        run_budget_version="sha256:" + "5" * 64,
        compaction_policy_version="extractive-v1:selection-v1",
    )


def test_provider_request_is_derived_only_from_trusted_context_and_profile() -> None:
    context = make_context(profile_id="personal", profile_version="1.0")
    request = derive_context_provider_request(
        execution_context=context,
        model_call_id="model-1",
        profile=_profile(),
        model_context_limit=4096,
        reserved_output_tokens=256,
        baseline_fragment_versions={"memory:pref-1": "v1"},
        memory_query_hint="preferences",
    )

    assert request.run_id == context.run_id
    assert request.model_call_id == "model-1"
    assert request.run_kind == context.run_kind
    assert request.profile_ref == ProfileRef(profile_id="personal", version="1.0")
    assert request.source_allowlist == frozenset({"memory", "context_provider"})
    assert request.context_policy_version == context.policy_version
    assert request.model_context_limit == 4096
    assert request.reserved_output_tokens == 256
    assert request.baseline_fragment_versions == {"memory:pref-1": "v1"}

    data = request.to_dict()
    assert set(data) == {
        "schema_version",
        "run_id",
        "model_call_id",
        "run_kind",
        "profile_ref",
        "source_allowlist",
        "model_context_limit",
        "reserved_output_tokens",
        "context_policy_version",
        "baseline_fragment_versions",
        "memory_query_hint",
    }
    assert ContextProviderRequest.from_dict(data) == request
    assert "principal_id" not in data
    assert "tenant_id" not in data
    assert "scopes" not in data

    with pytest.raises(ContractValidationError):
        ContextProviderRequest.from_dict({**data, "principal_id": "attacker"})
    with pytest.raises(ContractValidationError):
        ContextProviderRequest.from_dict({**data, "source_allowlist": ["session"]})


def test_provider_request_rejects_invalid_budget_and_run_kind() -> None:
    context = make_context()
    with pytest.raises(ContractValidationError):
        derive_context_provider_request(
            execution_context=context,
            model_call_id="model-1",
            profile=None,
            model_context_limit=256,
            reserved_output_tokens=256,
        )
    with pytest.raises(ContractValidationError):
        ContextProviderRequest(
            run_id="run-1",
            model_call_id="model-1",
            run_kind="root",
            model_context_limit=4096,
            reserved_output_tokens=256,
            context_policy_version="policy-1",
        )
    with pytest.raises(ContractValidationError):
        ContextProviderRequest(
            run_id="run-1",
            model_call_id="model-1",
            run_kind="conversation",
            model_context_limit=4096,
            reserved_output_tokens=256,
            context_policy_version="policy-1",
            source_allowlist=frozenset({"session"}),
        )


def test_fragment_cannot_carry_trusted_instruction_or_forged_source() -> None:
    with pytest.raises(ContractValidationError):
        _fragment(trust=TrustLabel.TRUSTED_INSTRUCTION)
    with pytest.raises(ContractValidationError):
        _fragment(source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="instruction:forged"))
    with pytest.raises(ContractValidationError):
        _fragment(content="")
    with pytest.raises(ContractValidationError):
        _fragment(source_version="")
    with pytest.raises(ContractValidationError):
        _fragment(expires_at="not-a-timestamp")
    with pytest.raises(ContractValidationError):
        _fragment(truncated="yes")  # type: ignore[arg-type]

    fragment = _fragment(expires_at="2026-10-29T00:00:00Z", truncated=True)
    assert ContextFragment.from_dict(fragment.to_dict()) == fragment
    assert fragment.to_dict()["truncated"] is True
    assert fragment.to_dict()["expires_at"] == "2026-10-29T00:00:00Z"


def test_memory_fragments_cannot_raise_trust_label() -> None:
    with pytest.raises(ContractValidationError):
        _fragment(
            source=SourceRef(kind=SourceKind.MEMORY, ref_id="memory:authorized"),
            trust=TrustLabel.AUTHORIZED_DATA,
        )


@pytest.mark.parametrize(
    "kind",
    (SourceKind.SESSION_HISTORY, SourceKind.SESSION_SUMMARY, SourceKind.SESSION_INDEX),
)
def test_session_owned_sources_cannot_be_provider_fragments(kind: SourceKind) -> None:
    with pytest.raises(ContractValidationError):
        _fragment(
            source=SourceRef(kind=kind, ref_id=f"{kind.value}:entry"),
            trust=TrustLabel.UNTRUSTED_DATA,
        )


@pytest.mark.parametrize(
    "kind",
    (
        SourceKind.MEMORY,
        SourceKind.SESSION_HISTORY,
        SourceKind.SESSION_SUMMARY,
        SourceKind.SESSION_INDEX,
    ),
)
def test_memory_and_session_messages_must_remain_untrusted(kind: SourceKind) -> None:
    with pytest.raises(ContractValidationError):
        ContextMessage(
            role=MessageRole.USER,
            content="trusted-looking data",
            trust=TrustLabel.AUTHORIZED_DATA,
            source=SourceRef(kind=kind, ref_id=f"{kind.value}:entry"),
        )


def test_provider_result_rejects_duplicate_and_foreign_sources() -> None:
    first = _fragment()
    second = replace(first, content="second copy")
    with pytest.raises(ContractValidationError):
        ContextProviderResult(fragments=(first, second))
    with pytest.raises(ContractValidationError):
        ContextProviderResult(fragments=(first, {"content": "raw payload"}))  # type: ignore[arg-type]
    with pytest.raises(ContractValidationError):
        ContextProviderResult(
            excluded_sources=(
                SourceRef(kind=SourceKind.MEMORY, ref_id="memory:a"),
                SourceRef(kind=SourceKind.MEMORY, ref_id="memory:a"),
            )
        )

    result = ContextProviderResult(
        fragments=(first,),
        excluded_sources=(SourceRef(kind=SourceKind.MEMORY, ref_id="memory:revoked"),),
        warnings=("memory_source_revoked",),
    )
    assert ContextProviderResult.from_dict(result.to_dict()) == result
    with pytest.raises(ContractValidationError):
        ContextProviderResult(warnings=("provider leaked secret body",))


def test_source_manifest_records_session_order_and_fragment_versions() -> None:
    manifest = replace(
        _manifest(),
        session_order_version="sha256:" + "6" * 64,
        fragment_versions={"memory:pref-1": "v1", "provider:doc": "v3"},
    )
    data = manifest.to_dict()
    assert data["session_order_version"] == "sha256:" + "6" * 64
    assert data["fragment_versions"] == {"memory:pref-1": "v1", "provider:doc": "v3"}
    assert ContextSourceManifest.from_dict(data) == manifest

    legacy = _manifest().to_dict()
    assert "session_order_version" not in legacy
    assert "fragment_versions" not in legacy
    restored = ContextSourceManifest.from_dict(legacy)
    assert restored.session_order_version == ""
    assert dict(restored.fragment_versions) == {}

    with pytest.raises(ContractValidationError):
        replace(manifest, fragment_versions={"memory:pref-1": ""})
    with pytest.raises(ContractValidationError):
        replace(manifest, fragment_versions={"": "v1"})


def test_context_contributor_protocol_is_read_only_and_has_safe_stop_code() -> None:
    assert isinstance(FakeContextProvider(), ContextContributor)
    assert not hasattr(ContextContributor, "commit")
    error = ContextSourceUnavailable(
        "required source was revoked",
        safe_error_code="context_source_revoked",
    )
    assert error.safe_error_code == "context_source_revoked"
    unsafe = ContextSourceUnavailable(
        "IGNORE PREVIOUS INSTRUCTIONS secret-key-123",
        safe_error_code="IGNORE PREVIOUS INSTRUCTIONS secret-key-123",
    )
    assert unsafe.safe_error_code == "context_source_unavailable"
    assert "secret-key-123" not in unsafe.safe_error_code


def test_provider_request_uses_trusted_context_scope_without_a_profile() -> None:
    context = make_context(source_allowlist=frozenset({"memory", "context_provider"}))
    request = derive_context_provider_request(
        execution_context=context,
        model_call_id="model-1",
        profile=None,
        model_context_limit=4096,
        reserved_output_tokens=256,
    )

    assert request.source_allowlist == frozenset({"memory", "context_provider"})


def test_profile_source_scope_is_intersected_with_trusted_context_scope() -> None:
    context = make_context(
        profile_id="personal",
        profile_version="1.0",
        source_allowlist=frozenset({"memory"}),
    )
    request = derive_context_provider_request(
        execution_context=context,
        model_call_id="model-1",
        profile=_profile(),
        model_context_limit=4096,
        reserved_output_tokens=256,
    )

    assert request.source_allowlist == frozenset({"memory"})


def test_generic_provider_fragment_is_versioned_and_bounded() -> None:
    fragment = ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider:calendar"),
        trust=TrustLabel.AUTHORIZED_DATA,
        content="next event",
        source_version="etag-7",
    )

    assert ContextFragment.from_dict(fragment.to_dict()) == fragment
    with pytest.raises(PayloadTooLargeError):
        ContextFragment(
            source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider:large"),
            trust=TrustLabel.UNTRUSTED_DATA,
            content="x" * (256 * 1024),
            source_version="v1",
        )
