"""Credential storage for user-registered MCP servers.

The generic AES-GCM machinery lives in
:mod:`otakuneko_infrastructure.credential_cipher` so business services (for
example external-account OAuth tokens) can reuse it without importing this MCP
module.  This module only supplies the MCP-specific key location, identifier
prefix and table.
"""

from __future__ import annotations

from pathlib import Path

from otakuneko_backend.config import BackendConfig
from otakuneko_infrastructure.credential_cipher import (
    CREDENTIAL_CIPHERTEXT_MAX_BYTES as CREDENTIAL_CIPHERTEXT_MAX_BYTES,
)
from otakuneko_infrastructure.credential_cipher import (
    CREDENTIAL_ID_MAX_LENGTH as CREDENTIAL_ID_MAX_LENGTH,
)
from otakuneko_infrastructure.credential_cipher import (
    CREDENTIAL_KEY_BYTES as CREDENTIAL_KEY_BYTES,
)
from otakuneko_infrastructure.credential_cipher import (
    CREDENTIAL_NONCE_BYTES as CREDENTIAL_NONCE_BYTES,
)
from otakuneko_infrastructure.credential_cipher import (
    CREDENTIAL_TOKEN_VERSION as CREDENTIAL_TOKEN_VERSION,
)
from otakuneko_infrastructure.credential_cipher import (
    CredentialCipher as _CredentialCipher,
)
from otakuneko_infrastructure.credential_cipher import (
    CredentialError as CredentialError,
)
from otakuneko_infrastructure.credential_cipher import (
    CredentialStoreDatabase as _CredentialStoreDatabase,
)
from otakuneko_infrastructure.credential_cipher import (
    EncryptedCredentialStore,
    load_key,
)
from otakuneko_infrastructure.credential_cipher import (
    new_credential_id as _new_credential_id,
)

CREDENTIAL_KEY_ENV = "OTAKUNEKO_MCP_CREDENTIAL_KEY"
CREDENTIAL_KEY_FILE_NAME = "mcp-credential.key"
CREDENTIAL_ID_PREFIX = "mcpcred_"
MCP_CREDENTIAL_TABLE = "mcp_credentials"


def new_credential_id(prefix: str = CREDENTIAL_ID_PREFIX) -> str:
    """Return a fresh credential identifier using the MCP prefix by default."""

    return _new_credential_id(prefix)


def credential_key_path(config: BackendConfig) -> Path:
    """Resolve the file that holds the MCP credential key."""

    data_dir = config.agent_data_dir
    if data_dir is None:
        if config.sqlite_path is None:
            raise CredentialError(
                "credential_key_missing",
                "OTAKUNEKO_MCP_CREDENTIAL_KEY is required when no local data directory exists",
            )
        data_dir = Path(config.sqlite_path).parent / "browser-agent"
    return Path(data_dir) / CREDENTIAL_KEY_FILE_NAME


class CredentialCipher(_CredentialCipher):
    """MCP credential cipher bound to the MCP key location."""

    @classmethod
    def load(cls, config: BackendConfig) -> CredentialCipher:
        """Load the configured key, creating the key file on first use."""

        return cls(
            key=load_key(
                env_names=(CREDENTIAL_KEY_ENV,),
                key_path=credential_key_path(config),
            )
        )


class CredentialStore(EncryptedCredentialStore):
    """Encrypt/decrypt MCP credential payloads and persist them in ``mcp_credentials``."""

    def __init__(self, database: _CredentialStoreDatabase, cipher: _CredentialCipher) -> None:
        super().__init__(
            database,
            cipher,
            table=MCP_CREDENTIAL_TABLE,
            id_prefix=CREDENTIAL_ID_PREFIX,
        )


__all__ = [
    "CREDENTIAL_CIPHERTEXT_MAX_BYTES",
    "CREDENTIAL_ID_MAX_LENGTH",
    "CREDENTIAL_ID_PREFIX",
    "CREDENTIAL_KEY_BYTES",
    "CREDENTIAL_KEY_ENV",
    "CREDENTIAL_KEY_FILE_NAME",
    "CREDENTIAL_NONCE_BYTES",
    "CREDENTIAL_TOKEN_VERSION",
    "MCP_CREDENTIAL_TABLE",
    "CredentialCipher",
    "CredentialError",
    "CredentialStore",
    "credential_key_path",
    "new_credential_id",
]
