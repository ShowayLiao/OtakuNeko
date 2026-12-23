from __future__ import annotations

import asyncio

import pytest

from otakuneko_services.contracts import ServiceError
from otakuneko_services.settings import SettingsService


def test_onboarding_settings_default_and_roundtrip(owner_and_context) -> None:
    _identity, _owner, _token, context = owner_and_context
    service = SettingsService(_identity.repositories)

    initial = asyncio.run(service.get_settings(context))
    assert initial["settings"]["onboarding"] == {
        "dismissed": False,
        "completed_at": None,
        "skipped_steps": [],
        "chat_disclosure_ack_version": None,
    }

    updated = {
        "dismissed": False,
        "completed_at": None,
        "skipped_steps": ["bangumi", "model"],
        "chat_disclosure_ack_version": "v1",
    }
    saved = asyncio.run(
        service.update_settings(
            context,
            {"onboarding": updated},
            request_key="onboarding-update-1",
        )
    )
    assert saved["onboarding"] == updated
    fetched = asyncio.run(service.get(context, "onboarding"))
    assert fetched == updated


@pytest.mark.parametrize(
    "bad_value",
    [
        "not-a-dict",
        {"unknown_key": True},
        {"dismissed": "yes"},
        {"completed_at": 123},
        {"skipped_steps": ["invalid_step"]},
        {"skipped_steps": ["model", "model"]},
        {"chat_disclosure_ack_version": ""},
        {"chat_disclosure_ack_version": "x" * 33},
    ],
)
def test_onboarding_settings_rejects_invalid_payloads(owner_and_context, bad_value) -> None:
    _identity, _owner, _token, context = owner_and_context
    service = SettingsService(_identity.repositories)

    with pytest.raises(ServiceError, match="invalid_setting"):
        asyncio.run(
            service.update_settings(
                context,
                {"onboarding": bad_value},
                request_key="onboarding-invalid",
            )
        )
