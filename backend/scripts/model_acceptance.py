"""Real-model acceptance for the externally injected Chat Completions endpoint.

This script calls the configured, potentially billable endpoint. It checks tools,
multi-turn request shape and streaming; 429/timeout are deterministic contract
tests (see tests/harness/acceptance/test_model_provider_acceptance.py), not
forced against the real provider.

It never prints the API key or upstream error bodies.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from dataclasses import replace

from harness_adapters.model.errors import ProviderError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import (
    DecisionKind,
    ModelRequest,
    StreamEventKind,
)
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_host.env_file import EnvFileError, load_env_file
from harness_host.model_injection import (
    API_KEY_ENV,
    HostModelConfigError,
    build_external_model,
    load_external_model_settings,
)

TOOL = ToolDefinitionProjection(
    capability_id="acceptance",
    capability_version="1.0.0",
    action_id="echo",
    description="Echo a query",
    input_schema={
        "type": "object",
        "properties": {"query": {"type": "string"}},
        "required": ["query"],
        "additionalProperties": False,
    },
)


def _system(content: str) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.SYSTEM,
        content=content,
        trust=TrustLabel.TRUSTED_INSTRUCTION,
        source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="acceptance-system"),
    )


def _user(content: str) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.USER,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="acceptance-user"),
    )


def _assistant(content: str) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.ASSISTANT,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.MODEL_OUTPUT, ref_id="acceptance-assistant"),
    )


def _request(messages, *, tools=(), stream=False) -> ModelRequest:
    return ModelRequest(
        model_call_id=f"acceptance-{stream}-{len(messages)}",
        run_id="acceptance-run",
        trace_id="acceptance-trace",
        messages=tuple(messages),
        tool_definitions=tools,
        required_provider_features=(frozenset({"stream"}) if stream else frozenset())
        | (frozenset({"tools"}) if tools else frozenset()),
        stream=stream,
    )


async def _case_tools(gateway) -> dict[str, object]:
    response = await gateway.infer(
        _request(
            (
                _system(
                    "You are an API acceptance test. You must call the echo tool "
                    "exactly once with query='acceptance'. Do not answer in text."
                ),
                _user("Call the tool now."),
            ),
            tools=(TOOL,),
        )
    )
    if response.decision.kind is not DecisionKind.INVOKE:
        raise AssertionError(f"expected tool invocation, got {response.decision.kind.value}")
    proposal = response.decision.proposals[0]
    if proposal.capability_id != "acceptance" or proposal.arguments != {"query": "acceptance"}:
        raise AssertionError("tool proposal did not match the expected echo argument")
    return {"tool_calls": len(response.decision.proposals)}


async def _case_multi_turn(gateway) -> dict[str, object]:
    first = await gateway.infer(
        _request(
            (
                _system("This is a multi-turn acceptance test."),
                _user("Reply with exactly: TURN-ONE"),
            )
        )
    )
    first_text = first.decision.final.content if first.decision.final else ""
    second = await gateway.infer(
        _request(
            (
                _system("This is a multi-turn acceptance test."),
                _user("Reply with exactly: TURN-ONE"),
                _assistant(first_text),
                _user("Reply with exactly: TURN-TWO"),
            )
        )
    )
    second_text = second.decision.final.content if second.decision.final else ""
    if (
        first.decision.kind is not DecisionKind.FINAL
        or second.decision.kind is not DecisionKind.FINAL
    ):
        raise AssertionError("multi-turn calls did not both return a final answer")
    if not second_text.strip():
        raise AssertionError("second turn returned empty text")
    return {"first": first_text[:80], "second": second_text[:80]}


async def _case_stream(gateway) -> dict[str, object]:
    events = [
        event
        async for event in gateway.stream(
            _request(
                (
                    _system("Reply with exactly: STREAM-OK"),
                    _user("stream acceptance"),
                ),
                stream=True,
            )
        )
    ]
    text = "".join(
        event.safe_payload["text"] for event in events if event.kind is StreamEventKind.TEXT_DELTA
    )
    if not events or events[-1].kind is not StreamEventKind.COMPLETED:
        raise AssertionError("stream did not complete")
    if not text.strip():
        raise AssertionError("stream produced no text deltas")
    return {"events": len(events), "text": text[:80]}


async def _run(env_file: str, case: str) -> int:
    try:
        load_env_file(env_file)
    except EnvFileError as error:
        print(f"FAIL: env file: {error}")
        return 1
    try:
        settings = load_external_model_settings()
    except HostModelConfigError as error:
        print(f"FAIL: model config: {error}")
        return 1
    if settings is None:
        print("NOT RUN: HARNESS_MODEL_* is not configured")
        return 2
    settings = replace(
        settings,
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
    )
    os.environ.pop(API_KEY_ENV, None)
    print(
        json.dumps(
            {"status": "CALLING", "provider": settings.provider_id, "model": settings.model},
            ensure_ascii=False,
        )
    )
    gateway = build_external_model(settings)
    cases = {
        "tools": _case_tools,
        "multi-turn": _case_multi_turn,
        "stream": _case_stream,
    }
    selected = list(cases) if case == "all" else [case]
    failures = 0
    try:
        for name in selected:
            try:
                detail = await cases[name](gateway)
                print(
                    json.dumps(
                        {"case": name, "status": "PASS", "detail": detail},
                        ensure_ascii=False,
                    )
                )
            except ProviderError as error:
                failures += 1
                print(
                    json.dumps(
                        {
                            "case": name,
                            "status": "FAIL",
                            "error": type(error).__name__,
                            "code": getattr(error, "safe_code", "provider_error"),
                        },
                        ensure_ascii=False,
                    )
                )
            except AssertionError as error:
                failures += 1
                print(
                    json.dumps(
                        {"case": name, "status": "FAIL", "reason": str(error)},
                        ensure_ascii=False,
                    )
                )
            except Exception as error:  # noqa: BLE001 - never print upstream payload
                failures += 1
                print(
                    json.dumps(
                        {"case": name, "status": "FAIL", "error": type(error).__name__},
                        ensure_ascii=False,
                    )
                )
    finally:
        await gateway.aclose()
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Real model provider acceptance")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument("--case", choices=("all", "tools", "multi-turn", "stream"), default="all")
    args = parser.parse_args()
    return asyncio.run(_run(args.env_file, args.case))


if __name__ == "__main__":
    raise SystemExit(main())
