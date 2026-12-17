from __future__ import annotations

import asyncio
from dataclasses import replace
from typing import Any

import pytest
from tests.backend.conftest import user_context
from tests.backend.support.fake_account_sync import (
    FakeConnector,
    RemoteCollectionPage,
    entry,
)
from tests.backend.support.fake_provider import FakeLookup, entity, fake_registration

from otakuneko_infrastructure.account_sync_repository import AccountSyncStore
from otakuneko_infrastructure.media_merge_repository import MediaMergeStore
from otakuneko_infrastructure.provider_registry import ProviderRegistry
from otakuneko_services.account_sync import AccountSyncService
from otakuneko_services.business_events import BusinessEventService, _event
from otakuneko_services.catalog import CatalogService
from otakuneko_services.contracts import ServiceError
from otakuneko_services.interest_foundation import (
    InterestEvidenceQuery,
    InterestFoundationService,
)
from otakuneko_services.library import LibraryService
from otakuneko_services.library_query import LibraryQueryService
from otakuneko_services.media_merge import MediaMergeService, MergeChoice


def _run(awaitable: Any) -> Any:
    return asyncio.run(awaitable)


def _maintain(context):
    return replace(context, scopes=context.scopes | {"catalog.maintain"})


class _Stack:
    def __init__(self, repositories, *, connector: FakeConnector) -> None:
        lookup = FakeLookup(
            details={
                ("fake", "subject", "subject-1"): entity("subject-1", title="Imported Title"),
            }
        )
        registration = fake_registration(
            "fake", lookup=lookup, importer=None, account_connector=connector
        )
        registry = ProviderRegistry([registration], enabled_provider_ids=frozenset({"fake"}))
        self.repositories = repositories
        self.registry = registry
        self.catalog = CatalogService(repositories, registry)
        self.library = LibraryService(repositories)
        self.merge = MediaMergeService(
            MediaMergeStore(repositories), materializer=self.catalog.materialize_external_ref
        )
        self.account_sync = AccountSyncService(AccountSyncStore(repositories), providers=registry)


def _snapshot(context, stack: _Stack, connector: FakeConnector, *, key: str):
    bindings = _run(stack.account_sync.list_bindings(context))
    binding_id = next(
        (binding.binding_id for binding in bindings if binding.provider == "fake"),
        None,
    )
    if binding_id is None:
        binding = _run(
            stack.account_sync.register_binding(
                context,
                provider="fake",
                credential="user-token",
                request_key=f"{key}-binding",
            )
        )
        binding_id = binding.binding_id
    return _run(
        stack.account_sync.create_remote_snapshot(
            context,
            binding_id=binding_id,
            credential="user-token",
            request_key=key,
        )
    )


def _commit(merge, context, preview, choices, *, operation_key: str):
    selections = _run(
        merge.save_selection(
            context,
            preview_id=preview.preview_id,
            choices=choices,
            request_key=f"{operation_key}-selection",
        )
    )
    confirmation_ref = _run(
        merge.issue_confirmation(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            operation_key=operation_key,
        )
    )
    return _run(
        merge.commit(
            context,
            preview_id=preview.preview_id,
            selection_ids=tuple(item.selection_id for item in selections),
            confirmation_ref=confirmation_ref,
            request_key=operation_key,
        )
    )


def _library_item(repositories, context, media_id):
    with repositories.transaction() as tx:
        return tx.get_library_item(context.tenant_id, context.authorization_subject_ref, media_id)


def _events(repositories, context, **filters):
    with repositories.transaction() as tx:
        rows = tx.list_business_events(
            context.tenant_id,
            context.authorization_subject_ref,
            **filters,
        )
    return [_event(row) for row in rows]


