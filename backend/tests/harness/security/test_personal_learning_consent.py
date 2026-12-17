"""Adapter consent: both personal learning lanes may propose memory in the background."""

from __future__ import annotations

from tests.harness.support import make_context, make_invocation

from harness_adapters.personal_memory import (
    PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
    _authorized,
)

_REQUIRED_SCOPE = "personal.memory.write"


def _invocation():
    return make_invocation(
        capability_id=PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,
        trusted_scopes=frozenset({_REQUIRED_SCOPE}),
        trusted_principal_kind="user",
        trusted_authorization_subject_ref="user-1",
        trusted_delegation_ref=None,
    )


def _context(*, profile_id: str, learning_scope: str):
    return make_context(
        run_kind="task",
        profile_id=profile_id,
        profile_version="1",
        scopes=frozenset({_REQUIRED_SCOPE, learning_scope}),
        capability_allowlist=(PERSONAL_MEMORY_PROPOSE_CAPABILITY_ID,),
        session_id=None,
        task_query_id="task-1",
    )


def test_incremental_lane_is_allowed_without_human_approval() -> None:
    context = _context(
        profile_id="personal.analysis",
        learning_scope="personal.learning.incremental",
    )

    assert _authorized(_invocation(), context) is True


def test_dreaming_lane_is_allowed_without_human_approval() -> None:
    context = _context(profile_id="personal.dreaming", learning_scope="personal.learning.dreaming")

    assert _authorized(_invocation(), context) is True


def test_unknown_profile_is_not_treated_as_background_consent() -> None:
    context = _context(profile_id="personal.unknown", learning_scope="personal.learning.dreaming")

    assert _authorized(_invocation(), context) is False
