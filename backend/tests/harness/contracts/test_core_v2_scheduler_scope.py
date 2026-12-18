"""W6 trusted scheduler scope is carried only by server-built contexts."""

from __future__ import annotations

import pytest
from tests.harness.support import make_context

from harness_core.contracts.codec import ContractValidationError
from harness_core.contracts.execution import (
    AuthorityFieldError,
    ExecutionContext,
    RunRequest,
    UserInput,
)


def test_scheduler_scope_key_round_trips_with_trusted_execution_context() -> None:
    context = make_context(scheduler_scope_key="workspace:library-a")

    restored = ExecutionContext.from_dict(context.to_dict())

    assert restored.scheduler_scope_key == "workspace:library-a"


def test_scheduler_scope_key_is_not_accepted_from_run_options() -> None:
    with pytest.raises(AuthorityFieldError):
        RunRequest(
            session_id="session-1",
            input=UserInput(text="read this"),
            agent_profile_ref="profile-1",
            client_request_id="client-1",
            run_options={"scheduler_scope_key": "workspace:attacker"},
        )


def test_scheduler_scope_key_must_be_non_empty_when_present() -> None:
    with pytest.raises(ContractValidationError):
        make_context(scheduler_scope_key=" ")
