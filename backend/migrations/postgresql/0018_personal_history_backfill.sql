-- Personal history backfill: a separate bounded cursor keeps pre-consent
-- transcript events away from the real-time ingestion cursor. The anchor
-- freezes the outbox position when history learning was authorized, so
-- disabling the setting stops all later backfill.
CREATE TABLE personal_history_backfill_cursors (
    tenant_id UUID NOT NULL,
    subject_ref UUID NOT NULL,
    owner_service TEXT NOT NULL,
    anchor_outbox_sequence INTEGER NOT NULL CHECK(anchor_outbox_sequence >= 0),
    anchor_settings_version INTEGER NOT NULL CHECK(anchor_settings_version > 0),
    last_outbox_sequence INTEGER NOT NULL CHECK(last_outbox_sequence >= 0),
    last_subject_sequence INTEGER NOT NULL CHECK(last_subject_sequence >= 0),
    last_event_id UUID,
    updated_at TIMESTAMPTZ NOT NULL,
    audit_ref UUID NOT NULL,
    schema_version TEXT NOT NULL CHECK(schema_version = '1.0'),
    PRIMARY KEY(tenant_id, subject_ref, owner_service),
    CHECK(last_outbox_sequence <= anchor_outbox_sequence),
    CHECK(
        (last_outbox_sequence = 0 AND last_subject_sequence = 0 AND last_event_id IS NULL)
        OR (
            last_outbox_sequence > 0
            AND last_subject_sequence > 0
            AND last_event_id IS NOT NULL
        )
    )
);
