from __future__ import annotations

import asyncio
import json
from pathlib import Path

import httpx
from tests.harness.acceptance.test_model_faults_p1 import _server

from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_core.contracts.execution import RunStatus
from harness_host.composition import HostConfig, build_host


def _model(
    base: str, path: str, *, key: str
) -> tuple[ChatCompletionsModelGateway, httpx.AsyncClient]:
    # Loopback fixture: never let host proxy env (e.g. NODE_USE_ENV_PROXY) break URL parsing.
    client = httpx.AsyncClient(trust_env=False)
    gateway = ChatCompletionsModelGateway(
        config=ChatCompletionsConfig(
            endpoint_url=f"{base}{path}",
            model="fixture-model",
            provider_id="local-host",
            api_key=key,
            timeout_seconds=5,
        ),
        feature_profile=ChatCompletionsFeatureProfile(
            supports_tools=True,
            supports_structured_output=True,
        ),
        client=client,
    )
    return gateway, client


def test_host_end_to_end_with_local_model_and_no_key_in_trace(
    tmp_path: Path, allow_loopback_connections: None
):
    with _server() as (base, _):
        model, client = _model(base, "/fast", key="trace-canary-key")
        host = build_host(
            HostConfig(data_dir=tmp_path, control_token="h" * 40, port=0),
            model=model,
        )
        session = host.sessions.create_session(host.identity)

        async def scenario():
            try:
                return await host.control_api.dispatch(
                    "POST",
                    "/v1/runs",
                    {
                        "session_id": session.session_id,
                        "client_request_id": "host-e2e-1",
                        "input": "simple host acceptance",
                    },
                )
            finally:
                await client.aclose()

        try:
            response = asyncio.run(scenario())
            assert response.status_code == 200
            assert response.body["status"] == RunStatus.SUCCEEDED.value
            trace_text = (tmp_path / "traces.jsonl").read_text(encoding="utf-8")
            assert "trace-canary-key" not in trace_text
            records = [json.loads(line)["record_type"] for line in trace_text.splitlines()]
            assert records == ["trace", "metrics"]
            for path in tmp_path.rglob("*"):
                if path.is_file():
                    assert b"trace-canary-key" not in path.read_bytes()
        finally:
            host.close()


def test_two_host_sessions_run_concurrently(tmp_path: Path, allow_loopback_connections: None):
    with _server() as (base, _):
        model, client = _model(base, "/fast", key="concurrent-canary")
        host = build_host(
            HostConfig(data_dir=tmp_path, control_token="c" * 40, port=0),
            model=model,
        )
        first = host.sessions.create_session(host.identity)
        second = host.sessions.create_session(host.identity)

        async def scenario():
            try:
                return await asyncio.gather(
                    host.control_api.dispatch(
                        "POST",
                        "/v1/runs",
                        {
                            "session_id": first.session_id,
                            "client_request_id": "concurrent-1",
                            "input": "one",
                        },
                    ),
                    host.control_api.dispatch(
                        "POST",
                        "/v1/runs",
                        {
                            "session_id": second.session_id,
                            "client_request_id": "concurrent-2",
                            "input": "two",
                        },
                    ),
                )
            finally:
                await client.aclose()

        try:
            responses = asyncio.run(scenario())
            assert [response.status_code for response in responses] == [200, 200]
        finally:
            host.close()


def test_same_session_is_busy_during_model_call(tmp_path: Path, allow_loopback_connections: None):
    with _server() as (base, _):
        model, client = _model(base, "/slow", key="busy-canary")
        host = build_host(
            HostConfig(data_dir=tmp_path, control_token="b" * 40, port=0),
            model=model,
        )
        session = host.sessions.create_session(host.identity)

        async def scenario():
            try:
                first = asyncio.create_task(
                    host.control_api.dispatch(
                        "POST",
                        "/v1/runs",
                        {
                            "session_id": session.session_id,
                            "client_request_id": "busy-1",
                            "input": "slow",
                        },
                    )
                )
                await asyncio.sleep(0.05)
                second = await host.control_api.dispatch(
                    "POST",
                    "/v1/runs",
                    {
                        "session_id": session.session_id,
                        "client_request_id": "busy-2",
                        "input": "second",
                    },
                )
                first_response = await first
                return first_response, second
            finally:
                await client.aclose()

        try:
            first_response, second = asyncio.run(scenario())
            assert first_response.status_code == 200
            assert second.status_code == 409
            assert second.body["error"] == "run_busy"
        finally:
            host.close()
