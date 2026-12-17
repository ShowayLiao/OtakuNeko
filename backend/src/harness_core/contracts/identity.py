"""Shared invariants for trusted actor, authorization subject, and delegation."""

from __future__ import annotations

from typing import Literal

from .codec import ContractValidationError, require_non_empty_str

PrincipalKind = Literal["user", "system"]


def normalize_identity_binding(
    *,
    principal_id: str,
    principal_kind: str,
    authorization_subject_ref: str | None,
    delegation_ref: str | None,
) -> str | None:
    """Apply ADR-0008's direct-user and delegated-system subject rules."""

    require_non_empty_str(principal_id, "principal_id")
    if principal_kind not in {"user", "system"}:
        raise ContractValidationError("principal_kind must be user or system")
    if authorization_subject_ref is None and principal_kind == "user":
        authorization_subject_ref = principal_id
    elif authorization_subject_ref is not None:
        require_non_empty_str(authorization_subject_ref, "authorization_subject_ref")
    if delegation_ref is not None:
        require_non_empty_str(delegation_ref, "delegation_ref")
        if authorization_subject_ref is None:
            raise ContractValidationError("delegation_ref requires an authorization subject")
    elif principal_kind == "user" and authorization_subject_ref != principal_id:
        raise ContractValidationError(
            "a user actor may target another subject only through a delegation"
        )
    elif principal_kind == "system" and authorization_subject_ref is not None:
        raise ContractValidationError(
            "a system actor may target a user subject only through a delegation"
        )
    return authorization_subject_ref


__all__ = ["PrincipalKind", "normalize_identity_binding"]
