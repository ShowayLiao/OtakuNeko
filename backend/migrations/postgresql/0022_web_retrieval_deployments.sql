-- Owner-managed web retrieval configuration for a local installation.
--
-- The deployment row holds only non-secret facts (parameters, enablement and
-- the revision used for optimistic concurrency). Credential material lives in
-- web_retrieval_credentials as AES-256-GCM ciphertext, and the encryption key
-- is created automatically outside the database, so the owner never has to edit
-- environment variables or provide a master key.

CREATE TABLE web_retrieval_deployments (
    deployment_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    enabled BOOLEAN NOT NULL,
    params_json TEXT NOT NULL,
    revision BIGINT NOT NULL,
    credential_id TEXT,
    last_outcome_json TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT web_retrieval_deployments_pkey PRIMARY KEY (deployment_id),
    CONSTRAINT web_retrieval_deployments_identity_key UNIQUE (tenant_id, owner_id, purpose),
    CONSTRAINT web_retrieval_deployments_purpose_check CHECK (purpose = 'web_retrieval'),
    CONSTRAINT web_retrieval_deployments_revision_check CHECK (revision >= 1),
    CONSTRAINT web_retrieval_deployments_id_length CHECK (length(deployment_id) BETWEEN 1 AND 64),
    CONSTRAINT web_retrieval_deployments_params_length CHECK (length(params_json) BETWEEN 2 AND 4096),
    CONSTRAINT web_retrieval_deployments_credential_length CHECK (
        credential_id IS NULL OR length(credential_id) BETWEEN 1 AND 64
    ),
    CONSTRAINT web_retrieval_deployments_outcome_length CHECK (
        last_outcome_json IS NULL OR length(last_outcome_json) BETWEEN 2 AND 1024
    )
);

CREATE TABLE web_retrieval_credentials (
    credential_id TEXT NOT NULL,
    ciphertext TEXT NOT NULL,
    key_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    CONSTRAINT web_retrieval_credentials_pkey PRIMARY KEY (credential_id),
    CONSTRAINT web_retrieval_credentials_id_length CHECK (length(credential_id) BETWEEN 1 AND 64),
    CONSTRAINT web_retrieval_credentials_ciphertext_length CHECK (
        length(ciphertext) BETWEEN 1 AND 65536
    ),
    CONSTRAINT web_retrieval_credentials_key_version_length CHECK (length(key_version) = 8)
);
