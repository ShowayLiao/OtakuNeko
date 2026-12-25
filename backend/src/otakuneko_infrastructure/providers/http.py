from __future__ import annotations

import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

from otakuneko_services.provider_contracts import ProviderError

_LOGGER = logging.getLogger("otakuneko.provider_access")


def _upstream_proxy() -> str | None:
    """Ambient HTTP(S) proxy used for provider egress when the host requires one.

    Provider requests pin the origin and disable ``trust_env`` so ambient proxy
    variables cannot rewrite the target. Hosts that reach the public API only
    through a local proxy (common on developer machines) still need egress, so
    the proxy address is read explicitly here instead of via ``trust_env``.

    Deployment-scoped ``OTAKUNEKO_PROVIDER_PROXY`` takes precedence when present
    in the environment. Setting it explicitly to an empty string disables proxy
    fallback and forces direct egress (matching Cloud Compose and templates).
    """

    if "OTAKUNEKO_PROVIDER_PROXY" in os.environ:
        dedicated = os.environ["OTAKUNEKO_PROVIDER_PROXY"].strip()
        return dedicated or None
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


def _log_access(
    *,
    source_id: str | None,
    operation: str | None,
    outcome: str,
    started: float,
    response_bytes: int | None = None,
    error_code: str | None = None,
) -> None:
    """Record one managed external access without credentials or response bodies."""

    _LOGGER.info(
        "provider_access",
        extra={
            "provider_access": {
                "source_id": source_id,
                "operation": operation,
                "outcome": outcome,
                "duration_ms": round((time.monotonic() - started) * 1000, 2),
                "response_bytes": response_bytes,
                "error_code": error_code,
            }
        },
    )


def create_provider_http_client() -> httpx.AsyncClient:
    """Shared provider-egress client with connection pooling.

    One client per application process keeps HTTP/TLS connections alive across
    provider calls.  Creating a client per request made parallel catalog
    lookups open a burst of fresh connections (slow and failure-prone behind a
    local egress proxy), which pushed provider requests past their timeout.
    Callers own the returned client and must close it at shutdown.

    Provider requests still pin the origin and ignore ambient proxy variables;
    only the explicitly resolved proxy above is used.
    """

    return httpx.AsyncClient(timeout=10.0, proxy=_upstream_proxy(), trust_env=False)


class JsonHttpClient:
    """Small async JSON transport shared by provider clients.

    Provider adapters receive this object, so tests can inject an httpx
    MockTransport without making network calls.
    """

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        self._client = client

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        source_id: str | None = None,
        operation: str | None = None,
    ) -> Any:
        started = time.monotonic()
        try:
            response = await self._send(
                method,
                url,
                params=params,
                json=json,
                data=data,
                headers=headers,
            )
            payload = self._decode(response)
        except ProviderError as error:
            _log_access(
                source_id=source_id,
                operation=operation,
                outcome="error",
                started=started,
                error_code=error.kind,
            )
            raise
        _log_access(
            source_id=source_id,
            operation=operation,
            outcome="ok",
            started=started,
            response_bytes=len(response.content),
        )
        return payload

    async def _send(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None,
        json: dict[str, Any] | None,
        data: dict[str, str] | None,
        headers: dict[str, str] | None,
    ) -> httpx.Response:
        client = self._client
        owns_client = client is None
        if client is None:
            client = create_provider_http_client()
        failure: Literal["timeout", "unavailable", "proxy_error"] | None = None
        response: httpx.Response | None = None
        try:
            response = await client.request(
                method,
                url,
                params=params,
                json=json,
                data=data,
                headers=headers,
                follow_redirects=False,
            )
        except httpx.TimeoutException:
            failure = "timeout"
        except httpx.ProxyError:
            # Only a confirmed proxy failure gets this code; DNS/TLS/connect
            # failures remain in the honest generic unavailable bucket.
            failure = "proxy_error"
        except httpx.HTTPError:
            failure = "unavailable"
        finally:
            if owns_client:
                await client.aclose()
        if failure is not None or response is None:
            raise ProviderError(failure or "unavailable")
        if 300 <= response.status_code < 400:
            raise ProviderError("unavailable")
        if response.status_code == 407:
            raise ProviderError("proxy_error")
        if response.status_code == 429:
            retry_after = response.headers.get("Retry-After")
            try:
                retry = float(retry_after) if retry_after else None
            except ValueError:
                retry = None
            raise ProviderError("rate_limited", retry_after_seconds=retry)
        if response.status_code in (401, 403):
            raise ProviderError("unauthorized")
        if response.status_code == 404:
            raise ProviderError("not_found")
        if response.status_code >= 500:
            raise ProviderError("unavailable")
        if response.status_code >= 400:
            raise ProviderError("invalid_response")
        return response

    @staticmethod
    def _decode(response: httpx.Response) -> Any:
        try:
            return response.json()
        except ValueError:
            raise ProviderError("invalid_response") from None


