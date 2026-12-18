"""W6 scope-aware bounded FIFO tool scheduling."""

from __future__ import annotations

import asyncio

from tests.harness.support import make_context

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
    IdempotencyRequirement,
    RetryClass,
    RiskClass,
)
from harness_core.tools.scheduler import ToolScheduler


def _definition(
    *,
    action_id: str,
    effect: EffectClass = EffectClass.READ,
    concurrency: ConcurrencyClass = ConcurrencyClass.PARALLEL_SAFE,
) -> CapabilityDefinition:
    is_read = effect is EffectClass.READ
    return CapabilityDefinition(
        capability_id="scheduler-test",
        capability_version="1.0.0",
        action_id=action_id,
        description=f"Synthetic {action_id}",
        input_schema={"type": "object"},
        output_schema={"type": "object"},
        effect_class=effect,
        risk_class=RiskClass.LOW,
        permission_requirements=(),
        timeout_seconds=5,
        retry_class=RetryClass.READ_ONLY_RETRY if is_read else RetryClass.NO_RETRY,
        idempotency_requirement=(
            IdempotencyRequirement.NONE if is_read else IdempotencyRequirement.REQUIRED
        ),
        concurrency_class=concurrency,
    )


def _context(
    run_id: str,
    *,
    tenant_id: str = "tenant-1",
    scope: str | None = "workspace-1",
) -> ExecutionContext:
    return make_context(
        run_id=run_id,
        tenant_id=tenant_id,
        scheduler_scope_key=scope,
    )


def test_fifo_writer_barrier_allows_reads_to_share_without_read_bypassing_write() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        names = ("read-a", "read-b", "write-c", "read-d")
        started = {name: asyncio.Event() for name in names}
        finished = {name: asyncio.Event() for name in names}
        release = {name: asyncio.Event() for name in names}
        definitions = {
            "read-a": _definition(action_id="read-a"),
            "read-b": _definition(action_id="read-b"),
            "write-c": _definition(
                action_id="write-c",
                effect=EffectClass.WRITE,
                concurrency=ConcurrencyClass.SERIAL,
            ),
            "read-d": _definition(action_id="read-d"),
        }

        async def run(name: str) -> None:
            async with scheduler.lease(
                definition=definitions[name],
                context=_context(f"run-{name}"),
            ):
                started[name].set()
                await release[name].wait()
            finished[name].set()

        tasks: list[asyncio.Task[None]] = []
        try:
            tasks.append(asyncio.create_task(run("read-a")))
            await asyncio.wait_for(started["read-a"].wait(), timeout=1)
            tasks.append(asyncio.create_task(run("read-b")))
            await asyncio.wait_for(started["read-b"].wait(), timeout=1)
            tasks.append(asyncio.create_task(run("write-c")))
            await asyncio.sleep(0)
            tasks.append(asyncio.create_task(run("read-d")))
            await asyncio.sleep(0)

            assert not started["write-c"].is_set()
            assert not started["read-d"].is_set()

            release["read-a"].set()
            await asyncio.wait_for(finished["read-a"].wait(), timeout=1)
            assert not started["write-c"].is_set()

            release["read-b"].set()
            await asyncio.wait_for(started["write-c"].wait(), timeout=1)
            assert not started["read-d"].is_set()

            release["write-c"].set()
            await asyncio.wait_for(started["read-d"].wait(), timeout=1)
            release["read-d"].set()
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
        finally:
            for event in release.values():
                event.set()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(scenario())


def test_global_concurrency_limit_is_four_across_scopes() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        started = [asyncio.Event() for _ in range(5)]
        release = [asyncio.Event() for _ in range(5)]

        async def run(index: int) -> None:
            async with scheduler.lease(
                definition=_definition(action_id=f"read-{index}"),
                context=_context(f"run-{index}", scope=f"workspace-{index}"),
            ):
                started[index].set()
                await release[index].wait()

        tasks = [asyncio.create_task(run(index)) for index in range(5)]
        try:
            await asyncio.wait_for(
                asyncio.gather(*(started[index].wait() for index in range(4))),
                timeout=1,
            )
            await asyncio.sleep(0)
            assert sum(event.is_set() for event in started) == 4

            release[0].set()
            await asyncio.wait_for(started[4].wait(), timeout=1)
            for event in release:
                event.set()
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
        finally:
            for event in release:
                event.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(scenario())


