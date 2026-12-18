from __future__ import annotations

import pytest
from tests.harness.support import make_budget, make_context

from harness_core.contracts.child_run import derive_child_scope
from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.profile import (
    ChildDelegationPolicy,
    Profile,
    ProfileContextPolicy,
    ProfileRef,
)


def _profile(
    profile_id: str,
    *,
    allowed: tuple[ProfileRef, ...] = (),
    capabilities: frozenset[str] = frozenset(),
    sources: frozenset[str] = frozenset(),
    recursive: bool = False,
) -> Profile:
    return Profile(
        profile_id=profile_id,
        version="1.0",
        input_schema={"type": "string"},
        output_schema={"type": "string"},
        system_instruction=f"Trusted {profile_id} instruction.",
        context_policy=ProfileContextPolicy(source_allowlist=sources),
        required_capabilities=frozenset(),
        capability_allowlist=capabilities,
        child_delegation=ChildDelegationPolicy(
            allowed_profiles=allowed,
            capability_allowlist=capabilities,
            source_allowlist=sources,
            budget_limit=make_budget(max_model_calls=2, max_tool_calls=1, max_steps=4),
            allow_recursive=recursive,
            max_depth=2 if recursive else 0,
        ),
    )


def test_child_context_is_only_the_intersection_of_parent_delegation_and_child_profile() -> None:
    child_ref = ProfileRef(profile_id="child", version="1.0")
    parent_profile = _profile(
        "parent",
        allowed=(child_ref,),
        capabilities=frozenset({"search", "write"}),
        sources=frozenset({"memory", "library"}),
        recursive=True,
    )
    child_profile = _profile(
        "child",
        capabilities=frozenset({"search", "calendar"}),
        sources=frozenset({"memory", "calendar"}),
    )
    parent = make_context(
        run_id="parent-run",
        capability_allowlist=("search", "write"),
        source_allowlist=frozenset(),
        deadline="2026-10-28T02:00:00Z",
    )

    scope = derive_child_scope(
        parent,
        parent_profile=parent_profile,
        child_profile=child_profile,
        child_run_id="child-run",
        parent_step_id="parent-step",
        parent_budget=make_budget(max_model_calls=5, max_tool_calls=4, max_steps=8),
    )

    assert scope.context.run_kind == "child"
    assert scope.context.parent_run_id == "parent-run"
    assert scope.context.principal_id == parent.principal_id
    assert scope.context.authorization_subject_ref == parent.authorization_subject_ref
    assert scope.context.delegation_ref == parent.delegation_ref
    assert scope.context.tenant_id == parent.tenant_id
    assert scope.context.roles == parent.roles
    assert scope.context.scopes == parent.scopes
    assert scope.context.session_id is None
    assert scope.context.task_query_id is None
    assert scope.context.capability_allowlist == frozenset({"search"})
    assert scope.source_allowlist == frozenset({"memory"})
    assert scope.budget.max_model_calls == 2
    assert scope.budget.max_tool_calls == 1
    assert scope.budget.max_steps == 4
    assert scope.context.deadline == parent.deadline


def test_child_profile_not_allowlisted_by_trusted_parent_is_rejected() -> None:
    parent_profile = _profile("parent", capabilities=frozenset({"search"}))
    child_profile = _profile("child", capabilities=frozenset({"search"}))

    with pytest.raises(ContractValidationError, match="not allowed"):
        derive_child_scope(
            make_context(run_id="parent-run"),
            parent_profile=parent_profile,
            child_profile=child_profile,
            child_run_id="child-run",
            parent_step_id="parent-step",
            parent_budget=make_budget(),
        )


def test_child_recursion_is_disabled_by_default_even_if_input_requests_it() -> None:
    profile = _profile("child")

    assert not profile.child_delegation.allow_recursive
    assert profile.child_delegation.max_depth == 0
    with pytest.raises(ContractValidationError, match="unknown field"):
        profile.child_delegation.from_dict(
            {"allow_recursive": True, "max_depth": 3, "model_may_enable": True}
        )
