"""One-shot Session title generation against the browser-selected model.

The caller supplies the same model target and credential used for the chat turn;
this module only returns a short display title and never logs the credential or
the upstream response body.
"""

from __future__ import annotations

import os

import httpx

from harness_adapters.model.targets import ModelTarget

__all__ = [
    "MAX_TITLE_CHARACTERS",
    "TITLE_TIMEOUT_SECONDS",
    "SessionTitleError",
    "generate_session_title",
]

TITLE_TIMEOUT_SECONDS = 15.0
MAX_TITLE_CHARACTERS = 40
_MAX_SOURCE_CHARACTERS = 1200
_MAX_TITLE_TOKENS = 256
_TITLE_PROMPT = (
    "你是聊天会话标题生成器。根据下面的用户消息和助手回复，写一个简短、具体的中文会话标题。"
    "标题不超过 20 个汉字，不要引号、句号、markdown、解释或前缀，只输出标题本身。"
)
_AUTHENTICATION_FAILURE_STATUSES = frozenset({401, 403})
_MODEL_UNAVAILABLE_STATUSES = frozenset({400, 404, 422})


class SessionTitleError(Exception):
    """Safe title-generation failure carrying the public error code and HTTP status."""

    def __init__(self, code: str, status: int) -> None:
        super().__init__(code)
        self.code = code
        self.status = status


def _environment_proxy() -> str | None:
    for name in (
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
        "ALL_PROXY",
        "all_proxy",
    ):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def _create_client(
    *,
    transport: httpx.AsyncBaseTransport | None,
    timeout: float,
) -> httpx.AsyncClient:
    if transport is not None:
        return httpx.AsyncClient(transport=transport, timeout=timeout)
    try:
        return httpx.AsyncClient(timeout=timeout)
    except httpx.InvalidURL:
        # A malformed ambient NO_PROXY entry (for example "[::1]") makes httpx
        # fail eagerly.  Keep the configured proxy instead of silently dropping
        # it: without the proxy every upstream request would fail on such hosts.
        try:
            return httpx.AsyncClient(timeout=timeout, proxy=_environment_proxy(), trust_env=False)
        except (httpx.InvalidURL, ValueError):
            return httpx.AsyncClient(timeout=timeout, trust_env=False)


def _clean_title(raw: str) -> str | None:
    lines = [line.strip() for line in raw.splitlines() if line.strip()]
    if not lines:
        return None
    text = " ".join(lines[0].split())
    for prefix in ("标题：", "标题:", "Title:", "title:"):
        if text.startswith(prefix):
            text = text[len(prefix) :].strip()
    text = text.strip("\"'“”‘’`")
    title = text[:MAX_TITLE_CHARACTERS].strip()
    return title or None


def _decode_title(response: httpx.Response) -> str | None:
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    choices = payload.get("choices")
    if not isinstance(choices, list) or not choices:
        return None
    first = choices[0]
    if not isinstance(first, dict):
        return None
    message = first.get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    return _clean_title(content) if isinstance(content, str) else None


async def generate_session_title(
    target: ModelTarget,
    credential: str,
    *,
    user_text: str,
    assistant_text: str,
    transport: httpx.AsyncBaseTransport | None = None,
    timeout: float = TITLE_TIMEOUT_SECONDS,
) -> str:
    """Generate a short title from the first user/assistant turn."""

    payload = {
        "model": target.model,
        "messages": [
            {"role": "system", "content": _TITLE_PROMPT},
            {
                "role": "user",
                "content": (
                    f"用户消息：\n{user_text[:_MAX_SOURCE_CHARACTERS]}\n\n"
                    f"助手回复：\n{assistant_text[:_MAX_SOURCE_CHARACTERS]}"
                ),
            },
        ],
        "max_tokens": _MAX_TITLE_TOKENS,
        "temperature": 0.2,
        "stream": False,
    }
    headers = {"Authorization": f"Bearer {credential}"}
    try:
        async with _create_client(transport=transport, timeout=timeout) as client:
            response = await client.post(
                target.endpoint_url,
                json=payload,
                headers=headers,
                follow_redirects=False,
            )
    except (httpx.TimeoutException, httpx.TransportError) as error:
        raise SessionTitleError("provider_network_failed", 502) from error
    if response.status_code in _AUTHENTICATION_FAILURE_STATUSES:
        raise SessionTitleError("provider_authentication_failed", 401)
    if response.status_code in _MODEL_UNAVAILABLE_STATUSES:
        raise SessionTitleError("model_not_available", 400)
    if 200 <= response.status_code < 300:
        title = _decode_title(response)
        if title is None:
            raise SessionTitleError("title_generation_failed", 502)
        return title
    raise SessionTitleError("provider_unavailable", 503)
