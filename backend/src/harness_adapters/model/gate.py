"""Infrastructure-level model request concurrency limit (P4 draft)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from harness_core.contracts.models import (
    ModelRequest,
    ModelResponse,
    ModelStreamEvent,
    ModelStreamFact,
    ProviderCapabilities,
)
from harness_core.ports.models import ModelGateway


class ModelRequestLimiter:
    """Wraps a ModelGateway with a Provider-level in-flight request limit.

    The limit is a *simultaneous request* bound, never a cumulative call budget.
    A slot is released on success, provider error or cancellation, so a failed
    request cannot leak capacity. One request failure still propagates to its
    own Run only; other Runs are untouched by this wrapper.
    """

    def __init__(self, inner: ModelGateway, *, max_in_flight_calls: int | None) -> None:
        if max_in_flight_calls is not None and (
            isinstance(max_in_flight_calls, bool)
            or not isinstance(max_in_flight_calls, int)
            or max_in_flight_calls < 1
        ):
            raise ValueError("max_in_flight_calls must be a positive integer or None")
        self._inner = inner
        self._max = max_in_flight_calls
        self._semaphore = asyncio.Semaphore(max_in_flight_calls) if max_in_flight_calls else None
        self._in_flight = 0
        self._peak_in_flight = 0

    @property
    def provider_id(self) -> str:
        return self._inner.provider_id

    @property
    def capabilities(self) -> ProviderCapabilities:
        return self._inner.capabilities

    @property
    def max_in_flight_calls(self) -> int | None:
        return self._max

    @property
    def peak_in_flight(self) -> int:
        return self._peak_in_flight

    @asynccontextmanager
    async def _slot(self) -> AsyncIterator[None]:
        semaphore = self._semaphore
        if semaphore is None:
            yield
            return
        async with semaphore:
            self._in_flight += 1
            self._peak_in_flight = max(self._peak_in_flight, self._in_flight)
            try:
                yield
            finally:
                self._in_flight -= 1

    async def infer(self, request: ModelRequest) -> ModelResponse:
        async with self._slot():
            return await self._inner.infer(request)

    async def stream_control(self, request: ModelRequest) -> AsyncIterator[ModelStreamFact]:
        async with self._slot():
            async for fact in self._inner.stream_control(request):
                yield fact

    async def stream(self, request: ModelRequest) -> AsyncIterator[ModelStreamEvent]:
        async with self._slot():
            async for event in self._inner.stream(request):
                yield event

    async def aclose(self) -> None:
        closer = getattr(self._inner, "aclose", None)
        if closer is not None:
            await closer()