def test_e2e_first_import_then_rating_conflict_requires_explicit_choice(
    owner_and_context, sqlite_repositories
):
    """E2E-1 + E2E-3: import a first collection, then resolve a rating conflict."""
    _, _, _, context = owner_and_context
    connector = FakeConnector(
        pages=[
            RemoteCollectionPage(
                (entry("subject-1", status="completed", rating=5, title="Imported Title"),)
            )
        ]
    )
    stack = _Stack(sqlite_repositories, connector=connector)

    first_snapshot = _snapshot(context, stack, connector, key="e2e-snap-1")
    first_preview = _run(
        stack.merge.create_preview(context, first_snapshot.snapshot_id, request_key="e2e-prev-1")
    )
    mapping = next(row for row in first_preview.fields if row.field == "__mapping__")
    assert mapping.classification == "mapping_missing"
    receipt = _commit(
        stack.merge,
        context,
        first_preview,
        (MergeChoice(mapping.item_id, "__mapping__", "use_remote"),),
        operation_key="e2e-merge-1",
    )
    assert receipt.status == "completed"
    media_id = receipt.items[0].media_id
    assert media_id is not None
    item = _library_item(sqlite_repositories, context, media_id)
    assert item is not None
    assert item["rating"] == 5

    # The owner edits the rating locally to 8.
    library = stack.library
    updated = _run(
        library.update_item(
            context,
            item["library_item_id"],
            {"rating": 8},
            expected_revision=item["revision"],
            request_key="e2e-local-rating",
        )
    )
    assert updated.rating == 8

    # The provider now reports rating 10: the preview must expose the conflict.
    connector.pages = [
        RemoteCollectionPage(
            (entry("subject-1", status="completed", rating=10, title="Imported Title"),)
        )
    ]
    second_snapshot = _snapshot(context, stack, connector, key="e2e-snap-2")
    second_preview = _run(
        stack.merge.create_preview(context, second_snapshot.snapshot_id, request_key="e2e-prev-2")
    )
    rating_field = next(row for row in second_preview.fields if row.field == "rating")
    assert rating_field.classification in {"both_changed", "remote_changed", "local_changed"}
    assert rating_field.local_value == 8
    assert rating_field.remote_value == 10
    assert "use_remote" in rating_field.permitted_choices
    assert _library_item(sqlite_repositories, context, media_id)["rating"] == 8

    _commit(
        stack.merge,
        context,
        second_preview,
        (MergeChoice(rating_field.item_id, "rating", "use_remote"),),
        operation_key="e2e-merge-2",
    )

    assert _library_item(sqlite_repositories, context, media_id)["rating"] == 10
    history = _events(sqlite_repositories, context, event_types=("library.rating_changed",))
    assert history
    assert history[-1].old_value == 8
    assert history[-1].new_value == 10
    assert history[-1].source == "merge"
    assert history[-1].media_id == media_id


def test_e2e_interest_input_uses_local_library_only(owner_and_context, sqlite_repositories):
    """E2E-6: build the interest analysis input without any provider call."""
    _, owner, _, context = owner_and_context
    library = LibraryService(repositories=sqlite_repositories)

    titles = (("Alpha", "completed", 9), ("Beta", "completed", 8), ("Gamma", "planned", 4))
    media_ids = []
    for title, status, rating in titles:
        media = _run(
            library.create_local_media(
                context,
                title=title,
                media_type="anime",
                entity_kind="work",
                request_key=f"e2e-media-{title}",
            )
        )
        _run(
            library.add(
                context,
                media.media_id,
                status=status,
                rating=rating,
                tags=("favorite",) if rating >= 8 else (),
                request_key=f"e2e-add-{title}",
            )
        )
        media_ids.append(media.media_id)

    registry = ProviderRegistry([], enabled_provider_ids=frozenset())
    catalog = CatalogService(sqlite_repositories, registry)
    library_query = LibraryQueryService(sqlite_repositories)
    business_events = BusinessEventService(sqlite_repositories)
    interest = InterestFoundationService(library_query, business_events, catalog)

    analysis = _run(
        interest.build_input(
            context,
            InterestEvidenceQuery(min_rating=0, limit=10, event_limit=20),
        )
    )

    assert analysis.prompt_version == "interest-input-v1"
    assert analysis.stats.total == 3
    assert analysis.stats.by_status == {"completed": 2, "planned": 1}
    assert {signal.title for signal in analysis.high_rated} == {"Alpha", "Beta", "Gamma"}
    assert analysis.recent_events
    assert {event.event_type for event in analysis.recent_events} >= {"library.added"}
    assert analysis.partial is False
    last_sequence = analysis.recent_events[-1].sequence

    # The cursor is incremental: no new events after consuming the page.
    follow_up = _run(
        interest.build_input(
            context,
            InterestEvidenceQuery(after_sequence=last_sequence, limit=10, event_limit=20),
        )
    )
    assert follow_up.recent_events == ()
    assert follow_up.event_cursor is None

    # Another owner never observes these events (rejected before or during access checks).
    other = user_context("other-user", tenant_id=owner.tenant_id)
    denied_codes = {"not_found", "permission_denied", "authentication_required"}
    with pytest.raises(ServiceError) as query_error:
        _run(library_query.query(other))
    assert query_error.value.code in denied_codes
    with pytest.raises(ServiceError) as event_error:
        _run(business_events.list_events(other))
    assert event_error.value.code in denied_codes
