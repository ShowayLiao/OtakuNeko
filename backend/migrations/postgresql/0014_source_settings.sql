-- Application-level data source settings (PostgreSQL).
-- Mirrors sqlite/0015_source_settings.sql: same columns, same semantics.
--
-- enabled and configuration are persisted per registered source (not per provider,
-- not per user).  The identity of a source stays a backend registration contract
-- and is therefore not stored here.  Configuration only carries schema-declared,
-- non-sensitive values and credentials are never written to this table.  revision
-- is the optimistic-concurrency token used by the management service.

CREATE TABLE source_settings (
    source_id TEXT PRIMARY KEY CHECK(char_length(source_id) BETWEEN 1 AND 128),
    enabled BOOLEAN NOT NULL,
    configuration JSONB NOT NULL CHECK(jsonb_typeof(configuration) = 'object'),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_at TIMESTAMPTZ NOT NULL
);
