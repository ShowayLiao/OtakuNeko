"""Regression tests for the archive download trusted-host defaults."""

from __future__ import annotations

from pathlib import Path

import pytest

from otakuneko_backend.config import DEFAULT_ARCHIVE_TRUSTED_HOSTS, BackendConfig
from otakuneko_services.archive_datasets import DEFAULT_TRUSTED_HOSTS

GITHUB_RELEASE_CDN = "release-assets.githubusercontent.com"


def test_archive_trusted_host_defaults_include_github_release_cdn() -> None:
    assert GITHUB_RELEASE_CDN in DEFAULT_ARCHIVE_TRUSTED_HOSTS
    assert GITHUB_RELEASE_CDN in DEFAULT_TRUSTED_HOSTS


def test_backend_config_from_env_trusts_github_release_cdn_by_default(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("OTAKUNEKO_DB_BACKEND", "sqlite")
    monkeypatch.setenv("OTAKUNEKO_SQLITE_PATH", str(tmp_path / "business.sqlite3"))
    monkeypatch.delenv("OTAKUNEKO_CATALOG_ARCHIVE_TRUSTED_HOSTS", raising=False)

    config = BackendConfig.from_env()

    assert GITHUB_RELEASE_CDN in config.catalog_archive_trusted_hosts
