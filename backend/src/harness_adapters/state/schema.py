"""SQLite schema for Harness-owned runtime state only."""

SCHEMA_VERSION = 18

SCHEMA_V1 = (
    """CREATE TABLE runs (
        run_id TEXT PRIMARY KEY,
        state_version INTEGER NOT NULL CHECK (state_version > 0),
        status TEXT NOT NULL,
        state_json TEXT NOT NULL
    )""",
    """CREATE TABLE runtime_events (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL CHECK (sequence > 0),
        event_id TEXT NOT NULL,
        event_json TEXT NOT NULL,
        PRIMARY KEY (run_id, sequence),
        UNIQUE (run_id, event_id)
    )""",
    """CREATE TABLE steps (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        step_id TEXT NOT NULL,
        step_json TEXT NOT NULL,
        PRIMARY KEY (run_id, step_id)
    )""",
    """CREATE TABLE invocation_intents (
        invocation_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        intent_json TEXT NOT NULL
    )""",
    """CREATE TABLE invocation_results (
        invocation_id TEXT PRIMARY KEY REFERENCES invocation_intents(invocation_id)
            ON DELETE CASCADE,
        result_json TEXT NOT NULL
    )""",
    """CREATE TABLE run_results (
        run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
        result_json TEXT NOT NULL,
        final_answer_json TEXT
    )""",
    """CREATE TABLE cancel_receipts (
        command_id TEXT PRIMARY KEY,
        command_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        receipt_json TEXT NOT NULL
    )""",
    """CREATE TABLE run_owners (
        run_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL
    )""",
    """CREATE TABLE run_admissions (
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES run_owners(run_id),
        PRIMARY KEY (tenant_id, principal_id, session_id, request_id)
    )""",
    """CREATE TABLE session_slots (
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        active_run_id TEXT NOT NULL REFERENCES run_owners(run_id),
        PRIMARY KEY (tenant_id, principal_id, session_id)
    )""",
)

SCHEMA_V2 = (
    """CREATE TABLE checkpoints (
        run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
        state_version INTEGER NOT NULL CHECK (state_version > 0),
        last_durable_sequence INTEGER NOT NULL CHECK (last_durable_sequence >= 0),
        checksum TEXT NOT NULL,
        checkpoint_json TEXT NOT NULL
    )""",
)

SCHEMA_V3 = (
    """CREATE TABLE approvals (
        approval_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        approval_json TEXT NOT NULL
    )""",
    """CREATE TABLE approval_command_receipts (
        command_id TEXT PRIMARY KEY,
        approval_id TEXT NOT NULL REFERENCES approvals(approval_id) ON DELETE CASCADE,
        command_digest TEXT NOT NULL,
        receipt_json TEXT NOT NULL
    )""",
)

SCHEMA_V4 = (
    "ALTER TABLE run_owners ADD COLUMN principal_kind TEXT NOT NULL DEFAULT 'user'",
    "ALTER TABLE run_owners ADD COLUMN authorization_subject_ref TEXT",
    "ALTER TABLE run_owners ADD COLUMN delegation_ref TEXT",
    "UPDATE run_owners SET authorization_subject_ref = principal_id "
    "WHERE authorization_subject_ref IS NULL AND principal_kind = 'user'",
)

SCHEMA_V5 = (
    """CREATE TABLE session_admissions_v2 (
        run_id TEXT PRIMARY KEY REFERENCES run_owners(run_id),
        phase TEXT NOT NULL CHECK (
            phase IN ('reserved', 'user_recorded', 'run_created', 'admission_failed')
        ),
        history_version INTEGER CHECK (history_version >= 0),
        history_refs_json TEXT,
        failure_code TEXT,
        CHECK (
            (history_version IS NULL AND history_refs_json IS NULL)
            OR (history_version IS NOT NULL AND history_refs_json IS NOT NULL)
        )
    )""",
)

