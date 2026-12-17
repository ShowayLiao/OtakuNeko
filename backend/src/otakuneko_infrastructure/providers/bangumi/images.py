"""Cover image extraction shared by the Bangumi lookup and archive sources.

Bangumi exposes subject images as a dict of size keys (large/common/medium/
small/grid) on the public API, while archive dumps may carry either that dict
or a plain ``image``/``cover`` URL. This module only reads already-fetched
payloads: it never invents a URL.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from otakuneko_services.provider_contracts import ProviderImage

_POSTER_SIZE_ORDER = ("large", "common", "medium", "small", "grid")


def poster_image(value: Any) -> ProviderImage | None:
    """Return a poster ProviderImage from a Bangumi images payload, else None."""
    url = _cover_url(value)
    if url is None:
        return None
    return ProviderImage(image_kind="poster", url=url)


def _cover_url(value: Any) -> str | None:
    if isinstance(value, str):
        return _http_url(value)
    if not isinstance(value, Mapping):
        return None
    for size in _POSTER_SIZE_ORDER:
        url = _http_url(value.get(size))
        if url is not None:
            return url
    for candidate in value.values():
        url = _http_url(candidate)
        if url is not None:
            return url
    return None


def _http_url(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    url = value.strip()
    if url.startswith(("http://", "https://")):
        return url
    return None
