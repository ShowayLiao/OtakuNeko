"""Fixed vectors and rejection rules for approval argument digests."""

from __future__ import annotations

import hashlib
import sqlite3

import pytest

from harness_adapters.state.migrations import apply_migrations
from harness_adapters.state.schema import SCHEMA_V1, SCHEMA_V2, SCHEMA_VERSION
from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    ApprovalRequest,
    ApprovalStatus,
)
from harness_core.policy.digests import (
    APPROVAL_DIGEST_VERSION,
    ApprovalDigestError,
    approval_digest,
    canonical_approval_json,
    normalize_arguments,
    parse_approval_json,
)


def test_canonical_approval_json_has_fixed_unicode_number_and_key_order_vector() -> None:
    value = {"z": 1.0, "用户": {"n": 1, "bool": False}, "a": 1}

    canonical = canonical_approval_json(value)

    assert canonical == b'{"a":1,"z":1.0,"\xe7\x94\xa8\xe6\x88\xb7":{"bool":false,"n":1}}'
    assert approval_digest(value) == (
        f"{APPROVAL_DIGEST_VERSION}:sha256:{hashlib.sha256(canonical).hexdigest()}"
    )
    assert approval_digest(1) != approval_digest(1.0)


@pytest.mark.parametrize(
    "raw",
    [
        b'{"resource_id":"a","resource_id":"b"}',
        b'{"amount":NaN}',
        b'{"amount":Infinity}',
    ],
)
def test_parser_rejects_duplicate_keys_and_non_json_numbers(raw: bytes) -> None:
    with pytest.raises(ApprovalDigestError):
        parse_approval_json(raw)


def test_digest_rejects_non_json_values_and_non_string_keys() -> None:
    with pytest.raises(ApprovalDigestError):
        approval_digest({"value": object()})
    with pytest.raises(ApprovalDigestError):
        approval_digest({1: "not a JSON object key"})
    with pytest.raises(ApprovalDigestError):
        approval_digest({"value": float("nan")})


def test_schema_defaults_are_applied_before_approval_binding_without_mutation() -> None:
    schema = {
        "type": "object",
        "properties": {
            "resource_id": {"type": "string"},
            "options": {
                "type": "object",
                "properties": {"mode": {"type": "string", "default": "safe"}},
                "additionalProperties": False,
            },
            "dry_run": {"type": "boolean", "default": True},
        },
        "required": ["resource_id"],
        "additionalProperties": False,
    }
    original = {"resource_id": "resource-1", "options": {}}

    normalized = normalize_arguments(schema, original)

    assert normalized == {
        "resource_id": "resource-1",
        "options": {"mode": "safe"},
        "dry_run": True,
    }
    assert original == {"resource_id": "resource-1", "options": {}}


def test_invalid_default_is_rejected_after_schema_validation() -> None:
    schema = {
        "type": "object",
        "properties": {"count": {"type": "integer", "default": "many"}},
        "additionalProperties": False,
    }

    with pytest.raises(ApprovalDigestError):
        normalize_arguments(schema, {})


def test_sqlite_v2_journal_migrates_to_identity_schema_and_preserves_owners() -> None:
    connection = sqlite3.connect(":memory:")
    try:
        for statement in (*SCHEMA_V1, *SCHEMA_V2):
            connection.execute(statement)
        connection.execute(
            """INSERT INTO run_owners(run_id, tenant_id, principal_id, session_id)
               VALUES ('run-legacy', 'tenant-1', 'user-1', 'session-1')"""
        )
        connection.execute(
            """INSERT INTO run_admissions(
                   tenant_id, principal_id, session_id, request_id, request_digest, run_id
               ) VALUES (
                   'tenant-1', 'user-1', 'session-1', 'request-1', 'digest-1', 'run-legacy'
               )"""
        )
        connection.execute("PRAGMA user_version = 2")
        connection.commit()

        apply_migrations(connection)

        version = connection.execute("PRAGMA user_version").fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        owner = connection.execute(
            """SELECT tenant_id, principal_id, session_id, principal_kind,
                      authorization_subject_ref, delegation_ref
               FROM run_owners WHERE run_id = 'run-legacy'"""
        ).fetchone()
        admission_count = connection.execute(
            "SELECT COUNT(*) FROM run_admissions WHERE run_id = 'run-legacy'"
        ).fetchone()[0]
        assert version == SCHEMA_VERSION
        assert {"approvals", "approval_command_receipts"} <= tables
        assert "session_admissions_v2" in tables
        assert owner == ("tenant-1", "user-1", "session-1", "user", "user-1", None)
        assert admission_count == 1
        assert "task_queries" in tables
    finally:
        connection.close()


def _approval_request(
    display_arguments: dict[str, object],
    *,
    requested_at: str = "2026-10-29T00:00:00Z",
    expires_at: str = "2026-10-29T00:15:00Z",
) -> ApprovalRequest:
    digest = approval_digest({"resource_id": "resource-1"})
    return ApprovalRequest(
        approval_id="approval-1",
        run_id="run-1",
        invocation_id="invocation-1",
        principal_id="principal-1",
        tenant_id="tenant-1",
        session_id="session-1",
        capability_id="capability-1",
        capability_version="1.0.0",
        action_id="write",
        arguments_digest=digest,
        resource_digest=digest,
        policy_version="policy-1",
        requested_at=requested_at,
        expires_at=expires_at,
        display_arguments=display_arguments,
    )


def test_approval_display_arguments_are_immutable_and_reject_sensitive_fragments() -> None:
    request = _approval_request({"resource": {"id": "resource-1"}})

    with pytest.raises(TypeError):
        request.display_arguments["resource"] = {"id": "other"}  # type: ignore[index]
    with pytest.raises(TypeError):
        request.display_arguments["resource"]["id"] = "other"  # type: ignore[index]
    with pytest.raises(ValueError, match="sensitive"):
        _approval_request({"access_token_hint": "must never be shown"})


def test_approval_receipt_requires_a_sha256_command_digest() -> None:
    with pytest.raises(ValueError, match="sha256"):
        ApprovalCommandReceipt(
            command_id="command-1",
            command_digest="not-a-digest",
            run_id="run-1",
            approval_id="approval-1",
            status=ApprovalStatus.APPROVED,
        )


def test_approval_expiry_compares_instants_across_timezone_offsets() -> None:
    request = _approval_request(
        {},
        requested_at="2026-10-29T10:00:00Z",
        expires_at="2026-10-29T09:30:00-02:00",
    )

    assert request.expires_at == "2026-10-29T09:30:00-02:00"
