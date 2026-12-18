from __future__ import annotations

import pytest

from harness_adapters.model.targets import ModelTarget
from otakuneko_backend.background_model import BackgroundModelAuthorizations


def test_authorization_is_scoped_to_tenant_and_subject() -> None:
    authorizations = BackgroundModelAuthorizations()
    target = ModelTarget(endpoint_url="https://api.example.com/v1/chat/completions", model="m")

    authorizations.authorize(
        tenant_id="tenant-a",
        subject_ref="user-a",
        target=target,
        credential="secret-a",
        reasoning="high",
    )

    assert authorizations.get("tenant-a", "user-a") is not None
    assert authorizations.get("tenant-b", "user-a") is None
    assert authorizations.get("tenant-a", "user-b") is None


def test_reauthorizing_replaces_target_and_credential() -> None:
    authorizations = BackgroundModelAuthorizations()
    first = ModelTarget(endpoint_url="https://one.example/v1/chat/completions", model="one")
    second = ModelTarget(endpoint_url="https://two.example/v1/chat/completions", model="two")

    authorizations.authorize(
        tenant_id="tenant-a",
        subject_ref="user-a",
        target=first,
        credential="old",
        reasoning="auto",
    )
    authorizations.authorize(
        tenant_id="tenant-a",
        subject_ref="user-a",
        target=second,
        credential="new",
        reasoning="low",
    )

    assert authorizations.get("tenant-a", "user-a") == (second, "new", "low")


def test_revoke_removes_only_the_selected_subject() -> None:
    authorizations = BackgroundModelAuthorizations()
    target = ModelTarget(endpoint_url="https://api.example.com/v1/chat/completions", model="m")
    for subject in ("user-a", "user-b"):
        authorizations.authorize(
            tenant_id="tenant-a",
            subject_ref=subject,
            target=target,
            credential=subject,
            reasoning="auto",
        )

    authorizations.revoke("tenant-a", "user-a")

    assert authorizations.get("tenant-a", "user-a") is None
    assert authorizations.get("tenant-a", "user-b") == (target, "user-b", "auto")


def test_invalid_authorization_is_rejected_without_changing_existing_grant() -> None:
    authorizations = BackgroundModelAuthorizations()
    target = ModelTarget(endpoint_url="https://api.example.com/v1/chat/completions", model="m")
    authorizations.authorize(
        tenant_id="tenant-a",
        subject_ref="user-a",
        target=target,
        credential="secret",
        reasoning="auto",
    )

    with pytest.raises(ValueError):
        authorizations.authorize(
            tenant_id="tenant-a",
            subject_ref="user-a",
            target=target,
            credential="",
            reasoning="invalid",
        )

    assert authorizations.get("tenant-a", "user-a") == (target, "secret", "auto")


def test_revoke_then_identical_reauthorization_changes_the_grant_generation() -> None:
    authorizations = BackgroundModelAuthorizations()
    target = ModelTarget(endpoint_url="https://api.example.com/v1/chat/completions", model="m")
    grant = (target, "same-secret", "auto")
    authorizations.authorize(
        tenant_id="tenant-a",
        subject_ref="user-a",
        target=target,
        credential="same-secret",
        reasoning="auto",
    )
    old_snapshot = authorizations.snapshot("tenant-a", "user-a")

    authorizations.revoke("tenant-a", "user-a")
    authorizations.authorize(
        tenant_id="tenant-a",
        subject_ref="user-a",
        target=target,
        credential="same-secret",
        reasoning="auto",
    )

    new_snapshot = authorizations.snapshot("tenant-a", "user-a")
    assert old_snapshot[0] == new_snapshot[0] == grant
    assert new_snapshot[1] > old_snapshot[1]
