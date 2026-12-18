ALTER TABLE personal_memories
    ADD COLUMN assertion_origin TEXT NOT NULL DEFAULT 'unclassified'
        CHECK(assertion_origin IN ('user_statement','model_inference','unclassified'));

ALTER TABLE personal_memories
    ADD COLUMN validity_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(validity_json) AND json_type(validity_json)='object');

ALTER TABLE personal_memory_versions
    ADD COLUMN assertion_origin TEXT NOT NULL DEFAULT 'unclassified'
        CHECK(assertion_origin IN ('user_statement','model_inference','unclassified'));

ALTER TABLE personal_memory_versions
    ADD COLUMN validity_json TEXT NOT NULL DEFAULT '{}'
        CHECK(json_valid(validity_json) AND json_type(validity_json)='object');

ALTER TABLE personal_operation_receipts
    ADD COLUMN evidence_refs_json TEXT NOT NULL DEFAULT '[]'
        CHECK(json_valid(evidence_refs_json) AND json_type(evidence_refs_json)='array');
