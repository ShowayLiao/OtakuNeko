from __future__ import annotations

from typing import Any

from otakuneko_infrastructure.providers.http import JsonHttpClient
from otakuneko_services.provider_contracts import (
    ProviderDetailRequest,
    ProviderEntity,
    ProviderEntityRef,
    ProviderError,
    ProviderField,
    ProviderSearchItem,
    ProviderSearchPage,
    ProviderSearchRequest,
    ProviderTitle,
)


class OpenLibraryLookup:
    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        http_client: object | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.user_agent = user_agent
        if isinstance(http_client, JsonHttpClient):
            self.http = http_client
        elif http_client is not None:
            self.http = JsonHttpClient(http_client)  # type: ignore[arg-type]
        else:
            self.http = JsonHttpClient()

    async def search(self, request: ProviderSearchRequest) -> ProviderSearchPage:
        data = await self.http.request_json(
            "GET",
            f"{self.base_url}/search.json",
            params={
                "q": request.query,
                "limit": request.limit,
                "fields": "key,title,author_name,first_publish_year,language",
            },
            headers={"User-Agent": self.user_agent, "Accept": "application/json"},
        )
        if not isinstance(data, dict) or not isinstance(data.get("docs"), list):
            raise ProviderError("invalid_response")
        items = []
        for raw in data["docs"][: request.limit]:
            if not isinstance(raw, dict):
                continue
            key = _text(raw.get("key"))
            title = _text(raw.get("title"))
            if key is None or title is None:
                continue
            external_id = key.strip("/").removeprefix("works/")
            items.append(
                ProviderSearchItem(
                    ref=ProviderEntityRef("openlibrary", "work", external_id),
                    media_type="book",
                    entity_kind="work",
                    titles=(ProviderTitle(title, None, "primary", True),),
                    release_year=_int(raw.get("first_publish_year")),
                )
            )
        return ProviderSearchPage(tuple(items))

    async def get_entity(self, request: ProviderDetailRequest) -> ProviderEntity:
        entity_type = request.ref.entity_type
        if entity_type not in {"work", "edition"}:
            raise ProviderError("unsupported")
        path = "works" if entity_type == "work" else "books"
        data = await self.http.request_json(
            "GET",
            f"{self.base_url}/{path}/{request.ref.external_id}.json",
            headers={"User-Agent": self.user_agent, "Accept": "application/json"},
        )
        if not isinstance(data, dict):
            raise ProviderError("invalid_response")
        title = _text(data.get("title"))
        if title is None:
            raise ProviderError("invalid_response")
        fields: dict[str, ProviderField] = {}
        authors = data.get("authors") or data.get("by_statement")
        if isinstance(authors, list):
            names = [
                str(item["name"]) for item in authors if isinstance(item, dict) and item.get("name")
            ]
            if names:
                fields["authors"] = ProviderField(names, "string_list")
        if entity_type == "edition":
            pages = _int(data.get("number_of_pages"))
            if pages is not None:
                fields["page_count"] = ProviderField(pages, "integer")
            date = _text(data.get("publish_date"))
            if date:
                fields["publication_date"] = ProviderField(date, "date")
        return ProviderEntity(
            ref=ProviderEntityRef("openlibrary", entity_type, request.ref.external_id),
            media_type="book",
            entity_kind=entity_type,
            titles=(ProviderTitle(title, None, "primary", True),),
            fields=fields,
        )


def _text(value: Any) -> str | None:
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None
