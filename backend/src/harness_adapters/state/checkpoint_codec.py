"""Canonical JSON encoding and integrity verification for Run checkpoints."""

from __future__ import annotations

import json
from typing import Any

from harness_core.contracts.codec import ContractValidationError, require_mapping
from harness_core.state.checkpoint import RunCheckpoint


class CheckpointCodecError(ValueError):
    """A stored checkpoint is malformed, unsupported, or corrupted."""


def encode_checkpoint(checkpoint: RunCheckpoint) -> str:
    try:
        checkpoint.verify_integrity()
        return json.dumps(
            checkpoint.to_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (ContractValidationError, TypeError, ValueError) as exc:
        raise CheckpointCodecError(str(exc)) from exc


def decode_checkpoint(encoded: str | bytes | bytearray) -> RunCheckpoint:
    try:
        raw: Any = json.loads(encoded)
        checkpoint = RunCheckpoint.from_dict(require_mapping(raw, "checkpoint"))
        checkpoint.verify_integrity()
        return checkpoint
    except (ContractValidationError, TypeError, ValueError, json.JSONDecodeError) as exc:
        if isinstance(exc, CheckpointCodecError):
            raise
        raise CheckpointCodecError(str(exc)) from exc


__all__ = ["CheckpointCodecError", "decode_checkpoint", "encode_checkpoint"]
