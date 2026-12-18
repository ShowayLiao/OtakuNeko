from __future__ import annotations

from types import SimpleNamespace

import pytest

from otakuneko_backend.features import (
    FeatureAccessPolicy,
    FeatureDescriptor,
    FeatureRegistry,
)
from otakuneko_backend.http_api import _can_manage_data_sources, _data_sources_access
from otakuneko_services.contracts import ServiceRequestContext


def _context(
    *,
    principal_id: str = "owner-1",
    principal_kind: str = "user",
    authorization_subject_ref: str | None = "owner-1",
    delegation_ref: str | None = None,
) -> ServiceRequestContext:
    return ServiceRequestContext(
        principal_id=principal_id,
        principal_kind=principal_kind,
        tenant_id="tenant-1",
        scopes=frozenset(),
        auth_method="local_session",
        session_ref="session-1",
        authorization_subject_ref=authorization_subject_ref,
        request_id="request-1",
        delegation_ref=delegation_ref,
    )


def _services(owner_id: str | None = "owner-1") -> SimpleNamespace:
    owner = None if owner_id is None else SimpleNamespace(user_id=owner_id)
    return SimpleNamespace(identity=SimpleNamespace(get_local_owner=lambda: owner))


def test_descriptor_defaults_to_version_one() -> None:
    descriptor = FeatureDescriptor(id="data_sources")

    assert descriptor.version == 1
    assert descriptor.id == "data_sources"


@pytest.mark.parametrize("feature_id", ["", "   "])
def test_descriptor_rejects_empty_id(feature_id: str) -> None:
    with pytest.raises(ValueError):
        FeatureDescriptor(id=feature_id)


def test_descriptor_rejects_non_positive_version() -> None:
    with pytest.raises(ValueError):
        FeatureDescriptor(id="data_sources", version=0)


def test_registry_rejects_duplicate_id() -> None:
    registry = FeatureRegistry()
    registry.register(FeatureDescriptor(id="data_sources"))

    with pytest.raises(ValueError, match="already registered"):
        registry.register(FeatureDescriptor(id="data_sources", version=2))


def test_registry_enumerates_in_stable_order_and_unregisters() -> None:
    registry = FeatureRegistry()
    registry.register(FeatureDescriptor(id="zeta"))
    registry.register(FeatureDescriptor(id="alpha"))

    assert [feature.id for feature in registry.descriptors()] == ["alpha", "zeta"]
    assert registry.has("alpha") is True

    assert registry.unregister("alpha") is True
    assert registry.unregister("alpha") is False
    assert registry.has("alpha") is False
    assert [feature.id for feature in registry.descriptors()] == ["zeta"]


def test_access_policy_uses_safe_defaults_without_a_resolver() -> None:
    policy = FeatureAccessPolicy()

    assert policy.access_for("unknown", None) == "authentication_required"
    assert policy.access_for("unknown", _context()) == "forbidden"


def test_access_policy_rejects_duplicate_resolver() -> None:
    policy = FeatureAccessPolicy()
    policy.register("data_sources", lambda _context: "available")

    with pytest.raises(ValueError, match="already registered"):
        policy.register("data_sources", lambda _context: "forbidden")


def test_access_policy_omits_features_hidden_from_an_identity() -> None:
    policy = FeatureAccessPolicy()
    policy.register("sensitive", lambda _context: None)
    policy.register("public", lambda _context: "authentication_required")

    assert policy.access_for("sensitive", _context()) is None
    assert policy.access_for("public", None) == "authentication_required"


def test_data_sources_access_requires_login_for_anonymous_callers() -> None:
    assert _data_sources_access(None, _services()) == "authentication_required"


def test_data_sources_access_is_available_only_to_the_local_owner() -> None:
    services = _services("owner-1")

    assert _data_sources_access(_context(principal_id="owner-1"), services) == "available"
    # A verified but different identity exists and is reported as forbidden.
    assert _data_sources_access(_context(principal_id="other-user"), services) == "forbidden"
    # Delegated or non-user principals never gain owner access.
    assert (
        _data_sources_access(
            _context(
                principal_id="owner-1",
                authorization_subject_ref="delegate-subject",
            ),
            services,
        )
        == "forbidden"
    )
    assert _data_sources_access(_context(principal_kind="agent"), services) == "forbidden"


def test_can_manage_data_sources_requires_an_initialized_owner() -> None:
    assert _can_manage_data_sources(_context(), _services(owner_id=None)) is False
    assert _can_manage_data_sources(_context(), _services("owner-1")) is True
    # Delegation never receives local management rights.
    assert _can_manage_data_sources(_context(delegation_ref="delegation-1"), _services()) is False
