-- Personal-P7: goals, schedules, and their operation receipts.

CREATE TABLE personal_goals (
    goal_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    title TEXT NOT NULL CHECK(length(title) > 0),
    description TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL CHECK(status IN ('active','paused','completed','archived')),
    progress INTEGER NOT NULL CHECK(progress >= 0 AND progress <= 100),
    deadline_at TEXT,
    time_zone TEXT NOT NULL CHECK(length(time_zone) > 0),
    version INTEGER NOT NULL CHECK(version > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    PRIMARY KEY(tenant_id, subject_ref, goal_id)
) STRICT;

CREATE TABLE personal_goal_receipts (
    receipt_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    effect_id TEXT,
    goal_id TEXT NOT NULL,
    goal_version INTEGER,
    submission_status TEXT NOT NULL CHECK(submission_status IN ('pending','committed')),
    submitted_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, receipt_id),
    UNIQUE(tenant_id, subject_ref, operation_key),
    CHECK((submission_status = 'pending' AND goal_version IS NULL AND effect_id IS NULL) OR
          (submission_status = 'committed' AND goal_version > 0 AND effect_id IS NOT NULL))
) STRICT;

CREATE TABLE personal_schedules (
    schedule_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    title TEXT NOT NULL CHECK(length(title) > 0),
    schedule_kind TEXT NOT NULL CHECK(schedule_kind IN ('once','recurring')),
    starts_at TEXT NOT NULL,
    duration_minutes INTEGER NOT NULL CHECK(duration_minutes >= 1 AND duration_minutes <= 1440),
    time_zone TEXT NOT NULL CHECK(length(time_zone) > 0),
    repeat_rule TEXT,
    deadline_at TEXT,
    status TEXT NOT NULL CHECK(status IN ('scheduled','completed','cancelled')),
    goal_id TEXT,
    version INTEGER NOT NULL CHECK(version > 0),
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    PRIMARY KEY(tenant_id, subject_ref, schedule_id),
    CHECK((schedule_kind = 'once' AND repeat_rule IS NULL) OR (schedule_kind = 'recurring' AND repeat_rule IS NOT NULL))
) STRICT;

CREATE TABLE personal_schedule_receipts (
    receipt_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    effect_id TEXT,
    schedule_id TEXT NOT NULL,
    schedule_version INTEGER,
    submission_status TEXT NOT NULL CHECK(submission_status IN ('pending','committed')),
    submitted_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, receipt_id),
    UNIQUE(tenant_id, subject_ref, operation_key),
    CHECK((submission_status = 'pending' AND schedule_version IS NULL AND effect_id IS NULL) OR
          (submission_status = 'committed' AND schedule_version > 0 AND effect_id IS NOT NULL))
) STRICT;

CREATE TABLE personal_schedule_sync_receipts (
    receipt_id TEXT NOT NULL,
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    request_hash TEXT NOT NULL CHECK(length(request_hash) = 64),
    schedule_id TEXT NOT NULL,
    sync_target TEXT NOT NULL CHECK(sync_target IN ('media','calendar')),
    sync_status TEXT NOT NULL CHECK(sync_status IN ('requested')),
    requested_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, receipt_id),
    UNIQUE(tenant_id, subject_ref, operation_key)
) STRICT;
