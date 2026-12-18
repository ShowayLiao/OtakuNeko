"""Declared token estimation, wire wrappers, and an explicit error allowance."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from harness_core.contracts.codec import require_int, require_non_empty_str, to_jsonable


def _chars_per_token_count(text: str) -> int:
    """Four ASCII characters per token, 0.75 tokens per non-ASCII code point.

    Calibrated against measured provider usage: ``utf8-bytes-v1`` over-counted
    Japanese/Chinese tool payloads by 4.18-4.37x (provider used 3.8-4.0 UTF-8
    bytes per token), so budget decisions fired roughly four times too early.
    ASCII keeps the familiar four-characters-per-token ratio.
    """
    ascii_chars = 0
    wide_chars = 0
    for char in text:
        if ord(char) < 128:
            ascii_chars += 1
        else:
            wide_chars += 1
    return (ascii_chars + 3 * wide_chars + 3) // 4


@dataclass(frozen=True, slots=True)
class TokenEstimator:
    method: str = "utf8-bytes-v1"
    counter: Callable[[str], int] = lambda text: len(text.encode("utf-8"))
    margin_percent: int = 10
    message_wrapper_tokens: int = 8
    request_wrapper_tokens: int = 32

    def __post_init__(self) -> None:
        require_non_empty_str(self.method, "token method")
        for name in ("margin_percent", "message_wrapper_tokens", "request_wrapper_tokens"):
            require_int(getattr(self, name), name, minimum=0)

    @classmethod
    def calibrated(cls) -> "TokenEstimator":
        return cls(method="chars-calibrated-v2", counter=_chars_per_token_count)

    def count(self, text: str) -> int:
        result = self.counter(text)
        require_int(result, "token count", minimum=0)
        return result

    def json(self, value: Any) -> int:
        return self.count(
            json.dumps(
                to_jsonable(value), ensure_ascii=False, sort_keys=True, separators=(",", ":")
            )
        )

    def margin(self, tokens: int) -> int:
        return (tokens * self.margin_percent + 99) // 100
