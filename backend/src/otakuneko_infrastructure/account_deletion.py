"""Owner-scoped business-data erasure for Cloud account deletion and data clearing."""

from __future__ import annotations

from typing import Any

from otakuneko_services.account_lifecycle import RETAINED_CLEAR_DATA_SETTING_KEYS


def _erase_account_rows(
    executor: Any,
    *,
    tenant_id: str,
    user_id: str,
    retain_setting_keys: frozenset[str],
) -> None:
    """Delete one user's business facts inside the caller's transaction.

    The statement order follows FK dependencies. Trial redemption/ledger rows
    and aggregate controls survive: deleting users nulls ledger user references
    via ON DELETE SET NULL while redeemed cids remain permanently consumed.
    Shared public catalog works and other users' rows are never touched.
    """

    uid = executor.id_value(user_id)

    def run(sql: str, params: tuple[Any, ...]) -> None:
        cursor = executor.execute(sql, params)
        del cursor

    def owned(table: str, *, owner: str = "owner_id", param: Any = uid) -> None:
        run(f"DELETE FROM {table} WHERE tenant_id=? AND {owner}=?", (tenant_id, param))

    # Merge graph: operations cascade decisions/receipts; previews cascade fields.
    owned("merge_operations")
    run(
        "DELETE FROM merge_confirmations WHERE tenant_id=? "
        "AND (authorization_subject_ref=? OR actor_principal_id=?)",
        (tenant_id, uid, user_id),
    )
    run(
        "DELETE FROM merge_selections WHERE tenant_id=? "
        "AND (authorization_subject_ref=? OR actor_principal_id=?)",
        (tenant_id, uid, user_id),
    )
    owned("merge_previews")
    # Account binding graph cascades snapshots/items/sync baselines/conflicts/ops/runs.
    run(
        "DELETE FROM account_credentials WHERE credential_id IN "
        "(SELECT credential_ref FROM account_bindings WHERE tenant_id=? AND owner_id=?)",
        (tenant_id, uid),
    )
    run("DELETE FROM source_credentials WHERE credential_id=?", ("srccred_tmdb." + user_id,))
    owned("account_bindings")
    owned("calendar_entries")
    owned("consumption_activities")
    owned("progress_unit_states")
    owned("progress_records")
    owned("library_items")
    owned("library_tags")
    owned("media_plans")
    owned("business_jobs")
    run(
        "DELETE FROM idempotency_records WHERE tenant_id=? "
        "AND (owner_id=? OR actor_principal_id=? OR authorization_subject_ref=?)",
        (tenant_id, uid, user_id, user_id),
    )
    owned("personal_business_events")
    # Personal memory/learning graph: children before parents.
    for table in (
        "personal_evidence_progress",
        "personal_source_event_progress",
        "personal_evidence",
        "personal_sources",
        "personal_memory_versions",
        "personal_memories",
        "personal_run_outcomes",
        "personal_learning_setting_receipts",
        "personal_background_dispatch_reservations",
        "personal_task_query_submissions",
        "personal_tasks",
    ):
        owned(table, owner="subject_ref", param=uid)
    for table in (
        "personal_background_dispatch_counters",
        "personal_history_backfill_cursors",
        "personal_source_event_cursors",
        "personal_learning_settings",
    ):
        owned(table, owner="subject_ref", param=uid)
    # Goal/schedule evidence and receipts do not all cascade; clear explicitly.
    for table in (
        "personal_goal_receipts",
        "personal_goals",
        "personal_schedule_receipts",
        "personal_schedule_sync_receipts",
        "personal_schedules",
        "personal_operation_receipts",
        "personal_forget_constraints",
    ):
        owned(table, owner="subject_ref", param=uid)
    owned("source_connection_tests")
    owned("provider_profile_snapshots")
    if retain_setting_keys:
        keys = tuple(sorted(retain_setting_keys))
        placeholders = ", ".join("?" for _ in keys)
        run(
            f"DELETE FROM user_settings WHERE tenant_id=? AND owner_id=? "
            f"AND setting_key NOT IN ({placeholders})",
            (tenant_id, uid, *keys),
        )
    else:
        owned("user_settings")
    owned("user_profiles")
    # Private media owned by the user: remove dependents before media_items.
    private_media = (
        "SELECT media_id FROM media_items WHERE tenant_id=? AND owner_id=? AND visibility='private'"
    )
    for sql, params in (
        (
            f"DELETE FROM broadcast_slots WHERE episode_media_id IN ({private_media}) "
            f"OR media_id IN ({private_media})",
            (tenant_id, uid, tenant_id, uid),
        ),
        (f"DELETE FROM media_ratings WHERE media_id IN ({private_media})", (tenant_id, uid)),
        (
            f"DELETE FROM media_relations WHERE source_media_id IN ({private_media}) "
            f"OR target_media_id IN ({private_media})",
            (tenant_id, uid, tenant_id, uid),
        ),
        (f"DELETE FROM media_external_refs WHERE media_id IN ({private_media})", (tenant_id, uid)),
        (f"DELETE FROM media_images WHERE media_id IN ({private_media})", (tenant_id, uid)),
        (f"DELETE FROM media_source_values WHERE media_id IN ({private_media})", (tenant_id, uid)),
        (f"DELETE FROM media_titles WHERE media_id IN ({private_media})", (tenant_id, uid)),
    ):
        run(sql, params)
    owned("media_items")
    owned("settings_edit_grants", owner="owner_ref")
    owned("delegation_grants")
    # Attachment metadata/file cleanup is performed separately by AttachmentService.


def purge_account_rows(executor: Any, *, tenant_id: str, user_id: str) -> None:
    """Delete all of one user's business facts and settings for account deletion."""

    _erase_account_rows(
        executor,
        tenant_id=tenant_id,
        user_id=user_id,
        retain_setting_keys=frozenset(),
    )


def clear_account_data_rows(executor: Any, *, tenant_id: str, user_id: str) -> None:
    """Clear one user's business facts while keeping language/appearance preferences.

    Preserves `users`, credentials, sessions, `legal_consents`, trial ledger rows,
    and `RETAINED_CLEAR_DATA_SETTING_KEYS` in `user_settings`.
    """

    _erase_account_rows(
        executor,
        tenant_id=tenant_id,
        user_id=user_id,
        retain_setting_keys=RETAINED_CLEAR_DATA_SETTING_KEYS,
    )
