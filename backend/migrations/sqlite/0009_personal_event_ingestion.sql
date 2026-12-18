CREATE TABLE personal_source_event_progress (
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    owner_service TEXT NOT NULL CHECK(length(owner_service) > 0),
    event_id TEXT NOT NULL,
    source_kind TEXT NOT NULL CHECK(length(source_kind) > 0),
    source_id TEXT NOT NULL CHECK(length(source_id) > 0),
    source_version TEXT NOT NULL CHECK(length(source_version) > 0),
    outbox_sequence INTEGER NOT NULL CHECK(outbox_sequence > 0),
    subject_sequence INTEGER NOT NULL CHECK(subject_sequence > 0),
    event_status TEXT NOT NULL CHECK(event_status = 'consumed'),
    evidence_status TEXT NOT NULL CHECK(evidence_status IN (
        'registered','not_applicable','learning_disabled','source_unavailable',
        'source_version_changed','invalidated'
    )),
    evidence_id TEXT,
    analysis_status TEXT NOT NULL CHECK(analysis_status IN ('pending','complete','not_applicable')),
    consumed_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    PRIMARY KEY(tenant_id, subject_ref, owner_service, event_id),
    UNIQUE(tenant_id, subject_ref, owner_service, subject_sequence),
    FOREIGN KEY(tenant_id, subject_ref, evidence_id)
        REFERENCES personal_evidence(tenant_id, subject_ref, evidence_id),
    CHECK((evidence_status = 'registered' AND evidence_id IS NOT NULL
               AND analysis_status IN ('pending','complete')) OR
          (evidence_status <> 'registered' AND evidence_id IS NULL
               AND analysis_status = 'not_applicable'))
) STRICT;

CREATE TABLE personal_source_event_cursors (
    tenant_id TEXT NOT NULL,
    subject_ref TEXT NOT NULL,
    owner_service TEXT NOT NULL CHECK(length(owner_service) > 0),
    last_outbox_sequence INTEGER NOT NULL CHECK(last_outbox_sequence >= 0),
    last_subject_sequence INTEGER NOT NULL CHECK(last_subject_sequence >= 0),
    last_event_id TEXT,
    updated_at TEXT NOT NULL,
    audit_ref TEXT NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, owner_service),
    CHECK((last_outbox_sequence = 0 AND last_subject_sequence = 0 AND last_event_id IS NULL) OR
          (last_outbox_sequence > 0 AND last_subject_sequence > 0 AND last_event_id IS NOT NULL))
) STRICT;
