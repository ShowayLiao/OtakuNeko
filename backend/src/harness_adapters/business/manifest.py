"""OtakuNeko page-extension manifest and its resource-list payload.

The manifest is an OtakuNeko extension carried over MCP resources; it is not an
MCP native capability. It may only choose which generic detail-page sections
render. It can never carry HTML, script, arbitrary component code, permission
or trust claims, so an invalid or hostile manifest degrades to the generic page
without affecting tool discovery. Server identity, origin and trust level come
from the backend registry, never from the manifest itself.
"""

from __future__ import annotations

import json
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

PAGE_MANIFEST_URI = "otakuneko://ui/manifest"
MAX_MANIFEST_BYTES = 16 * 1024
MAX_SECTIONS = 12
MAX_RESOURCE_PAYLOAD_BYTES = 64 * 1024
MAX_RESOURCE_ITEMS = 50
MAX_RESOURCE_DETAILS = 8
MAX_ICON_LENGTH = 256

SectionId = Annotated[str, Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,31}$")]
SectionType = Literal["resource_list", "mcp_tools", "connection_settings"]
ResourceUri = Annotated[str, Field(pattern=r"^otakuneko://[a-z0-9][a-z0-9/_-]{0,127}$")]
ItemId = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$")]
ItemStatus = Annotated[str, Field(pattern=r"^[a-z][a-z0-9_-]{0,31}$")]


class PageManifestError(ValueError):
    """Invalid page manifest; the caller renders the generic detail page."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def valid_icon_src(value: str) -> bool:
    """Icons may only be HTTPS URLs or same-origin absolute paths."""

    if not value or len(value) > MAX_ICON_LENGTH:
        return False
    if any(char in value for char in "<>\"'\\ "):
        return False
    if value.startswith("https://"):
        host, _, path = value.removeprefix("https://").partition("/")
        return bool(host) and "." in host and ".." not in path
    if not value.startswith("/") or value.startswith("//"):
        return False
    return ".." not in value.split("/")


def valid_same_origin_path(value: str) -> bool:
    if not value or len(value) > 256 or not value.startswith("/") or value.startswith("//"):
        return False
    if any(char in value for char in "<>\"'\\ "):
        return False
    return ".." not in value.split("/")


class PageSection(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: SectionId
    title: Annotated[str, Field(min_length=1, max_length=64)]
    type: SectionType
    resource_uri: ResourceUri | None = None

    @model_validator(mode="after")
    def _resource_uri_matches_type(self) -> Self:
        if self.type == "resource_list" and self.resource_uri is None:
            raise ValueError("resource_list sections require resource_uri")
        if self.type != "resource_list" and self.resource_uri is not None:
            raise ValueError("only resource_list sections may declare resource_uri")
        return self


class PageManifest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    icon: str | None = None
    sections: Annotated[list[PageSection], Field(min_length=1, max_length=MAX_SECTIONS)]

    @model_validator(mode="after")
    def _check(self) -> Self:
        ids = [section.id for section in self.sections]
        if len(ids) != len(set(ids)):
            raise ValueError("page section ids must be unique")
        if self.icon is not None and not valid_icon_src(self.icon):
            raise ValueError("invalid page manifest icon")
        return self


class ResourceItemDetail(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    label: Annotated[str, Field(min_length=1, max_length=48)]
    value: Annotated[str, Field(min_length=1, max_length=160)]


class PageResourceItem(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: ItemId
    title: Annotated[str, Field(min_length=1, max_length=120)]
    description: Annotated[str, Field(min_length=1, max_length=240)] | None = None
    status: ItemStatus | None = None
    href: str | None = None
    details: Annotated[list[ResourceItemDetail], Field(max_length=MAX_RESOURCE_DETAILS)] = Field(
        default_factory=list
    )

    @model_validator(mode="after")
    def _check_href(self) -> Self:
        if self.href is not None and not valid_same_origin_path(self.href):
            raise ValueError("resource item href must be a same-origin path")
        return self


class PageResourceList(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1]
    items: Annotated[list[PageResourceItem], Field(max_length=MAX_RESOURCE_ITEMS)]


def _decode(payload: bytes | str, *, limit: int, error: str) -> object:
    raw = payload.encode("utf-8") if isinstance(payload, str) else payload
    if len(raw) > limit:
        raise PageManifestError(error)
    try:
        return json.loads(raw)
    except (TypeError, ValueError):
        raise PageManifestError(error) from None


def parse_page_manifest(payload: bytes | str) -> PageManifest:
    """Validate a manifest resource; any failure means the generic page."""

    data = _decode(payload, limit=MAX_MANIFEST_BYTES, error="manifest_too_large")
    if not isinstance(data, dict):
        raise PageManifestError("manifest_invalid")
    try:
        return PageManifest.model_validate(data)
    except ValidationError:
        raise PageManifestError("manifest_invalid") from None


def parse_resource_list(payload: bytes | str) -> PageResourceList:
    """Validate a ``resource_list`` payload read from a declared resource URI."""

    data = _decode(payload, limit=MAX_RESOURCE_PAYLOAD_BYTES, error="resource_invalid")
    if not isinstance(data, dict):
        raise PageManifestError("resource_invalid")
    try:
        return PageResourceList.model_validate(data)
    except ValidationError:
        raise PageManifestError("resource_invalid") from None


__all__ = [
    "MAX_MANIFEST_BYTES",
    "MAX_RESOURCE_PAYLOAD_BYTES",
    "MAX_SECTIONS",
    "PAGE_MANIFEST_URI",
    "PageManifest",
    "PageManifestError",
    "PageResourceItem",
    "PageResourceList",
    "PageSection",
    "ResourceItemDetail",
    "parse_page_manifest",
    "parse_resource_list",
    "valid_icon_src",
    "valid_same_origin_path",
]
