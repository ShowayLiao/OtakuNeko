"""P2：静态注册、匹配、排序与冻结契约测试。"""

from __future__ import annotations

import pytest

from harness_core.lifecycle.registry import (
    SINGLETON_POINTS,
    ExtensionMatch,
    ExtensionPoint,
    ExtensionRegistration,
    ExtensionRegistry,
    ExtensionScope,
    LifecycleRegistrationError,
)
from harness_core.ports.approval_reviewer import ApprovalReviewer


class _Reviewer:
    reviewer_id = "reviewer-1"
    reviewer_version = "1.0"

    async def review(self, request: object) -> object:
        raise AssertionError("registry tests never invoke the reviewer")


def _registration(
    extension_id: str = "reviewer-1",
    *,
    point: ExtensionPoint = ExtensionPoint.APPROVAL_REVIEW,
    order: int = 0,
    match: ExtensionMatch | None = None,
    timeout_ms: int = 10_000,
    singleton: bool = True,
    handler: object | None = None,
) -> ExtensionRegistration:
    return ExtensionRegistration(
        extension_id=extension_id,
        version="1.0",
        point=point,
        order=order,
        match=match or ExtensionMatch(),
        timeout_ms=timeout_ms,
        singleton=singleton,
        handler=handler if handler is not None else _Reviewer(),
    )


def _scope(
    *,
    run_kind: str = "chat",
    capability_id: str | None = "anime.search",
    action_id: str | None = "search",
) -> ExtensionScope:
    return ExtensionScope(run_kind=run_kind, capability_id=capability_id, action_id=action_id)


def test_registry_rejects_unknown_trigger_point() -> None:
    with pytest.raises(LifecycleRegistrationError):
        ExtensionRegistration(
            extension_id="reviewer-1",
            version="1.0",
            point="approval.unknown",  # type: ignore[arg-type]
            handler=_Reviewer(),
        )


def test_registry_rejects_duplicate_extension_id() -> None:
    registry = ExtensionRegistry()
    registry.register(_registration())
    with pytest.raises(LifecycleRegistrationError):
        registry.register(_registration(point=ExtensionPoint.CONTEXT_CONTRIBUTE, singleton=False))


@pytest.mark.parametrize(
    "match",
    [
        ExtensionMatch(),
        ExtensionMatch(capability_ids=frozenset({"anime.search"})),
        ExtensionMatch(run_kinds=frozenset({"chat"})),
    ],
)
def test_registry_rejects_overlapping_singleton_registrations(
    match: ExtensionMatch,
) -> None:
    registry = ExtensionRegistry()
    registry.register(_registration())
    with pytest.raises(LifecycleRegistrationError):
        registry.register(_registration(extension_id="reviewer-2", match=match))


def test_registry_allows_disjoint_singleton_scopes() -> None:
    registry = ExtensionRegistry()
    registry.register(_registration(match=ExtensionMatch(capability_ids=frozenset({"a"}))))
    registry.register(
        _registration(
            extension_id="reviewer-2", match=ExtensionMatch(capability_ids=frozenset({"b"}))
        )
    )

    matched = registry.match(
        ExtensionPoint.APPROVAL_REVIEW,
        _scope(capability_id="b", action_id="search"),
    )
    assert [registration.extension_id for registration in matched] == ["reviewer-2"]


def test_registry_rejects_multi_instance_at_singleton_point() -> None:
    with pytest.raises(LifecycleRegistrationError):
        _registration(singleton=False)


def test_registry_validates_order_and_timeout_bounds() -> None:
    with pytest.raises(LifecycleRegistrationError):
        _registration(order=1_000_001)
    with pytest.raises(LifecycleRegistrationError):
        _registration(timeout_ms=0)
    with pytest.raises(LifecycleRegistrationError):
        _registration(timeout_ms=60_001)


def test_registry_requires_a_handler() -> None:
    with pytest.raises(LifecycleRegistrationError):
        ExtensionRegistration(
            extension_id="reviewer-1",
            version="1.0",
            point=ExtensionPoint.APPROVAL_REVIEW,
            handler=None,
        )


def test_registry_orders_instances_by_order_then_extension_id() -> None:
    registry = ExtensionRegistry()
    registry.register(
        _registration(
            extension_id="later",
            point=ExtensionPoint.CONTEXT_CONTRIBUTE,
            singleton=False,
            order=10,
            match=ExtensionMatch(),
        )
    )
    registry.register(
        _registration(
            extension_id="first-b",
            point=ExtensionPoint.CONTEXT_CONTRIBUTE,
            singleton=False,
            order=-5,
        )
    )
    registry.register(
        _registration(
            extension_id="first-a",
            point=ExtensionPoint.CONTEXT_CONTRIBUTE,
            singleton=False,
            order=-5,
        )
    )
    registry.freeze()

    ordered = [
        registration.extension_id
        for registration in registry.registrations(ExtensionPoint.CONTEXT_CONTRIBUTE)
    ]
    assert ordered == ["first-a", "first-b", "later"]


def test_registry_freeze_locks_registration() -> None:
    registry = ExtensionRegistry()
    assert registry.is_frozen is False
    registry.register(_registration())
    registry.freeze()

    assert registry.is_frozen is True
    with pytest.raises(LifecycleRegistrationError):
        registry.register(_registration(point=ExtensionPoint.EVENT_COMMITTED, singleton=False))


def test_match_dimensions_are_conjunctive_with_wildcards() -> None:
    match = ExtensionMatch(
        run_kinds=frozenset({"chat"}),
        capability_ids=frozenset({"anime.search"}),
        action_ids=frozenset({"search"}),
    )
    assert match.matches(_scope())
    assert not match.matches(_scope(run_kind="task"))
    assert not match.matches(_scope(action_id="different"))
    assert not match.matches(_scope(capability_id="other.capability"))


def test_overlaps_treats_empty_dimension_as_wildcard() -> None:
    wildcard = ExtensionMatch()
    search_only = ExtensionMatch(action_ids=frozenset({"search"}))
    other_only = ExtensionMatch(action_ids=frozenset({"other"}))
    task_only = ExtensionMatch(run_kinds=frozenset({"task"}))

    assert wildcard.overlaps(search_only)
    assert not search_only.overlaps(other_only)
    assert wildcard.overlaps(task_only)


def test_singleton_points_are_the_contract_ones() -> None:
    # approval.policy is explicitly multi-instance in the contract; only the
    # reviewer slot is limited to one matching extension per call.
    assert {ExtensionPoint.APPROVAL_REVIEW} == SINGLETON_POINTS


def test_approval_reviewer_protocol_covers_the_handler_shape() -> None:
    assert isinstance(_Reviewer(), ApprovalReviewer)
