-- Managed attachments for structured composer messages. Bytes live in the
-- attachment data directory keyed by the server-generated attachment id. This
-- table only carries owner-scoped metadata and lifecycle state. Message links
-- are kept separate from content so removing a draft only drops its links while
-- an attachment already referenced from history stays alive.
CREATE TABLE attachments (
    attachment_id TEXT NOT NULL PRIMARY KEY,
    owner_ref TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    filename TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes BIGINT NOT NULL CHECK(size_bytes > 0),
    sha256 TEXT NOT NULL,
    status TEXT NOT NULL CHECK(
        status IN ('uploading', 'processing', 'ready', 'failed', 'cancelled')
    ),
    failure_reason TEXT,
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL
);

CREATE INDEX attachments_owner_status_idx
    ON attachments(tenant_id, owner_ref, status);

CREATE TABLE attachment_links (
    attachment_id TEXT NOT NULL
        REFERENCES attachments(attachment_id) ON DELETE CASCADE,
    run_id TEXT NOT NULL,
    entry_id TEXT NOT NULL,
    owner_ref TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY(attachment_id, run_id, entry_id)
);

CREATE INDEX attachment_links_run_idx
    ON attachment_links(tenant_id, owner_ref, run_id);
