from __future__ import annotations

import asyncio
import json
import tomllib
from pathlib import Path

import pytest
from scripts.check_phase import _provider_smoke_status, _report_status

from harness_adapters.fakes.models import (
    FakeModelA,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_application.identity import AuthenticatedIdentity
from harness_application.sessions.service import SessionAccessDenied, SessionRunView
from harness_core.contracts.approval import ApprovalDecision
from harness_core.contracts.execution import RunRequest, RunStatus, UserInput
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ToolProposal,
)
from harness_host.cli import _call, main
from harness_host.composition import HostComposition, HostConfig, build_host


def test_generic_host_runs_fake_read_tool_and_persists_session(tmp_path: Path) -> None:
    config = HostConfig(data_dir=tmp_path, control_token="x" * 40)
    host = build_host(config, model=FakeModelA())
    session = host.sessions.create_session(host.identity)

    async def scenario():
        response = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session.session_id,
                "client_request_id": "client-smoke-1",
                "input": "find a science fiction anime",
            },
        )
        assert response.status_code == 200
        assert response.body["status"] == RunStatus.SUCCEEDED.value
        assert len(host.model.requests) == 2
        assert len(host.search_tool.invocations) == 1
        return response

    try:
        response = asyncio.run(scenario())
        lines = (tmp_path / "traces.jsonl").read_text(encoding="utf-8").splitlines()
        assert [json.loads(line)["record_type"] for line in lines] == ["trace", "metrics"]
        assert response.body["run_id"] in lines[0]
    finally:
        host.close()

    reopened = build_host(config, model=FakeModelA())
    try:
        views = asyncio.run(host_list_runs(reopened, session.session_id))
        assert len(views) == 1
        assert views[0].state.status is RunStatus.SUCCEEDED
    finally:
        reopened.close()


@pytest.mark.parametrize("model_profile, expected_model_calls", [("fake-a", 4), ("fake-b", 2)])
def test_host_default_fake_profiles_keep_independent_script_position_per_run(
    tmp_path: Path,
    model_profile: str,
    expected_model_calls: int,
) -> None:
    host = build_host(
        HostConfig(
            data_dir=tmp_path,
            control_token="f" * 40,
            model_profile=model_profile,
        )
    )

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        for index in range(2):
            response = await host.control_api.dispatch(
                "POST",
                "/v1/runs",
                {
                    "session_id": session_id,
                    "client_request_id": f"multi-run-{index}",
                    "input": "Give me one recommendation.",
                },
            )
            assert response.status_code == 200
            assert response.body["status"] == RunStatus.SUCCEEDED.value
        assert len(host.model.requests) == expected_model_calls

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_harness_distribution_excludes_business_sources() -> None:
    backend_root = Path(__file__).resolve().parents[3]
    config = tomllib.loads((backend_root / "pyproject.toml").read_text(encoding="utf-8"))
    build = config["tool"]["hatch"]["build"]["targets"]

    assert set(build["wheel"]["packages"]) == {
        "src/harness_core",
        "src/harness_adapters",
        "src/harness_application",
        "src/harness_host",
    }
    assert set(build["sdist"]["only-include"]) == {
        "src/harness_core",
        "src/harness_adapters",
        "src/harness_application",
        "src/harness_host",
        "tests/harness",
        "scripts/check.py",
        "scripts/batches.json",
        "scripts/core_smoke.py",
        "scripts/check_phase.py",
        "scripts/evaluate.py",
        "evals/harness",
        "pyproject.toml",
        "README.md",
    }


