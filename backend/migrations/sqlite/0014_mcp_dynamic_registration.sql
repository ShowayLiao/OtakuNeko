-- MCP dynamic registration: owner-scoped registrations, encrypted credentials,
-- discovered tool history, catalog revisions, per-run tool snapshots, OAuth state.

CREATE TABLE mcp_servers (
    server_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    display_name TEXT NOT NULL,
    endpoint TEXT NOT NULL,
    transport TEXT NOT NULL,
    auth_type TEXT NOT NULL,
    credential_ref TEXT,
    header_names TEXT NOT NULL CHECK(json_valid(header_names)),
    auth_status TEXT NOT NULL,
    enabled INTEGER NOT NULL,
    status TEXT NOT NULL,
    timeout_seconds REAL NOT NULL,
    config_revision INTEGER NOT NULL,
    discovery_revision INTEGER NOT NULL,
    last_error_code TEXT,
    last_checked_at TEXT,
    last_success_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(server_id),
    CHECK(length(server_id) BETWEEN 1 AND 64),
    CHECK(length(owner_id) BETWEEN 1 AND 128),
    CHECK(length(display_name) BETWEEN 1 AND 120),
    CHECK(length(endpoint) BETWEEN 1 AND 2048),
    CHECK(transport IN ('streamable_http')),
    CHECK(auth_type IN ('none','bearer','headers','oauth')),
    CHECK(auth_status IN ('not_configured','configured','authorized','reauth_required')),
    CHECK(enabled IN (0,1)),
    CHECK(status IN ('pending_verification','connecting','available','degraded','reauth_required','disabled','error')),
    CHECK(timeout_seconds > 0 AND timeout_seconds <= 120),
    CHECK(config_revision >= 1),
    CHECK(discovery_revision >= 0)
) STRICT;

CREATE INDEX mcp_servers_owner_idx ON mcp_servers(owner_id);

CREATE TABLE mcp_credentials (
    credential_id TEXT NOT NULL,
    ciphertext TEXT NOT NULL,
    key_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(credential_id),
    CHECK(length(credential_id) BETWEEN 1 AND 64),
    CHECK(length(ciphertext) BETWEEN 1 AND 65536),
    CHECK(length(key_version) BETWEEN 1 AND 32)
) STRICT;

CREATE TABLE mcp_server_tools (
    server_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    revision INTEGER NOT NULL,
    capability_id TEXT NOT NULL,
    capability_version TEXT NOT NULL,
    descriptor_hash TEXT NOT NULL,
    title TEXT,
    description TEXT NOT NULL,
    input_schema TEXT NOT NULL CHECK(json_valid(input_schema)),
    read_only_hint INTEGER,
    descriptor TEXT NOT NULL CHECK(json_valid(descriptor)),
    discovered_at TEXT NOT NULL,
    is_current INTEGER NOT NULL,
    PRIMARY KEY(server_id, tool_name, revision),
    FOREIGN KEY(server_id) REFERENCES mcp_servers(server_id) ON DELETE CASCADE,
    CHECK(length(tool_name) BETWEEN 1 AND 120),
    CHECK(revision >= 1),
    CHECK(length(capability_id) BETWEEN 1 AND 64),
    CHECK(length(descriptor_hash) = 64),
    CHECK(read_only_hint IS NULL OR read_only_hint IN (0,1)),
    CHECK(is_current IN (0,1))
) STRICT;

CREATE UNIQUE INDEX mcp_server_tools_current_idx
    ON mcp_server_tools(server_id, tool_name) WHERE is_current = 1;
CREATE UNIQUE INDEX mcp_server_tools_capability_current_idx
    ON mcp_server_tools(capability_id) WHERE is_current = 1;
CREATE INDEX mcp_server_tools_capability_revision_idx
    ON mcp_server_tools(capability_id, revision);

CREATE TABLE mcp_catalog_state (
    singleton INTEGER NOT NULL,
    revision INTEGER NOT NULL,
    descriptor_set_hash TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(singleton),
    CHECK(singleton = 1),
    CHECK(revision >= 0),
    CHECK(length(descriptor_set_hash) = 64)
) STRICT;

CREATE TABLE mcp_run_tool_snapshots (
    run_id TEXT NOT NULL,
    snapshot_id TEXT NOT NULL,
    catalog_revision INTEGER NOT NULL,
    descriptor_set_hash TEXT NOT NULL,
    snapshot TEXT NOT NULL CHECK(json_valid(snapshot)),
    created_at TEXT NOT NULL,
    PRIMARY KEY(run_id),
    CHECK(length(run_id) BETWEEN 1 AND 128),
    CHECK(length(snapshot_id) = 64),
    CHECK(catalog_revision >= 0),
    CHECK(length(descriptor_set_hash) = 64)
) STRICT;

CREATE TABLE mcp_oauth_clients (
    server_id TEXT NOT NULL,
    issuer TEXT NOT NULL,
    client_id TEXT NOT NULL,
    client_secret_ref TEXT,
    authorization_endpoint TEXT NOT NULL,
    token_endpoint TEXT NOT NULL,
    registration_endpoint TEXT,
    token_endpoint_auth_method TEXT NOT NULL,
    scopes TEXT NOT NULL CHECK(json_valid(scopes)),
    resource TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    PRIMARY KEY(server_id),
    FOREIGN KEY(server_id) REFERENCES mcp_servers(server_id) ON DELETE CASCADE,
    CHECK(length(server_id) BETWEEN 1 AND 64),
    CHECK(length(issuer) BETWEEN 1 AND 2048),
    CHECK(length(client_id) BETWEEN 1 AND 512),
    CHECK(length(authorization_endpoint) BETWEEN 1 AND 2048),
    CHECK(length(token_endpoint) BETWEEN 1 AND 2048)
) STRICT;

CREATE TABLE mcp_oauth_transactions (
    state TEXT NOT NULL,
    server_id TEXT NOT NULL,
    owner_id TEXT NOT NULL,
    code_verifier TEXT NOT NULL,
    redirect_uri TEXT NOT NULL,
    issuer TEXT,
    authorization_endpoint TEXT NOT NULL,
    token_endpoint TEXT NOT NULL,
    client_id TEXT NOT NULL,
    client_secret_ref TEXT,
    token_endpoint_auth_method TEXT NOT NULL,
    resource TEXT,
    scopes TEXT NOT NULL CHECK(json_valid(scopes)),
    expires_at TEXT NOT NULL,
    consumed_at TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY(state),
    FOREIGN KEY(server_id) REFERENCES mcp_servers(server_id) ON DELETE CASCADE,
    CHECK(length(state) BETWEEN 16 AND 128),
    CHECK(length(owner_id) BETWEEN 1 AND 128),
    CHECK(length(code_verifier) BETWEEN 43 AND 128),
    CHECK(length(redirect_uri) BETWEEN 1 AND 2048)
) STRICT;

CREATE INDEX mcp_oauth_transactions_server_idx ON mcp_oauth_transactions(server_id);
