"""Stable error vocabulary shared by authenticated business adapters.

Reads and writes both cross the MCP boundary, so the same vocabulary decides
whether the harness may treat a failed call as "no effect". Business rejections
that a service raises inside a transaction (validation, conflict, auth) roll the
transaction back: mapping them here keeps the caller from misreading them as an
unresolved side effect that has to be reconciled.
"""

ERROR_MESSAGES = {
    "authentication_required": "Authentication is required.",
    "permission_denied": "This operation is not permitted.",
    "not_found": "The requested item was not found.",
    "invalid_arguments": "The request arguments are invalid.",
    "unsupported": "This operation is not supported.",
    "upstream_unavailable": "A required read source is temporarily unavailable.",
    "result_too_large": "The result exceeds the response limit.",
    "source_disabled": "The selected Bangumi Source is disabled.",
    "archive_not_imported": "The selected Bangumi Archive has no imported dataset.",
    "provider_not_registered": "The selected Bangumi Source is not registered.",
    "rate_limited": "Bangumi temporarily rate-limited this read request.",
    "internal_error": "The operation could not be completed.",
    "reauth_required": "The linked external data source must be re-authorized.",
    "approval_required": "Human approval is required before this operation may run.",
    "conflict": "The request conflicts with an existing or concurrent operation.",
}

# Business Service codes are narrower than the read-wire contract. They map onto
# the stable read codes instead of leaking service-internal vocabulary to clients.
_ERROR_CODE_ALIASES = {
    "invalid_title": "invalid_arguments",
    "invalid_media_type": "invalid_arguments",
    "invalid_entity_kind": "invalid_arguments",
    "invalid_request_key": "invalid_arguments",
    "invalid_limit": "invalid_arguments",
    "invalid_query": "invalid_arguments",
    "invalid_media_id": "invalid_arguments",
    "invalid_batch_size": "invalid_arguments",
    "invalid_rating": "invalid_arguments",
    "invalid_rating_range": "invalid_arguments",
    "invalid_library_item": "invalid_arguments",
    "invalid_library_status": "invalid_arguments",
    "invalid_timestamp": "invalid_arguments",
    "invalid_tags": "invalid_arguments",
    "invalid_cursor": "invalid_arguments",
    "invalid_source": "invalid_arguments",
    "invalid_status": "invalid_arguments",
    "invalid_entity_type": "invalid_arguments",
    "invalid_external_id": "invalid_arguments",
    "external_ref_required": "invalid_arguments",
    "unsupported_progress_kind": "invalid_arguments",
    "request_in_progress": "conflict",
    "request_key_reused": "conflict",
    "revision_conflict": "conflict",
    "revision_mismatch": "conflict",
    "stale_preview": "conflict",
    "external_ref_conflict": "conflict",
    "external_identity_in_use": "conflict",
    "private_media_cannot_hold_external_ref": "conflict",
    "plan_changed": "conflict",
    "nothing_to_import": "conflict",
    "import_in_progress": "conflict",
    "inconsistent_progress": "conflict",
    "provider_unauthorized": "reauth_required",
    "provider_reauth_required": "reauth_required",
    "provider_auth_required": "reauth_required",
    # A policy rejection rejects the request before any write happens, so the
    # write adapter must be able to report it as a declared no-effect failure
    # instead of the opaque "internal_error" fallback.
    "storage_policy_blocked": "unsupported",
}


def safe_error_code(code: str) -> str:
    """Map a business error code onto the stable read-wire vocabulary."""

    if code in ERROR_MESSAGES:
        return code
    alias = _ERROR_CODE_ALIASES.get(code)
    if alias is not None:
        return alias
    # The services name every rejected input ``invalid_*`` (timezone, recurrence,
    # calendar entry, media plan, ...). None of those codes is an internal failure, so
    # a controller must never treat one as an unresolved side effect.
    if code.startswith("invalid_"):
        return "invalid_arguments"
    # A ``duplicate_*`` code means an existing entity conflicts with the request and the
    # service raised before writing; ``confirmation_*`` codes reject a stale confirmation
    # the same way. Both are conflicts, never unresolved side effects.
    if code.startswith("duplicate_") or code.startswith("confirmation_"):
        return "conflict"
    if code.startswith("provider_") or code.startswith("upstream_"):
        return "upstream_unavailable"
    return "internal_error"
