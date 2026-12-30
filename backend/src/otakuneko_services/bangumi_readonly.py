"""Bangumi read-only endpoint contracts and public community projection."""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import Any

_USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_REVIEWS_ORIGIN = "https://bgm.tv"
_AIR_DATE_PATTERN = re.compile(r"^(?:>=|<=|>|<)?\d{4}-\d{2}-\d{2}$")
_RATING_PATTERN = re.compile(r"^(?:>=|<=|>|<)?\d+(?:\.\d+)?$")
_COUNT_PATTERN = re.compile(r"^(?:>=|<=|>|<)?\d+$")
_PAGE_EDGE_PATTERN = re.compile(r"\(\s*(\d+)\s*/\s*(\d+)\s*\)")
_REVIEW_POSTED_PATTERN = re.compile(r"\d{4}-\d{1,2}-\d{1,2} \d{1,2}:\d{2}")
_REVIEW_SUMMARY_LIMIT = 300
_REVIEW_SECTIONS = ("comments", "reviews")
_INTEREST_TYPES = ("all", "wishes", "collections", "doings", "on_hold", "dropped")
_DEFAULT_REVIEW_SECTION = "comments"
_DEFAULT_REVIEWS_PAGE = 1
_MAX_REVIEWS_PAGE = 10_000
_DEFAULT_REVIEWS_LIMIT = 20
_MAX_REVIEWS_LIMIT = 50
MAX_API_RESPONSE_BYTES = 262_144
MAX_LARGE_LIST_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_REVIEWS_PAGE_BYTES = 512 * 1024
API_OUTPUT_BOUNDS = 262_144
REVIEWS_OUTPUT_BOUNDS = 65_536
_SUBJECT_LIST_ENDPOINTS = frozenset({"search_subjects", "browse_subjects"})
_UNPAGINATED_LIST_ENDPOINTS = frozenset({"get_subject_characters", "get_subject_persons"})
_ACTOR_SHORT_SUMMARY_LIMIT = 120
_VOID_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)


class _InvalidArguments(ValueError):
    """Raised when Bangumi tool arguments fail their declared allowlist."""


# Parameter specifications
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _IntegerParam:
    minimum: int = 1
    maximum: int = 2_147_483_647


@dataclass(frozen=True, slots=True)
class _EnumParam:
    values: tuple[object, ...]


@dataclass(frozen=True, slots=True)
class _StringParam:
    max_length: int = 40
    pattern: re.Pattern[str] | None = None


@dataclass(frozen=True, slots=True)
class _BooleanParam:
    pass


@dataclass(frozen=True, slots=True)
class _NumberParam:
    minimum: float = 0.0
    maximum: float = 10.0


@dataclass(frozen=True, slots=True)
class _ListParam:
    item: _IntegerParam | _EnumParam | _StringParam | _NumberParam
    max_items: int = 10
    exact_items: int | None = None


@dataclass(frozen=True, slots=True)
class _ObjectParam:
    fields: Mapping[str, _Param]
    required: frozenset[str] = frozenset()


_Param = (
    _IntegerParam
    | _EnumParam
    | _StringParam
    | _BooleanParam
    | _NumberParam
    | _ListParam
    | _ObjectParam
)


def _invalid(message: str) -> _InvalidArguments:
    return _InvalidArguments(message)


def _validate_value(param: _Param, value: object) -> object:
    if isinstance(param, _IntegerParam):
        if isinstance(value, bool) or not isinstance(value, int):
            raise _invalid("expected an integer")
        if not param.minimum <= value <= param.maximum:
            raise _invalid("integer out of range")
        return value
    if isinstance(param, _EnumParam):
        for candidate in param.values:
            if type(value) is type(candidate) and value == candidate:
                return value
        raise _invalid("value not in enum")
    if isinstance(param, _StringParam):
        if not isinstance(value, str):
            raise _invalid("expected a string")
        if len(value) > param.max_length:
            raise _invalid("string too long")
        if param.pattern is not None and param.pattern.fullmatch(value) is None:
            raise _invalid("string format is invalid")
        return value
    if isinstance(param, _BooleanParam):
        if not isinstance(value, bool):
            raise _invalid("expected a boolean")
        return value
    if isinstance(param, _NumberParam):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise _invalid("expected a number")
        if not param.minimum <= value <= param.maximum:
            raise _invalid("number out of range")
        return value
    if isinstance(param, _ListParam):
        if not isinstance(value, (list, tuple)):
            raise _invalid("expected an array")
        if param.exact_items is not None:
            if len(value) != param.exact_items:
                raise _invalid("array must have the exact item count")
        elif len(value) > param.max_items:
            raise _invalid("array too long")
        return [_validate_value(param.item, item) for item in value]
    if isinstance(param, _ObjectParam):
        if not isinstance(value, Mapping):
            raise _invalid("expected an object")
        provided = set(value)
        unknown = provided - set(param.fields)
        if unknown:
            raise _invalid("unknown object field")
        if not param.required <= provided:
            raise _invalid("missing required object field")
        return {
            name: _validate_value(param.fields[name], value[name])
            for name in param.fields
            if name in value
        }
    raise _invalid("unsupported parameter")


