"""Regression tests for SQLite/PostgreSQL TMDB configuration parity.

The PostgreSQL branch of ``BackendConfig.from_env`` used to drop
``tmdb_agent_allowed`` and ``mcp_tmdb_url`` even though the SQLite branch
carried them. These tests pin both branches to the same TMDB-related field
values so the Agent TMDB surface cannot be silently disabled by the database
backend alone.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from otakuneko_backend.browser_agent import tmdb_mcp_configured
from otakuneko_backend.config import BackendConfig

_BACKENDS = ("sqlite", "postgresql")
_INTERNAL_SECRET = "test-only-internal-mcp-secret-with-32-bytes"
_TMDB_MCP_URL = "http://127.0.0.1:18003/mcp"
_POSTGRES_DSN = "postgresql://otakuneko:test-only-password@127.0.0.1:5432/otakuneko"
_TMDB_ACCESS_TOKEN = "tmdb-read-access-token-for-config-test"

# Every environment variable ``BackendConfig.from_env`` reads. Tests clear them
# first so a developer shell or CI environment cannot leak unrelated settings.
_ENV_NAMES = (
    "OTAKUNEKO_AGENT_BUDGET_MODE",
    "OTAKUNEKO_AGENT_DATA_DIR",
    "OTAKUNEKO_AGENT_ENV",
    "OTAKUNEKO_AGENT_MODEL_ENDPOINTS",
    "OTAKUNEKO_ALLOW_LOCAL_AUTH_VIA_PROXY",
    "OTAKUNEKO_ALLOW_REMOTE_REGISTRATION",
    "OTAKUNEKO_ATTACHMENT_DATA_DIR",
    "OTAKUNEKO_ATTACHMENT_MAX_BYTES",
    "OTAKUNEKO_BANGUMI_CLIENT_ID",
    "OTAKUNEKO_BANGUMI_CLIENT_SECRET",
    "OTAKUNEKO_BANGUMI_ENABLED",
    "OTAKUNEKO_BANGUMI_REDIRECT_URI",
    "OTAKUNEKO_CATALOG_ARCHIVE_DATA_ROOT",
    "OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS",
    "OTAKUNEKO_CATALOG_ARCHIVE_URL",
    "OTAKUNEKO_DB_BACKEND",
    "OTAKUNEKO_FRONTEND_PROXY_SECRET",
    "OTAKUNEKO_HTTP_CURSOR_SECRET",
    "OTAKUNEKO_HTTP_HOST",
    "OTAKUNEKO_HTTP_PORT",
    "OTAKUNEKO_HTTP_TLS_CERTFILE",
    "OTAKUNEKO_HTTP_TLS_KEYFILE",
    "OTAKUNEKO_LOCAL_SETUP_SECRET",
    "OTAKUNEKO_MCP_BANGUMI_URL",
    "OTAKUNEKO_MCP_INTERNAL_SECRET",
    "OTAKUNEKO_MCP_INTERNAL_URL",
    "OTAKUNEKO_MCP_INTROSPECTION_CLIENT_ID",
    "OTAKUNEKO_MCP_INTROSPECTION_CLIENT_SECRET",
    "OTAKUNEKO_MCP_INTROSPECTION_URL",
    "OTAKUNEKO_MCP_ISSUER_URL",
    "OTAKUNEKO_MCP_PERSONAL_URL",
    "OTAKUNEKO_MCP_SERVERS_FILE",
    "OTAKUNEKO_MCP_TMDB_URL",
    "OTAKUNEKO_POSTGRES_DSN",
    "OTAKUNEKO_PUBLIC_ORIGIN",
    "OTAKUNEKO_SQLITE_PATH",
    "OTAKUNEKO_TMDB_AGENT_ALLOWED",
    "OTAKUNEKO_TMDB_READ_ACCESS_TOKEN",
    "OTAKUNEKO_TMDB_READ_ALLOWED",
    "OTAKUNEKO_TRUSTED_ISSUERS",
    "OTAKUNEKO_TRUSTED_SYSTEM_PRINCIPALS",
)


def _clear_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in _ENV_NAMES:
        monkeypatch.delenv(name, raising=False)


def _set_database_environment(
    monkeypatch: pytest.MonkeyPatch, backend: str, tmp_path: Path
) -> None:
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", backend)
    if backend == "sqlite":
        monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    else:
        monkeypatch.setenv("OTAKUNEKO_POSTGRES_DSN", _POSTGRES_DSN)


def _enable_tmdb_agent(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTAKUNEKO_TMDB_READ_ALLOWED", "true")
    monkeypatch.setenv("OTAKUNEKO_TMDB_AGENT_ALLOWED", "true")
    monkeypatch.setenv("OTAKUNEKO_MCP_TMDB_URL", _TMDB_MCP_URL)
    monkeypatch.setenv("OTAKUNEKO_MCP_INTERNAL_SECRET", _INTERNAL_SECRET)


@pytest.mark.parametrize("backend", _BACKENDS)
def test_tmdb_agent_configuration_reaches_both_database_backends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, backend: str
) -> None:
    _clear_environment(monkeypatch)
    _set_database_environment(monkeypatch, backend, tmp_path)
    _enable_tmdb_agent(monkeypatch)

    config = BackendConfig.from_env()

    assert config.database_backend == backend
    assert config.tmdb_read_allowed is True
    assert config.tmdb_agent_allowed is True
    assert config.mcp_tmdb_url == _TMDB_MCP_URL
    assert tmdb_mcp_configured(config) is True


def test_tmdb_fields_are_identical_across_database_backends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _clear_environment(monkeypatch)
    _enable_tmdb_agent(monkeypatch)
    monkeypatch.setenv("OTAKUNEKO_TMDB_READ_ACCESS_TOKEN", _TMDB_ACCESS_TOKEN)

    configurations: dict[str, BackendConfig] = {}
    for backend in _BACKENDS:
        _set_database_environment(monkeypatch, backend, tmp_path)
        configurations[backend] = BackendConfig.from_env()

    for field_name in (
        "tmdb_read_allowed",
        "tmdb_read_access_token",
        "tmdb_agent_allowed",
        "mcp_tmdb_url",
        "mcp_internal_secret",
    ):
        assert getattr(configurations["sqlite"], field_name) == getattr(
            configurations["postgresql"], field_name
        )
    assert tmdb_mcp_configured(configurations["postgresql"]) is True


@pytest.mark.parametrize("backend", _BACKENDS)
def test_tmdb_agent_settings_default_off_for_both_database_backends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, backend: str
) -> None:
    _clear_environment(monkeypatch)
    _set_database_environment(monkeypatch, backend, tmp_path)

    config = BackendConfig.from_env()

    assert config.tmdb_read_allowed is False
    assert config.tmdb_agent_allowed is False
    assert config.mcp_tmdb_url is None
    assert tmdb_mcp_configured(config) is False


@pytest.mark.parametrize("backend", _BACKENDS)
def test_tmdb_agent_requires_read_license_on_both_database_backends(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, backend: str
) -> None:
    _clear_environment(monkeypatch)
    _set_database_environment(monkeypatch, backend, tmp_path)
    monkeypatch.setenv("OTAKUNEKO_TMDB_AGENT_ALLOWED", "true")

    with pytest.raises(
        ValueError,
        match="OTAKUNEKO_TMDB_AGENT_ALLOWED requires OTAKUNEKO_TMDB_READ_ALLOWED",
    ):
        BackendConfig.from_env()