def test_missing_scope_uses_global_exclusive_barrier() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        read = _definition(action_id="read")
        write = _definition(
            action_id="write",
            effect=EffectClass.WRITE,
            concurrency=ConcurrencyClass.SERIAL,
        )
        started = {name: asyncio.Event() for name in ("before", "global", "after")}
        release = {name: asyncio.Event() for name in started}

        async def run(name: str, definition: CapabilityDefinition, scope: str | None) -> None:
            async with scheduler.lease(
                definition=definition,
                context=_context(f"run-{name}", scope=scope),
            ):
                started[name].set()
                await release[name].wait()

        tasks = [asyncio.create_task(run("before", read, "workspace-a"))]
        try:
            await asyncio.wait_for(started["before"].wait(), timeout=1)
            tasks.append(asyncio.create_task(run("global", write, None)))
            await asyncio.sleep(0)
            tasks.append(asyncio.create_task(run("after", read, "workspace-b")))
            await asyncio.sleep(0)
            assert not started["global"].is_set()
            assert not started["after"].is_set()

            release["before"].set()
            await asyncio.wait_for(started["global"].wait(), timeout=1)
            assert not started["after"].is_set()

            release["global"].set()
            await asyncio.wait_for(started["after"].wait(), timeout=1)
            release["after"].set()
            await asyncio.wait_for(asyncio.gather(*tasks), timeout=1)
        finally:
            for event in release.values():
                event.set()
            await asyncio.gather(*tasks, return_exceptions=True)

    asyncio.run(scenario())


def test_same_scope_write_is_exclusive_even_if_marked_parallel_safe() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        first = _definition(action_id="write-a", effect=EffectClass.WRITE)
        second = _definition(action_id="write-b", effect=EffectClass.WRITE)
        first_started = asyncio.Event()
        second_started = asyncio.Event()
        release_first = asyncio.Event()

        async def run(definition: CapabilityDefinition, started: asyncio.Event) -> None:
            async with scheduler.lease(
                definition=definition, context=_context(definition.action_id)
            ):
                started.set()
                if definition is first:
                    await release_first.wait()

        task_a = asyncio.create_task(run(first, first_started))
        await asyncio.wait_for(first_started.wait(), timeout=1)
        task_b = asyncio.create_task(run(second, second_started))
        try:
            await asyncio.sleep(0)
            assert not second_started.is_set()
            release_first.set()
            await asyncio.wait_for(second_started.wait(), timeout=1)
            await asyncio.wait_for(asyncio.gather(task_a, task_b), timeout=1)
        finally:
            release_first.set()
            await asyncio.gather(task_a, task_b, return_exceptions=True)

    asyncio.run(scenario())


def test_cancelling_queued_request_removes_it_without_blocking_following_reader() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        serial = _definition(action_id="serial", concurrency=ConcurrencyClass.SERIAL)
        read = _definition(action_id="read")
        first_started = asyncio.Event()
        queued_started = asyncio.Event()
        reader_started = asyncio.Event()
        release_first = asyncio.Event()

        async def first() -> None:
            async with scheduler.lease(definition=serial, context=_context("first")):
                first_started.set()
                await release_first.wait()

        async def queued() -> None:
            async with scheduler.lease(definition=serial, context=_context("queued")):
                queued_started.set()

        async def reader() -> None:
            async with scheduler.lease(definition=read, context=_context("reader")):
                reader_started.set()

        task_first = asyncio.create_task(first())
        await asyncio.wait_for(first_started.wait(), timeout=1)
        task_queued = asyncio.create_task(queued())
        await asyncio.sleep(0)
        task_queued.cancel()
        await asyncio.gather(task_queued, return_exceptions=True)
        task_reader = asyncio.create_task(reader())
        try:
            release_first.set()
            await asyncio.wait_for(reader_started.wait(), timeout=1)
            assert not queued_started.is_set()
            await asyncio.wait_for(asyncio.gather(task_first, task_reader), timeout=1)
        finally:
            release_first.set()
            await asyncio.gather(task_first, task_reader, return_exceptions=True)

    asyncio.run(scenario())


def test_cancelling_second_equivalent_waiter_removes_its_own_queue_entry() -> None:
    async def scenario() -> None:
        scheduler = ToolScheduler()
        holder_definition = _definition(
            action_id="holder",
            concurrency=ConcurrencyClass.SERIAL,
        )
        reader_definition = _definition(action_id="read")
        holder_started = asyncio.Event()
        release_holder = asyncio.Event()
        first_reader_started = asyncio.Event()
        second_reader_started = asyncio.Event()

        async def hold_scope() -> None:
            async with scheduler.lease(
                definition=holder_definition,
                context=_context("holder"),
            ):
                holder_started.set()
                await release_holder.wait()

        async def read(run_id: str, started: asyncio.Event) -> None:
            async with scheduler.lease(
                definition=reader_definition,
                context=_context(run_id),
            ):
                started.set()

        holder = asyncio.create_task(hold_scope())
        await asyncio.wait_for(holder_started.wait(), timeout=1)
        first = asyncio.create_task(read("reader-a", first_reader_started))
        second = asyncio.create_task(read("reader-b", second_reader_started))
        try:
            while len(scheduler._waiters) < 2:
                await asyncio.sleep(0)
            second.cancel()
            await asyncio.gather(second, return_exceptions=True)

            release_holder.set()
            await asyncio.wait_for(first_reader_started.wait(), timeout=1)
            assert not second_reader_started.is_set()
            await asyncio.wait_for(asyncio.gather(holder, first), timeout=1)
        finally:
            release_holder.set()
            for task in (holder, first, second):
                if not task.done():
                    task.cancel()
            await asyncio.gather(holder, first, second, return_exceptions=True)

    asyncio.run(scenario())
