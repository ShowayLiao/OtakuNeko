from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, cast
from urllib.parse import quote

from otakuneko_infrastructure.providers.http import BangumiReadonlyHttpClient
from otakuneko_services.account_sync import (
    AccountConnectorPort,
    CollectionPageRequest,
    ConnectorDescriptor,
    RemoteCollectionEntry,
    RemoteCollectionPage,
)
from otakuneko_services.provider_contracts import ProviderEntityRef, ProviderError

_BGM_TO_STATUS = {
    1: "planned",
    2: "completed",
    3: "in_progress",
    4: "on_hold",
    5: "dropped",
}

_BGM_TO_MEDIA_TYPE = {
    1: "book",
    2: "anime",
    3: "music",
    4: "game",
    6: "tv",
}

_READABLE_FIELDS = frozenset(
    {
        "status",
        "rating",
        "notes",
        "episode_progress",
        "volume_progress",
        "updated_at",
        "tags",
        "collection_created_at",
        "private",
        "subject_type",
    }
)


def _collection_text(value: Any, *, max_length: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not 1 <= len(text) <= max_length:
        return None
    return text


def _subject_media_type(subject_type: Any) -> str | None:
    if not isinstance(subject_type, int) or isinstance(subject_type, bool):
        return None
    return _BGM_TO_MEDIA_TYPE.get(subject_type)


def _tag_names(value: Any) -> list[str] | None:
    if not isinstance(value, list):
        return None
    names: list[str] = []
    for tag in value:
        if isinstance(tag, str):
            name = tag.strip()
        elif isinstance(tag, dict):
            name = _collection_text(tag.get("name"), max_length=256) or ""
        else:
            continue
        if name:
            names.append(name)
    return names


@dataclass(frozen=True, slots=True)
class BangumiIdentity:
    """Non-credential account profile derived from the official ``/v0/me`` payload."""

    external_account_id: str
    username: str
    display_name: str | None = None
    avatar_url: str | None = None

    def profile(self) -> dict[str, str | None]:
        return {
            "display_name": self.display_name or self.username,
            "username": self.username,
            "avatar_url": self.avatar_url,
            "external_account_id": self.external_account_id,
        }


def _display_text(value: Any, *, max_length: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text if 1 <= len(text) <= max_length else None


def _avatar_url(value: Any) -> str | None:
    if isinstance(value, str):
        return _display_text(value, max_length=2048)
    if isinstance(value, dict):
        for key in ("large", "medium", "small"):
            candidate = _display_text(value.get(key), max_length=2048)
            if candidate is not None:
                return candidate
    return None


class BangumiAccountConnector(AccountConnectorPort):
    """Bangumi account connector using a frontend-held bearer token per request.

    The credential is a transient method argument and is never stored by this class.
    """

    def __init__(
        self,
        *,
        base_url: str,
        user_agent: str,
        http_client: object | None = None,
        source_gate: Callable[[], bool] | None = None,
    ) -> None:
        self.base_url = BangumiReadonlyHttpClient.validate_api_base_url(base_url)
        self.user_agent = user_agent
        if isinstance(http_client, BangumiReadonlyHttpClient):
            self.http = http_client
        else:
            self.http = BangumiReadonlyHttpClient(cast(Any, http_client))
        self._source_gate = source_gate
        self._identity_cache: dict[str, BangumiIdentity] = {}

    def _ensure_source_enabled(self) -> None:
        if self._source_gate is not None and not self._source_gate():
            raise ProviderError("source_disabled")

    def descriptor(self) -> ConnectorDescriptor:
        return ConnectorDescriptor(
            provider="bangumi",
            readable_fields=_READABLE_FIELDS,
            account_scopes=("read:collection",),
        )

    def _headers(self, credential: str) -> dict[str, str]:
        return {
            "User-Agent": self.user_agent,
            "Authorization": f"Bearer {credential}",
            "Accept": "application/json",
        }

    async def verify_credential(self, credential: str) -> str:
        # Verification always contacts the upstream: a cached identity may belong to a
        # token that has just been revoked and must never hide an ``unauthorized``.
        return (await self.read_identity(credential, refresh=True)).external_account_id

    @staticmethod
    def _credential_key(credential: str) -> str:
        return hashlib.sha256(credential.encode("utf-8")).hexdigest()

    async def read_identity(self, credential: str, *, refresh: bool = False) -> BangumiIdentity:
        """Resolve the official profile behind ``credential`` (``/v0/me``, cached)."""
        self._ensure_source_enabled()
        if not credential:
            raise ProviderError("unauthorized")
        cache_key = self._credential_key(credential)
        cached = self._identity_cache.get(cache_key)
        if cached is not None and not refresh:
            return cached
        data = await self.http.request_json(
            "GET",
            f"{self.base_url}/v0/me",
            headers=self._headers(credential),
            source_id="bangumi.account",
            operation="read_identity",
        )
        if not isinstance(data, dict):
            raise ProviderError("invalid_response")
        raw_account_id = data.get("id")
        if type(raw_account_id) is int or (
            isinstance(raw_account_id, str)
            and raw_account_id.isascii()
            and raw_account_id.isdigit()
        ):
            numeric_id = int(raw_account_id)
        else:
            raise ProviderError("invalid_response")
        if numeric_id <= 0 or str(numeric_id) != str(raw_account_id):
            raise ProviderError("invalid_response")
        username = data.get("username")
        if (
            not isinstance(username, str)
            or not username.strip()
            or len(username) > 128
            or username in {".", "..", "-"}
            or "/" in username
            or "\\" in username
            or any(ord(char) < 32 or char.isspace() for char in username)
        ):
            raise ProviderError("invalid_response")
        identity = BangumiIdentity(
            external_account_id=str(numeric_id),
            username=username,
            display_name=_display_text(data.get("nickname"), max_length=128),
            avatar_url=_avatar_url(data.get("avatar")),
        )
        self._identity_cache[cache_key] = identity
        return identity

    async def _read_current_identity(self, credential: str) -> tuple[str, str]:
        identity = await self.read_identity(credential)
        return identity.external_account_id, identity.username

    async def read_collection_page(self, request: CollectionPageRequest) -> RemoteCollectionPage:
        if not request.external_account_id:
            raise ProviderError("unauthorized")
        if request.verified_account_id is not None:
            if request.verified_account_id != str(request.external_account_id):
                raise ProviderError("unauthorized")
            cached = self._identity_cache.get(self._credential_key(request.credential))
            if cached is None:
                identity = await self.read_identity(request.credential)
            else:
                identity = cached
            current_account_id, username = identity.external_account_id, identity.username
            if current_account_id != request.verified_account_id:
                raise ProviderError("unauthorized")
        else:
            current_account_id, username = await self._read_current_identity(request.credential)
            if current_account_id != str(request.external_account_id):
                raise ProviderError("unauthorized")
        self._ensure_source_enabled()
        params: dict[str, Any] = {"limit": request.limit, "offset": 0}
        if request.cursor:
            if not request.cursor.isdigit():
                raise ProviderError("invalid_response")
            else:
                params["offset"] = int(request.cursor)
        data = await self.http.request_json(
            "GET",
            f"{self.base_url}/v0/users/{quote(username, safe='')}/collections",
            params=params,
            headers=self._headers(request.credential),
            source_id="bangumi.account",
            operation="read_collection_page",
        )
        if not isinstance(data, dict) or not isinstance(data.get("data"), list):
            raise ProviderError("invalid_response")
        raw_entries = data["data"]
        total = data.get("total")
        offset = int(params["offset"])
        if (
            type(total) is not int
            or total < 0
            or offset > total
            or len(raw_entries) > request.limit
            or offset + len(raw_entries) > total
            or (offset < total and not raw_entries)
        ):
            raise ProviderError("invalid_response")
        entries = []
        for raw in raw_entries:
            if not isinstance(raw, dict):
                raise ProviderError("invalid_response")
            subject_id = raw.get("subject_id")
            subject = raw.get("subject")
            if subject_id is None and isinstance(subject, dict):
                subject_id = subject.get("id")
            if subject_id is None:
                raise ProviderError("invalid_response")
            if type(subject_id) is int:
                if subject_id <= 0:
                    raise ProviderError("invalid_response")
                external_id = str(subject_id)
            elif (
                isinstance(subject_id, str)
                and subject_id.isascii()
                and subject_id.isdigit()
                and subject_id[0] != "0"
            ):
                external_id = subject_id
            else:
                raise ProviderError("invalid_response")
            subject_data = subject if isinstance(subject, dict) else {}
            fields: dict[str, Any] = {}
            raw_type = raw.get("type")
            status = (
                _BGM_TO_STATUS.get(raw_type)
                if isinstance(raw_type, int) and not isinstance(raw_type, bool)
                else None
            )
            if status:
                fields["status"] = status
            rate = raw.get("rate")
            if isinstance(rate, int) and 0 <= rate <= 10:
                fields["rating"] = rate
            comment = raw.get("comment")
            if isinstance(comment, str):
                fields["notes"] = comment
            for source, target in (
                ("ep_status", "episode_progress"),
                ("vol_status", "volume_progress"),
            ):
                value = raw.get(source)
                if isinstance(value, int) and value >= 0:
                    fields[target] = value
            updated_at = raw.get("updated_at")
            if updated_at is None:
                updated_at = raw.get("lasttouch")
            updated_text = str(updated_at) if updated_at else None
            if updated_text is None or len(updated_text) > 64:
                updated_text = None
            else:
                fields["updated_at"] = updated_text
            tags = _tag_names(raw.get("tags"))
            if tags:
                fields["tags"] = tags
            collection_created = raw.get("collection_created_at")
            if collection_created is None:
                collection_created = raw.get("created_at")
            if isinstance(collection_created, str):
                created_text = collection_created.strip()
                if 1 <= len(created_text) <= 64:
                    fields["collection_created_at"] = created_text
            private = raw.get("private")
            if private is None:
                private = raw.get("privacy")
            if isinstance(private, bool):
                fields["private"] = private
            subject_type = subject_data.get("type")
            if subject_type is None:
                subject_type = raw.get("subject_type")
            if (
                isinstance(subject_type, int)
                and not isinstance(subject_type, bool)
                and subject_type in {1, 2, 3, 4, 5, 6}
            ):
                fields["subject_type"] = subject_type
            title = _collection_text(subject_data.get("name_cn"), max_length=512)
            if title is None:
                title = _collection_text(subject_data.get("name"), max_length=512)
            entries.append(
                RemoteCollectionEntry(
                    ProviderEntityRef("bangumi", "subject", external_id),
                    fields,
                    updated_text,
                    updated_text,
                    False,
                    title,
                    _subject_media_type(subject_type),
                )
            )
        next_offset = offset + len(raw_entries)
        next_cursor = str(next_offset) if next_offset < total else None
        return RemoteCollectionPage(tuple(entries), next_cursor)
