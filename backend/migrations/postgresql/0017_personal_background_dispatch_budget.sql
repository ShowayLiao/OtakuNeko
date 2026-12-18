-- Personal learning dispatch budget: one UTC-day counter and one stable-task
-- reservation prevent retries and concurrent coordinators from spending twice.
CREATE TABLE personal_background_dispatch_counters (
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    utc_date DATE NOT NULL,
    dispatched_runs INTEGER NOT NULL CHECK(dispatched_runs >= 0),
    version INTEGER NOT NULL CHECK(version > 0),
    updated_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    PRIMARY KEY(tenant_id, subject_ref, utc_date)
);

CREATE TABLE personal_background_dispatch_reservations (
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    task_id UUID NOT NULL,
    utc_date DATE NOT NULL,
    settings_version INTEGER NOT NULL CHECK(settings_version > 0),
    query_key TEXT NOT NULL CHECK(length(query_key) > 0),
    source_scope_json JSONB NOT NULL,
    evidence_refs_json JSONB NOT NULL,
    reserved_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, task_id),
    FOREIGN KEY(tenant_id, subject_ref, task_id)
        REFERENCES personal_tasks(tenant_id, subject_ref, task_id)
);
