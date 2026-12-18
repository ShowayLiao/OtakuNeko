"""Run a strictly limited, opt-in Chat Completions smoke against a configured endpoint."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import sys
from pathlib import Path

import httpx

from harness_adapters.fakes.tools import FAKE_SEARCH_CAPABILITY, FakeReadOnlySearchTool
from harness_adapters.model.chat_completions import (
    ChatCompletionsConfig,
    ChatCompletionsFeatureProfile,
    ChatCompletionsModelGateway,
)
from harness_adapters.state.inmemory import InMemoryRunJournal
from harness_core.context.builder import ContextBuilder
from harness_core.contracts.execution import ExecutionContext, RunBudget, RunRequest, UserInput
from harness_core.contracts.models import UsageAvailability
from harness_core.events.projector import EventProjector
from harness_core.policy.authorization import ToolPolicy
from harness_core.runtime.engine import AgentRuntime
from harness_core.tools.executor import ToolExecutor
from harness_core.tools.registry import StaticCapabilityRegistry

MAX_SMOKE_MODEL_CALLS = 3
MAX_SMOKE_OUTPUT_TOKENS = 256


def _read_config(path: Path) -> tuple[ChatCompletionsConfig, ChatCompletionsFeatureProfile]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        raise ValueError("provider configuration could not be read") from None
    if not isinstance(raw, dict):
        raise ValueError("provider configuration must be an object")
    allowed = {
        "endpoint_url",
        "model",
        "provider_id",
        "api_key_env",
        "timeout_seconds",
        "feature_profile",
    }
    if set(raw) - allowed:
        raise ValueError("provider configuration contains unknown fields")
    env_name = raw.get("api_key_env", "OPENAI_API_KEY")
    if not isinstance(env_name, str) or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", env_name):
        raise ValueError("api_key_env must name an environment variable")
    api_key = os.environ.get(env_name)
    if not api_key:
        raise ValueError("provider credential environment variable is not set")
    features = raw.get("feature_profile", {})
    if not isinstance(features, dict):
        raise ValueError("feature_profile must be an object")
    try:
        config = ChatCompletionsConfig(
            endpoint_url=raw["endpoint_url"],
            model=raw["model"],
            provider_id=raw.get("provider_id", "chat-completions"),
            api_key=api_key,
            timeout_seconds=raw.get("timeout_seconds", 30),
        )
        profile_values = dict(features)
        if "usage_availability" in profile_values:
            profile_values["usage_availability"] = UsageAvailability(
                profile_values["usage_availability"]
            )
        profile = ChatCompletionsFeatureProfile(**profile_values)
    except Exception:
        raise ValueError("provider configuration is invalid") from None
    return config, profile


def _request(*, text: str, session_id: str, client_request_id: str) -> RunRequest:
    return RunRequest(
        session_id=session_id,
        input=UserInput(text=text),
        agent_profile_ref="provider-smoke-v1",
        client_request_id=client_request_id,
    )


def _context(*, run_id: str, session_id: str, with_tool: bool) -> ExecutionContext:
    return ExecutionContext(
        principal_id="smoke-user",
        tenant_id="smoke-tenant",
        roles=frozenset({"user"}),
        scopes=frozenset({"anime:read"}) if with_tool else frozenset(),
        run_id=run_id,
        trace_id=f"trace:{run_id}",
        session_id=session_id,
        capability_allowlist=frozenset({"anime"}) if with_tool else frozenset(),
        policy_version="provider-smoke-v1",
    )


async def _run_smoke(
    *,
    config: ChatCompletionsConfig,
    profile: ChatCompletionsFeatureProfile,
    max_model_calls: int,
    max_output_tokens: int,
) -> int:
    client = httpx.AsyncClient()
    gateway = ChatCompletionsModelGateway(
        config=config,
        feature_profile=profile,
        client=client,
    )
    registry = StaticCapabilityRegistry((FAKE_SEARCH_CAPABILITY,))
    fake_tool = FakeReadOnlySearchTool()
    executor = ToolExecutor(registry=registry, policy=ToolPolicy(), port=fake_tool)
    journal = InMemoryRunJournal()
    output: list[tuple[str, str, int, int]] = []
    remaining_calls = max_model_calls
    per_call_output_tokens = max_output_tokens // max_model_calls
    model_context_limit = profile.max_context_tokens or 8192
    if per_call_output_tokens >= model_context_limit:
        await client.aclose()
        raise ValueError("output limit must be below the configured context limit")

    try:
        for label, with_tool in (("plain", False), ("fake-read-tool", True)):
            run_id = f"provider-smoke-{label}"
            session_id = f"session-{run_id}"
            fake_tool_calls_before = len(fake_tool.invocations)
            runtime = AgentRuntime(
                journal=journal,
                model=gateway,
                registry=registry,
                tool_executor=executor,
                context_builder=ContextBuilder(
                    system_instruction="Answer briefly. Tool calls are optional.",
                    model_context_limit=model_context_limit,
                    reserved_output_tokens=per_call_output_tokens,
                ),
                projector=EventProjector(),
                budget=RunBudget(
                    max_model_calls=remaining_calls,
                    max_tool_calls=1 if with_tool else 0,
                    max_steps=max(1, remaining_calls + 1),
                    max_output_tokens=per_call_output_tokens,
                ),
            )
            outcome = await runtime.run(
                _request(
                    text=(
                        "Reply with a short greeting."
                        if not with_tool
                        else (
                            "Search the synthetic anime catalogue for science fiction, "
                            "then reply briefly."
                        )
                    ),
                    session_id=session_id,
                    client_request_id=f"request-{run_id}",
                ),
                _context(run_id=run_id, session_id=session_id, with_tool=with_tool),
            )
            used_calls = outcome.state.budget_snapshot.used_model_calls
            fake_tool_calls = len(fake_tool.invocations) - fake_tool_calls_before
            remaining_calls -= used_calls
            output.append(
                (
                    label,
                    outcome.state.status.value,
                    used_calls,
                    fake_tool_calls,
                )
            )
            if outcome.result is None or outcome.state.status.value != "succeeded":
                code = (
                    outcome.result.safe_error_code
                    if outcome.result is not None
                    else "missing_result"
                )
                print(f"{label}: failed ({code})")
                return 1
            if with_tool and fake_tool_calls < 1:
                print("fake-read-tool: failed (tool_not_exercised)")
                return 1
        if remaining_calls < 0:
            print("provider exceeded the model-call limit")
            return 1
    except Exception:
        print("provider smoke failed; sensitive response details were suppressed")
        return 1
    finally:
        await client.aclose()

    for label, status, calls, tool_calls in output:
        print(f"{label}: {status}, model_calls={calls}, tool_calls={tool_calls}")
    print(f"total_model_calls={max_model_calls - remaining_calls} (limit={max_model_calls})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=Path(".local/harness-provider.json"))
    parser.add_argument(
        "--max-model-calls",
        type=int,
        default=MAX_SMOKE_MODEL_CALLS,
        help="maximum total model calls (both scenarios require 3)",
    )
    parser.add_argument("--max-output-tokens", type=int, default=MAX_SMOKE_OUTPUT_TOKENS)
    args = parser.parse_args(argv)
    if args.max_model_calls != MAX_SMOKE_MODEL_CALLS:
        parser.error(f"--max-model-calls must be {MAX_SMOKE_MODEL_CALLS} to run both scenarios")
    if not 1 <= args.max_output_tokens <= MAX_SMOKE_OUTPUT_TOKENS:
        parser.error(f"--max-output-tokens must be between 1 and {MAX_SMOKE_OUTPUT_TOKENS}")
    if args.max_output_tokens < args.max_model_calls:
        parser.error("--max-output-tokens must be at least --max-model-calls")
    try:
        config, profile = _read_config(args.config)
    except ValueError as error:
        print(str(error), file=sys.stderr)
        return 2
    return asyncio.run(
        _run_smoke(
            config=config,
            profile=profile,
            max_model_calls=args.max_model_calls,
            max_output_tokens=args.max_output_tokens,
        )
    )


if __name__ == "__main__":
    raise SystemExit(main())