class BangumiReadonlyHttpClient(JsonHttpClient):
    """Fixed-origin, fixed-route transport for Bangumi's read-only capabilities."""

    API_ORIGIN = "https://api.bgm.tv"
    OAUTH_ORIGIN = "https://bgm.tv"

    def __init__(self, client: httpx.AsyncClient | None = None) -> None:
        super().__init__(client)

    @classmethod
    def validate_api_base_url(cls, base_url: str) -> str:
        normalized = base_url.rstrip("/")
        if normalized != cls.API_ORIGIN:
            raise ValueError("Bangumi API origin is fixed")
        return normalized

    async def request_json(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
        source_id: str | None = None,
        operation: str | None = None,
    ) -> Any:
        self._validate_operation(method, url, params=params, json=json, data=data)
        return await super().request_json(
            method,
            url,
            params=params,
            json=json,
            data=data,
            headers=headers,
            source_id=source_id,
            operation=operation,
        )

    async def request_bounded(
        self,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
        max_bytes: int,
        source_id: str | None = None,
        operation: str | None = None,
    ) -> BoundedHttpResponse:
        """Fetch a bounded public Bangumi REST or review page through this Source client."""

        started = time.monotonic()
        if max_bytes <= 0:
            raise ValueError("max_bytes must be positive")
        try:
            self._validate_public_read_request(
                method, url, params=params, json=json, headers=headers
            )
        except ProviderError as error:
            _log_access(
                source_id=source_id,
                operation=operation,
                outcome="rejected",
                started=started,
                error_code=error.kind,
            )
            raise
        client = self._client
        owns_client = client is None
        if client is None:
            client = httpx.AsyncClient(
                timeout=10.0,
                follow_redirects=False,
                proxy=_upstream_proxy(),
                trust_env=False,
            )
        try:
            async with client.stream(
                method,
                url,
                params=params,
                json=json,
                headers=headers,
                follow_redirects=False,
            ) as response:
                raw_length = response.headers.get("Content-Length")
                try:
                    content_length = int(raw_length) if raw_length is not None else None
                except ValueError:
                    content_length = None
                if content_length is not None and content_length > max_bytes:
                    _log_access(
                        source_id=source_id,
                        operation=operation,
                        outcome="truncated",
                        started=started,
                        response_bytes=content_length,
                        error_code="result_too_large",
                    )
                    return BoundedHttpResponse(response.status_code, content_length, None)
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > max_bytes:
                        _log_access(
                            source_id=source_id,
                            operation=operation,
                            outcome="truncated",
                            started=started,
                            response_bytes=len(body),
                            error_code="result_too_large",
                        )
                        return BoundedHttpResponse(response.status_code, content_length, None)
                _log_access(
                    source_id=source_id,
                    operation=operation,
                    outcome="ok" if response.status_code < 400 else "error",
                    started=started,
                    response_bytes=len(body),
                    error_code=None if response.status_code < 400 else "http_error",
                )
                return BoundedHttpResponse(
                    response.status_code,
                    content_length if content_length is not None else len(body),
                    bytes(body),
                )
        except httpx.TimeoutException:
            _log_access(
                source_id=source_id,
                operation=operation,
                outcome="error",
                started=started,
                error_code="timeout",
            )
            raise ProviderError("timeout") from None
        except httpx.ProxyError:
            _log_access(
                source_id=source_id,
                operation=operation,
                outcome="error",
                started=started,
                error_code="proxy_error",
            )
            raise ProviderError("proxy_error") from None
        except httpx.HTTPError:
            _log_access(
                source_id=source_id,
                operation=operation,
                outcome="error",
                started=started,
                error_code="unavailable",
            )
            raise ProviderError("unavailable") from None
        finally:
            if owns_client:
                await client.aclose()

    @classmethod
    def _validate_public_read_request(
        cls,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None,
        json: dict[str, Any] | None,
        headers: dict[str, str] | None,
    ) -> None:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
            or parsed.query
            or parsed.fragment
            or "//" in parsed.path
            or ".." in parsed.path.split("/")
        ):
            raise ProviderError("unsupported")
        origin = f"{parsed.scheme}://{parsed.hostname}" if parsed.hostname else ""
        normalized_method = method.upper()
        header_names = {name.lower() for name in (headers or {})}
        if header_names & {"authorization", "cookie", "proxy-authorization"}:
            raise ProviderError("unsupported")
        if origin == cls.API_ORIGIN:
            if (
                parsed.path == "/calendar"
                and normalized_method == "GET"
                and not params
                and json is None
            ):
                return
            allowed = parsed.path.startswith("/v0/") and normalized_method in {"GET", "POST"}
            if not allowed:
                raise ProviderError("unsupported")
            if normalized_method == "POST" and (
                parsed.path
                not in {
                    "/v0/search/subjects",
                    "/v0/search/characters",
                    "/v0/search/persons",
                }
                or json is None
                or params is not None
                and set(params) - {"limit", "offset"}
            ):
                raise ProviderError("unsupported")
            if normalized_method == "GET" and json is not None:
                raise ProviderError("unsupported")
            return
        if (
            origin == cls.OAUTH_ORIGIN
            and normalized_method == "GET"
            and (
                re.fullmatch(r"/subject/[1-9][0-9]*/(?:comments|reviews)", parsed.path)
                and (params is None or set(params) <= {"page", "interest_type"})
                and (
                    params is None
                    or (
                        isinstance(params.get("page"), int)
                        and not isinstance(params.get("page"), bool)
                        and params["page"] > 0
                    )
                )
                and (
                    params is None
                    or params.get("interest_type", "all")
                    in {"all", "wishes", "collections", "doings", "on_hold", "dropped"}
                )
                and json is None
            )
        ):
            return
        raise ProviderError("unsupported")

    @classmethod
    def _validate_operation(
        cls,
        method: str,
        url: str,
        *,
        params: dict[str, Any] | None,
        json: dict[str, Any] | None,
        data: dict[str, str] | None,
    ) -> None:
        parsed = urlsplit(url)
        if (
            parsed.scheme != "https"
            or parsed.username is not None
            or parsed.password is not None
            or parsed.port is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ProviderError("unsupported")
        origin = f"{parsed.scheme}://{parsed.hostname}" if parsed.hostname else ""
        route = (method.upper(), origin, parsed.path)
        api = cls.API_ORIGIN
        oauth = cls.OAUTH_ORIGIN
        collection_match = re.fullmatch(
            r"/v0/users/([A-Za-z0-9_.%~-]{1,128})/collections", parsed.path
        )
        allowed = {
            ("GET", api, "/v0/me"),
            ("POST", api, "/v0/search/subjects"),
            ("POST", oauth, "/oauth/access_token"),
        }
        if route not in allowed:
            if (
                method.upper() == "GET"
                and origin == api
                and re.fullmatch(r"/v0/subjects/[1-9][0-9]*", parsed.path)
            ):
                if params is not None and set(params) - {"lang"}:
                    raise ProviderError("unsupported")
                if json is not None or data is not None:
                    raise ProviderError("unsupported")
                return
            if method.upper() == "GET" and origin == api and collection_match is not None:
                if collection_match.group(1) == "-":
                    raise ProviderError("unsupported")
                if params is not None and set(params) - {"limit", "offset"}:
                    raise ProviderError("unsupported")
                if json is not None or data is not None:
                    raise ProviderError("unsupported")
                return
            raise ProviderError("unsupported")
        if route == ("GET", api, "/v0/me"):
            if params is not None or json is not None or data is not None:
                raise ProviderError("unsupported")
        elif route == ("POST", api, "/v0/search/subjects"):
            if json is None or data is not None or params is not None:
                raise ProviderError("unsupported")
        elif route == ("POST", oauth, "/oauth/access_token"):
            required = {"grant_type", "client_id", "client_secret", "code", "redirect_uri"}
            if (
                data is None
                or not required.issubset(data)
                or data.get("grant_type") != "authorization_code"
                or json is not None
                or params is not None
            ):
                raise ProviderError("unsupported")


@dataclass(frozen=True, slots=True)
class BoundedHttpResponse:
    status_code: int
    content_length: int | None
    body: bytes | None
