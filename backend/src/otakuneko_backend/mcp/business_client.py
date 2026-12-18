"""HTTP client used by the Media MCP sidecar to reach the business backend.

The sidecar is a protocol adapter: it must not own provider, dataset or database
runtime state. Every tool call therefore travels to the trusted internal business
API carrying two credentials:

* the caller's own bearer token, so the backend resolves the delegated principal
  itself (the sidecar cannot invent ``owner_id``/``tenant_id``), and
* a short-lived service identity token proving the request comes from the Media
  MCP adapter.

Business errors are translated to :class:`MediaReadError` so the MCP layer can
project them with the stable error codes it already exposes.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import httpx

from otakuneko_backend.internal_api import (
    MAX_REQUEST_BODY_BYTES,
    SERVICE_IDENTITY_HEADER,
    internal_api_audience,
    internal_api_base_url,
)
from otakuneko_backend.mcp.catalog import MediaReadError
from otakuneko_backend.mcp.internal_identity import mint_internal_token
from otakuneko_services.contracts import ServiceError

if TYPE_CHECKING:
    from collections.abc import Sequence

MEDIA_MCP_SERVICE_ID = "otakuneko-media-mcp"
BANGUMI_MCP_SERVICE_ID = "otakuneko-bangumi-mcp"
TMDB_MCP_SERVICE_ID = "otakuneko-tmdb-mcp"
INTERNAL_READ_SCOPE = "internal.business.read"
DEFAULT_CONNECT_TIMEOUT_SECONDS = 2.0
DEFAULT_READ_TIMEOUT_SECONDS = 15.0
DEFAULT_SERVICE_TOKEN_TTL_SECONDS = 60
# The TMDB MCP sidecar waits 8s on the delegated read while the Harness declares a
# 10s capability budget. The value is duplicated here because the standalone
# business wheel must not import Harness packages; keep it in sync with the TMDB
# read capabilities in ``harness_adapters``.
TMDB_READ_TIMEOUT_SECONDS = 8.0
# The Harness declares a 120s capability budget for the library-sync tools, so the
# sidecar waits at least that long on the delegated business call. The value is
# duplicated here because the standalone business wheel must not import Harness
# packages; keep it in sync with ``LIBRARY_SYNC_*`` in ``harness_adapters``.
LIBRARY_SYNC_READ_TIMEOUT_SECONDS = 120.0
# The Harness declares a 60s capability budget for ``library_collect``; the sidecar
# waits at least that long because the collect may materialize the media through a
# provider lookup before adding the Library item.
LIBRARY_COLLECT_READ_TIMEOUT_SECONDS = 60.0


def _service_token(
    *,
    secret: str,
    audience: str,
    service_id: str = MEDIA_MCP_SERVICE_ID,
) -> str:
    return mint_internal_token(
        secret=secret,
        audience=audience,
        principal_id=service_id,
        principal_kind="internal_user",
        tenant_id="otakuneko",
        authorization_subject_ref=service_id,
        delegation_ref=None,
        run_id="media-mcp",
        scopes=(INTERNAL_READ_SCOPE,),
        ttl_seconds=DEFAULT_SERVICE_TOKEN_TTL_SECONDS,
    )


class BusinessApiClient:
    """Small pooled client for ``/internal/v1`` with stable error projection."""

    def __init__(
        self,
        *,
        base_url: str,
        service_secret: str,
        audience: str | None = None,
        service_id: str = MEDIA_MCP_SERVICE_ID,
        client: httpx.AsyncClient | None = None,
        connect_timeout_seconds: float = DEFAULT_CONNECT_TIMEOUT_SECONDS,
        read_timeout_seconds: float = DEFAULT_READ_TIMEOUT_SECONDS,
    ) -> None:
        if not base_url:
            raise ValueError("business API base URL is required")
        if len(service_secret) < 32:
            raise ValueError("service secret must be at least 32 bytes")
        self._base_url = base_url.rstrip("/")
        self._service_secret = service_secret
        self._audience = audience or self._base_url
        self._service_id = service_id
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=httpx.Timeout(
                connect=connect_timeout_seconds,
                read=read_timeout_seconds,
                write=read_timeout_seconds,
                pool=connect_timeout_seconds,
            ),
            limits=httpx.Limits(
                max_connections=32,
                max_keepalive_connections=16,
                keepalive_expiry=30.0,
            ),
            follow_redirects=False,
            trust_env=False,
        )

    @classmethod
    def from_backend_config(
        cls, config: Any, *, client: httpx.AsyncClient | None = None
    ) -> BusinessApiClient:
        secret = config.mcp_internal_secret
        if secret is None:
            raise ValueError(
                "OTAKUNEKO_MCP_INTERNAL_URL and OTAKUNEKO_MCP_INTERNAL_SECRET are "
                "required for the Media MCP to reach the business backend"
            )
        base_url = internal_api_base_url(config)
        return cls(
            base_url=base_url,
            service_secret=secret,
            audience=internal_api_audience(),
            client=client,
        )

    async def aclose(self) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def request(
        self,
        caller_token: Any,
        method: str,
        path: str,
        *,
        body: dict[str, Any] | None = None,
        params: Sequence[tuple[str, str]] | None = None,
        read_timeout_seconds: float | None = None,
    ) -> dict[str, Any]:
        headers = {
            "Authorization": f"Bearer {caller_token.token}",
            SERVICE_IDENTITY_HEADER: _service_token(
                secret=self._service_secret,
                audience=self._audience,
                service_id=self._service_id,
            ),
        }
        if body is not None and len(json.dumps(body).encode()) > MAX_REQUEST_BODY_BYTES:
            raise MediaReadError("invalid_arguments")
        timeout = self._client.timeout
        if read_timeout_seconds is not None:
            timeout = httpx.Timeout(timeout)
            timeout.read = read_timeout_seconds
        try:
            response = await self._client.request(
                method,
                f"{self._base_url}{path}",
                headers=headers,
                json=body,
                params=list(params) if params else None,
                timeout=timeout,
            )
        except httpx.HTTPError as exc:
            raise MediaReadError("upstream_unavailable") from exc
        return _envelope(response)


def _envelope(response: httpx.Response) -> dict[str, Any]:
    try:
        payload = response.json()
    except ValueError as exc:
        raise MediaReadError("upstream_unavailable") from exc
    if not isinstance(payload, dict):
        raise MediaReadError("upstream_unavailable")
    if response.status_code >= 500:
        # A business failure keeps its stable code even when the backend also
        # marks the response as a server failure; masking every 5xx as
        # "upstream_unavailable" would present rejected arguments as outages.
        error = payload.get("error")
        code = error.get("code") if isinstance(error, dict) else None
        raise MediaReadError(code if isinstance(code, str) else "upstream_unavailable")
    if payload.get("ok") is True:
        data = payload.get("data")
        if not isinstance(data, dict):
            raise MediaReadError("upstream_unavailable")
        return data
    error = payload.get("error")
    code = error.get("code") if isinstance(error, dict) else None
    raise MediaReadError(code if isinstance(code, str) else "upstream_unavailable")


class RemoteMediaReads:
    """:class:`~otakuneko_backend.mcp.catalog.MediaReads` backed by the backend."""

    def __init__(self, client: BusinessApiClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search(
        self,
        token: Any,
        query: str,
        *,
        media_types: list[str] | None = None,
        limit: int = 20,
        cursor: str | None = None,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/catalog/local-search",
            body={
                "query": query,
                "media_types": media_types,
                "limit": limit,
                "cursor": cursor,
            },
        )

    async def get_detail(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._client.request(token, "GET", f"/catalog/media/{media_id}")

    async def get_relations(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._client.request(token, "GET", f"/catalog/media/{media_id}/relations")

    async def get_broadcasts(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._client.request(token, "GET", f"/catalog/media/{media_id}/broadcasts")

    async def list_library(
        self,
        token: Any,
        *,
        status: str | None = None,
        query: str | None = None,
        limit: int = 20,
        after: str | None = None,
    ) -> dict[str, Any]:
        params: list[tuple[str, str]] = [("limit", str(limit))]
        if status is not None:
            params.append(("status", status))
        if query is not None:
            params.append(("query", query))
        if after is not None:
            params.append(("after", after))
        return await self._client.request(token, "GET", "/library/items", params=params)

    async def query_library(
        self,
        token: Any,
        *,
        statuses: list[str] | None = None,
        tags: list[str] | None = None,
        min_rating: int | None = None,
        max_rating: int | None = None,
        media_types: list[str] | None = None,
        created_from: str | None = None,
        created_to: str | None = None,
        updated_from: str | None = None,
        updated_to: str | None = None,
        limit: int = 50,
        after: str | None = None,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/query",
            body={
                "statuses": statuses,
                "tags": tags,
                "min_rating": min_rating,
                "max_rating": max_rating,
                "media_types": media_types,
                "created_from": created_from,
                "created_to": created_to,
                "updated_from": updated_from,
                "updated_to": updated_to,
                "limit": limit,
                "after": after,
            },
        )

    async def library_stats(self, token: Any) -> dict[str, Any]:
        return await self._client.request(token, "GET", "/library/stats")

    async def media_batch(self, token: Any, media_ids: Sequence[str]) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/media-batch",
            body={"media_ids": list(media_ids)},
        )

    async def history(
        self,
        token: Any,
        *,
        media_id: str | None = None,
        after_sequence: int = 0,
        limit: int = 50,
        event_types: list[str] | None = None,
    ) -> dict[str, Any]:
        params: list[tuple[str, str]] = [
            ("after_sequence", str(after_sequence)),
            ("limit", str(limit)),
        ]
        if media_id is not None:
            params.append(("media_id", media_id))
        if event_types:
            params.append(("event_types", ",".join(event_types)))
        return await self._client.request(token, "GET", "/library/history", params=params)

    async def progress(self, token: Any, media_id: str) -> dict[str, Any]:
        return await self._client.request(token, "GET", f"/progress/{media_id}")

    async def providers_payload(self, token: Any | None = None) -> dict[str, Any]:
        if token is None:
            raise MediaReadError("authentication_required")
        return await self._client.request(token, "GET", "/media/providers")


class RemoteLibrarySync:
    """Library sync adapter backed by the shared Collection Sync Business Service."""

    def __init__(self, client: BusinessApiClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def create_plan(self, token: Any, *, request_key: str) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/sync/plan",
            body={"request_key": request_key, "provider": "bangumi"},
            read_timeout_seconds=LIBRARY_SYNC_READ_TIMEOUT_SECONDS,
        )

    async def apply_plan(
        self,
        token: Any,
        *,
        preview_id: str,
        plan_digest: str,
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/sync/apply",
            body={
                "preview_id": preview_id,
                "plan_digest": plan_digest,
                "request_key": request_key,
            },
            read_timeout_seconds=LIBRARY_SYNC_READ_TIMEOUT_SECONDS,
        )


class RemoteLibraryWrites:
    """Controlled local-write adapter backed by the internal business API."""

    def __init__(self, client: BusinessApiClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def add(
        self,
        token: Any,
        *,
        media_id: str,
        status: str,
        rating: int | None,
        notes: str | None,
        tags: list[str] | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/items",
            body={
                "media_id": media_id,
                "status": status,
                "rating": rating,
                "notes": notes,
                "tags": tags,
                "request_key": request_key,
            },
        )

    async def update(
        self,
        token: Any,
        *,
        media_id: str,
        status: str | None,
        rating: int | None,
        notes: str | None,
        tags: list[str] | None,
        custom_title: str | None,
        pinned: bool | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/update",
            body={
                "media_id": media_id,
                "status": status,
                "rating": rating,
                "notes": notes,
                "tags": tags,
                "custom_title": custom_title,
                "pinned": pinned,
                "request_key": request_key,
            },
        )

    async def remove(self, token: Any, *, media_id: str, request_key: str) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/remove",
            body={"media_id": media_id, "request_key": request_key},
        )

    async def collect(
        self,
        token: Any,
        *,
        provider: str,
        entity_type: str,
        external_id: str,
        status: str,
        rating: int | None,
        notes: str | None,
        tags: list[str] | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/library/collect",
            body={
                "provider": provider,
                "entity_type": entity_type,
                "external_id": external_id,
                "status": status,
                "rating": rating,
                "notes": notes,
                "tags": tags,
                "request_key": request_key,
            },
            read_timeout_seconds=LIBRARY_COLLECT_READ_TIMEOUT_SECONDS,
        )

    async def record_progress(
        self,
        token: Any,
        *,
        media_id: str,
        watched_count: int,
        unit_kind: str,
        total_units: int | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/progress/record",
            body={
                "media_id": media_id,
                "watched_count": watched_count,
                "unit_kind": unit_kind,
                "total_units": total_units,
                "request_key": request_key,
            },
        )

    async def set_unit_states(
        self,
        token: Any,
        *,
        media_id: str,
        unit_kind: str,
        units: list[dict[str, Any]],
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/progress/units",
            body={
                "media_id": media_id,
                "unit_kind": unit_kind,
                "units": units,
                "request_key": request_key,
            },
        )

    async def delete_progress(
        self, token: Any, *, media_id: str, unit_kind: str, request_key: str
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/progress/delete",
            body={"media_id": media_id, "unit_kind": unit_kind, "request_key": request_key},
        )


class RemoteCalendarWrites:
    """Controlled Media Plan and Calendar write adapter backed by the internal API."""

    def __init__(self, client: BusinessApiClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def create_plan(
        self,
        token: Any,
        *,
        media_id: str,
        plan_kind: str,
        payload: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/plans",
            body={
                "media_id": media_id,
                "plan_kind": plan_kind,
                "payload": payload,
                "request_key": request_key,
            },
        )

    async def update_plan(
        self,
        token: Any,
        *,
        plan_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/plans/update",
            body={"plan_id": plan_id, **patch, "request_key": request_key},
        )

    async def delete_plan(self, token: Any, *, plan_id: str, request_key: str) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/plans/delete",
            body={"plan_id": plan_id, "request_key": request_key},
        )

    async def create_event(
        self,
        token: Any,
        *,
        title: str,
        starts_at: str,
        timezone: str,
        media_id: str | None,
        media_plan_id: str | None,
        ends_at: str | None,
        recurrence_rule: str | None,
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/calendar/events",
            body={
                "title": title,
                "starts_at": starts_at,
                "timezone": timezone,
                "media_id": media_id,
                "media_plan_id": media_plan_id,
                "ends_at": ends_at,
                "recurrence_rule": recurrence_rule,
                "request_key": request_key,
            },
        )

    async def update_event(
        self,
        token: Any,
        *,
        entry_id: str,
        patch: dict[str, Any],
        request_key: str,
    ) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/calendar/update",
            body={"entry_id": entry_id, **patch, "request_key": request_key},
        )

    async def cancel_event(self, token: Any, *, entry_id: str, request_key: str) -> dict[str, Any]:
        return await self._client.request(
            token,
            "POST",
            "/calendar/cancel",
            body={"entry_id": entry_id, "request_key": request_key},
        )


class RemoteBangumiReads:
    """Bangumi MCP adapter backed by the shared Bangumi Business Service."""

    def __init__(self, client: BusinessApiClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def api_call(self, token: Any, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        return await self._request(
            token,
            "/bangumi/api",
            {"endpoint": endpoint, "params": params},
        )

    async def reviews(self, token: Any, arguments: dict[str, Any]) -> dict[str, Any]:
        return await self._request(token, "/bangumi/community", arguments)

    async def _request(self, token: Any, path: str, body: dict[str, Any]) -> dict[str, Any]:
        try:
            return await self._client.request(token, "POST", path, body=body)
        except MediaReadError as exc:
            raise ServiceError(exc.code) from None


class RemoteTmdbReads:
    """TMDB MCP adapter backed by the shared read-only TMDB Business Service.

    The sidecar never reads TMDB directly and never owns credentials: every call
    travels to ``/internal/v1/tmdb`` with the caller token plus the sidecar service
    identity, exactly like the Media and Bangumi read adapters.
    """

    def __init__(self, client: BusinessApiClient) -> None:
        self._client = client

    async def aclose(self) -> None:
        await self._client.aclose()

    async def search(
        self,
        token: Any,
        *,
        query: str,
        media_type: str,
        page: int,
        language: str | None,
    ) -> dict[str, Any]:
        return await self._get(
            token,
            "/tmdb/search",
            [
                ("query", query),
                ("media_type", media_type),
                ("page", str(page)),
                *self._language_params(language),
            ],
        )

    async def discover(
        self,
        token: Any,
        *,
        media_type: str,
        country: str | None,
        category: str | None,
        page: int,
        language: str | None,
    ) -> dict[str, Any]:
        params: list[tuple[str, str]] = [
            ("media_type", media_type),
            ("page", str(page)),
        ]
        if country is not None:
            params.append(("country", country))
        if category is not None:
            params.append(("category", category))
        params.extend(self._language_params(language))
        return await self._get(token, "/tmdb/discover", params)

    async def work(
        self,
        token: Any,
        *,
        media_type: str,
        external_id: str,
        language: str | None,
    ) -> dict[str, Any]:
        return await self._get(
            token,
            f"/tmdb/works/{media_type}/{external_id}",
            self._language_params(language),
        )

    async def season(
        self,
        token: Any,
        *,
        external_id: str,
        season_number: int,
        language: str | None,
    ) -> dict[str, Any]:
        return await self._get(
            token,
            f"/tmdb/tv/{external_id}/seasons/{season_number}",
            self._language_params(language),
        )

    async def episode(
        self,
        token: Any,
        *,
        external_id: str,
        season_number: int,
        episode_number: int,
        language: str | None,
    ) -> dict[str, Any]:
        return await self._get(
            token,
            (f"/tmdb/tv/{external_id}/seasons/{season_number}/episodes/{episode_number}"),
            self._language_params(language),
        )

    @staticmethod
    def _language_params(language: str | None) -> list[tuple[str, str]]:
        return [] if language is None else [("language", language)]

    async def _get(
        self,
        token: Any,
        path: str,
        params: Sequence[tuple[str, str]],
    ) -> dict[str, Any]:
        try:
            return await self._client.request(
                token,
                "GET",
                path,
                params=params,
                read_timeout_seconds=TMDB_READ_TIMEOUT_SECONDS,
            )
        except MediaReadError as exc:
            raise ServiceError(exc.code) from None
