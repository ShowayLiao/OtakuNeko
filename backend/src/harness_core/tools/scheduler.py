"""Process-local bounded FIFO scheduling for tool execution leases."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass

from harness_core.contracts.execution import ExecutionContext
from harness_core.contracts.tools import (
    CapabilityDefinition,
    ConcurrencyClass,
    EffectClass,
)

type _ScopeKey = tuple[str, str] | None
_MAX_ACTIVE_TOOLS = 4


@dataclass(slots=True)
class _ScopeActivity:
    readers: int = 0
    exclusive: bool = False


@dataclass(slots=True, eq=False)
class _Waiter:
    scope: _ScopeKey
    shared: bool
    granted: bool = False


class ToolScheduler:
    """Share safe reads and fairly serialize all other work within trusted scopes.

    The scheduler is intended to be created once with an ``AgentRuntime`` and shared
    by that runtime's runs. It only controls in-process execution order; it does not
    own invocation persistence, authorization, Run state, or event emission.
    """

    def __init__(self, *, max_active_tools: int = _MAX_ACTIVE_TOOLS) -> None:
        if max_active_tools < 1:
            raise ValueError("max_active_tools must be at least 1")
        self._max_active_tools = max_active_tools
        self._condition = asyncio.Condition()
        self._waiters: list[_Waiter] = []
        self._active_scopes: dict[tuple[str, str], _ScopeActivity] = {}
        self._active_tools = 0
        self._global_exclusive = False

    @asynccontextmanager
    async def lease(
        self,
        *,
        definition: CapabilityDefinition,
        context: ExecutionContext,
    ) -> AsyncIterator[None]:
        scope = self._scope_key(context)
        shared = (
            scope is not None
            and definition.effect_class is EffectClass.READ
            and definition.concurrency_class is ConcurrencyClass.PARALLEL_SAFE
        )
        waiter = _Waiter(scope=scope, shared=shared)
        await self._acquire(waiter)
        try:
            yield
        finally:
            await self._release(waiter)

    @staticmethod
    def _scope_key(context: ExecutionContext) -> _ScopeKey:
        if context.scheduler_scope_key is None:
            return None
        return (context.tenant_id, context.scheduler_scope_key)

    async def _acquire(self, waiter: _Waiter) -> None:
        async with self._condition:
            self._waiters.append(waiter)
            self._grant_waiters()
            self._condition.notify_all()
            try:
                while not waiter.granted:
                    await self._condition.wait()
            except BaseException:
                if waiter.granted:
                    self._release_locked(waiter)
                else:
                    self._waiters.remove(waiter)
                self._grant_waiters()
                self._condition.notify_all()
                raise

    async def _release(self, waiter: _Waiter) -> None:
        async with self._condition:
            self._release_locked(waiter)
            self._grant_waiters()
            self._condition.notify_all()

    def _release_locked(self, waiter: _Waiter) -> None:
        if waiter.scope is None:
            if not self._global_exclusive:
                raise RuntimeError("global scheduler lease is not active")
            self._global_exclusive = False
        else:
            activity = self._active_scopes.get(waiter.scope)
            if activity is None:
                raise RuntimeError("scheduler scope lease is not active")
            if waiter.shared:
                activity.readers -= 1
                if activity.readers == 0:
                    del self._active_scopes[waiter.scope]
            else:
                if not activity.exclusive:
                    raise RuntimeError("exclusive scheduler lease is not active")
                del self._active_scopes[waiter.scope]
        self._active_tools -= 1

    def _grant_waiters(self) -> None:
        if self._global_exclusive:
            return

        while True:
            global_index = next(
                (index for index, waiter in enumerate(self._waiters) if waiter.scope is None),
                None,
            )
            scan_limit = len(self._waiters) if global_index is None else global_index
            granted: _Waiter | None = None
            for index in range(scan_limit):
                waiter = self._waiters[index]
                if self._can_grant(waiter, index):
                    granted = waiter
                    break

            if granted is not None:
                self._grant(granted)
                continue

            if global_index == 0 and self._active_tools == 0 and self._waiters[0].scope is None:
                self._grant(self._waiters[0])
                return
            return

    def _can_grant(self, waiter: _Waiter, index: int) -> bool:
        if waiter.scope is None or self._active_tools >= self._max_active_tools:
            return False

        earlier_same_scope = [
            queued for queued in self._waiters[:index] if queued.scope == waiter.scope
        ]
        activity = self._active_scopes.get(waiter.scope)
        if waiter.shared:
            return not any(not queued.shared for queued in earlier_same_scope) and not (
                activity is not None and activity.exclusive
            )
        return not earlier_same_scope and activity is None

    def _grant(self, waiter: _Waiter) -> None:
        self._waiters.remove(waiter)
        if waiter.scope is None:
            self._global_exclusive = True
        else:
            activity = self._active_scopes.setdefault(waiter.scope, _ScopeActivity())
            if waiter.shared:
                activity.readers += 1
            else:
                activity.exclusive = True
        self._active_tools += 1
        waiter.granted = True


__all__ = ["ToolScheduler"]
