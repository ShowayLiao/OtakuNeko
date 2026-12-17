"""W1 / Batch203：SessionService 拥有会话历史，Runtime 拥有 Run 与 Loop 状态。"""

from __future__ import annotations

import asyncio

from tests.harness.batch02_support import RuntimeHarness, make_run_request, make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import FakeModelA
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionService
from harness_core.contracts.execution import RunStatus


def _identity() -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id="user-1",
        principal_kind="user",
        tenant_id="tenant-1",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


def _service() -> tuple[SessionService, RuntimeHarness]:
    harness = make_runtime(model=FakeModelA())
    counter = iter(range(1, 1000))
    service = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        id_factory=lambda prefix: prefix + "-" + str(next(counter)),
        clock=lambda: FIXED_NOW,
    )
    return service, harness


def test_sequential_runs_share_session_history_but_keep_separate_run_state() -> None:
    async def scenario() -> None:
        service, harness = _service()
        identity = _identity()
        session = service.create_session(identity)

        first = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="request-1",
                text="first user turn",
            ),
        )
        second = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="request-2",
                text="second user turn",
            ),
        )

        assert first.state.run_id != second.state.run_id
        assert first.state.status is RunStatus.SUCCEEDED
        assert second.state.status is RunStatus.SUCCEEDED
        assert first.final_answer is not None
        assert second.final_answer is not None

        history = [
            block.content
            for block in second.snapshots[0].blocks
            if block.source.kind.value == "session_history"
        ]
        assert history == ["first user turn", first.final_answer.content]

        for outcome in (first, second):
            journal_state = await harness.journal.load_run(outcome.state.run_id)
            assert journal_state == outcome.state
            checkpoint = await harness.journal.load_checkpoint(outcome.state.run_id)
            assert checkpoint is not None
            assert checkpoint.state_version == outcome.state.state_version
            control = checkpoint.serialized_control_state
            assert control["decision"]["kind"] == "final"
            assert control["consumed_fact_sequence"] > 0

        first_checkpoint = await harness.journal.load_checkpoint(first.state.run_id)
        second_checkpoint = await harness.journal.load_checkpoint(second.state.run_id)
        assert first_checkpoint is not None
        assert second_checkpoint is not None
        assert (
            first_checkpoint.serialized_control_state["decision"]["final"]["content"]
            == first.final_answer.content
        )
        assert (
            second_checkpoint.serialized_control_state["decision"]["final"]["content"]
            == second.final_answer.content
        )

    asyncio.run(scenario())
