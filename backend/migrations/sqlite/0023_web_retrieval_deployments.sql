-- Owner-managed web retrieval configuration for a local installation.
--
-- The deployment row holds only non-secret facts (parameters, enablement and
-- the revision used for optimistic concurrency). Credential material lives in
-- web_retrieval_credentials as AES-256-GCM ciphertext, and the encryption key
-- is created automatically outside the database, so the owner never has to edit
-- environment variables or provide a master key.

CREATE TABLE web_retrieval_deployments (
    deployment_id TEXT PRIMARY KEY CHECK(length(deployment_id) BETWEEN 1 AND 64),
    tenant_id TEXT NOT NULL CHECK(length(tenant_id) BETWEEN 1 AND 128),
    owner_id TEXT NOT NULL CHECK(length(owner_id) BETWEEN 1 AND 128),
    purpose TEXT NOT NULL CHECK(purpose = 'web_retrieval'),
    enabled INTEGER NOT NULL CHECK(enabled IN (0, 1)),
    params_json TEXT NOT NULL CHECK(length(params_json) BETWEEN 2 AND 4096),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    credential_id TEXT CHECK(credential_id IS NULL OR length(credential_id) BETWEEN 1 AND 64),
    last_outcome_json TEXT CHECK(last_outcome_json IS NULL OR length(last_outcome_json) BETWEEN 2 AND 1024),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE (tenant_id, owner_id, purpose)
) STRICT;

CREATE TABLE web_retrieval_credentials (
    credential_id TEXT PRIMARY KEY CHECK(length(credential_id) BETWEEN 1 AND 64),
    ciphertext TEXT NOT NULL CHECK(length(ciphertext) BETWEEN 1 AND 65536),
    key_version TEXT NOT NULL CHECK(length(key_version) = 8),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
) STRICT;