SCHEMA_V6 = (
    """CREATE TABLE loop_facts (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        fact_sequence INTEGER NOT NULL CHECK (fact_sequence > 0),
        fact_id TEXT NOT NULL,
        fact_type TEXT NOT NULL,
        fact_digest TEXT NOT NULL,
        fact_json TEXT NOT NULL,
        PRIMARY KEY (run_id, fact_sequence),
        UNIQUE (run_id, fact_id)
    )""",
)

SCHEMA_V7 = (
    """CREATE TABLE task_queries (
        queue_order INTEGER PRIMARY KEY AUTOINCREMENT,
        query_id TEXT NOT NULL UNIQUE,
        tenant_id TEXT NOT NULL,
        producer_id TEXT NOT NULL,
        authorization_subject_ref TEXT NOT NULL,
        submission_key TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        status TEXT NOT NULL,
        priority INTEGER NOT NULL,
        mutex_key TEXT,
        run_id TEXT UNIQUE REFERENCES runs(run_id),
        authority_json TEXT NOT NULL,
        request_json TEXT NOT NULL,
        receipt_json TEXT NOT NULL,
        UNIQUE (tenant_id, producer_id, authorization_subject_ref, submission_key)
    )""",
    "CREATE INDEX task_queries_dispatch_order "
    "ON task_queries(status, priority DESC, queue_order ASC)",
)

SCHEMA_V8 = (
    "ALTER TABLE task_queries ADD COLUMN status_version INTEGER NOT NULL DEFAULT 1 "
    "CHECK (status_version > 0)",
    "ALTER TABLE task_queries ADD COLUMN failure_code TEXT",
    "ALTER TABLE task_queries ADD COLUMN task_run_start_json TEXT",
)

SCHEMA_V9 = (
    """CREATE TABLE resume_command_receipts (
        command_id TEXT PRIMARY KEY,
        command_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        receipt_json TEXT NOT NULL
    )""",
)

SCHEMA_V10 = (
    """CREATE TABLE provider_continuations (
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        model_call_id TEXT NOT NULL,
        ref TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        protocol TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        tool_call_ids_json TEXT NOT NULL,
        payload_digest TEXT NOT NULL,
        PRIMARY KEY (run_id, model_call_id)
    )""",
)

SCHEMA_V11 = (
    """CREATE TABLE questions (
        question_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        question_json TEXT NOT NULL
    )""",
    """CREATE TABLE user_input_command_receipts (
        command_id TEXT PRIMARY KEY,
        question_id TEXT NOT NULL REFERENCES questions(question_id) ON DELETE CASCADE,
        command_digest TEXT NOT NULL,
        receipt_json TEXT NOT NULL
    )""",
)

SCHEMA_V12 = (
    """CREATE TABLE session_deletions (
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        PRIMARY KEY (tenant_id, principal_id, session_id)
    )""",
)

SCHEMA_V13 = (
    """CREATE TABLE recovery_attempts (
        run_id TEXT PRIMARY KEY REFERENCES runs(run_id) ON DELETE CASCADE,
        attempts INTEGER NOT NULL CHECK (attempts > 0),
        max_attempts INTEGER NOT NULL CHECK (max_attempts > 0),
        policy_version TEXT NOT NULL,
        progress_digest TEXT NOT NULL,
        last_error_code TEXT,
        updated_at TEXT NOT NULL,
        schema_version INTEGER NOT NULL
    )""",
    """CREATE TABLE journal_leases (
        name TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        claimed_at REAL NOT NULL,
        expires_at REAL NOT NULL,
        version INTEGER NOT NULL CHECK (version > 0)
    )""",
)

SCHEMA_V14 = ("ALTER TABLE run_admissions ADD COLUMN request_json TEXT",)

SCHEMA_V15 = (
    """CREATE TABLE tool_result_artifacts (
        artifact_ref TEXT PRIMARY KEY,
        run_id TEXT NOT NULL,
        invocation_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        capture_reason TEXT NOT NULL,
        media_type TEXT NOT NULL,
        byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
        sha256 TEXT NOT NULL,
        preview TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL
    )""",
    """CREATE INDEX tool_result_artifacts_run
        ON tool_result_artifacts(run_id)""",
    """CREATE INDEX tool_result_artifacts_owner
        ON tool_result_artifacts(tenant_id, principal_id)""",
)