def test_loopback_cli_runs_fake_read_through_control_api(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    allow_loopback_connections: None,
) -> None:
    token = "loopback-cli-token-0123456789abcdef"
    data_dir = tmp_path / "host-data"
    host = build_host(HostConfig(data_dir=data_dir, control_token=token, port=0))
    config_path = tmp_path / "host.json"

    async def scenario() -> None:
        server = host.create_server(asyncio.get_running_loop())
        config_path.write_text(
            json.dumps(
                {
                    "data_dir": str(data_dir),
                    "port": server.address[1],
                    "model_profile": "fake-a",
                    "token_env": "HARNESS_TEST_CONTROL_TOKEN",
                }
            ),
            encoding="utf-8",
        )
        monkeypatch.setenv("HARNESS_TEST_CONTROL_TOKEN", token)
        server_task = asyncio.create_task(server.serve_forever())
        try:
            config_args = ["--config", str(config_path)]
            assert await asyncio.to_thread(main, [*config_args, "session", "create"]) == 0
            session_id = json.loads(capsys.readouterr().out)["session_id"]

            prompt = "Find one science fiction anime through the live local API."
            assert (
                await asyncio.to_thread(
                    main,
                    [*config_args, "run", session_id, prompt, "--request-id", "loopback-cli-1"],
                )
                == 0
            )
            run = json.loads(capsys.readouterr().out)
            assert run["status"] == RunStatus.SUCCEEDED.value
            assert run["client_request_id"] == "loopback-cli-1"
            assert len(host.search_tool.invocations) == 1

            assert (
                await asyncio.to_thread(
                    main,
                    [*config_args, "events", session_id, run["run_id"]],
                )
                == 0
            )
            events = json.loads(capsys.readouterr().out)["events"]
            assert events
            assert prompt not in json.dumps(events)
        finally:
            await server.shutdown()
            await server_task

    try:
        asyncio.run(scenario())
    finally:
        host.close()


async def host_list_runs(
    host: HostComposition,
    session_id: str,
) -> tuple[SessionRunView, ...]:
    return await host.sessions.list_runs(host.identity, session_id)


def test_cli_run_response_includes_generated_request_id(
    monkeypatch, capsys, tmp_path: Path
) -> None:
    class _Response:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self) -> bytes:
            return b'{"status":"waiting_approval"}'

    monkeypatch.setattr("harness_host.cli.urlopen", lambda *_args, **_kwargs: _Response())
    config = HostConfig(data_dir=tmp_path, control_token="x" * 40)

    status = _call(
        config,
        "POST",
        "/v1/runs",
        {"session_id": "session", "client_request_id": "cli-generated-id", "input": "write"},
        client_request_id="cli-generated-id",
    )

    assert status == 0
    assert '"client_request_id": "cli-generated-id"' in capsys.readouterr().out


def test_phase_report_status_uses_explicit_batch_evidence() -> None:
    assert _report_status("状态：PASS\nHistorical detail: one expected FAIL") == "PASS"
    assert _report_status("状态：FAIL\n\n## Re-run\n\n- 状态：PASS（2026-11-03）") == "PASS"
    assert _report_status("状态：PASS\n\n## Re-run\n\n- 状态：FAIL") == "FAIL"
    assert _report_status("| Complete offline gate | check.py --batch Batch06 | PASS |") == "PASS"
    assert (
        _report_status("Input is fail closed by policy; no gate result is recorded.") == "NOT RUN"
    )
    assert (
        _provider_smoke_status(
            "| CLI smoke | provider_smoke.py --help | PASS |\n"
            "| Provider endpoint smoke | provider_smoke.py | NOT RUN |"
        )
        == "NOT RUN"
    )
    assert (
        _provider_smoke_status("| Provider endpoint smoke | provider_smoke.py | PASS |") == "PASS"
    )


