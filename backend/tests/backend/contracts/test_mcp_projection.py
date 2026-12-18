from __future__ import annotations

import asyncio
from types import SimpleNamespace

from harness_adapters.business.definitions import (
    BUSINESS_READ_CAPABILITIES,
    CAPABILITIES_BY_ID,
    WIRE_INPUT_SCHEMAS_BY_CAPABILITY,
)
from otakuneko_backend.mcp.catalog import (
    LocalMediaReads,
    MCPReadTools,
    project_broadcasts,
    project_details,
    project_progress,
    project_relations,
    project_search,
    safe_error_code,
)
from otakuneko_backend.mcp.tools import MCPBusinessToolFailure
from otakuneko_services.catalog import (
    CatalogSearchResult,
    ExternalRefView,
    ImageView,
    MediaDetails,
    MediaSummary,
    ProviderStatus,
    RatingView,
    RelationView,
    TitleView,
)
from otakuneko_services.media_reads import MediaReadService
from otakuneko_services.progress import CompletionProgress


def test_media_search_contract_is_versioned_local_only_and_preserves_other_tools() -> None:
    search = CAPABILITIES_BY_ID["otakuneko.media_search"]
    assert search.capability_version == "2.0.0"
    assert "policy" not in WIRE_INPUT_SCHEMAS_BY_CAPABILITY["otakuneko.media_search"]["properties"]
    assert len(BUSINESS_READ_CAPABILITIES) == 10
    assert all(
        definition.capability_version == "1.0.0"
        for definition in BUSINESS_READ_CAPABILITIES
        if definition.capability_id != "otakuneko.media_search"
    )


def _media(media_id: str = "media-1") -> MediaSummary:
    return MediaSummary(media_id, "book", "work", "A title")


def test_project_search_marks_item_and_provider_truncation() -> None:
    result = CatalogSearchResult(
        query="title",
        items=tuple(_media(f"media-{index}") for index in range(21)),
        providers=tuple(ProviderStatus(f"provider-{index}", "ok") for index in range(6)),
        partial=False,
        fetched_at="2026-11-09T00:00:00+00:00",
    )

    projected = project_search(result)

    assert projected["partial"] is True
    assert projected["counts"] == {"items": 21, "providers": 6}
    assert projected["truncated"] == {"items": True, "providers": True}
    assert len(projected["items"]) == 20
    assert len(projected["providers"]) == 5


def test_project_details_preserves_freshness_and_marks_truncated_collections() -> None:
    details = MediaDetails(
        media=_media(),
        titles=tuple(
            TitleView(
                f"Title {index}",
                "en",
                "alias",
                index == 0,
                source="catalog",
                source_updated_at="2026-11-08T00:00:00+00:00",
                observed_at="2026-11-09T00:00:00+00:00",
            )
            for index in range(21)
        ),
        external_refs=tuple(
            ExternalRefView("catalog", "work", f"external-{index}") for index in range(21)
        ),
        source_values=(),
        ratings=tuple(
            RatingView(
                "catalog",
                8.0,
                0.0,
                10.0,
                10,
                "2026-11-09T00:00:00+00:00",
                "2026-11-08T00:00:00+00:00",
            )
            for _ in range(11)
        ),
        images=tuple(
            ImageView("catalog", "cover", f"https://example.test/{index}.jpg", "2026-11-09")
            for index in range(11)
        ),
        relations=tuple(RelationView("related", "outgoing", _media()) for _ in range(21)),
    )

    projected = project_details(details)

    assert projected["partial"] is True
    assert projected["counts"] == {
        "titles": 21,
        "external_refs": 21,
        "ratings": 11,
        "images": 11,
        "relations": 21,
    }
    assert projected["truncated"] == {
        "titles": True,
        "external_refs": True,
        "ratings": True,
        "images": True,
        "relations": True,
    }
    assert projected["titles"][0]["source"] == "catalog"
    assert projected["titles"][0]["source_updated_at"] == "2026-11-08T00:00:00+00:00"
    assert projected["titles"][0]["observed_at"] == "2026-11-09T00:00:00+00:00"
    assert projected["ratings"][0]["fetched_at"] == "2026-11-09T00:00:00+00:00"
    assert projected["ratings"][0]["source_updated_at"] == "2026-11-08T00:00:00+00:00"
    assert projected["images"][0]["fetched_at"] == "2026-11-09"


def test_project_relations_and_broadcasts_mark_truncation() -> None:
    relations = project_relations(
        "media-1",
        tuple(
            SimpleNamespace(
                relation_type="related",
                direction="outgoing",
                media=_media(f"media-{index}"),
                ordinal=index,
            )
            for index in range(21)
        ),
    )
    broadcasts = project_broadcasts(
        "media-1",
        tuple(
            SimpleNamespace(
                broadcast_id=f"broadcast-{index}",
                media_id="media-1",
                episode_media_id=None,
                provider="bangumi",
                slot_kind="tv",
                starts_at="2026-11-09T00:00:00+00:00",
                ends_at=None,
                timezone="Asia/Tokyo",
                status="scheduled",
            )
            for index in range(21)
        ),
    )

    assert relations["media_id"] == "media-1"
    assert relations["counts"] == {"relations": 21}
    assert relations["truncated"] == {"relations": True}
    assert len(relations["relations"]) == 20
    assert relations["relations"][0]["media"]["media_id"] == "media-0"

    assert broadcasts["media_id"] == "media-1"
    assert broadcasts["counts"] == {"broadcasts": 21}
    assert broadcasts["truncated"] == {"broadcasts": True}
    assert len(broadcasts["broadcasts"]) == 20
    assert broadcasts["broadcasts"][0]["broadcast_id"] == "broadcast-0"