# ---------------------------------------------------------------------------
# Endpoint allowlist
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _EndpointSpec:
    method: str
    path: str
    path_params: Mapping[str, _Param] = field(default_factory=dict)
    query_params: Mapping[str, _Param] = field(default_factory=dict)
    body_params: Mapping[str, _Param] = field(default_factory=dict)
    required: frozenset[str] = frozenset()
    default_limit: int | None = None


@dataclass(frozen=True, slots=True)
class _ApiRequest:
    method: str
    path: str
    query: dict[str, str]
    body: dict[str, Any] | None
    local_limit: int | None = None
    local_offset: int = 0


_ID = _IntegerParam()
_LIMIT_50 = _IntegerParam(minimum=1, maximum=50)
_LIMIT_200 = _IntegerParam(minimum=1, maximum=200)
_OFFSET = _IntegerParam(minimum=0, maximum=2_147_483_647)
# Listing endpoints that used to return hundreds of rows now page by default.
_DEFAULT_LIST_LIMIT = 25
_USERNAME = _StringParam(max_length=64, pattern=_USERNAME_PATTERN)
_SORT = _EnumParam(("match", "heat", "rank", "score"))
_SUBJECT_TYPE = _EnumParam((1, 2, 3, 4, 6))
_EPISODE_TYPE = _EnumParam((0, 1, 2, 3, 4, 6))
_COLLECTION_TYPE = _EnumParam((1, 2, 3, 4, 5))
_TAG = _StringParam(max_length=40)
_YEAR = _IntegerParam(minimum=1900, maximum=2100)
_MONTH = _IntegerParam(minimum=1, maximum=12)
_STRING_LIST = _ListParam(item=_TAG)

_SEARCH_SUBJECT_FILTER = _ObjectParam(
    fields={
        "type": _ListParam(item=_SUBJECT_TYPE, max_items=10),
        "meta_tags": _ListParam(item=_TAG, max_items=10),
        "tag": _ListParam(item=_TAG, max_items=10),
        "air_date": _ListParam(
            item=_StringParam(max_length=14, pattern=_AIR_DATE_PATTERN), max_items=4
        ),
        "rating": _ListParam(item=_StringParam(max_length=8, pattern=_RATING_PATTERN), max_items=4),
        "rating_count": _ListParam(
            item=_StringParam(max_length=12, pattern=_COUNT_PATTERN), max_items=4
        ),
        "rank": _ListParam(item=_StringParam(max_length=12, pattern=_COUNT_PATTERN), max_items=4),
        "nsfw": _BooleanParam(),
    },
)

