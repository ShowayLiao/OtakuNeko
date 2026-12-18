-- User-supplied credential material for built-in data sources (for example the
-- TMDB API Read Access Token entered on the data-source settings page).
-- Ciphertext is AES-256-GCM. The key lives outside the database and the value
-- is only ever decrypted inside the business service layer.

CREATE TABLE source_credentials (
    credential_id TEXT NOT NULL,
    ciphertext TEXT NOT NULL,
    key_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT source_credentials_pkey PRIMARY KEY (credential_id),
    CONSTRAINT source_credentials_id_length CHECK (length(credential_id) BETWEEN 1 AND 64),
    CONSTRAINT source_credentials_ciphertext_length CHECK (length(ciphertext) BETWEEN 1 AND 65536),
    CONSTRAINT source_credentials_key_version_length CHECK (length(key_version) = 8)
);
