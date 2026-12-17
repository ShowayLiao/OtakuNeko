from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest
from tests.harness.support import make_context

from harness_application.profiles import ProfileRegistry
from harness_core.contracts.child_run import ChildRunIntent
from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.profile import (
    ChildDelegationPolicy,
    Profile,
    ProfileContextPolicy,
    ProfileRef,
)

FIXTURE = Path(__file__).resolve().parent / "fixtures" / "core_p3" / "profile_child_run_v1.json"


def _fixture() -> dict[str, object]:
    return json.loads(FIXTURE.read_text(encoding="utf-8"))


def test_profile_fixture_round_trips_with_trusted_execution_requirements() -> None:
    fixture = _fixture()
    profile = Profile.from_dict(fixture["profile"])

    assert Profile.from_dict(profile.to_dict()) == profile
    assert profile.ref == ProfileRef(profile_id="research", version="1.0")
    assert profile.required_capabilities == frozenset({"search"})
    assert profile.capability_allowlist == frozenset({"search"})
    assert profile.context_policy.source_allowlist == frozenset({"session", "memory"})
    assert profile.child_delegation.allowed_profiles == (
        ProfileRef(profile_id="summarize", version="1.0"),
    )


def test_application_profile_registry_resolves_exact_versions_and_rejects_redefinition() -> None:
    profile = Profile(
        profile_id="research",
        version="1.0",
        input_schema={"type": "object", "required": ["topic"]},
        output_schema={"type": "string"},
        system_instruction="Research only the supplied topic.",
        context_policy=ProfileContextPolicy(source_allowlist=frozenset({"memory"})),
        required_capabilities=frozenset({"search"}),
        capability_allowlist=frozenset({"search"}),
        child_delegation=ChildDelegationPolicy(),
    )
    registry = ProfileRegistry()

    registry.register(profile)

    assert registry.resolve(profile.ref) is profile
    with pytest.raises(ValueError, match="already registered"):
        registry.register(profile)


def test_child_intent_is_versioned_and_keeps_model_requested_data_separate_from_authority() -> None:
    intent = ChildRunIntent.from_dict(_fixture()["child_intent"])

    assert intent.to_dict() == _fixture()["child_intent"]
    assert intent.parent_run_id == "parent-run-1"
    assert intent.child_run_id == "child-run-1"
    assert intent.profile_ref == ProfileRef(profile_id="summarize", version="1.0")
    assert intent.input_text == "Summarize the accepted findings."


def test_execution_context_omits_default_p3_fields_but_serializes_pinned_scope() -> None:
    legacy = make_context()
    legacy_payload = legacy.to_dict()
    p3_fields = {
        "parent_run_id",
        "parent_step_id",
        "child_depth",
        "profile_id",
        "profile_version",
        "source_allowlist",
    }
    assert p3_fields.isdisjoint(legacy_payload)

    child = replace(
        legacy,
        session_id=None,
        run_kind="child",
        parent_run_id="parent-run-1",
        parent_step_id="parent-step-1",
        child_depth=1,
        profile_id="summarize",
        profile_version="1.0",
        source_allowlist=frozenset({"memory"}),
    )
    payload = child.to_dict()

    assert {field: payload[field] for field in p3_fields} == {
        "parent_run_id": "parent-run-1",
        "parent_step_id": "parent-step-1",
        "child_depth": 1,
        "profile_id": "summarize",
        "profile_version": "1.0",
        "source_allowlist": ["memory"],
    }
    assert ExecutionContext.from_dict(payload) == child
