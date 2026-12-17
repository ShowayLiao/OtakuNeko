"""Product-facing collection of an external media candidate.

Search results are candidates: they carry a provider external identity but no
local media row.  ``MediaCollectionService.collect`` is the trusted application
use case behind the "collect this candidate" action:

1. resolve the provider external identity to a stable Media ID, materializing on
   demand through the trusted CatalogService path (server-side provider lookup,
   never client-supplied metadata),
2. write the personal library item for the authenticated owner.

The identity step is idempotent on ``(provider, entity_type, external_id)`` and
the library step is idempotent on the caller's request key, so retries cannot
create a second media row or a second library item.
"""

from __future__ import annotations

from dataclasses import dataclass

from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import (
    LibraryItem,
    ServiceError,
    ServiceRequestContext,
)
from otakuneko_services.library import LibraryService
from otakuneko_services.provider_contracts import ProviderEntityRef


@dataclass(frozen=True, slots=True)
class CollectedMedia:
    media_id: str
    library_item_id: str
    reused_media: bool
    materialization: str
    completeness: str
    item: LibraryItem


class MediaCollectionService:
    def __init__(self, catalog: CatalogService, library: LibraryService) -> None:
        self.catalog = catalog
        self.library = library

    async def collect(
        self,
        context: ServiceRequestContext,
        *,
        provider: str,
        entity_type: str,
        external_id: str,
        status: str = "planned",
        rating: int | None = None,
        notes: str | None = None,
        tags: tuple[str, ...] = (),
        expected_revision: int = 0,
        request_key: str,
        internal_scope: str | None = None,
    ) -> CollectedMedia:
        for value in (provider, entity_type, external_id):
            if not isinstance(value, str) or not value.strip():
                raise ServiceError("invalid_request")
        if not 1 <= len(request_key) <= 128:
            raise ServiceError("invalid_request")
        ref = ProviderEntityRef(provider.strip(), entity_type.strip(), external_id.strip())
        materialized = await self.catalog.materialize_external_ref(context, ref)
        try:
            item = await self.library.add(
                context,
                materialized.media.media_id,
                status=status,
                rating=rating,
                notes=notes,
                tags=tags,
                expected_revision=expected_revision,
                request_key=request_key,
                internal_scope=internal_scope,
            )
        except ServiceError:
            raise
        return CollectedMedia(
            media_id=materialized.media.media_id,
            library_item_id=item.library_item_id,
            reused_media=not materialized.created,
            materialization=(
                "minimal"
                if materialized.minimal
                else ("created" if materialized.created else "existing")
            ),
            completeness=materialized.completeness,
            item=item,
        )
