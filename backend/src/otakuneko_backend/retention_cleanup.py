"""Cloud TTL physical cleanup and full-stack session erasure coordinator.

Coordinates session removal across:
- SessionTranscript / TitleJobStore (including ``source.invalidated`` outbox)
- RunJournal terminal Runs, events, checkpoints, facts and artifacts
- RunCatalogStore run bindings
- AssistStore tasks and expired invocations
- Personal session evidence / sources derived from the deleted session
- Attachment links and orphaned attachment objects

Library items, progress records, media plans, user accounts, and trial
redemption/ledger tables are never modified by retention cleanup.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class RetentionCleanupResult:
    sessions_deleted: int = 0
    sessions_skipped_active: int = 0
    runs_purged: int = 0
    catalog_rows_deleted: int = 0
    assist_tasks_deleted: int = 0
    assist_invocations_deleted: int = 0
    personal_sources_invalidated: int = 0
    attachment_links_deleted: int = 0
    orphan_attachments_deleted: int = 0


def _purge_personal_session_evidence(
    database: Any,
    *,
    tenant_id: str,
    subject_ref: str,
    session_id: str,
) -> int:
    """Remove session-scoped Personal sources/evidence without touching user memories."""

    if database is None:
        return 0
    with database.transaction() as tx:
        uid = tx.id_value(subject_ref)
        source_rows = tx.execute(
            """SELECT source_ref_id FROM personal_sources
               WHERE tenant_id = ? AND subject_ref = ?
                 AND owner_service = 'session' AND source_id = ?""",
            (tenant_id, uid, session_id),
        ).fetchall()
        if not source_rows:
            return 0
        source_ref_ids = [str(row["source_ref_id"]) for row in source_rows]
        placeholders = ", ".join("?" for _ in source_ref_ids)
        tx.execute(
            f"""DELETE FROM personal_evidence_progress
                WHERE tenant_id = ? AND subject_ref = ?
                  AND evidence_id IN (
                      SELECT evidence_id FROM personal_evidence
                      WHERE tenant_id = ? AND subject_ref = ?
                        AND source_ref_id IN ({placeholders})
                  )""",
            (tenant_id, uid, tenant_id, uid, *source_ref_ids),
        )
        tx.execute(
            f"""DELETE FROM personal_evidence
                WHERE tenant_id = ? AND subject_ref = ?
                  AND source_ref_id IN ({placeholders})""",
            (tenant_id, uid, *source_ref_ids),
        )
        tx.execute(
            f"""DELETE FROM personal_sources
                WHERE tenant_id = ? AND subject_ref = ?
                  AND source_ref_id IN ({placeholders})""",
            (tenant_id, uid, *source_ref_ids),
        )
        return len(source_ref_ids)


async def purge_session_storage(
    *,
    tenant_id: str,
    principal_id: str,
    session_id: str,
    sessions: Any,
    journal: Any | None = None,
    catalog_store: Any | None = None,
    assist_store: Any | None = None,
    business_database: Any | None = None,
    attachments: Any | None = None,
) -> RetentionCleanupResult:
    """Erase one inactive Session across Transcript, Journal, Catalog, Assist, and links."""

    from harness_application.identity import AuthenticatedIdentity
    from harness_core.runtime.admission import SessionBusy

    actor = AuthenticatedIdentity(
        principal_id=principal_id,
        principal_kind="user",
        tenant_id=tenant_id,
        roles=frozenset(),
        scopes=frozenset({"session.write", "session.read"}),
        capability_allowlist=frozenset(),
        policy_version="retention-cleanup",
    )
    purged_runs: tuple[str, ...] = ()
    try:
        if sessions is not None:
            await sessions.delete_session(actor, session_id)
    except SessionBusy:
        return RetentionCleanupResult(sessions_skipped_active=1)
    except KeyError:
        pass
    if journal is not None and hasattr(journal, "purge_session_runs"):
        purged_runs = tuple(
            await journal.purge_session_runs(
                tenant_id=tenant_id,
                principal_id=principal_id,
                session_id=session_id,
            )
        )
    catalog_deleted = 0
    if catalog_store is not None and purged_runs and hasattr(catalog_store, "delete_runs"):
        catalog_deleted = int(catalog_store.delete_runs(purged_runs))
    assist_tasks_deleted = 0
    if assist_store is not None and purged_runs and hasattr(assist_store, "delete_for_runs"):
        assist_tasks_deleted = int(await assist_store.delete_for_runs(purged_runs))
    attachment_links_deleted = 0
    if attachments is not None and purged_runs:
        repo = getattr(attachments, "repository", None)
        if repo is not None and hasattr(repo, "delete_links_for_runs"):
            attachment_links_deleted = int(
                repo.delete_links_for_runs(
                    tenant_id=tenant_id,
                    owner_ref=principal_id,
                    run_ids=purged_runs,
                )
            )
    personal_invalidated = 0
    if business_database is not None:
        try:
            personal_invalidated = _purge_personal_session_evidence(
                business_database,
                tenant_id=tenant_id,
                subject_ref=principal_id,
                session_id=session_id,
            )
        except Exception as error:
            logger.warning(
                "personal evidence cleanup failed for session %s: %s",
                session_id,
                type(error).__name__,
            )
    return RetentionCleanupResult(
        sessions_deleted=1,
        runs_purged=len(purged_runs),
        catalog_rows_deleted=catalog_deleted,
        assist_tasks_deleted=assist_tasks_deleted,
        personal_sources_invalidated=personal_invalidated,
        attachment_links_deleted=attachment_links_deleted,
    )


class SessionRetentionCleaner:
    """Periodic physical cleanup of expired Cloud conversations."""

    def __init__(
        self,
        *,
        retention_days: int,
        sessions: Any,
        transcript: Any,
        journal: Any | None = None,
        catalog_store: Any | None = None,
        assist_store: Any | None = None,
        business_database: Any | None = None,
        attachments: Any | None = None,
        clock: Callable[[], datetime] | None = None,
        batch_size: int = 100,
    ) -> None:
        self._retention_days = retention_days
        self._sessions = sessions
        self._transcript = transcript
        self._journal = journal
        self._catalog_store = catalog_store
        self._assist_store = assist_store
        self._business_database = business_database
        self._attachments = attachments
        self._clock = clock or (lambda: datetime.now(UTC))
        self._batch_size = max(1, int(batch_size))

    async def run_once(self) -> RetentionCleanupResult:
        if self._retention_days <= 0:
            return RetentionCleanupResult()
        now = self._clock().astimezone(UTC)
        cutoff = now - timedelta(days=self._retention_days)
        cutoff_iso = cutoff.isoformat().replace("+00:00", "Z")
        totals = [0, 0, 0, 0, 0, 0, 0, 0, 0]
        if self._transcript is not None and hasattr(self._transcript, "list_expired_sessions"):
            expired = self._transcript.list_expired_sessions(
                cutoff_iso, limit=self._batch_size
            )
            for session_id, tenant_id, principal_id in expired:
                result = await purge_session_storage(
                    tenant_id=tenant_id,
                    principal_id=principal_id,
                    session_id=session_id,
                    sessions=self._sessions,
                    journal=self._journal,
                    catalog_store=self._catalog_store,
                    assist_store=self._assist_store,
                    business_database=self._business_database,
                    attachments=self._attachments,
                )
                totals[0] += result.sessions_deleted
                totals[1] += result.sessions_skipped_active
                totals[2] += result.runs_purged
                totals[3] += result.catalog_rows_deleted
                totals[4] += result.assist_tasks_deleted
                totals[6] += result.personal_sources_invalidated
                totals[7] += result.attachment_links_deleted
        if self._assist_store is not None and hasattr(
            self._assist_store, "delete_expired_invocations"
        ):
            totals[5] = int(await self._assist_store.delete_expired_invocations(cutoff_iso))
        if self._attachments is not None and hasattr(self._attachments, "cleanup_orphans"):
            with contextlib.suppress(TypeError):
                totals[8] = int(self._attachments.cleanup_orphans(older_than=timedelta(0)))
        return RetentionCleanupResult(
            sessions_deleted=totals[0],
            sessions_skipped_active=totals[1],
            runs_purged=totals[2],
            catalog_rows_deleted=totals[3],
            assist_tasks_deleted=totals[4],
            assist_invocations_deleted=totals[5],
            personal_sources_invalidated=totals[6],
            attachment_links_deleted=totals[7],
            orphan_attachments_deleted=totals[8],
        )


__all__ = ["RetentionCleanupResult", "SessionRetentionCleaner", "purge_session_storage"]
