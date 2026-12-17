-- Personal learning dispatch budget: one UTC-day counter and one stable-task
-- reservation prevent retries and concurrent coordinators from spending twice.
CREATE TABLE personal_background_dispatch_counters (
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    utc_date TEXT NOT NULL CHECK(length(utc_date) = 10),
    dispatched_runs INTEGER NOT NULL CHECK(dispatched_runs >= 0),
    version INTEGER NOT NULL CHECK(version > 0),
    updated_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    PRIMARY KEY(tenant_id, subject_ref, utc_date)
) STRICT;

CREATE TABLE personal_background_dispatch_reservations (
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    task_id TEXT NOT NULL,
    utc_date TEXT NOT NULL CHECK(length(utc_date) = 10),
    settings_version INTEGER NOT NULL CHECK(settings_version > 0),
    query_key TEXT NOT NULL CHECK(length(query_key) > 0),
    source_scope_json TEXT NOT NULL CHECK(json_valid(source_scope_json)),
    evidence_refs_json TEXT NOT NULL CHECK(json_valid(evidence_refs_json)),
    reserved_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, task_id),
    FOREIGN KEY(tenant_id, subject_ref, task_id)
        REFERENCES personal_tasks(tenant_id, subject_ref, task_id)
) STRICT;
