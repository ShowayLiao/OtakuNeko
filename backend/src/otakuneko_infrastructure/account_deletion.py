"""Owner-scoped business-data erasure for Cloud account deletion."""

from __future__ import annotations

from typing import Any


def purge_account_rows(executor: Any, *, tenant_id: str, user_id: str) -> None:
    """Delete one user's business facts inside the caller's transaction.

    The statement order follows FK dependencies. Trial redemption/ledger rows
    and aggregate controls survive: deleting users nulls ledger user references
    via ON DELETE SET NULL while redeemed cids remain permanently consumed.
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
    owned("delegation_grants")
    # Attachment metadata/file cleanup is performed separately by AttachmentService.