def test_safe_error_code_maps_service_codes_to_the_mcp_contract() -> None:
    assert safe_error_code("not_found") == "not_found"
    assert safe_error_code("provider_reauth_required") == "reauth_required"
    assert safe_error_code("provider_unauthorized") == "reauth_required"
    assert safe_error_code("request_key_reused") == "conflict"
    assert safe_error_code("invalid_status") == "invalid_arguments"
    assert safe_error_code("revision_conflict") == "conflict"
    assert safe_error_code("approval_required") == "approval_required"
    assert safe_error_code("upstream_timeout") == "upstream_unavailable"
    assert safe_error_code("unexpected_service_failure") == "internal_error"


def test_write_rejections_map_to_declared_conflicts_not_internal_errors() -> None:
    # Regression: a duplicate Library insert used to fall through to internal_error, so
    # the harness treated the write as an unresolved side effect and parked the Agent.
    assert safe_error_code("duplicate_library_item") == "conflict"
    assert safe_error_code("duplicate_binding") == "conflict"
    assert safe_error_code("confirmation_expired") == "conflict"
    assert safe_error_code("confirmation_consumed") == "conflict"
    assert safe_error_code("plan_changed") == "conflict"
    assert safe_error_code("nothing_to_import") == "conflict"
    assert safe_error_code("import_in_progress") == "conflict"
    assert safe_error_code("inconsistent_progress") == "conflict"
    assert safe_error_code("external_ref_conflict") == "conflict"
    assert safe_error_code("external_identity_in_use") == "conflict"
    assert safe_error_code("private_media_cannot_hold_external_ref") == "conflict"
    assert safe_error_code("invalid_calendar_entry") == "invalid_arguments"
    assert safe_error_code("external_ref_required") == "invalid_arguments"
    assert safe_error_code("unsupported_progress_kind") == "invalid_arguments"


def test_mcp_business_tool_failure_carries_the_normalized_code() -> None:
    failure = MCPBusinessToolFailure("duplicate_library_item")
    assert failure.code == "conflict"
    assert str(failure) == "conflict"


def test_project_progress_marks_truncated_records_and_unit_states() -> None:
    view = SimpleNamespace(
        media_id="media-1",
        records=tuple(
            SimpleNamespace(
                kind="completion",
                unit_kind="",
                payload=CompletionProgress(completed=False),
                revision=1,
                updated_at="2026-11-09T00:00:00+00:00",
            )
            for _ in range(21)
        ),
        unit_states=tuple(
            SimpleNamespace(
                unit_media_id=f"unit-{index}",
                unit_kind="chapter",
                state="completed",
                position=index,
                updated_at="2026-11-09T00:00:00+00:00",
            )
            for index in range(21)
        ),
        episodic_episode_watched=0,
        episodic_volume_watched=0,
    )

    projected = project_progress(view)

    assert projected["partial"] is True
    assert projected["counts"] == {"records": 21, "unit_states": 21}
    assert projected["truncated"] == {"records": True, "unit_states": True}
    assert len(projected["records"]) == 20
    assert len(projected["unit_states"]) == 20


class _PagingCatalog:
    def __init__(self) -> None:
        self.requests = []

    async def search_local(self, context, request) -> CatalogSearchResult:
        assert context == "trusted-context"
        self.requests.append(request)
        if request.cursor is None:
            media = _media("media-page-1")
            cursor = "cursor-page-2"
        else:
            media = _media("media-page-2")
            cursor = None
        return CatalogSearchResult(
            query=request.query,
            items=(media,),
            providers=(),
            partial=False,
            fetched_at="2026-11-09T00:00:00+00:00",
            next_cursor=cursor,
        )


def test_media_search_forwards_cursor_to_service_for_page_two() -> None:
    catalog = _PagingCatalog()
    tools = MCPReadTools(
        LocalMediaReads(
            MediaReadService(
                catalog=catalog,
                library=SimpleNamespace(),
                library_query=SimpleNamespace(),
                business_events=SimpleNamespace(),
                progress=SimpleNamespace(),
            ),
            SimpleNamespace(context_for=lambda token: "trusted-context"),
            SimpleNamespace(),
        )
    )

    async def read_two_pages():
        first = await tools.media_search("verified-token", "title", limit=1)
        first_data = first.structured_content["data"]
        second = await tools.media_search(
            "verified-token", "title", limit=1, cursor=first_data["next_cursor"]
        )
        return first_data, second.structured_content["data"]

    first, second = asyncio.run(read_two_pages())

    assert first["items"][0]["media_id"] == "media-page-1"
    assert catalog.requests[1].cursor == "cursor-page-2"
    assert second["items"][0]["media_id"] == "media-page-2"
