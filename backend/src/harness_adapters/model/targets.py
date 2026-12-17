"""Per-Run model target selected by the browser client.

The browser supplies an OpenAI-compatible endpoint base URL and a model name with
each Run or Resume request.  The backend normalizes the pair into a complete
``/chat/completions`` POST target and binds it to the execution context for the
duration of the Run, mirroring how frontend-held credentials are bound.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from hashlib import sha256
from urllib.parse import urlsplit

__all__ = [
    "ModelTarget",
    "clear_model_target",
    "current_model_target",
    "continuation_target_id",
    "model_target_from_payload",
    "normalize_model_endpoint",
    "use_model_target",
    "validate_model_name",
]

_MODEL_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]*$")
_CHAT_COMPLETIONS_SUFFIX = "/chat/completions"
_LOOPBACK_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})
_MAX_MODEL_NAME_LENGTH = 120
_MIN_CONTEXT_TOKENS = 1_024
_MAX_CONTEXT_TOKENS = 2_000_000
_MIN_OUTPUT_TOKENS = 1
_MAX_OUTPUT_TOKENS = 2_000_000


def continuation_target_id(provider_id: str, endpoint_url: str, model: str) -> str:
    """Return an opaque stable identity for a provider/model/endpoint tuple."""

    material = "\0".join(
        (provider_id, normalize_model_endpoint(endpoint_url), validate_model_name(model))
    )
    return f"target:{sha256(material.encode('utf-8')).hexdigest()}"


def validate_model_name(name: str) -> str:
    """Return a normalized model name or raise ``ValueError`` when invalid."""

    if (
        not isinstance(name, str)
        or not 1 <= len(name) <= _MAX_MODEL_NAME_LENGTH
        or _MODEL_NAME_PATTERN.fullmatch(name) is None
    ):
        raise ValueError(
            "model name must be 1-120 characters matching [A-Za-z0-9][A-Za-z0-9._:/-]*"
        )
    return name


def normalize_model_endpoint(endpoint: str) -> str:
    """Return the complete ``/chat/completions`` POST URL for ``endpoint``."""

    if not isinstance(endpoint, str) or not endpoint.strip():
        raise ValueError("model endpoint must be a non-empty string")
    parsed = urlsplit(endpoint.strip())
    try:
        _ = parsed.port
    except ValueError as error:
        raise ValueError("model endpoint must be an absolute HTTP(S) URL") from error
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
    ):
        raise ValueError("model endpoint must be an absolute HTTP(S) URL")
    if parsed.scheme != "https" and parsed.hostname not in _LOOPBACK_HOSTS:
        raise ValueError("model endpoint must use HTTPS unless it targets a loopback host")
    path = parsed.path.rstrip("/")
    if not path.endswith(_CHAT_COMPLETIONS_SUFFIX):
        path = f"{path}{_CHAT_COMPLETIONS_SUFFIX}"
    return parsed._replace(path=path).geturl()


def validate_max_output_tokens(value: object) -> int | None:
    """Return a validated per-request output cap or raise ``ValueError``."""

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("max_output_tokens must be an integer")
    if not _MIN_OUTPUT_TOKENS <= value <= _MAX_OUTPUT_TOKENS:
        raise ValueError(
            f"max_output_tokens must be between {_MIN_OUTPUT_TOKENS} and {_MAX_OUTPUT_TOKENS}"
        )
    return value


def validate_max_context_tokens(value: object) -> int | None:
    """Return a validated provider context window or raise ``ValueError``."""

    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError("max_context_tokens must be an integer")
    if not _MIN_CONTEXT_TOKENS <= value <= _MAX_CONTEXT_TOKENS:
        raise ValueError(
            f"max_context_tokens must be between {_MIN_CONTEXT_TOKENS} and {_MAX_CONTEXT_TOKENS}"
        )
    return value


@dataclass(frozen=True, slots=True)
class ModelTarget:
    """A validated model endpoint plus model name for one Run or Resume."""

    endpoint_url: str
    model: str
    # The provider-declared context window for this Run's model. ``None`` means
    # the caller did not declare one and the host configuration/fallback applies.
    max_context_tokens: int | None = None
    # The provider-declared per-request output cap. ``None`` keeps the historical
    # reserve derived from the context window.
    max_output_tokens: int | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "endpoint_url", normalize_model_endpoint(self.endpoint_url))
        object.__setattr__(self, "model", validate_model_name(self.model))
        object.__setattr__(
            self, "max_context_tokens", validate_max_context_tokens(self.max_context_tokens)
        )
        object.__setattr__(
            self, "max_output_tokens", validate_max_output_tokens(self.max_output_tokens)
        )
        if (
            self.max_context_tokens is not None
            and self.max_output_tokens is not None
            and self.max_output_tokens >= self.max_context_tokens
        ):
            raise ValueError("max_output_tokens must be smaller than max_context_tokens")


_PAYLOAD_FIELDS = frozenset({"name", "endpoint", "max_context_tokens", "max_output_tokens"})


def model_target_from_payload(payload: object) -> ModelTarget:
    """Build a ``ModelTarget`` from ``{"name", "endpoint"}`` plus optional limits."""

    if not isinstance(payload, Mapping):
        raise ValueError("model target must be an object")
    provided = set(payload)
    if provided - _PAYLOAD_FIELDS or not {"name", "endpoint"} <= provided:
        raise ValueError("model target must contain name, endpoint and optional token limits")
    name = payload["name"]
    endpoint = payload["endpoint"]
    if not isinstance(name, str) or not isinstance(endpoint, str):
        raise ValueError("model target name and endpoint must be strings")
    return ModelTarget(
        endpoint_url=endpoint,
        model=name,
        max_context_tokens=payload.get("max_context_tokens"),
        max_output_tokens=payload.get("max_output_tokens"),
    )


_CURRENT: ContextVar[ModelTarget | None] = ContextVar("harness_model_target", default=None)


def current_model_target() -> ModelTarget | None:
    """Return the model target bound to the current execution context."""

    return _CURRENT.get()


def clear_model_target() -> None:
    """Remove any model target from the current execution context."""

    _CURRENT.set(None)


@contextmanager
def use_model_target(target: ModelTarget | None) -> Iterator[None]:
    """Bind ``target`` for the duration of the context manager."""

    token = _CURRENT.set(target)
    try:
        yield
    finally:
        _CURRENT.reset(token)
