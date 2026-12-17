"""Batch03 合同测试：可信 create/cancel 命令及乐观版本检查。"""

from __future__ import annotations

import asyncio

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW, make_context

from harness_adapters.fakes.models import FakeModelB
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import CommandVersionConflict, SessionService
from harness_core.contracts.execution import ContractValidationError
from harness_core.contracts.session import CancelRunCommand, CommandActor, CreateRunCommand
from harness_core.runtime.commands import CommandReplayConflict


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


def test_create_command_binds_request_context_and_initial_version() -> None:
    request = make_run_request()
    context = make_context(run_id="run-1")
    actor = CommandActor(
        principal_id=context.principal_id,
        tenant_id=context.tenant_id,
        session_id=context.session_id,
    )
    command = CreateRunCommand(
        command_id=request.client_request_id,
        expected_state_version=0,
        actor=actor,
        request=request,
        execution_context=context,
    )
    assert command.to_dict()["command_id"] == request.client_request_id

    with pytest.raises(ContractValidationError, match="actor"):
        CreateRunCommand(
            command_id=request.client_request_id,
            expected_state_version=0,
            actor=CommandActor(
                principal_id="forged-user",
                tenant_id=context.tenant_id,
                session_id=context.session_id,
            ),
            request=request,
            execution_context=context,
        )


def test_cancel_command_requires_run_version_and_actor_scope() -> None:
    command = CancelRunCommand(
        command_id="cancel-1",
        expected_state_version=2,
        actor=CommandActor(principal_id="user-1", tenant_id="tenant-1", session_id="session-1"),
        run_id="run-1",
    )
    assert CancelRunCommand.from_dict(command.to_dict()) == command

    with pytest.raises(ContractValidationError):
        CancelRunCommand(
            command_id="cancel-1",
            expected_state_version=-1,
            actor=command.actor,
            run_id="run-1",
        )


def test_cancel_is_idempotent_and_rejects_stale_new_commands() -> None:
    async def scenario() -> None:
        class BlockingModel:
            def __init__(self) -> None:
                self.delegate = FakeModelB()
                self.entered = asyncio.Event()
                self.release = asyncio.Event()
                self.requests = []

            @property
            def capabilities(self):
                return self.delegate.capabilities

            async def infer(self, request):
                self.requests.append(request)
                self.entered.set()
                await self.release.wait()
                return await self.delegate.infer(request)

            async def stream_control(self, request):
                self.requests.append(request)
                self.entered.set()
                await self.release.wait()
                async for fact in self.delegate.stream_control(request):
                    yield fact

        model = BlockingModel()
        harness = make_runtime(model=model)  # type: ignore[arg-type]
        counter = iter(range(1, 100))
        service = SessionService(
            runtime=harness.runtime,
            journal=harness.journal,
            id_factory=lambda prefix: prefix + "-" + str(next(counter)),
            clock=lambda: FIXED_NOW,
        )
        identity = _identity()
        session = service.create_session(identity)
        request = make_run_request(session_id=session.session_id, client_request_id="create-1")
        running = asyncio.create_task(service.run(identity, request))
        await model.entered.wait()
        views = await service.list_runs(identity, session.session_id)
        run_id = views[0].state.run_id
        before = views[0].state

        first_cancel = await service.cancel_run(
            identity,
            run_id,
            command_id="cancel-1",
            expected_state_version=before.state_version,
        )
        replay = await service.cancel_run(
            identity,
            run_id,
            command_id="cancel-1",
            expected_state_version=before.state_version,
        )
        assert replay == first_cancel
        with pytest.raises(CommandReplayConflict):
            await service.cancel_run(
                identity,
                run_id,
                command_id="cancel-1",
                expected_state_version=before.state_version + 1,
            )
        model.release.set()
        outcome = await running
        assert outcome.state.status.value == "cancelled"
        assert len(outcome.steps) == 1
        assert len(model.requests) == 1
        assert outcome.state.budget_snapshot.used_model_calls == 1

        with pytest.raises(CommandVersionConflict):
            await service.cancel_run(
                identity,
                run_id,
                command_id="cancel-2",
                expected_state_version=before.state_version,
            )

    asyncio.run(scenario())
