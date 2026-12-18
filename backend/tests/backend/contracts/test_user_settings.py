from __future__ import annotations

import asyncio

import pytest

from otakuneko_services.contracts import ServiceError
from otakuneko_services.settings import SettingsService
from otakuneko_services.users import UserService


def _run(awaitable):
    return asyncio.run(awaitable)


def test_provider_profile_snapshot_does_not_replace_local_profile(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    users = UserService(sqlite_repositories)
    profile = _run(
        users.update_profile(
            context,
            display_name="Local Name",
            locale="zh-CN",
            timezone="Asia/Shanghai",
            expected_revision=0,
            request_key="profile-1",
        )
    )

    snapshot_id = _run(
        users.store_provider_snapshot(
            context,
            provider="example",
            external_account_id="account-1",
            profile={"display_name": "Remote Name"},
            observed_at="2026-10-30T00:00:00+00:00",
            request_key="snapshot-1",
        )
    )
    current = _run(users.get_profile(context))

    assert snapshot_id
    assert profile.display_name == "Local Name"
    assert current.display_name == "Local Name"
    assert current.revision == profile.revision


def test_settings_patch_keeps_defaults_and_rejects_unknown_keys(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    settings = SettingsService(sqlite_repositories)
    initial = _run(settings.get_settings(context))
    updated = _run(
        settings.update_settings(
            context,
            {"language": "en-US", "privacy": {"memory": True}},
            request_key="settings-1",
        )
    )
    current = _run(settings.get_settings(context))

    assert initial["settings"]["theme"] == "system"
    assert updated["language"] == "en-US"
    assert current["settings"]["language"] == "en-US"
    assert current["settings"]["timezone"] == "Asia/Shanghai"
    with pytest.raises(ServiceError, match="unknown_setting"):
        _run(settings.update_settings(context, {"unknown": True}, request_key="settings-2"))


def test_agent_mcp_toggle_updates_only_the_selected_first_party_service(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    settings = SettingsService(sqlite_repositories)

    assert (
        _run(
            settings.set_agent_mcp_service_enabled(
                context,
                "otakuneko-bangumi",
                False,
                request_key="agent-mcp-bangumi-off",
            )
        )
        is False
    )
    values = _run(settings.get_settings(context))["settings"]["agent_mcp_services"]
    assert values == {
        "otakuneko-media": True,
        "otakuneko-bangumi": False,
        "otakuneko-personal": True,
        "otakuneko-tmdb": False,
    }

    with pytest.raises(ServiceError, match="invalid_setting"):
        _run(
            settings.set_agent_mcp_service_enabled(
                context,
                "mcp-third-party",
                True,
                request_key="agent-mcp-third-party-on",
            )
        )


def test_agent_mcp_defaults_cover_personal_and_tmdb_services(
    owner_and_context, sqlite_repositories
):
    _, _, _, context = owner_and_context
    settings = SettingsService(sqlite_repositories)

    defaults = _run(settings.get_settings(context))["settings"]["agent_mcp_services"]
    assert defaults == {
        "otakuneko-media": True,
        "otakuneko-bangumi": True,
        "otakuneko-personal": True,
        "otakuneko-tmdb": False,
    }

    assert (
        _run(
            settings.set_agent_mcp_service_enabled(
                context,
                "otakuneko-personal",
                False,
                request_key="agent-mcp-personal-off",
            )
        )
        is False
    )
    assert _run(settings.get_settings(context))["settings"]["agent_mcp_services"] == {
        "otakuneko-media": True,
        "otakuneko-bangumi": True,
        "otakuneko-personal": False,
        "otakuneko-tmdb": False,
    }

    # TMDB starts disabled but a local user may enable it; unrelated grants keep their values.
    assert (
        _run(
            settings.set_agent_mcp_service_enabled(
                context,
                "otakuneko-tmdb",
                True,
                request_key="agent-mcp-tmdb-on",
            )
        )
        is True
    )
    assert _run(settings.get_settings(context))["settings"]["agent_mcp_services"] == {
        "otakuneko-media": True,
        "otakuneko-bangumi": True,
        "otakuneko-personal": False,
        "otakuneko-tmdb": True,
    }
