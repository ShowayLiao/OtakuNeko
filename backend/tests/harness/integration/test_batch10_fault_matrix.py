from __future__ import annotations

import asyncio
import sqlite3
from pathlib import Path

from harness_adapters.fakes.models import (
    FakeModelB,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_core.contracts.approval import ApprovalDecision
from harness_core.contracts.events import EventDurability, EventEnvelope
from harness_core.contracts.execution import RunStatus
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelRequest,
    ToolProposal,
)
from harness_host.composition import HostConfig, build_host
from harness_host.control_api import MAX_CONTROL_RESPONSE_BYTES, _event_page, authorized_bearer


class _BlockingModel(FakeModelB):
    def __init__(self) -> None:
        super().__init__()
        self.started = asyncio.Event()

    async def infer(self, request: ModelRequest):
        self._requests.append(request)
        self.started.set()
        await asyncio.Future()
        raise AssertionError("cancelled model call unexpectedly returned")


def _write_model() -> ScriptedModel:
    proposal = ToolProposal(
        proposal_id="fault-write-proposal",
        capability_id="synthetic",
        capability_version="1.0.0",
        action_id="write",
        arguments={"resource_id": "fault-matrix-resource"},
    )
    return ScriptedModel(
        provider_id="fault-matrix",
        model_id="scripted-write",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content="synthetic write finished",
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )


def test_cancel_during_model_call_finishes_without_tool_effect(tmp_path: Path) -> None:
    model = _BlockingModel()
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="c" * 40),
        model=model,
    )

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        request = asyncio.create_task(
            host.control_api.dispatch(
                "POST",
                "/v1/runs",
                {
                    "session_id": session_id,
                    "client_request_id": "fault-cancel-run",
                    "input": "cancel this pending model call",
                },
            )
        )
        await model.started.wait()
        views = await host.sessions.list_runs(host.identity, session_id)
        state = views[0].state
        cancelled = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{state.run_id}/cancel",
            {
                "session_id": session_id,
                "command_id": "fault-cancel-command",
                "expected_state_version": state.state_version,
            },
        )
        assert cancelled.status_code == 200
        response = await request
        assert response.body["status"] == RunStatus.CANCELLED.value
        assert host.write_tool.ledger.effect_count == 0

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_lost_write_response_is_reconciled_from_synthetic_ledger(tmp_path: Path) -> None:
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="u" * 40),
        model=_write_model(),
        lose_write_response=True,
    )

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        request_id = "fault-unknown-run"
        prompt = "reconcile the lost response"
        waiting = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {"session_id": session_id, "client_request_id": request_id, "input": prompt},
        )
        assert waiting.body["status"] == RunStatus.WAITING_APPROVAL.value
        run_id = waiting.body["run_id"]
        await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{run_id}/approve",
            {
                "session_id": session_id,
                "approval_id": waiting.body["pending_approval_ref"],
                "command_id": "fault-approve-command",
                "expected_state_version": waiting.body["state_version"],
                "decision": ApprovalDecision.APPROVE.value,
            },
        )
        unknown = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{run_id}/resume",
            {"session_id": session_id, "client_request_id": request_id, "input": prompt},
        )
        assert unknown.status_code == 409
        assert unknown.body["error"] == "reconciliation_required"
        assert host.write_tool.ledger.effect_count == 1
        views = await host.sessions.list_runs(host.identity, session_id)
        state = next(view.state for view in views if view.state.run_id == run_id)
        invocation_id = state.pending_invocation_ref
        assert invocation_id is not None
        invocation = await host.journal.load_invocation(invocation_id)
        assert invocation is not None
        observation = host.write_tool.ledger.query(invocation)
        recovered = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{run_id}/reconcile",
            {
                "session_id": session_id,
                "client_request_id": request_id,
                "input": prompt,
                "command_id": "fault-reconcile-command",
                "expected_state_version": state.state_version,
                "outcome": observation.outcome.value,
                "output": observation.output,
            },
        )
        assert recovered.body["status"] == RunStatus.SUCCEEDED.value
        assert host.write_tool.ledger.effect_count == 1

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_escaped_final_answer_is_bounded_before_terminal_commit() -> None:
    from tests.harness.batch02_support import make_run_request, make_runtime
    from tests.harness.support import make_context

    from harness_adapters.fakes.models import ScriptedModel, ScriptedTurn
    from harness_core.contracts.codec import MAX_EVENT_PAYLOAD_BYTES, payload_size
    from harness_core.contracts.events import EventType

    run_id = "run-escaped-final-answer"
    final_content = "\x01" * 6_000
    model = ScriptedModel(
        provider_id="payload-limit-test",
        model_id="payload-limit-test",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(
                        disposition=Disposition.ANSWERED,
                        content=final_content,
                    ),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )
    harness = make_runtime(model=model)
    outcome = asyncio.run(harness.runtime.run(make_run_request(), make_context(run_id=run_id)))

    event = next(event for event in outcome.events if event.event_type == EventType.RUN_COMPLETED)
    persisted = asyncio.run(harness.journal.load_final_answer(run_id))

    assert outcome.state.status is RunStatus.SUCCEEDED
    assert event.payload["final_answer_truncated"] is True
    assert payload_size(event.payload) <= MAX_EVENT_PAYLOAD_BYTES
    assert outcome.final_answer is not None
    # The event stays a bounded safe projection, but the authoritative answer
    # must not be shortened to the projection.
    assert outcome.final_answer.content == final_content
    assert event.payload["final_answer"] != final_content
    assert persisted == outcome.final_answer


