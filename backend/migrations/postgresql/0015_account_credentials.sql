-- External account credentials (OAuth tokens for bound external accounts).
-- Ciphertext is AES-256-GCM. The key lives outside the database and the
-- value is only ever decrypted inside the business service layer.

CREATE TABLE account_credentials (
    credential_id TEXT NOT NULL,
    ciphertext TEXT NOT NULL,
    key_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT account_credentials_pkey PRIMARY KEY (credential_id),
    CONSTRAINT account_credentials_id_length CHECK (length(credential_id) BETWEEN 1 AND 64),
    CONSTRAINT account_credentials_ciphertext_length CHECK (length(ciphertext) BETWEEN 1 AND 65536),
    CONSTRAINT account_credentials_key_version_length CHECK (length(key_version) = 8)
);