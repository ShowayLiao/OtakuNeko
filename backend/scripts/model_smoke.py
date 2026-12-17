"""Minimal real-model smoke for the externally injected Chat Completions model.

Loads backend/.env by default, never prints the API key, and exits non-zero on
failure. This is intentionally not part of the automated test suite because it
calls a real, potentially billable endpoint.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os

from harness_adapters.model.errors import ProviderError
from harness_core.contracts.context import (
    ContextMessage,
    MessageRole,
    SourceKind,
    SourceRef,
    TrustLabel,
)
from harness_core.contracts.models import ModelRequest
from harness_host.env_file import EnvFileError, load_env_file
from harness_host.model_injection import (
    API_KEY_ENV,
    HostModelConfigError,
    build_external_model,
    load_external_model_settings,
)


def _request() -> ModelRequest:
    return ModelRequest(
        model_call_id="smoke-model-call",
        run_id="smoke-run",
        trace_id="smoke-trace",
        messages=(
            ContextMessage(
                role=MessageRole.SYSTEM,
                content="Reply with exactly: OK",
                trust=TrustLabel.TRUSTED_INSTRUCTION,
                source=SourceRef(kind=SourceKind.INSTRUCTION, ref_id="smoke-policy"),
            ),
            ContextMessage(
                role=MessageRole.USER,
                content="smoke",
                trust=TrustLabel.UNTRUSTED_DATA,
                source=SourceRef(kind=SourceKind.USER_INPUT, ref_id="smoke-input"),
            ),
        ),
        output_reserve_tokens=64,
    )


async def _run(env_file: str) -> int:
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
    print(
        json.dumps(
            {"status": "CALLING", "provider": settings.provider_id, "model": settings.model},
            ensure_ascii=False,
        )
    )
    gateway = build_external_model(settings)
    try:
        response = await gateway.infer(_request())
        final = response.decision.final
        print(
            json.dumps(
                {
                    "status": "PASS",
                    "provider": response.provider_id,
                    "model": response.model_id,
                    "decision": response.decision.kind.value,
                    "finish_reason": response.finish_reason.value,
                    "answer": (final.content if final is not None else "")[:200],
                },
                ensure_ascii=False,
            )
        )
        return 0
    except ProviderError as error:
        print(f"FAIL: {type(error).__name__} code={getattr(error, 'safe_code', 'provider_error')}")
        return 1
    except Exception as error:  # noqa: BLE001 - never print upstream payload/key
        print(f"FAIL: {type(error).__name__}")
        return 1
    finally:
        await gateway.aclose()


def main() -> int:
    parser = argparse.ArgumentParser(description="Minimal real model smoke")
    parser.add_argument("--env-file", default=".env")
    args = parser.parse_args()
    return asyncio.run(_run(args.env_file))


if __name__ == "__main__":
    raise SystemExit(main())
