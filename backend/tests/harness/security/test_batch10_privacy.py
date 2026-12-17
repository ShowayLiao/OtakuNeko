from __future__ import annotations

import asyncio
import json
from io import StringIO
from pathlib import Path

from tests.harness.batch02_support import make_run_request, make_runtime
from tests.harness.support import make_context

from harness_adapters.fakes.models import (
    FakeModelB,
    ScriptedModel,
    ScriptedTurn,
    fake_model_capabilities,
)
from harness_adapters.observability.sinks import JSONLTraceSink
from harness_core.contracts.models import (
    DecisionKind,
    Disposition,
    FinalAnswer,
    FinishReason,
    ModelDecision,
    ModelUsage,
)
from harness_core.observability.metrics import project_run_metrics
from harness_core.observability.projection import project_run_trace
from harness_host.composition import HostConfig, build_host


def test_metrics_preserve_unknown_token_usage_per_field() -> None:
    model = ScriptedModel(
        provider_id="partial-usage",
        model_id="scripted-partial-usage",
        turns=(
            ScriptedTurn(
                decision=ModelDecision(
                    kind=DecisionKind.FINAL,
                    final=FinalAnswer(disposition=Disposition.ANSWERED, content="done"),
                ),
                finish_reason=FinishReason.STOP,
                usage=ModelUsage(input_tokens=17, output_tokens=None),
            ),
        ),
        capabilities=fake_model_capabilities(),
    )

    async def scenario() -> None:
        harness = make_runtime(model=model)
        outcome = await harness.runtime.run(make_run_request(), make_context())

        metrics = project_run_metrics(outcome)

        assert metrics.input_tokens == 17
        assert metrics.output_tokens is None

    asyncio.run(scenario())


def test_trace_and_metrics_exclude_prompt_and_answer_content() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelB())
        request = make_run_request(text="private-prompt-canary")
        outcome = await harness.runtime.run(request, make_context())

        trace = project_run_trace(outcome)
        metrics = project_run_metrics(outcome)
        output = StringIO()
        JSONLTraceSink(output).write(trace, metrics)
        serialized = output.getvalue()

        assert "private-prompt-canary" not in serialized
        assert outcome.final_answer is not None
        assert outcome.final_answer.content not in serialized
        assert trace.run_id == outcome.state.run_id
        assert metrics.model_calls == 1
        assert metrics.tool_calls == 0
        assert metrics.input_tokens == 80
        assert metrics.output_tokens == 18
        assert json.loads(serialized.splitlines()[0])["record_type"] == "trace"

    asyncio.run(scenario())


def test_trace_contains_correlated_ids_and_safe_event_summaries() -> None:
    async def scenario() -> None:
        harness = make_runtime(model=FakeModelB())
        outcome = await harness.runtime.run(make_run_request(), make_context())

        trace = project_run_trace(outcome)
        serialized = json.dumps(trace.to_dict(), sort_keys=True)

        assert trace.run_id == outcome.state.run_id
        assert trace.step_ids
        assert trace.model_call_ids
        assert "reasoning" not in serialized.lower()
        assert "provider_payload" not in serialized.lower()

    asyncio.run(scenario())


def test_host_control_surface_rejects_client_identity_fields(tmp_path: Path) -> None:
    host = build_host(HostConfig(data_dir=tmp_path, control_token="s" * 40), model=FakeModelB())

    async def scenario() -> None:
        response = await host.control_api.dispatch(
            "POST",
            "/v1/sessions",
            {"principal_id": "attacker", "tenant_id": "other"},
        )
        assert response.status_code == 400
        assert response.body == {"error": "invalid_request"}
        assert await host.journal.list_run_ids(host.identity.actor(session_id="session-1")) == ()

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_host_event_api_does_not_echo_user_prompt(tmp_path: Path) -> None:
    host = build_host(HostConfig(data_dir=tmp_path, control_token="e" * 40), model=FakeModelB())
    prompt = "private-event-prompt-canary"

    async def scenario() -> None:
        created = await host.control_api.dispatch("POST", "/v1/sessions", {})
        session_id = created.body["session_id"]
        run = await host.control_api.dispatch(
            "POST",
            "/v1/runs",
            {
                "session_id": session_id,
                "client_request_id": "event-canary-run",
                "input": prompt,
            },
        )
        events = await host.control_api.dispatch(
            "GET",
            f"/v1/sessions/{session_id}/runs/{run.body['run_id']}/events",
        )
        assert events.status_code == 200
        assert prompt not in json.dumps(events.body)

    try:
        asyncio.run(scenario())
    finally:
        host.close()


def test_host_config_does_not_reveal_control_token(tmp_path: Path) -> None:
    token = "control-token-canary-0123456789abcdef"
    config_path = tmp_path / "host.json"
    config_path.write_text(
        json.dumps(
            {
                "data_dir": "data",
                "port": 8765,
                "principal_id": "local-operator",
                "tenant_id": "local",
                "roles": ["operator"],
                "scopes": ["anime:read"],
                "capability_allowlist": ["anime"],
                "policy_version": "local-v1",
                "token_env": "HARNESS_CONTROL_TOKEN",
            }
        ),
        encoding="utf-8",
    )

    config = HostConfig.load(config_path, environ={"HARNESS_CONTROL_TOKEN": token})

    assert token not in repr(config)
    assert config.data_dir == tmp_path / "data"
    assert config.control_token == token
