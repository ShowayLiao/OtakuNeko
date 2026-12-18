from __future__ import annotations

from pathlib import Path

import pytest

from harness_host.env_file import EnvFileError, load_env_file
from harness_host.model_injection import (
    API_KEY_ENV,
    ENDPOINT_ENV,
    MODEL_ENV,
    load_external_model_settings,
)


def test_env_file_loads_defaults_without_overriding_process_values(tmp_path: Path) -> None:
    path = tmp_path / ".env"
    path.write_text(
        "# local secrets\n"
        "export HARNESS_MODEL_ENDPOINT='https://provider.example/v1/chat/completions'\n"
        'HARNESS_MODEL_NAME="fixture-model"\n'
        "HARNESS_MODEL_API_KEY=file-key\n"
        "EXISTING=file-value\n",
        encoding="utf-8",
    )
    environ = {"EXISTING": "process-value"}
    assert load_env_file(path, environ=environ) is True
    assert environ["EXISTING"] == "process-value"
    assert environ[ENDPOINT_ENV] == "https://provider.example/v1/chat/completions"
    assert environ[MODEL_ENV] == "fixture-model"
    assert environ[API_KEY_ENV] == "file-key"

    settings = load_external_model_settings(environ)
    assert settings is not None
    assert "file-key" not in repr(settings)


def test_env_file_missing_is_optional_and_invalid_line_is_safe(tmp_path: Path) -> None:
    assert load_env_file(tmp_path / "missing.env", environ={}) is False
    bad = tmp_path / "bad.env"
    bad.write_text("not-an-assignment-with-secret\n", encoding="utf-8")
    with pytest.raises(EnvFileError, match="line 1"):
        load_env_file(bad, environ={})
