from __future__ import annotations

import json
import re
from collections.abc import Callable
from typing import Any

from otakuneko_infrastructure.providers.bangumi.images import poster_image
from otakuneko_infrastructure.providers.http import (
    BangumiReadonlyHttpClient,
    BoundedHttpResponse,
)
from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderField,
    ProviderRating,
    ProviderSearchItem,
    ProviderSearchPage,
    ProviderSearchRequest,
    ProviderTitle,
)

_TYPE_TO_MEDIA: dict[int, str] = {
    1: "book",
    2: "anime",
    3: "music",
    4: "game",
    6: "tv",
}
_MEDIA_TO_TYPE: dict[str, int] = {
    "book": 1,
    "anime": 2,
    "music": 3,
    "game": 4,
    "tv": 6,
    "manga": 1,
}


class BangumiLookup:
    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        http_client: object | None = None,
        language: str | None = None,
        source_gate: Callable[[], bool] | None = None,
    ) -> None:
        self.base_url = BangumiReadonlyHttpClient.validate_api_base_url(base_url)
        self.user_agent = user_agent
        self.language = language
        self._source_gate = source_gate
        if isinstance(http_client, BangumiReadonlyHttpClient):
            self.http = http_client
        elif http_client is not None:
            self.http = BangumiReadonlyHttpClient(http_client)  # type: ignore[arg-type]
        else:
            self.http = BangumiReadonlyHttpClient()

    def _headers(self) -> dict[str, str]:
        return {"User-Agent": self.user_agent, "Accept": "application/json"}

    async def connection_probe(self) -> str | None:
        """Lightweight read-only connectivity probe for the fixed public API.

        Uses the existing allowlisted GET /calendar endpoint instead of a real
        empty-keyword, all-types subject search. Only status and response shape
        are inspected; the payload is never returned to callers or logs.
        """
        self._ensure_source_enabled()
        response = await self.http.request_bounded(
            "GET",
            f"{self.base_url}/calendar",
            params=None,
            json=None,
            headers=self._headers(),
            max_bytes=128 * 1024,
            source_id="bangumi.public",
            operation="connection_probe",
        )
        status = response.status_code
        if status == 407:
            raise ProviderError("proxy_error")
        if status == 429:
            raise ProviderError("rate_limited")
        if status in (401, 403):
            raise ProviderError("unauthorized")
        if status == 404:
            raise ProviderError("not_found")
        if status >= 500:
            raise ProviderError("unavailable")
        if status != 200 or response.body is None:
            raise ProviderError("invalid_response")
        try:
            data = json.loads(response.body.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            raise ProviderError("invalid_response") from None
        if not isinstance(data, list) or not all(isinstance(item, dict) for item in data):
            raise ProviderError("invalid_response")
        return self.base_url

    async def search(self, request: ProviderSearchRequest) -> ProviderSearchPage:
        self._ensure_source_enabled()
        types = sorted(
            {
                _MEDIA_TO_TYPE[media_type]
                for media_type in request.media_types
                if media_type in _MEDIA_TO_TYPE
            }
        )
        if not types:
            types = sorted(set(_MEDIA_TO_TYPE.values()))
        payload = {
            "keyword": request.query,
            "filter": {"type": types},
        }
        data = await self.http.request_json(
            "POST",
            f"{self.base_url}/v0/search/subjects",
            json=payload,
            headers=self._headers(),
            source_id="bangumi.public",
            operation="search_subjects",
        )
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ProviderError("invalid_response")
        items = []
        for raw in data["data"][: request.limit]:
            if not isinstance(raw, dict):
                continue
            item = _search_item(raw, self.base_url, request.language or self.language)
            if item is not None:
                items.append(item)
        fetched_at = str(data.get("fetched_at") or "")
        return ProviderSearchPage(
            tuple(items),
            next_cursor=None,
            partial=False,
            fetched_at=fetched_at,
        )

    async def get_entity(self, request: ProviderDetailRequest) -> ProviderEntity:
        self._ensure_source_enabled()
        if request.ref.entity_type != "subject":
            raise ProviderError("unsupported")
        data = await self.http.request_json(
            "GET",
            f"{self.base_url}/v0/subjects/{request.ref.external_id}",
            headers=self._headers(),
            params={"lang": request.language or self.language}
            if request.language or self.language
            else None,
            source_id="bangumi.public",
            operation="get_subject",
        )
        if not isinstance(data, dict):
            raise ProviderError("invalid_response")
        entity = _entity(data, self.base_url)
        if entity is None:
            raise ProviderError("invalid_response")
        return entity

    def _ensure_source_enabled(self) -> None:
        if self._source_gate is not None and not self._source_gate():
            raise ProviderError("source_disabled")

    async def request_readonly_endpoint(
        self,
        method: str,
        path: str,
        *,
        params: dict[str, Any] | None,
        json: dict[str, Any] | None,
        headers: dict[str, str],
        max_bytes: int,
    ) -> BoundedHttpResponse:
        """Execute a previously validated entry from the Bangumi REST allowlist."""

        self._ensure_source_enabled()
        if not path.startswith("/"):
            raise ProviderError("unsupported")
        return await self.http.request_bounded(
            method,
            f"{self.base_url}{path}",
            params=params,
            json=json,
            headers=headers,
            max_bytes=max_bytes,
            source_id="bangumi.public",
            operation="readonly_endpoint",
        )

    async def request_community_page(
        self,
        subject_id: int,
        section: str,
        page: int,
        *,
        interest_type: str = "all",
        headers: dict[str, str],
        max_bytes: int,
    ) -> BoundedHttpResponse:
        """Read one fixed-origin public comments/reviews page without account data."""

        self._ensure_source_enabled()
        if (
            isinstance(subject_id, bool)
            or not isinstance(subject_id, int)
            or subject_id < 1
            or section not in {"comments", "reviews"}
            or isinstance(page, bool)
            or not isinstance(page, int)
            or page < 1
            or interest_type not in {"all", "wishes", "collections", "doings", "on_hold", "dropped"}
        ):
            raise ProviderError("unsupported")
        params: dict[str, Any] = {"page": page}
        if section == "comments" and interest_type != "all":
            params["interest_type"] = interest_type
        return await self.http.request_bounded(
            "GET",
            f"https://bgm.tv/subject/{subject_id}/{section}",
            params=params,
            headers=headers,
            max_bytes=max_bytes,
            source_id="bangumi.public",
            operation="community_page",
        )


def _search_item(
    raw: dict[str, Any], base_url: str, language: str | None
) -> ProviderSearchItem | None:
    external_id = _text(raw.get("id"))
    title = _text(raw.get("name"))
    if external_id is None or title is None:
        return None
    media_type = _media_type(raw)
    titles = [ProviderTitle(title, language, "primary", True)]
    name_cn = _text(raw.get("name_cn"))
    if name_cn and name_cn != title:
        titles.append(ProviderTitle(name_cn, "zh", "translated", False))
    poster = poster_image(raw.get("images")) or poster_image(raw.get("image"))
    return ProviderSearchItem(
        ref=ProviderEntityRef(
            "bangumi", "subject", external_id, f"https://bgm.tv/subject/{external_id}"
        ),
        media_type=media_type,
        entity_kind="work",
        titles=tuple(titles),
        language=language,
        release_year=_release_year(_text(raw.get("date"))),
        score=_float(raw.get("score")),
        cover_url=poster.url if poster is not None else None,
    )


def _entity(raw: dict[str, Any], base_url: str) -> ProviderEntity | None:
    external_id = _text(raw.get("id"))
    title = _text(raw.get("name"))
    if external_id is None or title is None:
        return None
    media_type = _media_type(raw)
    titles = [ProviderTitle(title, None, "primary", True)]
    name_cn = _text(raw.get("name_cn"))
    if name_cn and name_cn != title:
        titles.append(ProviderTitle(name_cn, "zh", "translated", False))
    fields: dict[str, ProviderField] = {}
    for name, value_type in (
        ("summary", "string"),
        ("date", "date"),
        ("platform", "string"),
        ("eps", "integer"),
        ("volumes", "integer"),
        ("rank", "integer"),
    ):
        value = raw.get(name)
        if value is None or value == "":
            continue
        if value_type == "integer":
            parsed = _int(value)
            if parsed is None:
                continue
            fields[name] = ProviderField(parsed, "integer")
        else:
            fields[name] = ProviderField(str(value), value_type)  # type: ignore[arg-type]
    tags = raw.get("tags")
    if isinstance(tags, list):
        names = [str(tag["name"]) for tag in tags if isinstance(tag, dict) and tag.get("name")]
        if names:
            fields["tags"] = ProviderField(names, "string_list")
    ratings = []
    rating = raw.get("rating")
    if isinstance(rating, dict):
        score = _float(rating.get("score"))
        if score is not None:
            ratings.append(
                ProviderRating(
                    score,
                    scale_min=0.0,
                    scale_max=10.0,
                    vote_count=_int(rating.get("total")),
                )
            )
    images = []
    poster = poster_image(raw.get("images"))
    if poster is not None:
        images.append(poster)
    return ProviderEntity(
        ref=ProviderEntityRef(
            "bangumi", "subject", external_id, f"https://bgm.tv/subject/{external_id}"
        ),
        media_type=media_type,
        entity_kind="work",
        titles=tuple(titles),
        fields=fields,
        ratings=tuple(ratings),
        images=tuple(images),
    )


def _media_type(raw: dict[str, Any]) -> str:
    value = _int(raw.get("type"))
    if value is None:
        return "other"
    return _TYPE_TO_MEDIA.get(value, "other")


def _release_year(value: str | None) -> int | None:
    if not value:
        return None
    match = re.match(r"^(\d{4})", value)
    return int(match.group(1)) if match else None


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str):
        try:
            return int(value)
        except ValueError:
            return None
    return None


def _float(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None
