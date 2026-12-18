"""Ctx-P3：来源身份、贡献注册元数据绑定与 Runtime 规则摘要。"""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.support import make_context

from harness_core.context.builder import ContextBuilder
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.context import (
    ContextFragment,
    ContextLifecycleScope,
    ContextProviderRequest,
    ContextProviderResult,
    ContextSemanticType,
    ContextSourceManifest,
    ContextSourceRule,
    ContextUpdatePolicy,
    InjectionPoint,
    SourceKind,
    SourceRef,
    TrustLabel,
    context_source_key,
)
from harness_core.lifecycle.kernel import LifecycleCallOutcome, LifecycleKernel
from harness_core.lifecycle.registry import (
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    LifecycleRegistrationError,
)
from harness_host.composition import build_approval_lifecycle


def _fragment(ref_id: str, content: str = "contributed context") -> ContextFragment:
    return ContextFragment(
        source=SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id=ref_id),
        trust=TrustLabel.UNTRUSTED_DATA,
        content=content,
        source_version="v1",
    )


def _rule(
    source_id: str,
    *,
    injection_point: InjectionPoint = InjectionPoint.DYNAMIC_APPEND,
    lifecycle: ContextLifecycleScope = ContextLifecycleScope.SESSION,
    update_policy: ContextUpdatePolicy = ContextUpdatePolicy.APPEND,
    order: int = 0,
) -> ContextSourceRule:
    return ContextSourceRule(
        source_id=source_id,
        semantic_type=ContextSemanticType.REFERENCE,
        injection_point=injection_point,
        order=order,
        lifecycle=lifecycle,
        update_policy=update_policy,
    )


class _Contributor:
    def __init__(
        self,
        *,
        contributor_id: str = "project-context",
        fragments: tuple[ContextFragment, ...] = (),
        excluded_sources: tuple[SourceRef, ...] = (),
        fail: bool = False,
    ) -> None:
        self.contributor_id = contributor_id
        self.contributor_version = "1.0"
        self._fragments = fragments
        self._excluded_sources = excluded_sources
        self._fail = fail

    async def contribute(
        self, request: ContextProviderRequest, context: object
    ) -> ContextProviderResult:
        if self._fail:
            raise RuntimeError("contributor exploded")
        return ContextProviderResult(
            fragments=self._fragments,
            excluded_sources=self._excluded_sources,
        )


def _registration(
    contributor: _Contributor,
    *,
    order: int = 0,
    required: bool = False,
    rule: ContextSourceRule | None = None,
) -> ExtensionRegistration:
    return ExtensionRegistration(
        extension_id=contributor.contributor_id,
        version=contributor.contributor_version,
        point=ExtensionPoint.CONTEXT_CONTRIBUTE,
        order=order,
        timeout_ms=10_000,
        singleton=False,
        required=required,
        handler=contributor,
        context_rule=rule,
    )


def _kernel(*registrations: ExtensionRegistration) -> LifecycleKernel:
    registry = ExtensionRegistry()
    for registration in registrations:
        registry.register(registration)
    return LifecycleKernel(registry.freeze())


def _request(
    *, allowlist: frozenset[str] = frozenset({"context_provider"})
) -> ContextProviderRequest:
    return ContextProviderRequest(
        run_id="run-1",
        model_call_id="model-1",
        run_kind="conversation",
        model_context_limit=4096,
        reserved_output_tokens=256,
        context_policy_version="policy-1",
        source_allowlist=allowlist,
    )


def _contribute(kernel: LifecycleKernel):
    return asyncio.run(
        kernel.contribute_context(_request(), make_context(), run_kind="conversation")
    )


def _manifest(**overrides: str | int) -> ContextSourceManifest:
    values: dict[str, object] = {
        "session_history_version": "session:v1",
        "journal_cursor": 0,
        "memory_scope_version": "memory:v1",
        "visible_tool_definitions_version": "tools:v1",
        "policy_template_version": "policy:v1",
        "run_budget_version": "budget:v1",
        "compaction_policy_version": "recent-turns-v1:1",
    }
    values.update(overrides)
    return ContextSourceManifest(**values)  # type: ignore[arg-type]


