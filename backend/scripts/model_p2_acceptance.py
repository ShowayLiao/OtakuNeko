"""P2 real-provider acceptance (opt-in; can be billable).

Covers safe authentication/404 checks plus optional long-context, complex-tool
schema, and two-call concurrency. Real 429/timeout/interruption are not forced
against the provider; use the P1 local fault suite for those failure modes.

Never prints the API key or upstream payload.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from dataclasses import replace

from harness_adapters.model.errors import (
    ProviderAuthenticationError,
    ProviderError,
    ProviderRequestError,
)
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import DecisionKind, ModelRequest
from harness_core.contracts.tools import ToolDefinitionProjection
from harness_host.env_file import EnvFileError, load_env_file
from harness_host.model_injection import (
    API_KEY_ENV,
    ExternalModelSettings,
    HostModelConfigError,
    build_external_model,
    load_external_model_settings,
)

COMPLEX_SCHEMA = {
    "type": "object",
    "properties": {
        "filters": {
            "type": "object",
            "properties": {
                "tags": {"type": "array", "items": {"type": "string"}},
                "mode": {"type": "string", "enum": ["any", "all"]},
            },
            "required": ["tags", "mode"],
            "additionalProperties": False,
        },
        "limit": {"type": "integer", "default": 5, "minimum": 1},
    },
    "required": ["filters"],
    "additionalProperties": False,
}

COMPLEX_TOOL = ToolDefinitionProjection(
    capability_id="acceptance",
    capability_version="1.0.0",
    action_id="echo",
    description="Search with nested filters",
    input_schema=COMPLEX_SCHEMA,
)


def _system(content: str) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.SYSTEM,
        content=content,
        trust=TrustLabel.TRUSTED_INSTRUCTION,
        source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="p2-system"),
    )


def _user(content: str) -> ContextMessage:
    return ContextMessage(
        role=MessageRole.USER,
        content=content,
        trust=TrustLabel.UNTRUSTED_DATA,
        source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="p2-user"),
    )


def _request(
    *,
    messages,
    tools=(),
    output_reserve_tokens: int = 16,
) -> ModelRequest:
    return ModelRequest(
        model_call_id="p2-acceptance",
        run_id="p2-run",
        trace_id="p2-trace",
        messages=tuple(messages),
        tool_definitions=tools,
        required_provider_features=frozenset({"tools"}) if tools else frozenset(),
        output_reserve_tokens=output_reserve_tokens,
    )


async def _case_auth(settings: ExternalModelSettings) -> dict[str, object]:
    gateway = build_external_model(replace(settings, api_key="invalid-acceptance-key"))
    try:
        try:
            await gateway.infer(_request(messages=(_user("hello"),)))
        except ProviderAuthenticationError:
            return {"authentication": "rejected"}
        raise AssertionError("invalid key was not rejected")
    finally:
        await gateway.aclose()


async def _case_not_found(settings: ExternalModelSettings) -> dict[str, object]:
    endpoint = settings.endpoint_url.rstrip("/") + "/__acceptance_missing__"
    gateway = build_external_model(replace(settings, endpoint_url=endpoint))
    try:
        try:
            await gateway.infer(_request(messages=(_user("hello"),)))
        except ProviderRequestError as error:
            if error.status_code != 404:
                raise AssertionError(f"expected 404, got {error.status_code}") from None
            return {"status_code": 404}
        raise AssertionError("missing endpoint did not fail with a request error")
    finally:
        await gateway.aclose()


async def _case_long_context(settings: ExternalModelSettings) -> dict[str, object]:
    gateway = build_external_model(settings)
    text = "long-context-acceptance " * 3000
    try:
        response = await gateway.infer(
            _request(
                messages=(
                    _system("Reply with exactly: LONG-OK"),
                    _user(text),
                ),
                output_reserve_tokens=16,
            )
        )
        final = response.decision.final
        if final is None:
            raise AssertionError("long context did not return a final answer")
        return {"input_chars": len(text), "answer": final.content[:40]}
    finally:
        await gateway.aclose()


async def _case_complex_tools(settings: ExternalModelSettings) -> dict[str, object]:
    gateway = build_external_model(settings)
    try:
        response = await gateway.infer(
            _request(
                messages=(
                    _system(
                        "You must call the echo tool exactly once with filters.mode='all', "
                        "filters.tags=['sci-fi'], and limit=2. Do not answer in text."
                    ),
                    _user("Call the tool now."),
                ),
                tools=(COMPLEX_TOOL,),
            )
        )
        if response.decision.kind is not DecisionKind.INVOKE:
            raise AssertionError("complex tool schema was not invoked")
        arguments = response.decision.proposals[0].arguments
        return {"arguments_keys": sorted(str(key) for key in arguments)}
    finally:
        await gateway.aclose()


async def _case_concurrency(settings: ExternalModelSettings) -> dict[str, object]:
    gateway = build_external_model(settings)
    try:

        async def one(label: str):
            return await gateway.infer(
                _request(
                    messages=(
                        _system("Reply with exactly: CONCURRENT-OK"),
                        _user(label),
                    )
                )
            )

        first, second = await asyncio.gather(one("one"), one("two"))
        if first.decision.final is None or second.decision.final is None:
            raise AssertionError("concurrent call did not return two final answers")
        return {"calls": 2}
    finally:
        await gateway.aclose()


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
    os.environ.pop(API_KEY_ENV, None)
    settings = replace(
        settings,
        supports_tools=True,
        supports_stream=True,
        supports_structured_output=True,
    )
    cases = {
        "auth": _case_auth,
        "not-found": _case_not_found,
        "long-context": _case_long_context,
        "complex-tools": _case_complex_tools,
        "concurrency": _case_concurrency,
    }
    selected = list(cases) if case == "all" else [case]
    failures = 0
    for name in selected:
        try:
            detail = await cases[name](settings)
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
    return 1 if failures else 0


def main() -> int:
    parser = argparse.ArgumentParser(description="P2 real model acceptance")
    parser.add_argument("--env-file", default=".env")
    parser.add_argument(
        "--case",
        choices=("all", "auth", "not-found", "long-context", "complex-tools", "concurrency"),
        default="all",
    )
    args = parser.parse_args()
    return asyncio.run(_run(args.env_file, args.case))


if __name__ == "__main__":
    raise SystemExit(main())
