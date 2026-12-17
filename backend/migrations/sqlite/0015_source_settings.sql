-- Application-level data source settings.
--
-- enabled and configuration are persisted per registered source (not per provider,
-- not per user).  The identity of a source (provider_id, kind, capabilities, auth
-- contract) stays a backend registration contract and is therefore not stored here.
-- Configuration only carries schema-declared, non-sensitive values and credentials
-- are never written to this table.  revision is the optimistic-concurrency token
-- used by the management service (compare-and-swap on every write).
--
-- This migration is additive.  The deployment environment keeps providing the
-- initial default until the first row is persisted, so upgrading never overwrites
-- an existing user-managed configuration.

CREATE TABLE source_settings (
    source_id TEXT PRIMARY KEY CHECK(length(source_id) BETWEEN 1 AND 128),
    enabled INTEGER NOT NULL CHECK(enabled IN (0,1)),
    configuration TEXT NOT NULL
        CHECK(json_valid(configuration) AND json_type(configuration) = 'object'),
    revision INTEGER NOT NULL CHECK(revision >= 1),
    updated_at TEXT NOT NULL
) STRICT;
