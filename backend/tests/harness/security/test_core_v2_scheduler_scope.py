"""W6 scheduler scope sharing is server-derived and tenant isolated."""

from __future__ import annotations

import asyncio

from tests.harness.support import make_context

from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
)
from harness_core.tools.scheduler import ToolScheduler


def _serial_definition() -> CapabilityDefinition:
    return CapabilityDefinition(
        capability_id="scope-test",
        capability_version="1.0.0",
        action_id="write",
        description="Synthetic serial write",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        effect_class=EffectClass.WRITE,
        risk_class=RiskClass.LOW,
        permission_requirements=(),
        timeout_seconds=5,
        retry_class=RetryClass.NO_RETRY,
        idempotency_requirement=IdempotencyRequirement.REQUIRED,
        concurrency_class=ConcurrencyClass.SERIAL,
    )


def test_same_runtime_scheduler_blocks_same_scope_across_run_and_session() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        definition = _serial_definition()
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        release_first = asyncio.Event()

        async def run(run_id: str, session_id: str, started: asyncio.Event) -> None:
            context = make_context(
                run_id=run_id,
                session_id=session_id,
                scheduler_scope_key="workspace:trusted",
            )
            async with scheduler.lease(definition=definition, context=context):
                started.set()
                if run_id == "run-a":
                    await release_first.wait()

        first = asyncio.create_task(run("run-a", "session-a", first_started))
        await asyncio.wait_for(first_started.wait(), timeout=1)
        second = asyncio.create_task(run("run-b", "session-b", second_started))
        try:
            await asyncio.sleep(0)
            assert not second_started.is_set()
            release_first.set()
            await asyncio.wait_for(second_started.wait(), timeout=1)
            await asyncio.wait_for(asyncio.gather(first, second), timeout=1)
        finally:
            release_first.set()
            await asyncio.gather(first, second, return_exceptions=True)

    asyncio.run(scenario())


def test_equal_scope_keys_from_different_tenants_do_not_share_a_lock() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        definition = _serial_definition()
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        release_first = asyncio.Event()

        async def run(
            run_id: str,
            tenant_id: str,
            started: asyncio.Event,
            *,
            hold: bool,
        ) -> None:
            context = make_context(
                run_id=run_id,
                tenant_id=tenant_id,
                scheduler_scope_key="workspace:same-name",
            )
            async with scheduler.lease(definition=definition, context=context):
                started.set()
                if hold:
                    await release_first.wait()

        first = asyncio.create_task(run("run-a", "tenant-a", first_started, hold=True))
        await asyncio.wait_for(first_started.wait(), timeout=1)
        second = asyncio.create_task(run("run-b", "tenant-b", second_started, hold=False))
        try:
            await asyncio.wait_for(second_started.wait(), timeout=1)
            assert not first.done()
            release_first.set()
            await asyncio.wait_for(asyncio.gather(first, second), timeout=1)
        finally:
            release_first.set()
            await asyncio.gather(first, second, return_exceptions=True)
