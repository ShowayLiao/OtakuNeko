CREATE TABLE personal_information_types (
    type_id TEXT NOT NULL,
    type_version INTEGER NOT NULL CHECK(type_version > 0),
    owner_service TEXT NOT NULL CHECK(owner_service IN ('memory','goal','schedule')),
    payload_schema_json JSONB NOT NULL,
    allowed_operations_json JSONB NOT NULL,
    registered_tenant_id UUID NOT NULL,
    registered_by UUID NOT NULL,
    authorization_ref UUID NOT NULL,
    authorization_version INTEGER NOT NULL CHECK(authorization_version > 0),
    audit_ref UUID NOT NULL,
    registered_at TIMESTAMPTZ NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(type_id, type_version)
);

CREATE TABLE personal_sources (
    source_ref_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    owner_service TEXT NOT NULL CHECK(length(owner_service) > 0),
    source_kind TEXT NOT NULL CHECK(length(source_kind) > 0),
    source_id TEXT NOT NULL CHECK(length(source_id) > 0),
    source_version TEXT NOT NULL CHECK(length(source_version) > 0),
    access_scope TEXT NOT NULL CHECK(length(access_scope) > 0),
    occurred_at TIMESTAMPTZ,
    observed_at TIMESTAMPTZ NOT NULL,
    source_updated_at TIMESTAMPTZ,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, source_ref_id),
    UNIQUE(tenant_id, subject_ref, owner_service, source_kind, source_id, source_version)
);

CREATE TABLE personal_evidence (
    evidence_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    source_ref_id UUID NOT NULL,
    source_span_ref TEXT NOT NULL,
    relation TEXT NOT NULL CHECK(relation IN ('support','contradict','context')),
    excerpt_or_digest TEXT NOT NULL CHECK(length(excerpt_or_digest) > 0),
    valid_status TEXT NOT NULL CHECK(valid_status IN ('valid','review_required','invalidated')),
    version INTEGER NOT NULL CHECK(version > 0),
    registered_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, evidence_id),
    UNIQUE(tenant_id, subject_ref, source_ref_id, source_span_ref),
    FOREIGN KEY(tenant_id, subject_ref, source_ref_id)
        REFERENCES personal_sources(tenant_id, subject_ref, source_ref_id)
);

CREATE TABLE personal_memories (
    memory_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    type_id TEXT NOT NULL,
    type_version INTEGER NOT NULL,
    payload_json JSONB NOT NULL,
    applicability_json JSONB NOT NULL,
    source_refs_json JSONB NOT NULL,
    evidence_refs_json JSONB NOT NULL,
    verification_state TEXT NOT NULL CHECK(verification_state IN ('unverified','user_confirmed','review_required','retracted')),
    status TEXT NOT NULL CHECK(status IN ('active','revoked','superseded','expired')),
    version INTEGER NOT NULL CHECK(version > 0),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, memory_id),
    FOREIGN KEY(type_id, type_version)
        REFERENCES personal_information_types(type_id, type_version)
);

CREATE TABLE personal_memory_versions (
    memory_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    type_id TEXT NOT NULL,
    type_version INTEGER NOT NULL,
    payload_json JSONB NOT NULL,
    applicability_json JSONB NOT NULL,
    source_refs_json JSONB NOT NULL,
    evidence_refs_json JSONB NOT NULL,
    verification_state TEXT NOT NULL CHECK(verification_state IN ('unverified','user_confirmed','review_required','retracted')),
    status TEXT NOT NULL CHECK(status IN ('active','revoked','superseded','expired')),
    version INTEGER NOT NULL CHECK(version > 0),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    actor_ref UUID NOT NULL,
    authorization_ref UUID NOT NULL,
    authorization_version INTEGER NOT NULL CHECK(authorization_version > 0),
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, memory_id, version),
    UNIQUE(tenant_id, subject_ref, operation_key),
    FOREIGN KEY(tenant_id, subject_ref, memory_id)
        REFERENCES personal_memories(tenant_id, subject_ref, memory_id),
    FOREIGN KEY(type_id, type_version)
        REFERENCES personal_information_types(type_id, type_version)
);

CREATE TABLE personal_tasks (
    task_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    task_kind TEXT NOT NULL CHECK(length(task_kind) > 0),
    workflow_profile_ref TEXT NOT NULL,
    workflow_profile_version INTEGER NOT NULL CHECK(workflow_profile_version > 0),
    trigger_source TEXT NOT NULL CHECK(trigger_source IN ('user','event','schedule')),
    source_scope_json JSONB NOT NULL,
    exact_evidence_refs_json JSONB NOT NULL,
    authorization_ref UUID NOT NULL,
    authorization_version INTEGER NOT NULL CHECK(authorization_version > 0),
    budget_snapshot_json JSONB NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('queued','waiting_authorization','running','waiting_run','succeeded','failed','cancelled','skipped')),
    attempt INTEGER NOT NULL CHECK(attempt > 0),
    receipt_refs_json JSONB NOT NULL,
    linked_query_id UUID,
    linked_run_id UUID,
    result_ref TEXT,
    version INTEGER NOT NULL CHECK(version > 0),
    created_at TIMESTAMPTZ NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, task_id)
);

CREATE TABLE personal_operation_receipts (
    receipt_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    actor_ref UUID NOT NULL,
    authorization_ref UUID NOT NULL,
    authorization_version INTEGER NOT NULL CHECK(authorization_version > 0),
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    request_hash CHAR(64) NOT NULL,
    effect_id TEXT,
    memory_id UUID NOT NULL,
    memory_version INTEGER,
    submission_status TEXT NOT NULL CHECK(submission_status IN ('pending','committed')),
    submitted_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, receipt_id),
    UNIQUE(tenant_id, subject_ref, operation_key),
    CHECK((submission_status = 'pending' AND memory_version IS NULL AND effect_id IS NULL) OR
          (submission_status = 'committed' AND memory_version > 0 AND effect_id IS NOT NULL))
);

CREATE TABLE personal_forget_constraints (
    constraint_id UUID NOT NULL,
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    target_kind TEXT NOT NULL CHECK(target_kind IN ('memory','evidence','source','type')),
    target_id TEXT NOT NULL CHECK(length(target_id) > 0),
    target_version TEXT NOT NULL CHECK(length(target_version) > 0),
    scope TEXT NOT NULL CHECK(length(scope) > 0),
    operation_key TEXT NOT NULL CHECK(length(operation_key) > 0),
    version INTEGER NOT NULL CHECK(version > 0),
    created_at TIMESTAMPTZ NOT NULL,
    actor_ref UUID NOT NULL,
    authorization_ref UUID NOT NULL,
    authorization_version INTEGER NOT NULL CHECK(authorization_version > 0),
    delegation_ref UUID,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, constraint_id),
    UNIQUE(tenant_id, subject_ref, operation_key),
    UNIQUE(tenant_id, subject_ref, target_kind, target_id, target_version, scope)
);
