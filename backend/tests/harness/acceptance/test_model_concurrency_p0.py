from __future__ import annotations

import asyncio
import contextlib

import httpx
from tests.harness.model_acceptance_support import final_response, request

from harness_adapters.model.credentials import (
    current_model_credential,
    use_model_credential,
)
from harness_host.model_injection import (
    ExternalModelSettings,
    build_external_model,
)


def test_concurrent_run_credentials_do_not_leak():
    seen: list[str] = []

    def handler(incoming: httpx.Request) -> httpx.Response:
        seen.append(incoming.headers["authorization"])
        return httpx.Response(200, json=final_response("OK"))

    async def scenario() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        model = build_external_model(
            ExternalModelSettings(
                endpoint_url="https://provider.example/v1/chat/completions",
                model="fixture-model",
                provider_id="fixture-provider",
                api_key="default-key",
            ),
            client=client,
        )

        async def call(key: str) -> None:
            with use_model_credential(key):
                await asyncio.sleep(0)
                await model.infer(request())
                assert current_model_credential() == key

        try:
            await asyncio.gather(call("run-key-a"), call("run-key-b"))
        finally:
            await client.aclose()
        assert current_model_credential() is None

    asyncio.run(scenario())
    assert sorted(seen) == ["Bearer run-key-a", "Bearer run-key-b"]


def test_credential_scope_resets_after_failure():
    def handler(incoming: httpx.Request) -> httpx.Response:
        return httpx.Response(500, text="private")

    async def scenario() -> None:
        client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        model = build_external_model(
            ExternalModelSettings(
                endpoint_url="https://provider.example/v1/chat/completions",
                model="fixture-model",
                provider_id="fixture-provider",
                api_key="default-key",
            ),
            client=client,
        )
        try:
            with use_model_credential("failing-key"):
                with contextlib.suppress(Exception):
                    await model.infer(request())
                assert current_model_credential() == "failing-key"
            assert current_model_credential() is None
        finally:
            await client.aclose()

    asyncio.run(scenario())
