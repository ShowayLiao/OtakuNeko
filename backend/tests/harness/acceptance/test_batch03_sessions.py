"""Batch03 接受测试：会话历史、请求去重与每会话准入。"""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import FIXED_NOW

from harness_adapters.fakes.models import FakeModelB
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionBusy, SessionService
from harness_core.contracts.models import ModelRequest, ModelStreamFact
from harness_core.ports.models import ModelGateway


def _identity(principal_id: str = "user-1", tenant_id: str = "tenant-1") -> AuthenticatedIdentity:
    return AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}),
        capability_allowlist=frozenset({"anime"}),
        policy_version="policy-1",
    )


class _BlockingModel:
    def __init__(self) -> None:
        self.delegate = FakeModelB()
        self.entered = asyncio.Event()
        self.second_entered = asyncio.Event()
        self.release = asyncio.Event()
        self.requests: list[ModelRequest] = []

    @property
    def capabilities(self):
        return self.delegate.capabilities

    async def infer(self, request: ModelRequest):
        self.requests.append(request)
        self.entered.set()
        if len(self.requests) == 2:
            self.second_entered.set()
        await self.release.wait()
        return await self.delegate.infer(request)

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        self.requests.append(request)
        self.entered.set()
        if len(self.requests) == 2:
            self.second_entered.set()
        await self.release.wait()
        async for fact in self.delegate.stream_control(request):
            yield fact


def _blocking_service(model: ModelGateway) -> tuple[SessionService, object]:
    harness = make_runtime(model=model)
    counter = iter(range(1, 1000))
    service = SessionService(
        runtime=harness.runtime,
        journal=harness.journal,
        id_factory=lambda prefix: prefix + "-" + str(next(counter)),
        clock=lambda: FIXED_NOW,
    )
    return service, harness


def test_same_session_history_is_snapshotted_as_untrusted_data() -> None:
    async def scenario() -> None:
        service, _ = _blocking_service(FakeModelB())
        identity = _identity()
        session = service.create_session(identity)

        first_request = make_run_request(
            session_id=session.session_id,
            client_request_id="request-1",
            text="first user turn",
        )
        first = await service.run(identity, first_request)
        assert first.final_answer is not None
        first_snapshot = first.snapshots[0]
        first_snapshot_payload = first_snapshot.to_dict()
        first_snapshot_hash = first_snapshot.snapshot_hash

        second = await service.run(
            identity,
            make_run_request(
                session_id=session.session_id,
                client_request_id="request-2",
                text="second user turn",
            ),
        )
        history = [
            block
            for block in second.snapshots[0].blocks
            if block.source.kind.value == "session_history"
        ]

        assert [block.content for block in history] == [
            "first user turn",
            first.final_answer.content,
        ]
        assert all(block.trust.value == "untrusted_data" for block in history)
        assert first.snapshots[0].to_dict() == first_snapshot_payload
        assert first_snapshot.snapshot_hash == first_snapshot_hash

        runs = await service.list_runs(identity, session.session_id)
        assert [run.state.run_id for run in runs] == [first.state.run_id, second.state.run_id]
        assert all(run.steps for run in runs)
        assert all(all(step.run_id == run.state.run_id for step in run.steps) for run in runs)

    asyncio.run(scenario())


def test_same_request_is_joined_and_changed_payload_conflicts() -> None:
    async def scenario() -> None:
        model = _BlockingModel()
        service, _ = _blocking_service(model)
        identity = _identity()
        session = service.create_session(identity)
        request = make_run_request(session_id=session.session_id, client_request_id="same-key")

        first_task = asyncio.create_task(service.run(identity, request))
        await model.entered.wait()
        duplicate_task = asyncio.create_task(service.run(identity, request))
        await asyncio.sleep(0)

        with pytest.raises(SessionBusy):
            await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id="different-key",
                    text="a distinct in-flight request",
                ),
            )

        assert len(model.requests) == 1
        model.release.set()
        first, duplicate = await asyncio.gather(first_task, duplicate_task)
        assert first is duplicate
        assert first.state.run_id == duplicate.state.run_id

        with pytest.raises(ValueError, match="same client_request_id"):
            await service.run(
                identity,
                make_run_request(
                    session_id=session.session_id,
                    client_request_id="same-key",
                    text="changed request payload",
                ),
            )

    asyncio.run(scenario())


def test_different_sessions_can_run_concurrently_without_history_leakage() -> None:
    async def scenario() -> None:
        model = _BlockingModel()
        service, _ = _blocking_service(model)
        identity = _identity()
        first_session = service.create_session(identity)
        second_session = service.create_session(identity)

        first = asyncio.create_task(
            service.run(
                identity,
                make_run_request(
                    session_id=first_session.session_id,
                    client_request_id="same-key",
                    text="private to session one",
                ),
            )
        )
        await model.entered.wait()
        second = asyncio.create_task(
            service.run(
                identity,
                make_run_request(
                    session_id=second_session.session_id,
                    client_request_id="same-key",
                    text="private to session two",
                ),
            )
        )
        await asyncio.wait_for(model.second_entered.wait(), timeout=2)
        model.release.set()
        first_outcome, second_outcome = await asyncio.gather(first, second)

        first_texts = [message.content for message in first_outcome.model_requests[0].messages]
        second_texts = [message.content for message in second_outcome.model_requests[0].messages]
        assert "private to session one" in first_texts
        assert "private to session two" not in first_texts
        assert "private to session two" in second_texts
        assert "private to session one" not in second_texts

    asyncio.run(scenario())