def test_write_tool_waits_for_host_approval_then_reconciles_once(tmp_path: Path) -> None:
    proposal = ToolProposal(
        proposal_id="proposal-write",
        capability_id="synthetic",
        capability_version="1.0.0",
        action_id="write",
        arguments={"resource_id": "offline-resource"},
    )
    model = ScriptedModel(
        provider_id="offline-eval",
        model_id="scripted-write",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(kind=DecisionKind.INVOKE, proposals=(proposal,)),
                finish_reason=FinishReason.TOOL_PROPOSALS,
            ),
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
                ),
                finish_reason=FinishReason.STOP,
            ),
        ),
        capabilities=fake_model_capabilities(),
    )
    host = build_host(HostConfig(data_dir=tmp_path, control_token="w" * 40), model=model)

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        request = RunRequest(
            session_id=session_id,
            input=UserInput(text="write synthetic result", input_ref="input-write-1"),
            agent_profile_ref="generic-offline-v1",
            client_request_id="client-write-1",
        )
        waiting = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": request.client_request_id,
                "input": request.input.text,
            },
        )
        assert waiting.status_code == 200
        assert waiting.body["status"] == RunStatus.WAITING_APPROVAL.value
        approval_id = waiting.body["pending_approval_ref"]
        assert approval_id is not None
        assert host.write_tool.ledger.effect_count == 0
        forged = AuthenticatedIdentity(
            principal_id="other-operator",
            principal_kind="user",
            tenant_id="other-tenant",
            roles=frozenset({"operator"}),
            scopes=frozenset({"synthetic:write"}),
            capability_allowlist=frozenset({"synthetic"}),
            policy_version="local-v1",
        )
        with pytest.raises(SessionAccessDenied):
            await host.sessions.approve_run(
                forged,
                waiting.body["run_id"],
                approval_id=approval_id,
                command_id="forged-approval-command",
                expected_state_version=waiting.body["state_version"],
                decision=ApprovalDecision.APPROVE,
            )

        approved = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{waiting.body['run_id']}/approve",
            {
                "session_id": session_id,
                "approval_id": approval_id,
                "command_id": "approve-write-1",
                "expected_state_version": waiting.body["state_version"],
                "decision": ApprovalDecision.APPROVE.value,
            },
        )
        assert approved.status_code == 200
        result = await host.control_api.dispatch(
            "POST",
            f"/v1/runs/{waiting.body['run_id']}/resume",
            {
                "session_id": session_id,
                "client_request_id": request.client_request_id,
                "input": request.input.text,
            },
        )
        assert result.status_code == 200
        assert result.body["status"] == RunStatus.SUCCEEDED.value
        assert host.write_tool.ledger.effect_count == 1

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_cli_fake_write_profile_resumes_after_host_restart(tmp_path: Path) -> None:
    config = HostConfig(
        data_dir=tmp_path,
        control_token="r" * 40,
        model_profile="fake-write",
    )
    host = build_host(config)
    first_host_closed = False

    async def scenario() -> None:
        nonlocal first_host_closed
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        waiting = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": "fake-write-restart",
                "input": "write one synthetic record",
            },
        )
        assert waiting.body["status"] == RunStatus.WAITING_APPROVAL.value
        run_id = waiting.body["run_id"]
        approval_id = waiting.body["pending_approval_ref"]
        state_version = waiting.body["state_version"]
        host.close()
        first_host_closed = True

        recovered_host = build_host(config)
        try:
            approved = await recovered_host.control_api.dispatch(
                "POST",
                f"/v1/runs/{run_id}/approve",
                {
                    "session_id": session_id,
                    "approval_id": approval_id,
                    "command_id": "fake-write-restart-approval",
                    "expected_state_version": state_version,
                    "decision": ApprovalDecision.APPROVE.value,
                },
            )
            assert approved.status_code == 200
            resumed = await recovered_host.control_api.dispatch(
                "POST",
                f"/v1/runs/{run_id}/resume",
                {
                    "session_id": session_id,
                    "client_request_id": "fake-write-restart",
                    "input": "write one synthetic record",
                },
            )
            assert resumed.body["status"] == RunStatus.SUCCEEDED.value
            assert recovered_host.write_tool.ledger.effect_count == 1
        finally:
            recovered_host.close()

    try:
        asyncio.run(scenario())
    finally:
        if not first_host_closed:
            host.close()
