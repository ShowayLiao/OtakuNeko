-- User-supplied credential material for built-in data sources (for example the
-- TMDB API Read Access Token entered on the data-source settings page).
-- Ciphertext is AES-256-GCM. The key lives outside the database and the value
-- is only ever decrypted inside the business service layer.

CREATE TABLE source_credentials (
    credential_id TEXT PRIMARY KEY CHECK(length(credential_id) BETWEEN 1 AND 64),
    ciphertext TEXT NOT NULL CHECK(length(ciphertext) BETWEEN 1 AND 65536),
    key_version TEXT NOT NULL CHECK(length(key_version) = 8),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
