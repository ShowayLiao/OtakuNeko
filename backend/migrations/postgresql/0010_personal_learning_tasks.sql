-- Personal-P5: learning settings, setting receipts, task query submissions, run outcomes, evidence progress.

CREATE TABLE personal_learning_settings (
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    online_enabled BOOLEAN NOT NULL,
    incremental_enabled BOOLEAN NOT NULL,
    dreaming_enabled BOOLEAN NOT NULL,
    historical_lookback_enabled BOOLEAN NOT NULL,
    external_sources_enabled BOOLEAN NOT NULL,
    informed_at TIMESTAMPTZ,
    background_budget_json JSONB NOT NULL,
    version INTEGER NOT NULL CHECK(version > 0),
    updated_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    PRIMARY KEY(tenant_id, subject_ref)
);

CREATE TABLE personal_learning_setting_receipts (
    receipt_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    request_hash CHAR(64) NOT NULL,
    settings_version INTEGER NOT NULL CHECK(settings_version > 0),
    settings_json JSONB NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, receipt_id),
    UNIQUE(tenant_id, subject_ref, operation_key),
    FOREIGN KEY(tenant_id, subject_ref) REFERENCES personal_learning_settings(tenant_id, subject_ref)
);

CREATE TABLE personal_task_query_submissions (
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    query_key TEXT NOT NULL CHECK(length(query_key) > 0),
    task_id UUID NOT NULL,
    query_id UUID,
    request_hash CHAR(64) NOT NULL,
    submitted_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, query_key),
    FOREIGN KEY(tenant_id, subject_ref, task_id) REFERENCES personal_tasks(tenant_id, subject_ref, task_id)
);

CREATE TABLE personal_run_outcomes (
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    run_id UUID NOT NULL,
    task_id UUID NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('terminal','waiting','unknown')),
    payload_json JSONB NOT NULL,
    observed_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, run_id),
    FOREIGN KEY(tenant_id, subject_ref, task_id) REFERENCES personal_tasks(tenant_id, subject_ref, task_id)
);

CREATE TABLE personal_evidence_progress (
    progress_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    task_id UUID NOT NULL,
    evidence_id UUID NOT NULL,
    evidence_version INTEGER NOT NULL CHECK(evidence_version > 0),
    source_ref_id UUID NOT NULL,
    analyzed_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, progress_id),
    UNIQUE(tenant_id, subject_ref, task_id, evidence_id),
    FOREIGN KEY(tenant_id, subject_ref, task_id) REFERENCES personal_tasks(tenant_id, subject_ref, task_id),
    FOREIGN KEY(tenant_id, subject_ref, evidence_id) REFERENCES personal_evidence(tenant_id, subject_ref, evidence_id)
);
