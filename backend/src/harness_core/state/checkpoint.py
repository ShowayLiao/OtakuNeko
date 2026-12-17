"""Versioned, JSON-safe durable control state for Run recovery."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

from harness_core.contracts.codec import (
    CURRENT_SCHEMA_VERSION,
    ContractValidationError,
    check_payload_limit,
    digest_json,
    freeze_json_object,
    parse_schema_version,
    reject_unknown_fields,
    require_int,
    require_mapping,
    require_non_empty_str,
    require_supported_version,
    to_jsonable,
    validate_digest,
    validate_utc_timestamp,
)
from harness_core.contracts.events import find_sensitive_payload_keys
from harness_core.contracts.execution import RunBudget

CHECKPOINT_VERSION = "2.6"
MAX_CHECKPOINT_BYTES = 512 * 1024


def _require_checkpoint_version(value: Any) -> str:
    version = require_non_empty_str(value, "checkpoint_version")
    major, _minor = parse_schema_version(version)
    if major not in {1, 2, 3}:
        raise ContractValidationError(f"unsupported checkpoint version: {version}")
    return version


@dataclass(frozen=True, slots=True, kw_only=True)
class RunCheckpoint:
    """Runtime-owned control snapshot; authority is re-resolved on every resume."""

    run_id: str
    state_version: int
    last_durable_sequence: int
    serialized_control_state: dict[str, Any]
    budget_snapshot: RunBudget
    strategy_id: str
    strategy_version: str
    pending_invocation_ref: str | None
    pending_approval_ref: str | None
    pending_child_intent_ref: str | None
    capability_hashes: dict[str, str]
    policy_version: str
    deadline: str | None
    timestamp: str
    checksum: str
    scheduler_scope_key: str | None = None
    pending_question_ref: str | None = None
    pending_pause_ref: str | None = None
    checkpoint_version: str = CHECKPOINT_VERSION
    schema_version: str = CURRENT_SCHEMA_VERSION

    def __post_init__(self) -> None:
        require_supported_version(self.schema_version)
        _require_checkpoint_version(self.checkpoint_version)
        require_non_empty_str(self.run_id, "run_id")
        require_int(self.state_version, "state_version", minimum=1)
        require_int(self.last_durable_sequence, "last_durable_sequence", minimum=0)
        if not isinstance(self.budget_snapshot, RunBudget):
            raise ContractValidationError("budget_snapshot must be a RunBudget")
        checkpoint_major, _minor = parse_schema_version(self.checkpoint_version)
        budget_major, _minor = parse_schema_version(self.budget_snapshot.schema_version)
        if checkpoint_major != budget_major:
            raise ContractValidationError("checkpoint and RunBudget versions must match")
        require_non_empty_str(self.strategy_id, "strategy_id")
        require_non_empty_str(self.strategy_version, "strategy_version")
        require_non_empty_str(self.policy_version, "policy_version")
        for name in (
            "pending_invocation_ref",
            "pending_approval_ref",
            "pending_child_intent_ref",
            "pending_question_ref",
            "pending_pause_ref",
        ):
            value = getattr(self, name)
            if value is not None:
                require_non_empty_str(value, name)
        if self.scheduler_scope_key is not None:
            require_non_empty_str(self.scheduler_scope_key, "scheduler_scope_key")
        if self.deadline is not None:
            validate_utc_timestamp(self.deadline, "deadline")
        validate_utc_timestamp(self.timestamp, "timestamp")
        validate_digest(self.checksum, "checksum")

        control_state = require_mapping(self.serialized_control_state, "serialized_control_state")
        sensitive = find_sensitive_payload_keys(control_state)
        if sensitive:
            raise ContractValidationError(
                "checkpoint control state contains sensitive fields: " + ", ".join(sensitive)
            )
        frozen_control = freeze_json_object(control_state, label="serialized_control_state")
        object.__setattr__(self, "serialized_control_state", dict(frozen_control))

        hashes = require_mapping(self.capability_hashes, "capability_hashes")
        normalized_hashes: dict[str, str] = {}
        for key, value in hashes.items():
            require_non_empty_str(key, "capability hash key")
            normalized_hashes[key] = validate_digest(value, f"capability_hashes[{key!r}]")
        object.__setattr__(self, "capability_hashes", dict(sorted(normalized_hashes.items())))

        check_payload_limit(
            self.integrity_payload(),
            limit=MAX_CHECKPOINT_BYTES,
            label="checkpoint",
        )

    @classmethod
    def create(
        cls,
        *,
        run_id: str,
        state_version: int,
        last_durable_sequence: int,
        serialized_control_state: dict[str, Any],
        budget_snapshot: RunBudget,
        strategy_id: str,
        strategy_version: str,
        pending_invocation_ref: str | None,
        pending_approval_ref: str | None,
        pending_child_intent_ref: str | None = None,
        pending_question_ref: str | None = None,
        pending_pause_ref: str | None = None,
        capability_hashes: dict[str, str],
        policy_version: str,
        deadline: str | None,
        timestamp: str,
        scheduler_scope_key: str | None = None,
        checkpoint_version: str = CHECKPOINT_VERSION,
        schema_version: str = CURRENT_SCHEMA_VERSION,
    ) -> RunCheckpoint:
        checkpoint = cls(
            run_id=run_id,
            state_version=state_version,
            last_durable_sequence=last_durable_sequence,
            serialized_control_state=serialized_control_state,
            budget_snapshot=budget_snapshot,
            strategy_id=strategy_id,
            strategy_version=strategy_version,
            pending_invocation_ref=pending_invocation_ref,
            pending_approval_ref=pending_approval_ref,
            pending_child_intent_ref=pending_child_intent_ref,
            pending_question_ref=pending_question_ref,
            pending_pause_ref=pending_pause_ref,
            capability_hashes=capability_hashes,
            policy_version=policy_version,
            deadline=deadline,
            timestamp=timestamp,
            checksum="sha256:" + "0" * 64,
            scheduler_scope_key=scheduler_scope_key,
            checkpoint_version=checkpoint_version,
            schema_version=schema_version,
        )
        return replace(checkpoint, checksum=digest_json(checkpoint.integrity_payload()))

    def integrity_payload(self) -> dict[str, Any]:
        payload = {
            "schema_version": self.schema_version,
            "checkpoint_version": self.checkpoint_version,
            "run_id": self.run_id,
            "state_version": self.state_version,
            "last_durable_sequence": self.last_durable_sequence,
            "serialized_control_state": to_jsonable(self.serialized_control_state),
            "budget_snapshot": self.budget_snapshot.to_dict(),
            "strategy_id": self.strategy_id,
            "strategy_version": self.strategy_version,
            "pending_invocation_ref": self.pending_invocation_ref,
            "pending_approval_ref": self.pending_approval_ref,
            "capability_hashes": dict(self.capability_hashes),
            "policy_version": self.policy_version,
            "deadline": self.deadline,
            "timestamp": self.timestamp,
        }
        # Omitting None preserves the integrity payload of existing v1/v2.1 checkpoints.
        if self.scheduler_scope_key is not None:
            payload["scheduler_scope_key"] = self.scheduler_scope_key
        # Omitting None preserves the checksum of existing checkpoint payloads.
        if self.pending_child_intent_ref is not None:
            payload["pending_child_intent_ref"] = self.pending_child_intent_ref
        # Omitting None preserves the checksum of existing checkpoint payloads.
        if self.pending_question_ref is not None:
            payload["pending_question_ref"] = self.pending_question_ref
        # Omitting None preserves the checksum of existing checkpoint payloads.
        if self.pending_pause_ref is not None:
            payload["pending_pause_ref"] = self.pending_pause_ref
        return payload

    def verify_integrity(self) -> None:
        if digest_json(self.integrity_payload()) != self.checksum:
            raise ContractValidationError("checkpoint checksum does not match its contents")

    def to_dict(self) -> dict[str, Any]:
        return {**self.integrity_payload(), "checksum": self.checksum}

    @classmethod
    def from_dict(cls, data: Any) -> RunCheckpoint:
        reject_unknown_fields(
            data,
            {
                "schema_version",
                "checkpoint_version",
                "run_id",
                "state_version",
                "last_durable_sequence",
                "serialized_control_state",
                "budget_snapshot",
                "strategy_id",
                "strategy_version",
                "pending_invocation_ref",
                "pending_approval_ref",
                "capability_hashes",
                "policy_version",
                "deadline",
                "timestamp",
                "checksum",
                "scheduler_scope_key",
                "pending_child_intent_ref",
                "pending_question_ref",
                "pending_pause_ref",
            },
        )
        budget = require_mapping(data.get("budget_snapshot"), "budget_snapshot")
        return cls(
            schema_version=data.get("schema_version", CURRENT_SCHEMA_VERSION),
            checkpoint_version=data.get("checkpoint_version", "1.0"),
            run_id=data.get("run_id"),
            state_version=data.get("state_version"),
            last_durable_sequence=data.get("last_durable_sequence"),
            serialized_control_state=dict(
                require_mapping(data.get("serialized_control_state"), "serialized_control_state")
            ),
            budget_snapshot=RunBudget.from_dict(budget),
            strategy_id=data.get("strategy_id"),
            strategy_version=data.get("strategy_version"),
            pending_invocation_ref=data.get("pending_invocation_ref"),
            pending_approval_ref=data.get("pending_approval_ref"),
            capability_hashes=dict(
                require_mapping(data.get("capability_hashes"), "capability_hashes")
            ),
            policy_version=data.get("policy_version"),
            deadline=data.get("deadline"),
            timestamp=data.get("timestamp"),
            checksum=data.get("checksum"),
            scheduler_scope_key=data.get("scheduler_scope_key"),
            pending_child_intent_ref=data.get("pending_child_intent_ref"),
            pending_question_ref=data.get("pending_question_ref"),
            pending_pause_ref=data.get("pending_pause_ref"),
        )


__all__ = ["CHECKPOINT_VERSION", "MAX_CHECKPOINT_BYTES", "RunCheckpoint"]
