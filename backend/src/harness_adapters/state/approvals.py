"""JSON codecs and CAS validation for approval rows in the Harness Journal."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Mapping
from typing import Any

from harness_core.contracts.approval import (
    ApprovalCommandReceipt,
    ApprovalRequest,
)
from harness_core.contracts.codec import canonical_json_bytes
from harness_core.contracts.journal import JournalError
from harness_core.state.commit import validate_approval_command_commit


def encode_approval(approval: ApprovalRequest) -> str:
    return canonical_json_bytes(approval.to_dict()).decode("utf-8")


def decode_approval(value: str | Mapping[str, Any]) -> ApprovalRequest:
    data = json.loads(value) if isinstance(value, str) else value
    if not isinstance(data, Mapping):
        raise ValueError("stored approval must be an object")
    return ApprovalRequest.from_dict(data)


def encode_approval_receipt(receipt: ApprovalCommandReceipt) -> str:
    return canonical_json_bytes(receipt.to_dict()).decode("utf-8")


def decode_approval_receipt(value: str | Mapping[str, Any]) -> ApprovalCommandReceipt:
    data = json.loads(value) if isinstance(value, str) else value
    if not isinstance(data, Mapping):
        raise ValueError("stored approval receipt must be an object")
    return ApprovalCommandReceipt.from_dict(data)


def validate_approval_replay(
    existing: ApprovalCommandReceipt,
    requested: ApprovalCommandReceipt,
) -> ApprovalCommandReceipt:
    if (
        existing.command_digest != requested.command_digest
        or existing.run_id != requested.run_id
        or existing.approval_id != requested.approval_id
    ):
        raise JournalError(f"command_id {requested.command_id} has different approval content")
    return existing


def validate_approval_update(
    expected: ApprovalRequest,
    updated: ApprovalRequest,
    receipt: ApprovalCommandReceipt,
) -> None:
    validate_approval_command_commit(expected=expected, updated=updated, receipt=receipt)


def store_approval(
    connection: sqlite3.Connection,
    approval: ApprovalRequest,
    *,
    previous: ApprovalRequest | None,
) -> None:
    encoded = encode_approval(approval)
    if previous is None:
        connection.execute(
            "INSERT INTO approvals(approval_id, run_id, approval_json) VALUES (?, ?, ?)",
            (approval.approval_id, approval.run_id, encoded),
        )
    else:
        if previous.approval_id != approval.approval_id or previous.run_id != approval.run_id:
            raise JournalError("approval binding cannot change its run")
        connection.execute(
            "UPDATE approvals SET approval_json = ? WHERE approval_id = ? AND run_id = ?",
            (encoded, approval.approval_id, approval.run_id),
        )


__all__ = [
    "decode_approval",
    "decode_approval_receipt",
    "encode_approval",
    "encode_approval_receipt",
    "store_approval",
    "validate_approval_replay",
    "validate_approval_update",
]
