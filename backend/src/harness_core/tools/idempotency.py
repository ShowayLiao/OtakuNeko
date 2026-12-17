"""Runtime-owned stable idempotency keys for side-effecting invocations."""

from __future__ import annotations

from harness_core.contracts.codec import digest_json


def make_scoped_idempotency_key(
    *,
    invocation_id: str,
    capability_id: str,
    capability_version: str,
    action_id: str,
    principal_id: str,
    principal_kind: str,
    authorization_subject_ref: str | None,
    delegation_ref: str | None,
    tenant_id: str,
) -> str:
    """Return an opaque key bound to the trusted actor and pinned action version.

    Arguments are intentionally excluded: an idempotency store must detect a key
    reused with changed parameters instead of silently treating it as a new effect.
    """

    digest = digest_json(
        {
            "schema": "harness-idempotency-v1",
            "invocation_id": invocation_id,
            "capability_id": capability_id,
            "capability_version": capability_version,
            "action_id": action_id,
            "principal_id": principal_id,
            "principal_kind": principal_kind,
            "authorization_subject_ref": authorization_subject_ref,
            "delegation_ref": delegation_ref,
            "tenant_id": tenant_id,
        }
    )
    return f"harness-idem-v1:{digest.removeprefix('sha256:')}"


__all__ = ["make_scoped_idempotency_key"]
