ALTER TABLE personal_memories
    ADD COLUMN assertion_origin TEXT NOT NULL DEFAULT 'unclassified'
        CHECK(assertion_origin IN ('user_statement','model_inference','unclassified')),
    ADD COLUMN validity_json JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK(jsonb_typeof(validity_json)='object');

ALTER TABLE personal_memory_versions
    ADD COLUMN assertion_origin TEXT NOT NULL DEFAULT 'unclassified'
        CHECK(assertion_origin IN ('user_statement','model_inference','unclassified')),
    ADD COLUMN validity_json JSONB NOT NULL DEFAULT '{}'::jsonb
        CHECK(jsonb_typeof(validity_json)='object');

ALTER TABLE personal_operation_receipts
    ADD COLUMN evidence_refs_json JSONB NOT NULL DEFAULT '[]'::jsonb
        CHECK(jsonb_typeof(evidence_refs_json)='array');
