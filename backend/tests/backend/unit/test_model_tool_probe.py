from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from harness_adapters.model.targets import ModelTarget
from harness_host.model_probe import ModelProbeError, probe_model_tool_call


def test_tool_probe_accepts_deepseek_thinking_tool_calls() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["authorization"] = request.headers["authorization"]
        payload = json.loads(request.content)
        captured["payload"] = payload
        # DeepSeek enables thinking by default and rejects forced tool choices.
        if payload.get("tool_choice", "auto") != "auto":
            return httpx.Response(400)
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "type": "function",
                                    "function": {
                                        "name": "otakuneko_tool_call_probe",
                                        "arguments": "{}",
                                    },
                                }
                            ]
                        }
                    }
                ]
            },
        )

    asyncio.run(
        probe_model_tool_call(
            ModelTarget(endpoint_url="https://api.deepseek.com", model="deepseek-flash"),
            "synthetic-tool-probe-key",
            transport=httpx.MockTransport(handler),
        )
    )

    assert captured["authorization"] == "Bearer synthetic-tool-probe-key"
    payload = captured["payload"]
    assert isinstance(payload, dict)
    assert payload["tools"][0]["function"]["name"] == "otakuneko_tool_call_probe"
    assert payload["stream"] is False


def test_tool_probe_rejects_a_model_that_does_not_return_tool_calls() -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "I cannot call tools."}}]},
        )

    with pytest.raises(ModelProbeError) as caught:
        asyncio.run(
            probe_model_tool_call(
                ModelTarget(endpoint_url="https://provider.example/v1", model="fixture-model"),
                "synthetic-tool-probe-key",
                transport=httpx.MockTransport(handler),
            )
        )

    assert caught.value.code == "model_tool_call_unsupported"
    assert "synthetic-tool-probe-key" not in str(caught.value)