def test_event_pages_respect_payload_and_page_size_bounds() -> None:
    events = tuple(
        EventEnvelope(
            event_id=f"fault-event-{sequence}",
            run_id="fault-page-run",
            sequence=sequence,
            occurred_at="2026-10-30T00:00:00Z",
            event_type="metrics.sample",
            payload_type="MetricsSample",
            durability=EventDurability.DURABLE_FACT,
            payload={"sample": "x" * 30_000},
        )
        for sequence in range(1, 8)
    )

    page, next_after = _event_page(events, 0)

    assert len(page) < 7
    assert next_after == page[-1]["sequence"]
    assert len(str(page).encode("utf-8")) < MAX_CONTROL_RESPONSE_BYTES
    remaining, cursor = _event_page(events, int(next_after))
    assert remaining
    assert remaining[0]["sequence"] == next_after + 1
    assert cursor is None


def test_bearer_authentication_requires_exact_configured_token() -> None:
    assert authorized_bearer("Bearer " + "t" * 40, "t" * 40)
    assert not authorized_bearer("Bearer " + "t" * 39, "t" * 40)
    assert not authorized_bearer("Basic " + "t" * 40, "t" * 40)


def test_sqlite_journal_lock_rejects_then_allows_same_run_request(tmp_path: Path) -> None:
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="d" * 40),
        model=FakeModelB(),
    )
    blocker = sqlite3.connect(
        tmp_path / "run-journal.sqlite3",
        timeout=0,
        isolation_level=None,
    )
    blocker.execute("BEGIN IMMEDIATE")
    host.journal._connection.execute("PRAGMA busy_timeout = 0")

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        request_body = {
            "session_id": session_id,
            "client_request_id": "retry-after-sqlite-lock",
            "input": "read after the local journal lock clears",
        }
        locked = await host.control_api.dispatch("POST", "/v1/runs", request_body)
        assert locked.status_code == 500
        assert locked.body == {"error": "internal_error"}
        assert host.write_tool.ledger.effect_count == 0

        blocker.rollback()
        retried = await host.control_api.dispatch("POST", "/v1/runs", request_body)
        assert retried.status_code == 200
        assert retried.body["status"] == RunStatus.SUCCEEDED.value

    try:
        asyncio.run(scenario())
    finally:
        blocker.close()
        host.close()


def test_trace_disk_write_failure_does_not_change_run_result(
    tmp_path: Path,
    monkeypatch,
) -> None:
    host = build_host(
        HostConfig(data_dir=tmp_path, control_token="t" * 40),
        model=FakeModelB(),
    )

    def fail_write(*_args, **_kwargs) -> None:
        raise OSError("synthetic trace disk failure")

    monkeypatch.setattr(host.control_api._trace_sink, "write", fail_write)

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        result = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": "trace-write-failure",
                "input": "answer without a trace file",
            },
        )
        assert result.status_code == 200
        assert result.body["status"] == RunStatus.SUCCEEDED.value
        assert result.body["observability_status"] == "write_failed"
        assert await host.journal.load_run_result(result.body["run_id"]) is not None

    try:
        asyncio.run(scenario())
    finally:
        host.close()
