-- Personal-P5: learning settings, setting receipts, task query submissions, run outcomes, evidence progress.

CREATE TABLE personal_learning_settings (
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    online_enabled INTEGER NOT NULL CHECK(online_enabled IN (0,1)),
    incremental_enabled INTEGER NOT NULL CHECK(incremental_enabled IN (0,1)),
    dreaming_enabled INTEGER NOT NULL CHECK(dreaming_enabled IN (0,1)),
    historical_lookback_enabled INTEGER NOT NULL CHECK(historical_lookback_enabled IN (0,1)),
    external_sources_enabled INTEGER NOT NULL CHECK(external_sources_enabled IN (0,1)),
    informed_at TEXT,
    background_budget_json TEXT NOT NULL CHECK(json_valid(background_budget_json) AND json_type(background_budget_json) = 'object'),
    version INTEGER NOT NULL CHECK(version > 0),
    updated_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    PRIMARY KEY(tenant_id, subject_ref)
) STRICT;

CREATE TABLE personal_learning_setting_receipts (
    receipt_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    settings_version INTEGER NOT NULL CHECK(settings_version > 0),
    settings_json TEXT NOT NULL CHECK(json_valid(settings_json) AND json_type(settings_json) = 'object'),
    submitted_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, receipt_id),
    UNIQUE(tenant_id, subject_ref, operation_key),
    FOREIGN KEY(tenant_id, subject_ref) REFERENCES personal_learning_settings(tenant_id, subject_ref)
) STRICT;

CREATE TABLE personal_task_query_submissions (
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    query_key TEXT NOT NULL CHECK(length(query_key) > 0),
    task_id TEXT NOT NULL,
    query_id TEXT,
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    submitted_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, query_key),
    FOREIGN KEY(tenant_id, subject_ref, task_id) REFERENCES personal_tasks(tenant_id, subject_ref, task_id)
) STRICT;

CREATE TABLE personal_run_outcomes (
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('terminal','waiting','unknown')),
    payload_json TEXT NOT NULL CHECK(json_valid(payload_json) AND json_type(payload_json) = 'object'),
    observed_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, run_id),
    FOREIGN KEY(tenant_id, subject_ref, task_id) REFERENCES personal_tasks(tenant_id, subject_ref, task_id)
) STRICT;

CREATE TABLE personal_evidence_progress (
    progress_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    task_id TEXT NOT NULL,
    evidence_id TEXT NOT NULL,
    evidence_version INTEGER NOT NULL CHECK(evidence_version > 0),
    source_ref_id TEXT NOT NULL,
    analyzed_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, progress_id),
    UNIQUE(tenant_id, subject_ref, task_id, evidence_id),
    FOREIGN KEY(tenant_id, subject_ref, task_id) REFERENCES personal_tasks(tenant_id, subject_ref, task_id),
    FOREIGN KEY(tenant_id, subject_ref, evidence_id) REFERENCES personal_evidence(tenant_id, subject_ref, evidence_id)
) STRICT;
