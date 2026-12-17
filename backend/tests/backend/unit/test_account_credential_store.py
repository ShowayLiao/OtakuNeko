from __future__ import annotations

import base64
import secrets

import pytest

from otakuneko_infrastructure.account_credential_store import (
    ACCOUNT_CREDENTIAL_KEY_ENV,
    account_credential_key_configured,
    load_account_cipher,
)
from otakuneko_infrastructure.credential_cipher import (
    CREDENTIAL_KEY_BYTES,
    CredentialError,
)


def test_env_key_alone_supports_deployments_without_data_dir(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    key = secrets.token_bytes(CREDENTIAL_KEY_BYTES)
    monkeypatch.setenv(ACCOUNT_CREDENTIAL_KEY_ENV, base64.urlsafe_b64encode(key).decode("ascii"))

    assert account_credential_key_configured() is True
    cipher = load_account_cipher(None)

    payload = cipher.encrypt({"refresh_token": "secret"})
    assert cipher.decrypt(payload) == {"refresh_token": "secret"}


def test_missing_env_key_without_data_dir_is_actionable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv(ACCOUNT_CREDENTIAL_KEY_ENV, raising=False)

    assert account_credential_key_configured() is False
    with pytest.raises(CredentialError) as error:
        load_account_cipher(None)
    assert error.value.code == "credential_key_missing"
