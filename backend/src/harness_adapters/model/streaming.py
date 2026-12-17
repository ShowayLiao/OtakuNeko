"""Small Server-Sent Events data-frame reader for Chat Completions streams."""

from __future__ import annotations

from collections.abc import AsyncIterator

from .errors import ProviderStreamProtocolError

MAX_SSE_DATA_FRAME_BYTES = 1_048_576


class SSEFrameTooLarge(ValueError):
    """The provider sent one SSE data frame larger than the bounded parser buffer."""


async def iter_sse_data(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """Yield each SSE event's joined data fields; comments and other fields are ignored."""

    data: list[str] = []
    data_size = 0
    async for line in lines:
        if line == "":
            if data:
                yield "\n".join(data)
                data.clear()
                data_size = 0
            continue
        if line.startswith(":"):
            continue
        field, separator, value = line.partition(":")
        if field != "data":
            continue
        if separator and value.startswith(" "):
            value = value[1:]
        value_size = len(value.encode("utf-8")) + (1 if data else 0)
        if data_size + value_size > MAX_SSE_DATA_FRAME_BYTES:
            raise SSEFrameTooLarge("SSE data frame exceeds the configured byte limit")
        data.append(value)
        data_size += value_size
    if data:
        yield "\n".join(data)


async def iter_sse_frames(lines: AsyncIterator[str]) -> AsyncIterator[str]:
    """Yield bounded SSE data frames, mapping parser overflow to a typed error."""

    try:
        async for data in iter_sse_data(lines):
            yield data
    except SSEFrameTooLarge:
        raise ProviderStreamProtocolError() from None


__all__ = [
    "MAX_SSE_DATA_FRAME_BYTES",
    "SSEFrameTooLarge",
    "iter_sse_data",
    "iter_sse_frames",
]