def test_context_source_key_is_the_single_canonical_identity() -> None:
    assert (
        context_source_key(SourceRef(kind=SourceKind.MEMORY, ref_id="memory:pref-1"))
        == "memory:memory:pref-1"
    )
    assert (
        context_source_key(SourceRef(kind=SourceKind.CONTEXT_PROVIDER, ref_id="provider:1"))
        == "context_provider:provider:1"
    )
    with pytest.raises(ContractValidationError, match="SourceRef"):
        context_source_key("memory:pref-1")  # type: ignore[arg-type]


def test_wildcard_rule_is_valid_metadata_but_builder_never_accepts_it() -> None:
    wildcard = _rule(ContextSourceRule.WILDCARD_SOURCE_ID)
    assert wildcard.source_id == "*"
    assert wildcard.to_dict()["source_id"] == "*"

    builder = ContextBuilder(
        system_instruction="You are a test assistant.",
        model_context_limit=4096,
        reserved_output_tokens=256,
    )
    with pytest.raises(ContractValidationError, match="unknown context source rule"):
        builder.build(
            execution_context=make_context(),
            model_call_id="model-1",
            user_text="hello",
            user_ref="input-1",
            fragments=(_fragment("provider:one"),),
            source_rules=(wildcard,),
        )


def test_manifest_digest_keys_are_present_only_when_recorded() -> None:
    plain = _manifest().to_dict()
    assert "lifecycle_registry_digest" not in plain
    assert "selection_policy_version" not in plain

    recorded = _manifest(
        lifecycle_registry_digest="digest-1",
        selection_policy_version="recent-turns-v1",
    )
    payload = recorded.to_dict()
    assert payload["lifecycle_registry_digest"] == "digest-1"
    assert payload["selection_policy_version"] == "recent-turns-v1"
    assert ContextSourceManifest.from_dict(payload) == recorded

    # A restarted Host must not treat the absent keys as a mismatch.
    legacy = ContextSourceManifest.from_dict(plain)
    assert legacy.lifecycle_registry_digest == ""
    assert legacy.selection_policy_version == ""


def test_registry_rejects_duplicate_concrete_contribution_sources() -> None:
    rule = _rule("context_provider:provider:one")
    registry = ExtensionRegistry()
    registry.register(_registration(_Contributor(), order=0, rule=rule))
    with pytest.raises(LifecycleRegistrationError, match="already claimed"):
        registry.register(_registration(_Contributor(contributor_id="other"), order=1, rule=rule))


def test_wildcard_rule_does_not_claim_a_concrete_source() -> None:
    registry = ExtensionRegistry()
    registry.register(_registration(_Contributor(contributor_id="wild"), order=0, rule=_rule("*")))
    registry.register(
        _registration(
            _Contributor(contributor_id="concrete"),
            order=1,
            rule=_rule("context_provider:provider:one"),
        )
    )
    assert len(registry.registrations(ExtensionPoint.CONTEXT_CONTRIBUTE)) == 2


def test_registry_digest_only_covers_contribution_metadata() -> None:
    assert LifecycleKernel(ExtensionRegistry().freeze()).context_registry_digest is None

    rule = _rule("context_provider:provider:one")
    first = _kernel(_registration(_Contributor(contributor_id="a"), order=0, rule=rule))
    second = _kernel(_registration(_Contributor(contributor_id="b"), order=0, rule=rule))
    assert first.context_registry_digest is not None
    assert second.context_registry_digest is not None
    # Registration call order never changes the digest: extension_id and order do.
    assert first.context_registry_digest != second.context_registry_digest

    changed = _kernel(
        _registration(
            _Contributor(contributor_id="a"),
            order=0,
            rule=_rule("context_provider:provider:one", order=7),
        )
    )
    assert changed.context_registry_digest != first.context_registry_digest


