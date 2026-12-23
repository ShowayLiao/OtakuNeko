"""PostgreSQL v1 baseline schema for the ``harness_journal`` logical schema.

Matches SQLite ``schema.py`` v18 table-for-table (26 tables). Columns whose
exact text bytes participate in digests, checksums, or canonical replay remain
``TEXT`` so PostgreSQL JSONB canonicalization never breaks contract hashes.
"""

from __future__ import annotations

HARNESS_JOURNAL_SCHEMA = "harness_journal"
HARNESS_JOURNAL_SCHEMA_VERSION = 1

_S = HARNESS_JOURNAL_SCHEMA

HARNESS_JOURNAL_BASELINE_STATEMENTS: tuple[str, ...] = (
    f"""CREATE TABLE IF NOT EXISTS {_S}.runs (
        run_id TEXT PRIMARY KEY,
        state_version INTEGER NOT NULL CHECK (state_version > 0),
        status TEXT NOT NULL,
        state_json TEXT NOT NULL,
        updated_at TEXT
    )""",
    f"CREATE INDEX IF NOT EXISTS runs_updated_at ON {_S}.runs(updated_at)",
    f"""CREATE TABLE IF NOT EXISTS {_S}.runtime_events (
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        sequence INTEGER NOT NULL CHECK (sequence > 0),
        event_id TEXT NOT NULL,
        event_json TEXT NOT NULL,
        PRIMARY KEY (run_id, sequence),
        UNIQUE (run_id, event_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.steps (
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        step_id TEXT NOT NULL,
        step_json TEXT NOT NULL,
        PRIMARY KEY (run_id, step_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.invocation_intents (
        invocation_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        intent_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.invocation_results (
        invocation_id TEXT PRIMARY KEY REFERENCES {_S}.invocation_intents(invocation_id)
            ON DELETE CASCADE,
        result_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.run_results (
        run_id TEXT PRIMARY KEY REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        result_json TEXT NOT NULL,
        final_answer_json TEXT
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.cancel_receipts (
        command_id TEXT PRIMARY KEY,
        command_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        receipt_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.pause_command_receipts (
        command_id TEXT PRIMARY KEY,
        command_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        receipt_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.resume_command_receipts (
        command_id TEXT PRIMARY KEY,
        command_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        receipt_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.run_owners (
        run_id TEXT PRIMARY KEY,
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        principal_kind TEXT NOT NULL DEFAULT 'user',
        authorization_subject_ref TEXT,
        delegation_ref TEXT
    )""",
    f"""CREATE INDEX IF NOT EXISTS run_owners_owner_session
        ON {_S}.run_owners(tenant_id, principal_id, session_id)""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.run_admissions (
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        request_id TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        run_id TEXT NOT NULL REFERENCES {_S}.run_owners(run_id),
        request_json TEXT,
        PRIMARY KEY (tenant_id, principal_id, session_id, request_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.session_slots (
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        active_run_id TEXT NOT NULL REFERENCES {_S}.run_owners(run_id),
        PRIMARY KEY (tenant_id, principal_id, session_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.session_admissions_v2 (
        run_id TEXT PRIMARY KEY REFERENCES {_S}.run_owners(run_id),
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
    f"""CREATE TABLE IF NOT EXISTS {_S}.checkpoints (
        run_id TEXT PRIMARY KEY REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        state_version INTEGER NOT NULL CHECK (state_version > 0),
        last_durable_sequence INTEGER NOT NULL CHECK (last_durable_sequence >= 0),
        checksum TEXT NOT NULL,
        checkpoint_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.approvals (
        approval_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        approval_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.approval_command_receipts (
        command_id TEXT PRIMARY KEY,
        approval_id TEXT NOT NULL REFERENCES {_S}.approvals(approval_id) ON DELETE CASCADE,
        command_digest TEXT NOT NULL,
        receipt_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.loop_facts (
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        fact_sequence INTEGER NOT NULL CHECK (fact_sequence > 0),
        fact_id TEXT NOT NULL,
        fact_type TEXT NOT NULL,
        fact_digest TEXT NOT NULL,
        fact_json TEXT NOT NULL,
        PRIMARY KEY (run_id, fact_sequence),
        UNIQUE (run_id, fact_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.task_queries (
        queue_order BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
        query_id TEXT NOT NULL UNIQUE,
        tenant_id TEXT NOT NULL,
        producer_id TEXT NOT NULL,
        authorization_subject_ref TEXT NOT NULL,
        submission_key TEXT NOT NULL,
        request_digest TEXT NOT NULL,
        status TEXT NOT NULL,
        priority INTEGER NOT NULL,
        mutex_key TEXT,
        run_id TEXT UNIQUE REFERENCES {_S}.runs(run_id),
        authority_json TEXT NOT NULL,
        request_json TEXT NOT NULL,
        receipt_json TEXT NOT NULL,
        status_version INTEGER NOT NULL DEFAULT 1 CHECK (status_version > 0),
        failure_code TEXT,
        task_run_start_json TEXT,
        UNIQUE (tenant_id, producer_id, authorization_subject_ref, submission_key)
    )""",
    f"""CREATE INDEX IF NOT EXISTS task_queries_dispatch_order
        ON {_S}.task_queries(status, priority DESC, queue_order ASC)""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.provider_continuations (
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        model_call_id TEXT NOT NULL,
        ref TEXT NOT NULL,
        provider_id TEXT NOT NULL,
        protocol TEXT NOT NULL,
        payload_json TEXT NOT NULL,
        tool_call_ids_json TEXT NOT NULL,
        payload_digest TEXT NOT NULL,
        PRIMARY KEY (run_id, model_call_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.questions (
        question_id TEXT PRIMARY KEY,
        run_id TEXT NOT NULL REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        question_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.user_input_command_receipts (
        command_id TEXT PRIMARY KEY,
        question_id TEXT NOT NULL REFERENCES {_S}.questions(question_id) ON DELETE CASCADE,
        command_digest TEXT NOT NULL,
        receipt_json TEXT NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.session_deletions (
        tenant_id TEXT NOT NULL,
        principal_id TEXT NOT NULL,
        session_id TEXT NOT NULL,
        PRIMARY KEY (tenant_id, principal_id, session_id)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.recovery_attempts (
        run_id TEXT PRIMARY KEY REFERENCES {_S}.runs(run_id) ON DELETE CASCADE,
        attempts INTEGER NOT NULL CHECK (attempts > 0),
        max_attempts INTEGER NOT NULL CHECK (max_attempts > 0),
        policy_version TEXT NOT NULL,
        progress_digest TEXT NOT NULL,
        last_error_code TEXT,
        updated_at TEXT NOT NULL,
        schema_version INTEGER NOT NULL
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.journal_leases (
        name TEXT PRIMARY KEY,
        owner_id TEXT NOT NULL,
        claimed_at DOUBLE PRECISION NOT NULL,
        expires_at DOUBLE PRECISION NOT NULL,
        version INTEGER NOT NULL CHECK (version > 0)
    )""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.tool_result_artifacts (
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
    f"CREATE INDEX IF NOT EXISTS tool_result_artifacts_run ON {_S}.tool_result_artifacts(run_id)",
    f"""CREATE INDEX IF NOT EXISTS tool_result_artifacts_owner
        ON {_S}.tool_result_artifacts(tenant_id, principal_id)""",
    f"""CREATE TABLE IF NOT EXISTS {_S}.run_state_outbox (
        sequence BIGINT GENERATED BY DEFAULT AS IDENTITY PRIMARY KEY,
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
    f"""CREATE INDEX IF NOT EXISTS run_state_outbox_owner_sequence
        ON {_S}.run_state_outbox(tenant_id, principal_id, sequence)""",
    f"""CREATE INDEX IF NOT EXISTS run_state_outbox_owner_subject
        ON {_S}.run_state_outbox(tenant_id, principal_id, subject_id, sequence)""",
    f"""CREATE INDEX IF NOT EXISTS run_state_outbox_owner_session
        ON {_S}.run_state_outbox(tenant_id, principal_id, session_id, sequence)""",
)

HARNESS_JOURNAL_TABLE_NAMES: frozenset[str] = frozenset(
    {
        "runs",
        "runtime_events",
        "steps",
        "invocation_intents",
        "invocation_results",
        "run_results",
        "cancel_receipts",
        "pause_command_receipts",
        "resume_command_receipts",
        "run_owners",
        "run_admissions",
        "session_slots",
        "session_admissions_v2",
        "checkpoints",
        "approvals",
        "approval_command_receipts",
        "loop_facts",
        "task_queries",
        "provider_continuations",
        "questions",
        "user_input_command_receipts",
        "session_deletions",
        "recovery_attempts",
        "journal_leases",
        "tool_result_artifacts",
        "run_state_outbox",
    }
)

__all__ = [
    "HARNESS_JOURNAL_BASELINE_STATEMENTS",
    "HARNESS_JOURNAL_SCHEMA",
    "HARNESS_JOURNAL_SCHEMA_VERSION",
    "HARNESS_JOURNAL_TABLE_NAMES",
]