SCHEMA_V16 = (
    # Last state-commit timestamp, so global projections never have to parse
    # state_json or scan the whole runs table to order activity.
    "ALTER TABLE runs ADD COLUMN updated_at TEXT",
    "CREATE INDEX runs_updated_at ON runs(updated_at)",
    # Owner-scoped lookup of the Runs of a Session.
    "CREATE INDEX run_owners_owner_session ON run_owners(tenant_id, principal_id, session_id)",
    # Transactional outbox for globally observable Run lifecycle changes.
    """CREATE TABLE run_state_outbox (
        sequence INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id TEXT NOT NULL UNIQUE,
        event_type TEXT NOT NULL,
        source TEXT NOT NULL,
        subject_id TEXT NOT NULL,
        session_id TEXT,
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        occurred_at TEXT NOT NULL,
        payload_json TEXT NOT NULL
    )""",
    """CREATE INDEX run_state_outbox_owner_sequence
        ON run_state_outbox(tenant_id, principal_id, sequence)""",
    """CREATE INDEX run_state_outbox_owner_subject
        ON run_state_outbox(tenant_id, principal_id, subject_id, sequence)""",
    """CREATE INDEX run_state_outbox_owner_session
        ON run_state_outbox(tenant_id, principal_id, session_id, sequence)""",
)

SCHEMA_V17 = (
    # Content addressing must not collapse ownership: the same bytes captured by two Runs
    # are two Artifacts. Rebuild the table with (run_id, artifact_ref) as the identity so a
    # second Run never reuses (or later loses) the first Run's row. Existing rows keep their
    # original Run and stay readable.
    """CREATE TABLE tool_result_artifacts_v17 (
        artifact_ref TEXT NOT NULL,
        run_id TEXT NOT NULL,
        invocation_id TEXT NOT NULL,
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        capture_reason TEXT NOT NULL,
        media_type TEXT NOT NULL,
        byte_size INTEGER NOT NULL CHECK (byte_size >= 0),
        sha256 TEXT NOT NULL,
        preview TEXT NOT NULL,
        content TEXT NOT NULL,
        created_at TEXT NOT NULL,
        PRIMARY KEY (run_id, artifact_ref)
    )""",
    """INSERT INTO tool_result_artifacts_v17 (
           artifact_ref, run_id, invocation_id, tenant_id, principal_id,
           capture_reason, media_type, byte_size, sha256, preview, content, created_at
       )
       SELECT artifact_ref, run_id, invocation_id, tenant_id, principal_id,
              capture_reason, media_type, byte_size, sha256, preview, content, created_at
       FROM tool_result_artifacts""",
    "DROP TABLE tool_result_artifacts",
    "ALTER TABLE tool_result_artifacts_v17 RENAME TO tool_result_artifacts",
    """CREATE INDEX tool_result_artifacts_run
        ON tool_result_artifacts(run_id)""",
    """CREATE INDEX tool_result_artifacts_owner
        ON tool_result_artifacts(tenant_id, principal_id)""",
)

SCHEMA_V18 = (
    # Idempotent pause commands: one durable receipt per command_id, written
    # before the Runtime commits the pause wait.
    """CREATE TABLE pause_command_receipts (
        command_id TEXT PRIMARY KEY,
        command_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES runs(run_id) ON DELETE CASCADE,
        receipt_json TEXT NOT NULL
    )""",
)

__all__ = [
    "SCHEMA_V1",
    "SCHEMA_V2",
    "SCHEMA_V3",
    "SCHEMA_V4",
    "SCHEMA_V5",
    "SCHEMA_V6",
    "SCHEMA_V7",
    "SCHEMA_V8",
    "SCHEMA_V9",
    "SCHEMA_V10",
    "SCHEMA_V11",
    "SCHEMA_V12",
    "SCHEMA_V13",
    "SCHEMA_V14",
    "SCHEMA_V15",
    "SCHEMA_V16",
    "SCHEMA_V17",
    "SCHEMA_V18",
    "SCHEMA_VERSION",
]