def test_wildcard_rule_binds_every_accepted_source() -> None:
    contributor = _Contributor(fragments=(_fragment("provider:one"), _fragment("provider:two")))
    kernel = _kernel(_registration(contributor, rule=_rule("*", order=3)))

    outcome = _contribute(kernel)

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert [key for key, _ in outcome.context_rules] == [
        "context_provider:provider:one",
        "context_provider:provider:two",
    ]
    assert all(rule.order == 3 for _, rule in outcome.context_rules)
    assert all(rule.source_id == key for key, rule in outcome.context_rules)


def test_concrete_rule_must_match_exactly_one_supplied_source() -> None:
    unmatched = _Contributor(fragments=(_fragment("provider:one"),))
    optional = _contribute(
        _kernel(_registration(unmatched, rule=_rule("context_provider:provider:other")))
    )
    assert optional.outcome is LifecycleCallOutcome.RETURNED
    assert optional.context_rules == ()
    assert "context_contribution_invalid" in optional.warnings

    required = _contribute(
        _kernel(
            _registration(
                _Contributor(fragments=(_fragment("provider:one"),)),
                required=True,
                rule=_rule("context_provider:provider:other"),
            )
        )
    )
    assert required.outcome is LifecycleCallOutcome.INVALID_RESULT
    assert required.required_failure == "context_contribution_invalid"


def test_concrete_rule_binds_the_matching_source_and_keeps_authority() -> None:
    rule = ContextSourceRule(
        source_id="context_provider:provider:one",
        semantic_type=ContextSemanticType.INSTRUCTION,
        injection_point=InjectionPoint.STATIC_SYSTEM_AFTER,
        order=2,
        lifecycle=ContextLifecycleScope.GLOBAL,
        update_policy=ContextUpdatePolicy.FROZEN,
        authority=TrustLabel.UNTRUSTED_DATA,
    )
    kernel = _kernel(_registration(_Contributor(fragments=(_fragment("provider:one"),)), rule=rule))

    outcome = _contribute(kernel)

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert len(outcome.context_rules) == 1
    key, bound = outcome.context_rules[0]
    assert key == "context_provider:provider:one"
    assert bound == rule
    # Binding metadata never elevates the fragment's own trust label.
    assert outcome.fragments[0].trust is TrustLabel.UNTRUSTED_DATA


def test_source_dropped_by_a_ref_conflict_is_not_bound() -> None:
    rule_one = _rule("context_provider:provider:one")
    duplicate = _Contributor(contributor_id="duplicate", fragments=(_fragment("provider:one"),))
    kernel = _kernel(
        _registration(
            _Contributor(contributor_id="first", fragments=(_fragment("provider:one"),)),
            order=0,
            rule=rule_one,
        ),
        _registration(duplicate, order=1, rule=_rule("*")),
    )

    outcome = _contribute(kernel)

    assert outcome.outcome is LifecycleCallOutcome.RETURNED
    assert [key for key, _ in outcome.context_rules] == ["context_provider:provider:one"]
    assert "context_contribution_conflict" in outcome.warnings


def test_composition_binds_rules_by_concrete_contributor_id() -> None:
    contributor = _Contributor(contributor_id="project-context")
    rule = _rule("context_provider:provider:one")

    kernel = build_approval_lifecycle(
        None, (), (contributor,), contributor_rules={"project-context": rule}
    )

    assert kernel is not None
    assert kernel.context_registry_digest is not None
    registration = kernel._registry.registrations(ExtensionPoint.CONTEXT_CONTRIBUTE)[0]
    assert registration.context_rule == rule

    with pytest.raises(ValueError, match="registered contributor"):
        build_approval_lifecycle(None, (), (contributor,), contributor_rules={"unknown": rule})
    with pytest.raises(ValueError, match="ContextSourceRule"):
        build_approval_lifecycle(
            None,
            (),
            (contributor,),
            contributor_rules={"project-context": object()},  # type: ignore[dict-item]
        )