_ENDPOINTS: Mapping[str, _EndpointSpec] = {
    "search_subjects": _EndpointSpec(
        method="POST",
        path="/v0/search/subjects",
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        body_params={
            "keyword": _StringParam(max_length=200),
            "sort": _SORT,
            "filter": _SEARCH_SUBJECT_FILTER,
        },
        required=frozenset({"keyword"}),
    ),
    "search_characters": _EndpointSpec(
        method="POST",
        path="/v0/search/characters",
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        body_params={
            "keyword": _StringParam(max_length=200),
            "filter": _ObjectParam(fields={"nsfw": _BooleanParam()}),
        },
        required=frozenset({"keyword"}),
    ),
    "search_persons": _EndpointSpec(
        method="POST",
        path="/v0/search/persons",
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        body_params={
            "keyword": _StringParam(max_length=200),
            "filter": _ObjectParam(fields={"career": _STRING_LIST}),
        },
        required=frozenset({"keyword"}),
    ),
    "get_subject": _EndpointSpec(
        method="GET",
        path="/v0/subjects/{subject_id}",
        path_params={"subject_id": _ID},
        required=frozenset({"subject_id"}),
    ),
    "get_subject_persons": _EndpointSpec(
        method="GET",
        path="/v0/subjects/{subject_id}/persons",
        path_params={"subject_id": _ID},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"subject_id"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_subject_characters": _EndpointSpec(
        method="GET",
        path="/v0/subjects/{subject_id}/characters",
        path_params={"subject_id": _ID},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"subject_id"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_subject_relations": _EndpointSpec(
        method="GET",
        path="/v0/subjects/{subject_id}/subjects",
        path_params={"subject_id": _ID},
        required=frozenset({"subject_id"}),
    ),
    "browse_subjects": _EndpointSpec(
        method="GET",
        path="/v0/subjects",
        query_params={
            "type": _SUBJECT_TYPE,
            "cat": _IntegerParam(minimum=1, maximum=1000),
            "series": _BooleanParam(),
            "platform": _TAG,
            "sort": _SORT,
            "year": _YEAR,
            "month": _MONTH,
            "limit": _LIMIT_50,
            "offset": _OFFSET,
        },
        required=frozenset({"type"}),
    ),
    "list_episodes": _EndpointSpec(
        method="GET",
        path="/v0/episodes",
        query_params={
            "subject_id": _ID,
            "type": _EPISODE_TYPE,
            "limit": _LIMIT_200,
            "offset": _OFFSET,
        },
        required=frozenset({"subject_id"}),
    ),
    "get_episode": _EndpointSpec(
        method="GET",
        path="/v0/episodes/{episode_id}",
        path_params={"episode_id": _ID},
        required=frozenset({"episode_id"}),
    ),
    "get_character": _EndpointSpec(
        method="GET",
        path="/v0/characters/{character_id}",
        path_params={"character_id": _ID},
        required=frozenset({"character_id"}),
    ),
    "get_character_subjects": _EndpointSpec(
        method="GET",
        path="/v0/characters/{character_id}/subjects",
        path_params={"character_id": _ID},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"character_id"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_character_persons": _EndpointSpec(
        method="GET",
        path="/v0/characters/{character_id}/persons",
        path_params={"character_id": _ID},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"character_id"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_person": _EndpointSpec(
        method="GET",
        path="/v0/persons/{person_id}",
        path_params={"person_id": _ID},
        required=frozenset({"person_id"}),
    ),
    "get_person_subjects": _EndpointSpec(
        method="GET",
        path="/v0/persons/{person_id}/subjects",
        path_params={"person_id": _ID},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"person_id"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_person_characters": _EndpointSpec(
        method="GET",
        path="/v0/persons/{person_id}/characters",
        path_params={"person_id": _ID},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"person_id"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_calendar": _EndpointSpec(method="GET", path="/calendar"),
    "get_user": _EndpointSpec(
        method="GET",
        path="/v0/users/{username}",
        path_params={"username": _USERNAME},
        required=frozenset({"username"}),
    ),
    "get_user_collections": _EndpointSpec(
        method="GET",
        path="/v0/users/{username}/collections",
        path_params={"username": _USERNAME},
        query_params={
            "subject_type": _SUBJECT_TYPE,
            "type": _COLLECTION_TYPE,
            "limit": _LIMIT_50,
            "offset": _OFFSET,
        },
        required=frozenset({"username"}),
    ),
    "get_user_collection": _EndpointSpec(
        method="GET",
        path="/v0/users/{username}/collections/{subject_id}",
        path_params={"username": _USERNAME, "subject_id": _ID},
        required=frozenset({"username", "subject_id"}),
    ),
    "get_user_character_collections": _EndpointSpec(
        method="GET",
        path="/v0/users/{username}/collections/-/characters",
        path_params={"username": _USERNAME},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"username"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_user_character_collection": _EndpointSpec(
        method="GET",
        path="/v0/users/{username}/collections/-/characters/{character_id}",
        path_params={"username": _USERNAME, "character_id": _ID},
        required=frozenset({"username", "character_id"}),
    ),
    "get_user_person_collections": _EndpointSpec(
        method="GET",
        path="/v0/users/{username}/collections/-/persons",
        path_params={"username": _USERNAME},
        query_params={"limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"username"}),
        default_limit=_DEFAULT_LIST_LIMIT,
    ),
    "get_user_person_collection": _EndpointSpec(
        method="GET",
        path="/v0/users/{username}/collections/-/persons/{person_id}",
        path_params={"username": _USERNAME, "person_id": _ID},
        required=frozenset({"username", "person_id"}),
    ),
    "list_subject_revisions": _EndpointSpec(
        method="GET",
        path="/v0/revisions/subjects",
        query_params={"subject_id": _ID, "limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"subject_id"}),
    ),
    "get_subject_revision": _EndpointSpec(
        method="GET",
        path="/v0/revisions/subjects/{revision_id}",
        path_params={"revision_id": _ID},
        required=frozenset({"revision_id"}),
    ),
    "list_character_revisions": _EndpointSpec(
        method="GET",
        path="/v0/revisions/characters",
        query_params={"character_id": _ID, "limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"character_id"}),
    ),
    "get_character_revision": _EndpointSpec(
        method="GET",
        path="/v0/revisions/characters/{revision_id}",
        path_params={"revision_id": _ID},
        required=frozenset({"revision_id"}),
    ),
    "list_person_revisions": _EndpointSpec(
        method="GET",
        path="/v0/revisions/persons",
        query_params={"person_id": _ID, "limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"person_id"}),
    ),
    "get_person_revision": _EndpointSpec(
        method="GET",
        path="/v0/revisions/persons/{revision_id}",
        path_params={"revision_id": _ID},
        required=frozenset({"revision_id"}),
    ),
    "list_episode_revisions": _EndpointSpec(
        method="GET",
        path="/v0/revisions/episodes",
        query_params={"episode_id": _ID, "limit": _LIMIT_50, "offset": _OFFSET},
        required=frozenset({"episode_id"}),
    ),
    "get_episode_revision": _EndpointSpec(
        method="GET",
        path="/v0/revisions/episodes/{revision_id}",
        path_params={"revision_id": _ID},
        required=frozenset({"revision_id"}),
    ),
}


def _param_label(name: str, param: _Param) -> str:
    if isinstance(param, _EnumParam):
        allowed = "/".join(str(value) for value in param.values)
        return f"{name} ({allowed})"
    if isinstance(param, _ListParam) and isinstance(param.item, _EnumParam):
        allowed = "/".join(str(value) for value in param.item.values)
        return f"{name} ({allowed} list)"
    return name


def _param_names(spec: _EndpointSpec) -> str:
    params = {**spec.path_params, **spec.query_params, **spec.body_params}
    return ", ".join(_param_label(name, param) for name, param in params.items())


def api_description() -> str:
    endpoint_help = "; ".join(f"{name}({_param_names(spec)})" for name, spec in _ENDPOINTS.items())
    return (
        "Call one read-only endpoint of the public Bangumi API on https://api.bgm.tv. "
        "Provide the endpoint name and its exact params object; numeric params are integers, "
        "never words; unknown endpoints, unknown params, or extra params are rejected. "
        "Collection type values: 1=wishlist, 2=completed, 3=in progress, 4=on hold, "
        "5=dropped. Subject type values: 1=book, 2=anime, 3=music, 4=game, 6=real. "
        "Endpoints: "
        f"{endpoint_help}. Responses larger than 256 KiB fail with result_too_large; "
        "narrow large listings with limit/offset. Person, character and collection list "
        "endpoints return 25 items by default and accept limit (max 50) and offset. "
        "get_subject_characters and get_subject_persons return trimmed, locally paged "
        "records ({total, offset, limit, has_more, data}) without image URLs; "
        "search_subjects and browse_subjects return trimmed subject records "
        "(id/name/name_cn/date/type/eps/rating); use a page size such as limit=20 "
        "instead of fetching subjects one by one, and call get_subject when one subject "
        "needs its full record."
    )


def max_response_bytes_for(endpoint: str) -> int:
    """Allow a larger raw download only for endpoints that are trimmed and paged locally."""

    return (
        MAX_LARGE_LIST_RESPONSE_BYTES
        if endpoint in _UNPAGINATED_LIST_ENDPOINTS
        else MAX_API_RESPONSE_BYTES
    )


def build_api_request(endpoint: object, params: object) -> _ApiRequest:
    if not isinstance(endpoint, str):
        raise _invalid("endpoint must be a string")
    spec = _ENDPOINTS.get(endpoint)
    if spec is None:
        raise _invalid("unknown endpoint")
    if not isinstance(params, Mapping):
        raise _invalid("params must be an object")
    declared: dict[str, _Param] = {}
    for group in (spec.path_params, spec.query_params, spec.body_params):
        declared.update(group)
    unknown = set(params) - set(declared)
    if unknown:
        raise _invalid("unknown parameters")
    if not spec.required <= set(params):
        raise _invalid("missing required parameter")
    values = {name: _validate_value(declared[name], params[name]) for name in params}
    if spec.default_limit is not None and "limit" not in values:
        values["limit"] = spec.default_limit
    path = spec.path.format(**{name: values[name] for name in spec.path_params})
    query = {name: _query_value(values[name]) for name in spec.query_params if name in values}
    body = (
        {name: values[name] for name in spec.body_params if name in values}
        if spec.body_params
        else None
    )
    local_limit: int | None = None
    local_offset = 0
    if endpoint in _UNPAGINATED_LIST_ENDPOINTS:
        raw_limit = values.get("limit")
        raw_offset = values.get("offset")
        if isinstance(raw_limit, int) and not isinstance(raw_limit, bool):
            local_limit = raw_limit
        if isinstance(raw_offset, int) and not isinstance(raw_offset, bool):
            local_offset = raw_offset
    return _ApiRequest(
        method=spec.method,
        path=path,
        query=query,
        body=body,
        local_limit=local_limit,
        local_offset=local_offset,
    )


def _query_value(value: object) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _subject_summary(subject: object) -> object:
    """Trim one list subject to the fields an Agent needs to choose and page."""

    if not isinstance(subject, Mapping):
        return subject
    summary: dict[str, object] = {}
    for key in ("id", "name", "name_cn", "date", "type", "eps", "nsfw"):
        if key in subject:
            summary[key] = subject[key]
    rating = subject.get("rating")
    if isinstance(rating, Mapping):
        summary["rating"] = {
            key: rating[key] for key in ("score", "rank", "total") if key in rating
        }
    return summary


def _actor_summary(actor: object) -> object:
    """Trim one voice actor entry inside a subject character record."""

    if not isinstance(actor, Mapping):
        return actor
    summary: dict[str, object] = {}
    for key in ("id", "name", "type", "career"):
        if key in actor:
            summary[key] = actor[key]
    short_summary = actor.get("short_summary")
    if isinstance(short_summary, str):
        summary["short_summary"] = (
            short_summary
            if len(short_summary) <= _ACTOR_SHORT_SUMMARY_LIMIT
            else f"{short_summary[:_ACTOR_SHORT_SUMMARY_LIMIT]}..."
        )
    return summary


def _subject_character_summary(item: object) -> object:
    """Trim one subject character record to identity, relation and voice actors."""

    if not isinstance(item, Mapping):
        return item
    summary: dict[str, object] = {}
    for key in ("id", "name", "relation", "type"):
        if key in item:
            summary[key] = item[key]
    actors = item.get("actors")
    if isinstance(actors, list):
        summary["actors"] = [_actor_summary(actor) for actor in actors]
    return summary


def _subject_person_summary(item: object) -> object:
    """Trim one subject staff/person record to identity, relation and career."""

    if not isinstance(item, Mapping):
        return item
    summary: dict[str, object] = {}
    for key in ("id", "name", "relation", "type", "career"):
        if key in item:
            summary[key] = item[key]
    return summary


def project_api_data(
    endpoint: str,
    data: object,
    *,
    limit: int | None = None,
    offset: int = 0,
) -> object:
    """Drop bulk detail fields from subject list, character and person list responses.

    Raw subject lists carry images, collection counts, tags, summary and infobox;
    Bangumi v0 character and person endpoints ignore limit/offset and return the
    entire cast/staff array with image URLs. Detail endpoints keep their full
    payload so one-subject lookups stay lossless.
    """

    if endpoint in _UNPAGINATED_LIST_ENDPOINTS and isinstance(data, list):
        effective_limit = limit if limit is not None else _DEFAULT_LIST_LIMIT
        total = len(data)
        safe_offset = max(0, offset)
        page = data[safe_offset : safe_offset + effective_limit]
        projector = (
            _subject_character_summary
            if endpoint == "get_subject_characters"
            else _subject_person_summary
        )
        return {
            "total": total,
            "offset": safe_offset,
            "limit": effective_limit,
            "has_more": safe_offset + len(page) < total,
            "data": [projector(item) for item in page],
        }
    if endpoint not in _SUBJECT_LIST_ENDPOINTS:
        return data
    if isinstance(data, Mapping):
        projected = dict(data)
        items = projected.get("data")
        if isinstance(items, list):
            projected["data"] = [_subject_summary(item) for item in items]
        return projected
    if isinstance(data, list):
        return [_subject_summary(item) for item in data]
    return data


@dataclass(slots=True)
class _HtmlNode:
    tag: str
    attributes: dict[str, str]
    children: list[_HtmlNode | str] = field(default_factory=list)


class _TreeBuilder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.root = _HtmlNode("#document", {})
        self._stack: list[_HtmlNode] = [self.root]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _HtmlNode(tag, {name: value or "" for name, value in attrs})
        self._stack[-1].children.append(node)
        if tag not in _VOID_TAGS:
            self._stack.append(node)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        node = _HtmlNode(tag, {name: value or "" for name, value in attrs})
        self._stack[-1].children.append(node)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self._stack) - 1, 0, -1):
            if self._stack[index].tag == tag:
                del self._stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if data:
            self._stack[-1].children.append(data)


def _parse_html(markup: str) -> _HtmlNode:
    builder = _TreeBuilder()
    builder.feed(markup)
    builder.close()
    return builder.root


def _iter_nodes(node: _HtmlNode) -> Iterator[_HtmlNode]:
    yield node
    for child in node.children:
        if isinstance(child, _HtmlNode):
            yield from _iter_nodes(child)


def _iter_text(node: _HtmlNode) -> Iterator[str]:
    for child in node.children:
        if isinstance(child, str):
            yield child
        else:
            yield from _iter_text(child)


def _node_text(node: _HtmlNode) -> str:
    return "".join(_iter_text(node))


def _has_class(node: _HtmlNode, class_name: str) -> bool:
    return class_name in node.attributes.get("class", "").split()


def _find_by_id(root: _HtmlNode, node_id: str) -> _HtmlNode | None:
    for candidate in _iter_nodes(root):
        if candidate.attributes.get("id") == node_id:
            return candidate
    return None


def _find_first(
    root: _HtmlNode,
    *,
    tag: str | None = None,
    class_name: str | None = None,
) -> _HtmlNode | None:
    for candidate in _iter_nodes(root):
        if tag is not None and candidate.tag != tag:
            continue
        if class_name is not None and not _has_class(candidate, class_name):
            continue
        return candidate
    return None


def _total_pages(root: _HtmlNode) -> int | None:
    edge = _find_first(root, class_name="p_edge")
    if edge is None:
        return None
    match = _PAGE_EDGE_PATTERN.search(_node_text(edge).replace("\xa0", " "))
    if match is None:
        return None
    return int(match.group(2))


def _parse_comments(root: _HtmlNode, limit: int) -> list[dict[str, str]]:
    box = _find_by_id(root, "comment_box")
    if box is None:
        return []
    comments: list[dict[str, str]] = []
    for node in _iter_nodes(box):
        if node is box or not _has_class(node, "item"):
            continue
        text_node = _find_first(node, class_name="text")
        if text_node is None:
            continue
        content_node = _find_first(text_node, tag="p", class_name="comment")
        if content_node is None:
            continue
        content = _node_text(content_node).strip()
        if not content:
            continue
        author_link = _find_first(text_node, tag="a", class_name="l")
        if author_link is None:
            author_link = _find_first(text_node, tag="a")
        author = "" if author_link is None else _node_text(author_link).strip()
        status = ""
        posted = ""
        for child in _iter_nodes(text_node):
            if child.tag != "small" or not _has_class(child, "grey"):
                continue
            value = _node_text(child).strip()
            if not value:
                continue
            if value.startswith("@"):
                if not posted:
                    posted = value[1:].strip()
            elif not status:
                status = value
        comments.append({"author": author, "status": status, "posted": posted, "content": content})
        if len(comments) >= limit:
            break
    return comments


def _parse_reviews(root: _HtmlNode, limit: int) -> list[dict[str, str]]:
    box = _find_by_id(root, "entry_list")
    if box is None:
        return []
    reviews: list[dict[str, str]] = []
    for node in _iter_nodes(box):
        if node is box or not _has_class(node, "item"):
            continue
        title_container = _find_first(node, class_name="title")
        content_node = _find_first(node, class_name="content")
        if title_container is None or content_node is None:
            continue
        title_link = _find_first(title_container, tag="a")
        if title_link is None:
            continue
        summary = _node_text(content_node).strip()
        if len(summary) > _REVIEW_SUMMARY_LIMIT:
            summary = f"{summary[:_REVIEW_SUMMARY_LIMIT]}..."
        author = ""
        posted = ""
        time_node = _find_first(node, class_name="time")
        if time_node is not None:
            author_link = _find_first(time_node, tag="a", class_name="l")
            if author_link is None:
                author_link = _find_first(time_node, tag="a")
            if author_link is not None:
                author = _node_text(author_link).strip()
            match = _REVIEW_POSTED_PATTERN.search(_node_text(time_node))
            if match is not None:
                posted = match.group(0)
        reviews.append(
            {
                "title": _node_text(title_link).strip(),
                "summary": summary,
                "author": author,
                "posted": posted,
            }
        )
        if len(reviews) >= limit:
            break
    return reviews


def parse_feedback_page(
    markup: str,
    *,
    section: str,
    limit: int,
) -> tuple[list[dict[str, str]], int | None]:
    root = _parse_html(markup)
    if section == "comments":
        return _parse_comments(root, limit), _total_pages(root)
    return _parse_reviews(root, limit), _total_pages(root)


def _positive_int(value: object, *, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise _invalid("expected an integer")
    if not minimum <= value <= maximum:
        raise _invalid("integer out of range")
    return value


@dataclass(frozen=True, slots=True)
class ReviewsQuery:
    subject_id: int
    section: str
    page: int
    limit: int
    interest_type: str


def validate_reviews_arguments(arguments: Mapping[str, Any]) -> ReviewsQuery:
    declared = {"subject_id", "section", "page", "limit", "interest_type"}
    if set(arguments) - declared:
        raise _invalid("unknown parameters")
    if "subject_id" not in arguments:
        raise _invalid("missing subject_id")
    subject_id = _positive_int(arguments["subject_id"], minimum=1, maximum=2_147_483_647)
    section = arguments.get("section", _DEFAULT_REVIEW_SECTION)
    if section not in _REVIEW_SECTIONS:
        raise _invalid("unsupported section")
    page = _positive_int(
        arguments.get("page", _DEFAULT_REVIEWS_PAGE), minimum=1, maximum=_MAX_REVIEWS_PAGE
    )
    limit = _positive_int(
        arguments.get("limit", _DEFAULT_REVIEWS_LIMIT),
        minimum=1,
        maximum=_MAX_REVIEWS_LIMIT,
    )
    interest_type = arguments.get("interest_type", "all")
    if interest_type not in _INTEREST_TYPES:
        raise _invalid("unsupported interest_type")
    if section == "reviews" and interest_type != "all":
        raise _invalid("interest_type only applies to comments")
    return ReviewsQuery(
        subject_id=subject_id,
        section=section,
        page=page,
        limit=limit,
        interest_type=interest_type,
    )


def _reviews_url(query: ReviewsQuery) -> str:
    base = f"{_REVIEWS_ORIGIN}/subject/{query.subject_id}"
    if query.section == "reviews":
        return f"{base}/reviews?page={query.page}"
    url = f"{base}/comments?page={query.page}"
    if query.interest_type != "all":
        url = f"{url}&interest_type={query.interest_type}"
    return url


__all__ = [
    "API_OUTPUT_BOUNDS",
    "MAX_API_RESPONSE_BYTES",
    "MAX_LARGE_LIST_RESPONSE_BYTES",
    "MAX_REVIEWS_PAGE_BYTES",
    "REVIEWS_OUTPUT_BOUNDS",
    "ReviewsQuery",
    "_ENDPOINTS",
    "api_description",
    "build_api_request",
    "max_response_bytes_for",
    "parse_feedback_page",
    "project_api_data",
    "validate_reviews_arguments",
]
