from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile
from collections.abc import Callable, Sequence
from pathlib import Path
from uuid import uuid4

BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPOSITORY_ROOT = BACKEND_ROOT.parent
ARTIFACTS = BACKEND_ROOT / ".artifacts"
POSTGRES_REQUIRED_TESTS = (
    "tests/backend/contracts/test_repository_contract.py::test_postgresql_repository_contract",
    "tests/backend/integration/test_repositories.py"
    "::test_postgres_migration_opens_empty_schema_and_supports_service_slice",
)
POSTGRES_CATALOG_TEST = (
    "tests/backend/integration/test_catalog_routing.py::test_postgres_catalog_import_and_search",
)
POSTGRES_E_REQUIRED_TESTS = (
    "tests/backend/integration/test_postgres_migrations.py"
    "::test_postgres_search_migration_normalizes_legacy_local_titles",
    "tests/backend/integration/test_postgres_gate04.py"
    "::test_postgresql_merge_commit_rolls_back_atomically_and_replays_receipt",
    "tests/backend/integration/test_postgres_gate04.py"
    "::test_postgresql_merge_enforces_owner_acl_and_compare_and_swap",
    "tests/backend/integration/test_postgres_gate04.py"
    "::test_postgresql_concurrent_merge_replay_applies_one_decision",
    "tests/backend/integration/test_postgres_gate04.py"
    "::test_postgresql_upgrade_preserves_populated_v4_title_and_library_rows",
)
POSTGRES_F_REQUIRED_TESTS = (
    "tests/backend/migration/test_legacy_import.py::test_synthetic_import_postgresql",
    "tests/backend/migration/test_legacy_import.py::test_postgresql_source_snapshot_is_read_only_and_fingerprinted",
)
BATCH11_F_REQUIRED_TESTS = (
    "tests/backend/migration/test_legacy_import.py::test_fingerprint_sqlite_snapshot_returns_sha256_after_schema_validation",
    "tests/backend/migration/test_legacy_import.py::test_sqlite_source_reader_yields_bounded_collection_batches",
    "tests/backend/migration/test_legacy_import.py::test_dry_run_is_deterministic_read_only_and_sanitized",
    "tests/backend/migration/test_legacy_import.py::test_dry_run_rejects_staging_path_that_aliases_source_snapshot",
    "tests/backend/migration/test_legacy_import.py::test_dry_run_rejects_report_path_that_aliases_sqlite_target",
    "tests/backend/migration/test_legacy_import.py::test_apply_replays_idempotently_and_never_creates_activity_from_progress",
    "tests/backend/migration/test_legacy_import.py::test_apply_creates_shared_new_media_once_for_multiple_owners",
    "tests/backend/migration/test_legacy_import.py::test_apply_requires_explicit_owner_approval_and_verified_backup",
    "tests/backend/migration/test_legacy_import.py::test_apply_rejects_backup_approved_for_a_different_target",
    "tests/backend/migration/test_legacy_import.py::test_source_fingerprint_mismatch_is_rejected_before_target_access",
    "tests/backend/migration/test_legacy_import.py::test_apply_rejects_changed_owner_crosswalk_after_review",
    "tests/backend/migration/test_legacy_import.py::test_apply_rejects_quarantine_set_changed_after_review",
    "tests/backend/migration/test_legacy_import.py::test_unmapped_source_user_is_quarantined_without_name_matching",
    "tests/backend/migration/test_legacy_import.py::test_failed_target_batch_rolls_back_and_can_resume",
    "tests/backend/migration/test_legacy_import.py::test_apply_commits_and_resumes_between_bounded_batches",
    "tests/backend/migration/test_schedule_classification.py::test_legacy_schedule_is_quarantined_without_explicit_semantics",
    "tests/backend/migration/test_schedule_classification.py::test_schedule_without_absolute_date_is_not_a_calendar_event",
)
BUSINESS_E_REQUIRED_TESTS = (
    "tests/backend/integration/test_http_media.py"
    "::test_local_setup_authenticates_http_services_and_keeps_state_local",
    "tests/backend/integration/test_http_media.py"
    "::test_http_bangumi_oauth_callback_binds_account_and_returns_to_console",
    "tests/backend/integration/test_http_media.py"
    "::test_http_snapshot_preview_selection_confirmation_and_local_commit",
    "tests/backend/integration/test_schema_lifecycle.py"
    "::test_sqlite_schema_ledger_is_idempotent_and_backup_restores_service_data",
    "tests/backend/integration/test_media_merge_migrations.py"
    "::test_sqlite_0004_preserves_existing_progress_rows",
    "tests/backend/integration/test_stage04_provider_provenance.py"
    "::test_second_provider_search_detail_snapshot_preview_and_merge_use_shared_services",
    "tests/backend/performance/test_business_performance.py"
    "::test_sqlite_catalog_scale_queries[10000]",
    "tests/backend/performance/test_business_performance.py"
    "::test_sqlite_catalog_scale_queries[100000]",
    "tests/backend/performance/test_business_performance.py"
    "::test_sqlite_catalog_scale_queries[1000000]",
    "tests/backend/performance/test_business_performance.py"
    "::test_sqlite_queries_remain_bounded_during_100k_import",
    "tests/backend/performance/test_business_performance.py"
    "::test_sqlite_sixty_second_concurrent_load[1]",
    "tests/backend/performance/test_business_performance.py"
    "::test_sqlite_sixty_second_concurrent_load[2]",
    "tests/backend/acceptance/test_standalone.py"
    "::test_installed_business_wheel_launches_outside_repository",
)
MCP_TEST_MODULES = (
    "tests/backend/contracts/test_mcp_mapping.py",
    "tests/backend/contracts/test_mcp_projection.py",
    "tests/backend/integration/test_mcp_client_fixture.py",
    "tests/backend/integration/test_mcp_server.py",
    "tests/backend/security/test_mcp_delegation.py",
)
BATCH12_SERVER_REQUIRED_TESTS = (
    "tests/backend/contracts/test_mcp_mapping.py"
    "::test_user_context_comes_from_identity_service_and_contains_read_scopes_only",
    "tests/backend/security/test_mcp_delegation.py"
    "::test_oauth_introspection_rejects_inactive_expired_and_wrong_audience",
    "tests/backend/security/test_mcp_delegation.py"
    "::test_oauth_introspection_returns_only_allowlisted_identity_claims",
    "tests/backend/security/test_mcp_delegation.py"
    "::test_mcp_system_identity_rechecks_revoked_delegation",
    "tests/backend/integration/test_mcp_server.py"
    "::test_streamable_http_auth_acl_directory_and_safe_projection",
)
REQUIRED_FILES = (
    "src/otakuneko_services/context.py",
    "src/otakuneko_services/contracts.py",
    "src/otakuneko_services/ports.py",
    "src/otakuneko_services/identity.py",
    "src/otakuneko_services/library.py",
    "src/otakuneko_services/progress.py",
    "src/otakuneko_services/calendar.py",
    "src/otakuneko_services/users.py",
    "src/otakuneko_services/settings.py",
    "src/otakuneko_infrastructure/database.py",
    "src/otakuneko_infrastructure/repositories.py",
    "src/otakuneko_infrastructure/repository_sets.py",
    "src/otakuneko_infrastructure/auth.py",
    "src/otakuneko_backend/composition.py",
    "src/otakuneko_backend/config.py",
    "migrations/sqlite/0001_business_core.sql",
    "migrations/postgresql/0001_business_core.sql",
    "tests/backend/contracts/test_identity_lifecycle.py",
    "tests/backend/contracts/test_repository_contract.py",
    "tests/backend/contracts/test_library_progress.py",
    "tests/backend/contracts/test_calendar_lifecycle.py",
    "tests/backend/contracts/test_user_settings.py",
    "tests/backend/security/test_resources.py",
    "tests/backend/security/test_delegation_acl.py",
    "tests/backend/architecture/test_dependencies.py",
    "tests/backend/integration/test_repositories.py",
)
REQUIRED_FILES_C = REQUIRED_FILES + (
    "src/otakuneko_services/catalog.py",
    "src/otakuneko_services/provider_contracts.py",
    "src/otakuneko_infrastructure/catalog_repository.py",
    "src/otakuneko_infrastructure/provider_registry.py",
    "src/otakuneko_infrastructure/providers/http.py",
    "src/otakuneko_infrastructure/providers/bangumi/archive.py",
    "src/otakuneko_infrastructure/providers/bangumi/lookup.py",
    "src/otakuneko_infrastructure/providers/bangumi/registration.py",
    "src/otakuneko_infrastructure/providers/tmdb/lookup.py",
    "src/otakuneko_infrastructure/providers/tmdb/registration.py",
    "src/otakuneko_infrastructure/providers/openlibrary/lookup.py",
    "src/otakuneko_infrastructure/providers/openlibrary/registration.py",
    "scripts/catalog_smoke.py",
    "migrations/sqlite/0002_catalog.sql",
    "migrations/postgresql/0002_catalog.sql",
    "tests/backend/contracts/test_providers.py",
    "tests/backend/contracts/test_media_identity.py",
    "tests/backend/unit/test_media_search.py",
    "tests/backend/integration/test_archive.py",
    "tests/backend/integration/test_catalog_routing.py",
    "tests/backend/security/test_catalog_scope.py",
)
REQUIRED_FILES_D = REQUIRED_FILES_C + (
    "src/otakuneko_services/account_sync.py",
    "src/otakuneko_infrastructure/account_sync_repository.py",
    "src/otakuneko_infrastructure/providers/bangumi/account_connector.py",
    "migrations/sqlite/0003_account_sync.sql",
    "migrations/postgresql/0003_account_sync.sql",
    "tests/backend/contracts/test_account_connectors.py",
    "tests/backend/integration/test_sync_conflicts.py",
    "tests/backend/integration/test_sync_recovery.py",
    "tests/backend/security/test_account_scope.py",
)
REQUIRED_FILES_E = REQUIRED_FILES_D + (
    "src/otakuneko_backend/http_api.py",
    "src/otakuneko_services/normalization.py",
    "migrations/sqlite/0006_catalog_substring_search.sql",
    "migrations/postgresql/0006_catalog_substring_search.sql",
    "tests/backend/integration/test_http_media.py",
    "tests/backend/integration/test_schema_lifecycle.py",
    "tests/backend/integration/test_postgres_migrations.py",
    "tests/backend/performance/test_business_performance.py",
    "tests/backend/acceptance/test_standalone.py",
)
REQUIRED_FILES_F = REQUIRED_FILES_E + (
    "src/otakuneko_migration/__init__.py",
    "src/otakuneko_migration/legacy_import/__init__.py",
    "src/otakuneko_migration/legacy_import/importer.py",
    "src/otakuneko_migration/legacy_import/mapping.py",
    "scripts/import_legacy.py",
    "tests/backend/migration/test_legacy_import.py",
    "tests/backend/migration/test_schedule_classification.py",
)
REQUIRED_FILES_BATCH12_SERVER = REQUIRED_FILES_E + (
    "business/pyproject.toml",
    "src/otakuneko_backend/mcp/__init__.py",
    "src/otakuneko_backend/mcp/identity.py",
    "src/otakuneko_backend/mcp/catalog.py",
    "src/otakuneko_backend/mcp/tools.py",
    "src/otakuneko_backend/mcp/server.py",
    "scripts/mcp_smoke.py",
    "scripts/mcp_client_fixture.py",
    "tests/backend/contracts/test_mcp_mapping.py",
    "tests/backend/security/test_mcp_delegation.py",
    "tests/backend/integration/test_mcp_server.py",
)
PERSONAL_P1_REQUIRED_FILES = (
    "business/pyproject.toml",
    "src/otakuneko_personal/__init__.py",
    "src/otakuneko_personal/contracts.py",
    "src/otakuneko_personal/errors.py",
    "src/otakuneko_personal/ports.py",
    "src/otakuneko_personal/service.py",
    "src/otakuneko_personal/types.py",
    "src/otakuneko_personal_infrastructure/__init__.py",
    "src/otakuneko_personal_infrastructure/repository.py",
    "migrations/sqlite/0008_personal_memory.sql",
    "migrations/postgresql/0007_personal_memory.sql",
    "tests/backend/fixtures/personal_memory_p1_v1.json",
    "tests/backend/contracts/test_personal_types.py",
    "tests/backend/contracts/test_personal_repository.py",
    "tests/backend/architecture/test_dependencies.py",
)
PERSONAL_P1_REQUIRED_TESTS = (
    "tests/backend/contracts/test_personal_types.py"
    "::test_personal_v1_fixture_loads_all_versioned_contracts",
    "tests/backend/contracts/test_personal_types.py"
    "::test_registry_uses_only_trusted_versioned_definitions",
    "tests/backend/contracts/test_personal_types.py"
    "::test_interest_hypothesis_confidence_is_one_of_five_levels",
    "tests/backend/contracts/test_personal_types.py"
    "::test_request_shape_has_no_type_or_schema_registration_fields",
    "tests/backend/contracts/test_personal_repository.py"
    "::test_sqlite_service_persists_memory_and_idempotent_receipt",
    "tests/backend/contracts/test_personal_repository.py"
    "::test_model_payload_cannot_register_a_type_or_choose_subject",
    "tests/backend/contracts/test_personal_repository.py"
    "::test_context_subject_controls_source_access_and_memory_storage",
    "tests/backend/contracts/test_personal_repository.py"
    "::test_memory_write_requires_host_context_and_scope",
    "tests/backend/contracts/test_personal_repository.py"
    "::test_same_operation_key_with_different_content_is_rejected",
    "tests/backend/contracts/test_personal_repository.py"
    "::test_sqlite_compare_and_swap_allows_only_one_concurrent_update",
    "tests/backend/contracts/test_personal_repository.py"
    "::test_source_unique_key_and_personal_records_survive_repository_restart",
    "tests/backend/architecture/test_dependencies.py"
    "::test_personal_domain_is_independent_of_core_business_and_infrastructure",
    "tests/backend/architecture/test_dependencies.py"
    "::test_personal_infrastructure_does_not_depend_on_core_or_transports",
)
PERSONAL_P1_POSTGRES_REQUIRED_TESTS = (
    "tests/backend/contracts/test_personal_repository.py"
    "::test_personal_postgresql_repository_contract",
)
PERSONAL_P2_REQUIRED_FILES = PERSONAL_P1_REQUIRED_FILES + (
    "src/otakuneko_personal/ingestion.py",
    "src/otakuneko_personal_infrastructure/source_clients.py",
    "migrations/sqlite/0009_personal_event_ingestion.sql",
    "migrations/postgresql/0008_personal_event_ingestion.sql",
    "tests/backend/integration/test_evidence_ingestion.py",
    "tests/harness/integration/test_transcript_outbox.py",
)
PERSONAL_P2_REQUIRED_TESTS = PERSONAL_P1_REQUIRED_TESTS + (
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_user_event_registers_digest_only_evidence_and_persists_progress",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_duplicate_event_and_explicit_same_source_return_same_evidence",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_assistant_event_is_consumed_without_becoming_evidence",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_out_of_order_event_does_not_advance_cursor_and_recovers_in_order",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_outbox_recovery_checkpoints_existing_history_and_resumes_after_restart",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_revoked_learning_scope_and_changed_source_version_do_not_learn",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_source_invalidation_event_invalidates_existing_evidence",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_business_event_without_committed_owner_state_cannot_register_evidence",
    "tests/backend/integration/test_evidence_ingestion.py"
    "::test_uncommitted_invalidation_event_cannot_invalidate_source_evidence",
)
PERSONAL_P2_POSTGRES_REQUIRED_TESTS = (
    "tests/backend/contracts/test_personal_repository.py"
    "::test_personal_postgresql_repository_contract",
)
PERSONAL_P3_REQUIRED_FILES = PERSONAL_P2_REQUIRED_FILES + (
    "../ARCHITECTURE.md",
    "../CONTRACTS.md",
    "../docs/adr/ADR-0001.md",
    "../docs/adr/ADR-0017-personal-memory-learning-and-subagent.md",
    "../docs/adr/ADR-0018-personal-memory-continuous-learning.md",
    "../docs/adr/ADR-0019-unified-runtime-task-query-and-context.md",
    "../docs/contracts/personal-memory-learning-v2.md",
    "../docs/migration/MIGRATION.md",
    "../docs/superpowers/plans/2026-11-16-personal-agent-service.md",
    "../docs/reports/Personal-P3.md",
    "src/otakuneko_personal/memory.py",
    "src/otakuneko_personal/proposals.py",
    "src/otakuneko_personal/projection.py",
    "src/otakuneko_personal/tool.py",
    "src/harness_adapters/personal_memory.py",
    "src/otakuneko_personal_infrastructure/memory_repository.py",
    "migrations/sqlite/0010_personal_memory_proposals.sql",
    "migrations/postgresql/0009_personal_memory_proposals.sql",
    "tests/backend/contracts/test_memory_proposal.py",
    "tests/backend/integration/test_memory_projection.py",
    "tests/backend/integration/test_personal_memory_tool.py",
    "tests/backend/security/test_memory_authority.py",
    "tests/backend/architecture/test_personal_gate_scope.py",
    "scripts/check_backend.py",
)
PERSONAL_P3_REQUIRED_TESTS = (
    "tests/backend/contracts/test_memory_proposal.py"
    "::test_receipt_binds_accepted_evidence_and_replays_idempotently",
    "tests/backend/contracts/test_memory_proposal.py"
    "::test_memory_write_replays_receipt_after_source_access_is_revoked",
    "tests/backend/contracts/test_memory_proposal.py"
    "::test_confirm_replays_receipt_after_cas_advances",
    "tests/backend/contracts/test_memory_proposal.py"
    "::test_interest_confidence_only_changes_with_a_new_evidence_set",
    "tests/backend/contracts/test_memory_proposal.py"
    "::test_personal_memory_migrations_add_matching_p3_state",
    "tests/backend/contracts/test_memory_proposal.py"
    "::test_current_source_owner_must_authorize_the_exact_source_version",
    "tests/backend/integration/test_memory_projection.py"
    "::test_l0_rebuild_filters_expired_memory_at_read_time",
    "tests/backend/integration/test_memory_projection.py"
    "::test_confirmed_memory_conflict_is_preserved_and_removed_from_l0",
    "tests/backend/integration/test_memory_projection.py"
    "::test_l0_rebuild_does_not_advance_evidence_progress",
    "tests/backend/integration/test_memory_projection.py"
    "::test_l0_revalidates_source_owner_access_and_version",
    "tests/backend/integration/test_personal_memory_tool.py"
    "::test_harness_memory_proposal_requires_approval_then_reaches_service",
    "tests/backend/security/test_memory_authority.py"
    "::test_model_proposal_cannot_claim_user_asserted_origin",
    "tests/backend/security/test_memory_authority.py"
    "::test_untrusted_inference_without_evidence_is_never_labeled_user_fact",
    "tests/backend/security/test_memory_authority.py"
    "::test_explicit_user_statement_path_requires_trusted_host_scope",
    "tests/backend/security/test_memory_authority.py"
    "::test_source_reference_must_match_current_owner_version",
    "tests/backend/architecture/test_personal_gate_scope.py"
    "::test_personal_gate_python_paths_stop_at_the_registered_work_package_scope",
)
PERSONAL_P3_POSTGRES_REQUIRED_TESTS = PERSONAL_P2_POSTGRES_REQUIRED_TESTS + (
    "tests/backend/contracts/test_memory_proposal.py::test_personal_p3_postgresql_contract",
)

PERSONAL_P2_GATE_EXTRA_PYTHON_FILES = (
    "src/harness_application/sessions/transcript.py",
    "src/harness_application/sessions/sqlite_transcript.py",
    "src/harness_application/sessions/service.py",
    "scripts/check_backend.py",
)


def _python_paths(*file_groups: tuple[str, ...]) -> tuple[str, ...]:
    return tuple(
        dict.fromkeys(path for group in file_groups for path in group if path.endswith(".py"))
    )


PERSONAL_P2_GATE_PYTHON_PATHS = _python_paths(
    PERSONAL_P2_REQUIRED_FILES,
    PERSONAL_P2_GATE_EXTRA_PYTHON_FILES,
)
PERSONAL_P2_GATE_MYPY_PATHS = tuple(
    path
    for path in PERSONAL_P2_GATE_PYTHON_PATHS
    if path.startswith(("src/otakuneko_personal/", "src/otakuneko_personal_infrastructure/"))
)
PERSONAL_P3_GATE_PYTHON_PATHS = _python_paths(PERSONAL_P3_REQUIRED_FILES)
PERSONAL_P3_GATE_MYPY_PATHS = tuple(
    path for path in PERSONAL_P3_GATE_PYTHON_PATHS if path.startswith("src/")
)

PERSONAL_P4_TEST_FILES = tuple(
    path
    for path in PERSONAL_P3_REQUIRED_FILES
    if path.startswith("tests/") and path.endswith(".py")
) + (
    "tests/backend/contracts/test_memory_retrieval.py",
    "tests/backend/integration/test_memory_search_expand.py",
    "tests/harness/integration/test_personal_memory_reader.py",
)
PERSONAL_P4_REQUIRED_FILES = PERSONAL_P3_REQUIRED_FILES + (
    "../docs/reports/Personal-P4.md",
    "src/otakuneko_personal/retrieval.py",
    "src/otakuneko_personal_infrastructure/search.py",
    "src/harness_adapters/memory/personal_client.py",
    "src/otakuneko_backend/personal_context.py",
    "src/otakuneko_backend/mcp/personal_memory.py",
    "src/harness_host/composition.py",
    "tests/backend/personal_retrieval_support.py",
    *PERSONAL_P4_TEST_FILES,
    "scripts/check_backend.py",
)
PERSONAL_P4_REQUIRED_TESTS = PERSONAL_P3_REQUIRED_TESTS + (
    "tests/backend/contracts/test_memory_retrieval.py"
    "::test_reader_returns_bounded_l0_candidates_with_reverifiable_refs",
    "tests/backend/contracts/test_memory_retrieval.py"
    "::test_reader_filters_expired_revoked_review_required_and_invalid_sources",
    "tests/backend/contracts/test_memory_retrieval.py"
    "::test_cross_user_and_revoked_delegation_are_denied",
    "tests/backend/contracts/test_memory_retrieval.py"
    "::test_unbounded_query_and_depth_budget_are_rejected",
    "tests/backend/integration/test_memory_search_expand.py"
    "::test_search_finds_l1_l2_and_authorized_old_conversation",
    "tests/backend/integration/test_memory_search_expand.py"
    "::test_expand_reverifies_each_owner_and_version",
    "tests/backend/integration/test_memory_search_expand.py"
    "::test_search_without_exact_source_reports_unverified",
    "tests/backend/integration/test_memory_search_expand.py"
    "::test_read_only_search_does_not_create_learning_tasks_or_proposals",
    "tests/harness/integration/test_personal_memory_reader.py"
    "::test_core_memory_reader_reads_personal_candidates_as_untrusted_context",
)
PERSONAL_P4_POSTGRES_REQUIRED_TESTS = PERSONAL_P3_POSTGRES_REQUIRED_TESTS + (
    "tests/backend/contracts/test_memory_retrieval.py"
    "::test_retrieval_postgresql_read_path_contract",
)
PERSONAL_P5_TEST_FILES = PERSONAL_P4_TEST_FILES + (
    "tests/backend/contracts/test_learning_settings.py",
    "tests/backend/integration/test_personal_task_outcome.py",
    "tests/backend/security/test_learning_grants.py",
)
PERSONAL_P5_REQUIRED_FILES = PERSONAL_P4_REQUIRED_FILES + (
    "../docs/reports/Personal-P5.md",
    "src/otakuneko_personal/settings.py",
    "src/otakuneko_personal/tasks.py",
    "src/otakuneko_personal/coordinator.py",
    "src/otakuneko_personal/outcomes.py",
    "src/otakuneko_personal_infrastructure/task_repository.py",
    "src/otakuneko_backend/http_api.py",
    "src/otakuneko_backend/composition.py",
    "migrations/sqlite/0011_personal_learning_tasks.sql",
    "migrations/postgresql/0010_personal_learning_tasks.sql",
    "tests/backend/contracts/test_learning_settings.py",
    "tests/backend/integration/test_personal_task_outcome.py",
    "tests/backend/security/test_learning_grants.py",
    "scripts/check_backend.py",
)
PERSONAL_P5_REQUIRED_TESTS = PERSONAL_P4_REQUIRED_TESTS + (
    "tests/backend/contracts/test_learning_settings.py"
    "::test_new_user_defaults_online_on_incremental_off_dreaming_on_when_informed",
    "tests/backend/contracts/test_learning_settings.py"
    "::test_legacy_user_dreaming_is_not_retroactively_enabled",
    "tests/backend/contracts/test_learning_settings.py"
    "::test_settings_update_requires_expected_version_and_idempotency_key",
    "tests/backend/contracts/test_learning_settings.py"
    "::test_settings_replay_is_idempotent_and_conflicts_on_changed_payload",
    "tests/backend/integration/test_personal_task_outcome.py"
    "::test_incremental_off_with_dreaming_on_only_ingests_authorized_range",
    "tests/backend/integration/test_personal_task_outcome.py"
    "::test_frozen_evidence_range_survives_restart_and_duplicate_outcome",
    "tests/backend/integration/test_personal_task_outcome.py"
    "::test_non_terminal_run_outcome_keeps_task_waiting",
    "tests/backend/integration/test_personal_task_outcome.py"
    "::test_terminal_outcome_without_domain_receipts_does_not_advance_progress",
    "tests/backend/integration/test_personal_task_outcome.py"
    "::test_partial_success_keeps_unprocessed_evidence",
    "tests/backend/integration/test_personal_task_outcome.py"
    "::test_unknown_submission_reconciled_by_original_key",
    "tests/backend/integration/test_personal_task_outcome.py"
    "::test_new_evidence_during_run_is_not_consumed_by_current_task",
    "tests/backend/security/test_learning_grants.py"
    "::test_delegation_cannot_exceed_granted_learning_scopes",
    "tests/backend/security/test_learning_grants.py"
    "::test_revoked_delegation_cannot_dispatch_task_query",
    "tests/backend/security/test_learning_grants.py"
    "::test_historical_lookback_requires_separate_authorization",
)
PERSONAL_P5_POSTGRES_REQUIRED_TESTS = PERSONAL_P4_POSTGRES_REQUIRED_TESTS + (
    "tests/backend/contracts/test_learning_settings.py::test_personal_task_postgresql_contract",
)
PERSONAL_P7_TEST_FILES = PERSONAL_P5_TEST_FILES + (
    "tests/backend/contracts/test_personal_goal_schedule.py",
    "tests/backend/security/test_personal_goal_schedule_acl.py",
)
PERSONAL_P7_REQUIRED_FILES = PERSONAL_P5_REQUIRED_FILES + (
    "../docs/reports/Personal-P7.md",
    "src/otakuneko_personal/goals.py",
    "src/otakuneko_personal/schedule.py",
    "src/otakuneko_personal_infrastructure/goal_repository.py",
    "src/otakuneko_backend/mcp/personal_goals.py",
    "migrations/sqlite/0012_personal_goals_schedules.sql",
    "migrations/postgresql/0011_personal_goals_schedules.sql",
    "tests/backend/contracts/test_personal_goal_schedule.py",
    "tests/backend/security/test_personal_goal_schedule_acl.py",
    "scripts/check_backend.py",
)
PERSONAL_P7_REQUIRED_TESTS = PERSONAL_P5_REQUIRED_TESTS + (
    "tests/backend/contracts/test_personal_goal_schedule.py::test_goal_revision_cas_and_receipt",
    "tests/backend/contracts/test_personal_goal_schedule.py"
    "::test_schedule_timezone_deadline_and_repeat_rules",
    "tests/backend/contracts/test_personal_goal_schedule.py"
    "::test_goal_and_schedule_are_not_memory_authority",
    "tests/backend/security/test_personal_goal_schedule_acl.py"
    "::test_cross_user_goal_and_schedule_denied",
    "tests/backend/security/test_personal_goal_schedule_acl.py"
    "::test_revoked_delegation_cannot_read_or_write",
    "tests/backend/security/test_personal_goal_schedule_acl.py"
    "::test_media_calendar_and_personal_schedule_do_not_cross_write_implicitly",
)
PERSONAL_P7_POSTGRES_REQUIRED_TESTS = PERSONAL_P5_POSTGRES_REQUIRED_TESTS + (
    "tests/backend/contracts/test_personal_goal_schedule.py"
    "::test_goal_schedule_postgresql_contract",
)
PERSONAL_P6_TEST_FILES = PERSONAL_P5_TEST_FILES + (
    "tests/backend/contracts/test_memory_forget.py",
    "tests/backend/integration/test_memory_forget_restart.py",
    "tests/harness/security/test_forgotten_context.py",
)
PERSONAL_P6_REQUIRED_FILES = PERSONAL_P5_REQUIRED_FILES + (
    "../docs/reports/Personal-P6.md",
    "src/otakuneko_personal/forget.py",
    "src/harness_application/sessions/context_projection.py",
    "tests/backend/personal_forget_support.py",
    *PERSONAL_P6_TEST_FILES,
)
PERSONAL_P6_REQUIRED_TESTS = PERSONAL_P5_REQUIRED_TESTS + (
    "tests/backend/contracts/test_memory_forget.py"
    "::test_memory_forget_revokes_and_hides_read_paths",
    "tests/backend/contracts/test_memory_forget.py"
    "::test_source_forget_hides_all_versions_and_blocks_tasks",
    "tests/backend/contracts/test_memory_forget.py"
    "::test_forgotten_content_is_hidden_from_search_store_and_ingestion",
    "tests/backend/integration/test_memory_forget_restart.py"
    "::test_forgotten_source_stays_hidden_after_restart",
    "tests/backend/integration/test_memory_forget_restart.py"
    "::test_mcp_search_and_expand_hide_forgotten_source_after_restart",
    "tests/harness/security/test_forgotten_context.py"
    "::test_revoked_transcript_range_is_trimmed_from_projection_and_drops_summary",
    "tests/harness/security/test_forgotten_context.py"
    "::test_next_run_projects_no_revoked_history_entry",
    "tests/harness/security/test_forgotten_context.py"
    "::test_unavailable_personal_context_provider_never_resends_forgotten_content",
)
PERSONAL_P6_POSTGRES_REQUIRED_TESTS = PERSONAL_P5_POSTGRES_REQUIRED_TESTS + (
    "tests/backend/contracts/test_memory_forget.py::test_forget_round_trip_postgres",
)
PERSONAL_P8_TEST_FILES = PERSONAL_P7_TEST_FILES + (
    "tests/backend/acceptance/test_personal_standalone.py",
)
PERSONAL_P8_REQUIRED_FILES = PERSONAL_P7_REQUIRED_FILES + (
    "../docs/reports/Personal-P8.md",
    "src/otakuneko_backend/composition.py",
    "src/otakuneko_backend/http_api.py",
    "src/otakuneko_backend/mcp/server.py",
    "src/otakuneko_infrastructure/database.py",
    "tests/backend/acceptance/test_personal_standalone.py",
)
PERSONAL_P8_REQUIRED_TESTS = PERSONAL_P7_REQUIRED_TESTS + (
    "tests/backend/acceptance/test_personal_standalone.py"
    "::test_http_and_personal_mcp_share_injected_personal_dependencies",
    "tests/backend/acceptance/test_personal_standalone.py"
    "::test_serve_forwards_injected_dependencies",
    "tests/backend/acceptance/test_personal_standalone.py"
    "::test_forgotten_memory_and_revoked_source_are_hidden_from_reads",
    "tests/backend/acceptance/test_personal_standalone.py"
    "::test_business_wheel_installs_and_imports_without_harness",
    "tests/backend/acceptance/test_personal_standalone.py"
    "::test_sqlite_backup_and_restore_preserve_personal_state",
)
PERSONAL_P8_POSTGRES_REQUIRED_TESTS = PERSONAL_P7_POSTGRES_REQUIRED_TESTS + (
    "tests/backend/acceptance/test_personal_standalone.py"
    "::test_standalone_postgres_service_and_http_smoke",
)


def _matches_module(classname: str, module: str) -> bool:
    if not classname:
        return False
    return (
        classname == module
        or classname.endswith("." + module)
        or classname.split(".")[-1] == module.rsplit(".", 1)[-1]
    )


def _venv_python(venv_dir: Path) -> Path:
    if os.name == "nt":
        return venv_dir / "Scripts" / "python.exe"
    return venv_dir / "bin" / "python"


def _clean_env() -> dict[str, str]:
    env = dict(os.environ)
    env.pop("PYTHONPATH", None)
    env["PYTHONNOUSERSITE"] = "1"
    return env


def _missing_or_skipped_cases(report: Path, required: Sequence[str]) -> list[str]:
    if not report.is_file():
        return [f"missing JUnit report {report}"]
    try:
        tree = ET.parse(report)
    except ET.ParseError as error:
        return [f"invalid JUnit report: {error}"]
    cases = list(tree.iter("testcase"))
    problems: list[str] = []
    for node_id in required:
        module_path, function = node_id.split("::", 1)
        module = module_path.removesuffix(".py").replace("/", ".")
        matching = [
            case
            for case in cases
            if case.get("name") == function and _matches_module(case.get("classname", ""), module)
        ]
        if not matching:
            problems.append(f"{node_id}: not executed")
        elif any(child.tag == "skipped" for case in matching for child in case):
            problems.append(f"{node_id}: skipped")
    return problems


def _postgres_gate_problems(report: Path, work_package: str, *, required: bool) -> list[str]:
    if not required:
        return []
    cases = POSTGRES_REQUIRED_TESTS
    if work_package in {"Batch11-C", "Batch11-D", "Batch11-E", "Batch11-F"}:
        cases += POSTGRES_CATALOG_TEST
    if work_package in {"Batch11-E", "Batch11-F"}:
        cases += (
            "tests/backend/integration/test_postgres_migrations.py"
            "::test_postgres_migration_ledger_and_backup_restore",
        )
    if work_package == "Batch11-E":
        cases += POSTGRES_E_REQUIRED_TESTS
    if work_package == "Batch11-F":
        cases += POSTGRES_F_REQUIRED_TESTS
    return _missing_or_skipped_cases(report, cases)


def _batch11_e_local_gate_problems(report: Path) -> list[str]:
    return _missing_or_skipped_cases(report, BUSINESS_E_REQUIRED_TESTS)


def _batch11_f_local_gate_problems(report: Path) -> list[str]:
    return _missing_or_skipped_cases(report, BATCH11_F_REQUIRED_TESTS)


def _source_paths_for_work_package(work_package: str) -> list[str]:
    paths = [
        "src/otakuneko_services",
        "src/otakuneko_infrastructure",
        "src/otakuneko_backend",
        "tests/backend",
        "scripts/check_backend.py",
    ]
    if work_package != "Batch11-B":
        paths.append("scripts/catalog_smoke.py")
    if work_package == "Batch11-F":
        paths.extend(("src/otakuneko_migration", "scripts/import_legacy.py"))
    if work_package == "Batch12-server":
        paths.extend(("scripts/mcp_smoke.py", "scripts/mcp_client_fixture.py"))
    return paths


def _backend_test_excludes(work_package: str) -> tuple[str, ...]:
    excludes: list[str] = []
    if work_package != "Batch11-F":
        excludes.append("tests/backend/migration")
    if work_package != "Batch12-server":
        excludes.extend(MCP_TEST_MODULES)
    return tuple(excludes)


def _mypy_backend_args(work_package: str) -> list[str]:
    args = [
        "mypy",
        "--strict",
        "src/otakuneko_services",
        "src/otakuneko_infrastructure",
        "src/otakuneko_backend",
    ]
    if work_package != "Batch12-server":
        args.extend(("--exclude", r"(^|[/\\])mcp([/\\]|$)"))
    return args


def run(
    label: str,
    args: list[str],
    *,
    env: dict[str, str] | None = None,
    cwd: Path = BACKEND_ROOT,
) -> bool:
    print(f"\n[{label}] {' '.join(args)}", flush=True)
    completed = subprocess.run(
        args,
        cwd=cwd,
        env=env,
        text=True,
        encoding="utf-8",
        errors="replace",
        capture_output=True,
        check=False,
    )
    if completed.stdout:
        print(completed.stdout, end="")
    if completed.stderr:
        print(completed.stderr, end="", file=sys.stderr)
    state = "PASS" if completed.returncode == 0 else f"FAIL (exit {completed.returncode})"
    print(f"[{label}] {state}", flush=True)
    return completed.returncode == 0


_WHEEL_ENTRY_IMPORT_PROBE = '''\
"""Import wheel entry modules with repository sources and HARNESS packages unavailable."""

import importlib
import sys
from pathlib import Path

HARNESS_MODULES = ("harness_core", "harness_application", "harness_adapters", "harness_host")


class HarnessBlocker:
    def find_spec(self, name, path=None, target=None):
        if name == "harness" or name.startswith("harness_"):
            raise ModuleNotFoundError(f"No module named {name!r}", name=name)
        return None


def main(argv):
    install_root = Path(argv[1]).resolve()
    repository_root = Path(argv[2]).resolve()
    venv_root = Path(sys.executable).resolve().parents[1]
    entries = []
    for entry in sys.path:
        if not entry:
            continue
        resolved = Path(entry).resolve()
        if resolved.is_relative_to(repository_root) and not resolved.is_relative_to(venv_root):
            if resolved != install_root:
                continue
        entries.append(entry)
    sys.path = [str(install_root), *entries]
    sys.meta_path.insert(0, HarnessBlocker())
    for module_name in argv[3:]:
        module = importlib.import_module(module_name)
        origin = Path(module.__file__).resolve()
        if not origin.is_relative_to(install_root):
            raise SystemExit(
                f"FAIL: {module_name} was imported from {origin}, not from the installed wheel"
            )
        if any(name in sys.modules for name in HARNESS_MODULES):
            raise SystemExit(f"FAIL: {module_name} imported a HARNESS package")
        print(f"OK {module_name} <- {origin}")
    print("ENTRY IMPORT CHECK PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
'''


def _verify_wheel_entry_imports(wheel: Path, modules: Sequence[str]) -> bool:
    """Check console entry modules stay importable without the HARNESS distribution.

    The standalone business wheel intentionally does not depend on ``harness_*``: the Browser
    Agent assembly is only loaded when an Agent host is explicitly enabled. Importing the
    wheel's entry modules in this probe must therefore succeed with the repository sources and
    every ``harness_*`` package blocked.
    """

    label = "wheel-entry-imports"
    uv = shutil.which("uv")
    if uv is None:
        print(f"[{label}] FAIL: uv is required to install the business wheel", file=sys.stderr)
        return False
    with tempfile.TemporaryDirectory(prefix="wheel-entry-imports-", dir=ARTIFACTS) as temp_dir:
        install_root = Path(temp_dir) / "installed"
        probe = Path(temp_dir) / "entry_import_probe.py"
        probe.write_text(_WHEEL_ENTRY_IMPORT_PROBE, encoding="utf-8")
        install_env = dict(os.environ)
        for variable in ("TEMP", "TMP", "TMPDIR"):
            install_env[variable] = temp_dir
        install = subprocess.run(
            [
                uv,
                "pip",
                "install",
                "--offline",
                "--no-cache",
                "--no-deps",
                "--python",
                sys.executable,
                "--target",
                str(install_root),
                str(wheel.resolve()),
            ],
            cwd=temp_dir,
            env=install_env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        if install.returncode != 0:
            print(
                f"[{label}] FAIL: uv could not install {wheel.name} (exit {install.returncode})",
                file=sys.stderr,
            )
            print(install.stdout, end="")
            print(install.stderr, end="", file=sys.stderr)
            return False
        probe_env = dict(os.environ)
        probe_env.pop("PYTHONPATH", None)
        completed = subprocess.run(
            [sys.executable, str(probe), str(install_root), str(REPOSITORY_ROOT), *modules],
            cwd=temp_dir,
            env=probe_env,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            check=False,
        )
        if completed.stdout:
            print(completed.stdout, end="")
        if completed.returncode != 0:
            print(
                f"[{label}] FAIL: {', '.join(modules)} require HARNESS packages or repository "
                "sources to import from the standalone business wheel",
                file=sys.stderr,
            )
            print(completed.stderr, end="", file=sys.stderr)
            return False
        print(f"[{label}] PASS: {' and '.join(modules)} import with HARNESS packages absent")
        return True


def _personal_p1_gate() -> int:
    missing = [path for path in PERSONAL_P1_REQUIRED_FILES if not (BACKEND_ROOT / path).is_file()]
    if missing:
        for path in missing:
            print(f"FAIL: required Personal-P1 file missing: {path}", file=sys.stderr)
        return 2

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    junit_dir = ARTIFACTS / "junit"
    junit_dir.mkdir(parents=True, exist_ok=True)
    report = junit_dir / "Personal-P1.xml"
    base = [sys.executable, "-m"]
    source_paths = [
        "src/otakuneko_personal",
        "src/otakuneko_personal_infrastructure",
        "tests/backend/contracts/test_personal_types.py",
        "tests/backend/contracts/test_personal_repository.py",
        "tests/backend/architecture/test_dependencies.py",
        "scripts/check_backend.py",
    ]

    passed = run("personal-ruff", base + ["ruff", "check", *source_paths])
    format_ok = run("personal-ruff-format", base + ["ruff", "format", "--check", *source_paths])
    passed = format_ok and passed
    passed = (
        run(
            "personal-mypy",
            base
            + [
                "mypy",
                "--strict",
                "--follow-imports=silent",
                "src/otakuneko_personal",
                "src/otakuneko_personal_infrastructure",
            ],
        )
        and passed
    )

    wheel_ok = False
    with tempfile.TemporaryDirectory(prefix="personal-p1-wheel-", dir=ARTIFACTS) as wheel_temp:
        wheel_root = Path(wheel_temp)
        dist_dir = wheel_root / "dist"
        dist_dir.mkdir()
        built = run(
            "personal-business-wheel-build",
            base + ["build", "--no-isolation", "--wheel", "--outdir", str(dist_dir), "business"],
        )
        passed = built and passed
        wheels = sorted(dist_dir.glob("*.whl")) if built else []
        if len(wheels) != 1:
            print(f"[personal-wheel-content] FAIL: expected one wheel, found {len(wheels)}")
            passed = False
        else:
            wheel = wheels[0]
            with zipfile.ZipFile(wheel) as archive:
                names = set(archive.namelist())
            expected_entries = {
                "otakuneko_personal/contracts.py",
                "otakuneko_personal/types.py",
                "otakuneko_personal/service.py",
                "otakuneko_personal_infrastructure/repository.py",
                "otakuneko_infrastructure/migrations/sqlite/0008_personal_memory.sql",
                "otakuneko_infrastructure/migrations/postgresql/0007_personal_memory.sql",
            }
            missing_entries = sorted(expected_entries - names)
            packaged_core = sorted(
                name
                for name in names
                if name.partition("/")[0]
                in {"harness_core", "harness_adapters", "harness_application", "harness_host"}
            )
            if missing_entries or packaged_core:
                print(
                    "[personal-wheel-content] FAIL: "
                    f"missing={missing_entries}, packaged_core={packaged_core[:5]}"
                )
                passed = False
            else:
                print(
                    "[personal-wheel-content] PASS: Personal packages included; "
                    "Harness packages absent"
                )
                wheel_ok = True

        if wheel_ok:
            venv_dir = wheel_root / "venv"
            created = run("personal-wheel-venv", [sys.executable, "-m", "venv", str(venv_dir)])
            passed = created and passed
            if created:
                python = _venv_python(venv_dir)
                installed = run(
                    "personal-wheel-install",
                    [
                        str(python),
                        "-m",
                        "pip",
                        "install",
                        "--no-index",
                        "--no-deps",
                        "--disable-pip-version-check",
                        str(wheel),
                    ],
                    env=_clean_env(),
                )
                passed = installed and passed
                if installed:
                    import_script = (
                        "from importlib.util import find_spec\n"
                        "import otakuneko_personal, otakuneko_personal_infrastructure\n"
                        "from otakuneko_personal.service import PersonalMemoryService\n"
                        "from otakuneko_personal_infrastructure.repository "
                        "import PersonalRepository\n"
                        "assert find_spec('harness_core') is None\n"
                        "assert find_spec('harness_application') is None\n"
                        "assert find_spec('harness_adapters') is None\n"
                        "assert find_spec('harness_host') is None\n"
                        "print(PersonalMemoryService.__name__, PersonalRepository.__name__)\n"
                    )
                    imported = run(
                        "personal-wheel-import-outside-repository",
                        [str(python), "-I", "-c", import_script],
                        env=_clean_env(),
                        cwd=wheel_root,
                    )
                    passed = imported and passed
                    wheel_ok = imported

    with tempfile.TemporaryDirectory(prefix="pytest-personal-p1-", dir=ARTIFACTS) as pytest_temp:
        pytest_root = Path(pytest_temp)
        test_env = dict(os.environ)
        test_args = base + [
            "pytest",
            "tests/backend/contracts/test_personal_types.py",
            "tests/backend/contracts/test_personal_repository.py",
            "tests/backend/architecture/test_dependencies.py",
            "-q",
            "--disable-warnings",
            f"--basetemp={pytest_root / 'tmp'}",
            f"--junitxml={report}",
        ]
        tests_passed = run("personal-contract-tests", test_args, env=test_env)
        passed = tests_passed and passed
        if tests_passed:
            problems = _missing_or_skipped_cases(report, PERSONAL_P1_REQUIRED_TESTS)
            if problems:
                print(f"[personal-required] FAIL: {'; '.join(problems)}", file=sys.stderr)
                passed = False
            else:
                print(
                    "[personal-required] PASS: SQLite, scope, registry and architecture "
                    "cases executed"
                )

            if os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"):
                postgres_problems = _missing_or_skipped_cases(
                    report, PERSONAL_P1_POSTGRES_REQUIRED_TESTS
                )
                if postgres_problems:
                    print(
                        f"[personal-postgres] FAIL: {'; '.join(postgres_problems)}",
                        file=sys.stderr,
                    )
                    passed = False
                else:
                    print("[personal-postgres] PASS: real PostgreSQL contract executed")
            else:
                print("[personal-postgres] NOT RUN: OTAKUNEKO_TEST_POSTGRES_DSN is unset")

    print(f"\nPersonal-P1 independent gate: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


def _personal_p2_gate() -> int:
    missing = [path for path in PERSONAL_P2_REQUIRED_FILES if not (BACKEND_ROOT / path).is_file()]
    if missing:
        for path in missing:
            print(f"FAIL: required Personal-P2 file missing: {path}", file=sys.stderr)
        return 2

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    junit_dir = ARTIFACTS / "junit"
    junit_dir.mkdir(parents=True, exist_ok=True)
    report = junit_dir / "Personal-P2.xml"
    base = [sys.executable, "-m"]
    source_paths = PERSONAL_P2_GATE_PYTHON_PATHS
    passed = run("personal-p2-ruff", base + ["ruff", "check", *source_paths])
    format_ok = run("personal-p2-ruff-format", base + ["ruff", "format", "--check", *source_paths])
    passed = format_ok and passed
    passed = (
        run(
            "personal-p2-mypy",
            base
            + [
                "mypy",
                "--strict",
                "--follow-imports=silent",
                *PERSONAL_P2_GATE_MYPY_PATHS,
            ],
        )
        and passed
    )

    with tempfile.TemporaryDirectory(prefix="personal-p2-wheel-", dir=ARTIFACTS) as wheel_temp:
        dist_dir = Path(wheel_temp) / "dist"
        dist_dir.mkdir()
        built = run(
            "personal-p2-business-wheel-build",
            base + ["build", "--no-isolation", "--wheel", "--outdir", str(dist_dir), "business"],
        )
        passed = built and passed
        wheels = sorted(dist_dir.glob("*.whl")) if built else []
        if len(wheels) != 1:
            print(f"[personal-p2-wheel-content] FAIL: expected one wheel, found {len(wheels)}")
            passed = False
        else:
            with zipfile.ZipFile(wheels[0]) as archive:
                names = set(archive.namelist())
            expected = {
                "otakuneko_personal/ingestion.py",
                "otakuneko_personal_infrastructure/source_clients.py",
                "otakuneko_infrastructure/migrations/sqlite/0009_personal_event_ingestion.sql",
                "otakuneko_infrastructure/migrations/postgresql/0008_personal_event_ingestion.sql",
            }
            missing_entries = sorted(expected - names)
            packaged_core = sorted(
                name
                for name in names
                if name.partition("/")[0]
                in {"harness_core", "harness_adapters", "harness_application", "harness_host"}
            )
            if missing_entries or packaged_core:
                print(
                    "[personal-p2-wheel-content] FAIL: "
                    f"missing={missing_entries}, packaged_core={packaged_core[:5]}"
                )
                passed = False
            else:
                print("[personal-p2-wheel-content] PASS: ingestion packaged without Harness")

    with tempfile.TemporaryDirectory(prefix="pytest-personal-p2-", dir=ARTIFACTS) as pytest_temp:
        test_args = base + [
            "pytest",
            "tests/backend/contracts/test_personal_types.py",
            "tests/backend/contracts/test_personal_repository.py",
            "tests/backend/architecture/test_dependencies.py",
            "tests/backend/integration/test_evidence_ingestion.py",
            "-q",
            "--disable-warnings",
            f"--basetemp={Path(pytest_temp) / 'tmp'}",
            f"--junitxml={report}",
        ]
        tests_passed = run("personal-p2-contract-tests", test_args)
        passed = tests_passed and passed
        if tests_passed:
            problems = _missing_or_skipped_cases(report, PERSONAL_P2_REQUIRED_TESTS)
            if problems:
                print(f"[personal-p2-required] FAIL: {'; '.join(problems)}", file=sys.stderr)
                passed = False
            else:
                print(
                    "[personal-p2-required] PASS: evidence, ordering, invalidation, "
                    "SQLite and architecture cases executed"
                )
            if os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"):
                postgres_problems = _missing_or_skipped_cases(
                    report, PERSONAL_P2_POSTGRES_REQUIRED_TESTS
                )
                if postgres_problems:
                    print(
                        f"[personal-p2-postgres] FAIL: {'; '.join(postgres_problems)}",
                        file=sys.stderr,
                    )
                    passed = False
                else:
                    print("[personal-p2-postgres] PASS: real PostgreSQL contract executed")
            else:
                print("[personal-p2-postgres] NOT RUN: OTAKUNEKO_TEST_POSTGRES_DSN is unset")

    print(f"\nPersonal-P2 independent gate: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


def _personal_p3_gate() -> int:
    missing = [path for path in PERSONAL_P3_REQUIRED_FILES if not (BACKEND_ROOT / path).is_file()]
    if missing:
        for path in missing:
            print(f"FAIL: required Personal-P3 file missing: {path}", file=sys.stderr)
        return 2

    passed = _personal_p2_gate() == 0
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    junit_dir = ARTIFACTS / "junit"
    junit_dir.mkdir(parents=True, exist_ok=True)
    report = junit_dir / "Personal-P3.xml"
    base = [sys.executable, "-m"]
    source_paths = PERSONAL_P3_GATE_PYTHON_PATHS
    passed = run("personal-p3-ruff", base + ["ruff", "check", *source_paths]) and passed
    passed = (
        run("personal-p3-ruff-format", base + ["ruff", "format", "--check", *source_paths])
        and passed
    )
    passed = (
        run(
            "personal-p3-mypy",
            base
            + [
                "mypy",
                "--strict",
                "--follow-imports=silent",
                *PERSONAL_P3_GATE_MYPY_PATHS,
            ],
        )
        and passed
    )

    with tempfile.TemporaryDirectory(prefix="personal-p3-wheel-", dir=ARTIFACTS) as wheel_temp:
        dist_dir = Path(wheel_temp) / "dist"
        dist_dir.mkdir()
        built = run(
            "personal-p3-business-wheel-build",
            base + ["build", "--no-isolation", "--wheel", "--outdir", str(dist_dir), "business"],
        )
        passed = built and passed
        wheels = sorted(dist_dir.glob("*.whl")) if built else []
        if len(wheels) != 1:
            print(f"[personal-p3-wheel-content] FAIL: expected one wheel, found {len(wheels)}")
            passed = False
        else:
            with zipfile.ZipFile(wheels[0]) as archive:
                names = set(archive.namelist())
            expected = {
                "otakuneko_personal/memory.py",
                "otakuneko_personal/proposals.py",
                "otakuneko_personal/projection.py",
                "otakuneko_personal/tool.py",
                "otakuneko_personal_infrastructure/memory_repository.py",
                "otakuneko_infrastructure/migrations/sqlite/0010_personal_memory_proposals.sql",
                "otakuneko_infrastructure/migrations/postgresql/0009_personal_memory_proposals.sql",
            }
            missing_entries = sorted(expected - names)
            packaged_core = sorted(
                name
                for name in names
                if name.partition("/")[0]
                in {"harness_core", "harness_adapters", "harness_application", "harness_host"}
            )
            if missing_entries or packaged_core:
                print(
                    "[personal-p3-wheel-content] FAIL: "
                    f"missing={missing_entries}, packaged_core={packaged_core[:5]}"
                )
                passed = False
            else:
                print("[personal-p3-wheel-content] PASS: P3 modules packaged without Harness")

    with tempfile.TemporaryDirectory(prefix="pytest-personal-p3-", dir=ARTIFACTS) as pytest_temp:
        test_args = base + [
            "pytest",
            "tests/backend/contracts/test_personal_repository.py",
            "tests/backend/contracts/test_memory_proposal.py",
            "tests/backend/integration/test_memory_projection.py",
            "tests/backend/integration/test_personal_memory_tool.py",
            "tests/backend/security/test_memory_authority.py",
            "tests/backend/architecture/test_personal_gate_scope.py",
            "-q",
            "--disable-warnings",
            f"--basetemp={Path(pytest_temp) / 'tmp'}",
            f"--junitxml={report}",
        ]
        tests_passed = run("personal-p3-contract-tests", test_args)
        passed = tests_passed and passed
        if tests_passed:
            problems = _missing_or_skipped_cases(report, PERSONAL_P3_REQUIRED_TESTS)
            if problems:
                print(f"[personal-p3-required] FAIL: {'; '.join(problems)}", file=sys.stderr)
                passed = False
            else:
                print("[personal-p3-required] PASS: mandatory P3 cases ran")
            if os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"):
                postgres_problems = _missing_or_skipped_cases(
                    report, PERSONAL_P3_POSTGRES_REQUIRED_TESTS
                )
                if postgres_problems:
                    print(
                        f"[personal-p3-postgres] FAIL: {'; '.join(postgres_problems)}",
                        file=sys.stderr,
                    )
                    passed = False
                else:
                    print("[personal-p3-postgres] PASS: real PostgreSQL contracts executed")
            else:
                print("[personal-p3-postgres] NOT RUN: OTAKUNEKO_TEST_POSTGRES_DSN is unset")

    print(f"\nPersonal-P3 independent gate: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


def _personal_work_package_gate(
    *,
    name: str,
    required_files: Sequence[str],
    required_tests: Sequence[str],
    postgres_required_tests: Sequence[str],
    source_paths: Sequence[str],
    test_files: Sequence[str],
    wheel_expected: Sequence[str],
    prior_gate: Callable[[], int],
) -> int:
    """Run the standard independent gate for a Personal-Px work package.

    Every package re-runs the previous package's gate, then lints/types the
    personal packages, builds the standalone business wheel (asserting personal
    modules are packaged and Harness Core is not), executes the package tests
    with mandatory case ids, and requires real PostgreSQL contracts when a DSN
    is configured.
    """
    label = name.lower()
    missing = [path for path in required_files if not (BACKEND_ROOT / path).is_file()]
    if missing:
        for path in missing:
            print(f"FAIL: required Personal-{name} file missing: {path}", file=sys.stderr)
        return 2

    passed = prior_gate() == 0
    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    junit_dir = ARTIFACTS / "junit"
    junit_dir.mkdir(parents=True, exist_ok=True)
    report = junit_dir / f"Personal-{name}.xml"
    base = [sys.executable, "-m"]
    checked_paths = list(source_paths)
    # P2/P3 type-check production sources; test modules can have duplicate
    # top-level and `tests.*` names when supplied as mypy roots.
    mypy_paths = [path for path in checked_paths if path.startswith("src/")]
    passed = run(f"personal-{label}-ruff", base + ["ruff", "check", *checked_paths]) and passed
    passed = (
        run(
            f"personal-{label}-ruff-format",
            base + ["ruff", "format", "--check", *checked_paths],
        )
        and passed
    )
    passed = (
        run(
            f"personal-{label}-mypy",
            base + ["mypy", "--strict", "--follow-imports=silent", *mypy_paths],
        )
        and passed
    )
    if "tests/backend/personal_retrieval_support.py" in checked_paths:
        passed = (
            run(
                f"personal-{label}-support-mypy",
                base
                + [
                    "mypy",
                    "--strict",
                    "--follow-imports=silent",
                    "tests/backend/personal_retrieval_support.py",
                ],
            )
            and passed
        )

    with tempfile.TemporaryDirectory(
        prefix=f"personal-{label}-wheel-", dir=ARTIFACTS
    ) as wheel_temp:
        dist_dir = Path(wheel_temp) / "dist"
        dist_dir.mkdir()
        built = run(
            f"personal-{label}-business-wheel-build",
            base + ["build", "--no-isolation", "--wheel", "--outdir", str(dist_dir), "business"],
        )
        passed = built and passed
        wheels = sorted(dist_dir.glob("*.whl")) if built else []
        if len(wheels) != 1:
            print(f"[personal-{label}-wheel-content] FAIL: expected one wheel, found {len(wheels)}")
            passed = False
        else:
            with zipfile.ZipFile(wheels[0]) as archive:
                names = set(archive.namelist())
            expected = set(wheel_expected)
            missing_entries = sorted(expected - names)
            packaged_core = sorted(
                entry
                for entry in names
                if entry.partition("/")[0]
                in {"harness_core", "harness_adapters", "harness_application", "harness_host"}
            )
            if missing_entries or packaged_core:
                print(
                    f"[personal-{label}-wheel-content] FAIL: "
                    f"missing={missing_entries}, packaged_core={packaged_core[:5]}"
                )
                passed = False
            else:
                print(f"[personal-{label}-wheel-content] PASS: {name} modules packaged")

    with tempfile.TemporaryDirectory(
        prefix=f"pytest-personal-{label}-", dir=ARTIFACTS
    ) as pytest_temp:
        test_args = base + [
            "pytest",
            *test_files,
            "-q",
            "--disable-warnings",
            f"--basetemp={Path(pytest_temp) / 'tmp'}",
            f"--junitxml={report}",
        ]
        tests_passed = run(f"personal-{label}-contract-tests", test_args)
        passed = tests_passed and passed
        if tests_passed:
            problems = _missing_or_skipped_cases(report, required_tests)
            if problems:
                print(f"[personal-{label}-required] FAIL: {'; '.join(problems)}", file=sys.stderr)
                passed = False
            else:
                print(f"[personal-{label}-required] PASS: mandatory {name} cases ran")
            if os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"):
                postgres_problems = _missing_or_skipped_cases(report, postgres_required_tests)
                if postgres_problems:
                    print(
                        f"[personal-{label}-postgres] FAIL: {'; '.join(postgres_problems)}",
                        file=sys.stderr,
                    )
                    passed = False
                else:
                    print(f"[personal-{label}-postgres] PASS: real PostgreSQL contracts executed")
            else:
                print(f"[personal-{label}-postgres] NOT RUN: OTAKUNEKO_TEST_POSTGRES_DSN is unset")

    print(f"\nPersonal-{name} independent gate: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


def _personal_p4_gate() -> int:
    return _personal_work_package_gate(
        name="P4",
        required_files=PERSONAL_P4_REQUIRED_FILES,
        required_tests=PERSONAL_P4_REQUIRED_TESTS,
        postgres_required_tests=PERSONAL_P4_POSTGRES_REQUIRED_TESTS,
        source_paths=(
            "src/otakuneko_personal",
            "src/otakuneko_personal_infrastructure",
            "src/harness_adapters/memory",
            "src/otakuneko_backend/personal_context.py",
            "src/otakuneko_backend/mcp/personal_memory.py",
            "src/harness_host/composition.py",
            "tests/backend/personal_retrieval_support.py",
            *PERSONAL_P4_TEST_FILES,
            "scripts/check_backend.py",
        ),
        test_files=PERSONAL_P4_TEST_FILES,
        wheel_expected=(
            "otakuneko_personal/retrieval.py",
            "otakuneko_personal_infrastructure/search.py",
            "otakuneko_backend/personal_context.py",
            "otakuneko_backend/mcp/personal_memory.py",
        ),
        prior_gate=_personal_p3_gate,
    )


def _personal_p5_gate() -> int:
    return _personal_work_package_gate(
        name="P5",
        required_files=PERSONAL_P5_REQUIRED_FILES,
        required_tests=PERSONAL_P5_REQUIRED_TESTS,
        postgres_required_tests=PERSONAL_P5_POSTGRES_REQUIRED_TESTS,
        source_paths=(
            "src/otakuneko_personal",
            "src/otakuneko_personal_infrastructure",
            "src/harness_adapters/memory",
            "src/otakuneko_backend/personal_context.py",
            "src/otakuneko_backend/mcp",
            *PERSONAL_P5_TEST_FILES,
            "scripts/check_backend.py",
        ),
        test_files=PERSONAL_P5_TEST_FILES,
        wheel_expected=(
            "otakuneko_personal/settings.py",
            "otakuneko_personal/tasks.py",
            "otakuneko_personal/coordinator.py",
            "otakuneko_personal/outcomes.py",
            "otakuneko_personal_infrastructure/task_repository.py",
            "otakuneko_infrastructure/migrations/sqlite/0011_personal_learning_tasks.sql",
            "otakuneko_infrastructure/migrations/postgresql/0010_personal_learning_tasks.sql",
        ),
        prior_gate=_personal_p4_gate,
    )


def _personal_p7_gate() -> int:
    return _personal_work_package_gate(
        name="P7",
        required_files=PERSONAL_P7_REQUIRED_FILES,
        required_tests=PERSONAL_P7_REQUIRED_TESTS,
        postgres_required_tests=PERSONAL_P7_POSTGRES_REQUIRED_TESTS,
        source_paths=(
            "src/otakuneko_personal",
            "src/otakuneko_personal_infrastructure",
            "src/harness_adapters/memory",
            "src/otakuneko_backend/personal_context.py",
            "src/otakuneko_backend/mcp",
            *PERSONAL_P7_TEST_FILES,
            "scripts/check_backend.py",
        ),
        test_files=PERSONAL_P7_TEST_FILES,
        wheel_expected=(
            "otakuneko_personal/goals.py",
            "otakuneko_personal/schedule.py",
            "otakuneko_personal_infrastructure/goal_repository.py",
            "otakuneko_backend/mcp/personal_goals.py",
            "otakuneko_infrastructure/migrations/sqlite/0012_personal_goals_schedules.sql",
            "otakuneko_infrastructure/migrations/postgresql/0011_personal_goals_schedules.sql",
        ),
        prior_gate=_personal_p5_gate,
    )


def _personal_p6_gate() -> int:
    return _personal_work_package_gate(
        name="P6",
        required_files=PERSONAL_P6_REQUIRED_FILES,
        required_tests=PERSONAL_P6_REQUIRED_TESTS,
        postgres_required_tests=PERSONAL_P6_POSTGRES_REQUIRED_TESTS,
        source_paths=(
            "src/otakuneko_personal",
            "src/otakuneko_personal_infrastructure",
            "src/harness_adapters/memory",
            "src/harness_application/sessions/transcript.py",
            "src/harness_application/sessions/sqlite_transcript.py",
            "src/otakuneko_backend/personal_context.py",
            "src/otakuneko_backend/mcp/personal_memory.py",
            "tests/backend/personal_forget_support.py",
            *PERSONAL_P6_TEST_FILES,
            "scripts/check_backend.py",
        ),
        test_files=PERSONAL_P6_TEST_FILES,
        wheel_expected=(
            "otakuneko_personal/forget.py",
            "otakuneko_personal_infrastructure/memory_repository.py",
            "otakuneko_backend/personal_context.py",
            "otakuneko_backend/mcp/personal_memory.py",
        ),
        prior_gate=_personal_p5_gate,
    )


def _personal_p8_gate() -> int:
    return _personal_work_package_gate(
        name="P8",
        required_files=PERSONAL_P8_REQUIRED_FILES,
        required_tests=PERSONAL_P8_REQUIRED_TESTS,
        postgres_required_tests=PERSONAL_P8_POSTGRES_REQUIRED_TESTS,
        source_paths=(
            "src/otakuneko_backend/composition.py",
            "src/otakuneko_backend/mcp/server.py",
            "src/otakuneko_infrastructure/database.py",
            *PERSONAL_P8_TEST_FILES,
            "scripts/check_backend.py",
        ),
        test_files=PERSONAL_P8_TEST_FILES,
        wheel_expected=(
            "otakuneko_backend/composition.py",
            "otakuneko_backend/http_api.py",
            "otakuneko_backend/mcp/server.py",
        ),
        prior_gate=_personal_p7_gate,
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Independent OtakuNeko business backend gate")
    parser.add_argument(
        "--work-package",
        choices=(
            "Batch11-B",
            "Batch11-C",
            "Batch11-D",
            "Batch11-E",
            "Batch11-F",
            "Batch12-server",
            "Personal-P1",
            "Personal-P2",
            "Personal-P3",
            "Personal-P4",
            "Personal-P5",
            "Personal-P6",
            "Personal-P7",
            "Personal-P8",
        ),
        required=True,
    )
    parser.add_argument(
        "--require-postgres",
        action="store_true",
        help="Fail unless the real PostgreSQL contract tests actually execute (CI mode).",
    )
    args = parser.parse_args()
    if args.require_postgres and not os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN"):
        print(
            "FAIL: --require-postgres requires OTAKUNEKO_TEST_POSTGRES_DSN to be set",
            file=sys.stderr,
        )
        return 2
    expected_venv = (BACKEND_ROOT / ".venv").resolve()
    if expected_venv not in Path(sys.executable).resolve().parents:
        print(
            f"FAIL: Python is not running from {expected_venv}: {sys.executable}", file=sys.stderr
        )
        return 2
    print(f"Python: {sys.executable}")

    if args.work_package == "Personal-P1":
        return _personal_p1_gate()
    if args.work_package == "Personal-P2":
        return _personal_p2_gate()
    if args.work_package == "Personal-P3":
        return _personal_p3_gate()
    if args.work_package == "Personal-P4":
        return _personal_p4_gate()
    if args.work_package == "Personal-P5":
        return _personal_p5_gate()
    if args.work_package == "Personal-P6":
        return _personal_p6_gate()
    if args.work_package == "Personal-P7":
        return _personal_p7_gate()
    if args.work_package == "Personal-P8":
        return _personal_p8_gate()

    missing = [
        path
        for path in (
            REQUIRED_FILES
            if args.work_package == "Batch11-B"
            else REQUIRED_FILES_D
            if args.work_package == "Batch11-D"
            else REQUIRED_FILES_E
            if args.work_package == "Batch11-E"
            else REQUIRED_FILES_F
            if args.work_package == "Batch11-F"
            else REQUIRED_FILES_BATCH12_SERVER
            if args.work_package == "Batch12-server"
            else REQUIRED_FILES_C
        )
        if not (BACKEND_ROOT / path).is_file()
    ]
    if missing:
        for path in missing:
            print(f"FAIL: required {args.work_package} file missing: {path}", file=sys.stderr)
        return 2
    if args.work_package == "Batch11-E":
        required_documents = (
            "docs/runbooks/business-backend.md",
            "docs/compatibility/business-api-inventory.md",
            "docs/compatibility/service-contracts.md",
            "docs/compatibility/provider-matrix.md",
        )
        missing_documents = [
            path for path in required_documents if not (REPOSITORY_ROOT / path).is_file()
        ]
        if missing_documents:
            for path in missing_documents:
                print(f"FAIL: required Batch11-E document missing: {path}", file=sys.stderr)
            return 2
    if args.work_package == "Batch11-F":
        required_documents = (
            "docs/runbooks/legacy-import.md",
            "docs/reports/Batch11-F.md",
        )
        missing_documents = [
            path for path in required_documents if not (REPOSITORY_ROOT / path).is_file()
        ]
        if missing_documents:
            for path in missing_documents:
                print(f"FAIL: required Batch11-F document missing: {path}", file=sys.stderr)
            return 2
    if args.work_package == "Batch12-server":
        required_documents = (
            "docs/adr/ADR-0008-identity-authentication-and-delegation.md",
            "docs/compatibility/service-contracts.md",
            "docs/compatibility/mcp-contract.md",
            "docs/compatibility/mcp-capabilities.md",
            "docs/runbooks/mcp.md",
            "docs/reports/Batch12.md",
        )
        missing_documents = [
            path for path in required_documents if not (REPOSITORY_ROOT / path).is_file()
        ]
        if missing_documents:
            for path in missing_documents:
                print(f"FAIL: required Batch12-server document missing: {path}", file=sys.stderr)
            return 2

    ARTIFACTS.mkdir(parents=True, exist_ok=True)
    report = ARTIFACTS / "junit" / f"{args.work_package}.xml"
    report.parent.mkdir(parents=True, exist_ok=True)
    report.unlink(missing_ok=True)
    source_paths = _source_paths_for_work_package(args.work_package)
    base = [sys.executable, "-m"]
    passed = True
    wheel_dir = ARTIFACTS / "business-wheel"
    if args.work_package in {"Batch11-E", "Batch11-F", "Batch12-server"}:
        wheel_dir = wheel_dir / f"{args.work_package}-{uuid4().hex}"
    wheel_dir.mkdir(parents=True, exist_ok=True)
    passed &= run(
        "wheel-build",
        base
        + [
            "build",
            "--no-isolation",
            "--wheel",
            "--outdir",
            str(wheel_dir),
            str(BACKEND_ROOT / "business"),
        ],
    )
    if args.work_package == "Batch11-F":
        passed &= run(
            "mypy-legacy-import",
            base + ["mypy", "--strict", "src/otakuneko_migration"],
        )
    wheels = sorted(
        wheel_dir.glob("otakuneko_backend-*.whl"), key=lambda path: path.stat().st_mtime
    )
    wheel_ok = bool(wheels)
    if not wheels:
        print("[wheel-content] FAIL: no wheel was produced", file=sys.stderr)
        passed = False
    else:
        with zipfile.ZipFile(wheels[-1]) as wheel:
            names = set(wheel.namelist())
            needed = {
                "otakuneko_services/identity.py",
                "otakuneko_services/catalog.py",
                "otakuneko_infrastructure/repository_sets.py",
                "otakuneko_infrastructure/providers/bangumi/lookup.py",
                "otakuneko_infrastructure/migrations/sqlite/0001_business_core.sql",
                "otakuneko_infrastructure/migrations/sqlite/0002_catalog.sql",
                "otakuneko_infrastructure/migrations/postgresql/0001_business_core.sql",
                "otakuneko_infrastructure/migrations/postgresql/0002_catalog.sql",
            }
            if args.work_package in {"Batch11-D", "Batch11-E"}:
                needed |= {
                    "otakuneko_services/account_sync.py",
                    "otakuneko_infrastructure/account_sync_repository.py",
                    "otakuneko_infrastructure/providers/bangumi/account_connector.py",
                    "otakuneko_infrastructure/migrations/sqlite/0003_account_sync.sql",
                    "otakuneko_infrastructure/migrations/postgresql/0003_account_sync.sql",
                }
            if args.work_package == "Batch11-E":
                needed |= {
                    "otakuneko_backend/http_api.py",
                    "otakuneko_backend/config.py",
                    "otakuneko_backend/composition.py",
                    "otakuneko_infrastructure/migrations/sqlite/0004_media_merge.sql",
                    "otakuneko_infrastructure/migrations/sqlite/0005_media_title_provenance.sql",
                    "otakuneko_infrastructure/migrations/sqlite/0006_catalog_substring_search.sql",
                    "otakuneko_infrastructure/migrations/postgresql/0004_media_merge.sql",
                    "otakuneko_infrastructure/migrations/postgresql/0005_media_title_provenance.sql",
                    "otakuneko_infrastructure/migrations/postgresql/0006_catalog_substring_search.sql",
                    "otakuneko_services/normalization.py",
                }
            if args.work_package == "Batch12-server":
                needed |= {
                    "otakuneko_backend/mcp/__init__.py",
                    "otakuneko_backend/mcp/identity.py",
                    "otakuneko_backend/mcp/catalog.py",
                    "otakuneko_backend/mcp/tools.py",
                    "otakuneko_backend/mcp/server.py",
                }
            if args.work_package == "Batch11-B":
                needed -= {
                    "otakuneko_services/catalog.py",
                    "otakuneko_infrastructure/providers/bangumi/lookup.py",
                    "otakuneko_infrastructure/migrations/sqlite/0002_catalog.sql",
                    "otakuneko_infrastructure/migrations/postgresql/0002_catalog.sql",
                }
            missing_wheel = needed - names
            if missing_wheel:
                print(f"[wheel-content] FAIL: missing {sorted(missing_wheel)}", file=sys.stderr)
                passed = False
                wheel_ok = False
            else:
                print("[wheel-content] PASS: business services and migrations are packaged")
            if args.work_package == "Batch11-F" and any(
                name.startswith("otakuneko_migration/") for name in names
            ):
                print(
                    "[wheel-content] FAIL: offline migration tooling leaked into business wheel",
                    file=sys.stderr,
                )
                passed = False
            entry_points = next(
                (name for name in names if name.endswith(".dist-info/entry_points.txt")), None
            )
            if args.work_package in {"Batch11-E", "Batch12-server"}:
                if entry_points is None:
                    print(
                        "[wheel-content] FAIL: console entry point metadata is missing",
                        file=sys.stderr,
                    )
                    passed = False
                    wheel_ok = False
                else:
                    entry_text = wheel.read(entry_points).decode("utf-8")
                    required_entries = ["otakuneko-backend = otakuneko_backend.http_api:main"]
                    if args.work_package == "Batch12-server":
                        required_entries.append("otakuneko-mcp = otakuneko_backend.mcp.server:main")
                    missing_entries = [
                        entry for entry in required_entries if entry not in entry_text
                    ]
                    if missing_entries:
                        print(
                            f"[wheel-content] FAIL: missing console entries {missing_entries}",
                            file=sys.stderr,
                        )
                        passed = False
                        wheel_ok = False
                if args.work_package == "Batch12-server":
                    metadata_name = next(
                        (name for name in names if name.endswith(".dist-info/METADATA")), None
                    )
                    metadata = wheel.read(metadata_name).decode("utf-8") if metadata_name else ""
                    if "Provides-Extra: mcp" not in metadata or "mcp==2.3.0" not in metadata:
                        print(
                            "[wheel-content] FAIL: pinned MCP optional dependency is missing",
                            file=sys.stderr,
                        )
                        passed = False
                        wheel_ok = False
    if wheel_ok and args.work_package in {"Batch11-E", "Batch11-F", "Batch12-server"}:
        entry_modules = ["otakuneko_backend.http_api"]
        if args.work_package == "Batch12-server":
            entry_modules.append("otakuneko_backend.mcp.server")
        # ``mcp`` is a declared optional wheel dependency and ``mcp==2.3.0`` is a backend dev
        # dependency, so the gate interpreter provides it; HARNESS packages must not be needed.
        passed &= _verify_wheel_entry_imports(wheels[-1], entry_modules)
    passed &= run("ruff", base + ["ruff", "check", *source_paths])
    passed &= run("ruff-format", base + ["ruff", "format", "--check", *source_paths])
    passed &= run(
        "mypy-business",
        base + _mypy_backend_args(args.work_package),
    )
    with tempfile.TemporaryDirectory(
        prefix=f"pytest-{args.work_package.lower()}-", dir=ARTIFACTS
    ) as temp_dir:
        test_env = dict(os.environ)
        if args.work_package == "Batch11-E":
            test_env["OTAKUNEKO_RUN_PERFORMANCE"] = "1"
        if args.work_package in {"Batch11-E", "Batch11-F", "Batch12-server"}:
            test_env["OTAKUNEKO_BUSINESS_WHEEL_PATH"] = str(wheels[-1]) if wheel_ok else ""
        test_args = base + [
            "pytest",
            "tests/backend",
            "-q",
            "--disable-warnings",
            f"--basetemp={temp_dir}",
            f"--junitxml={report}",
        ]
        for excluded_path in _backend_test_excludes(args.work_package):
            test_args.extend(("--ignore", excluded_path))
        passed &= run(
            "backend-tests",
            test_args,
            env=test_env,
        )
    postgres_dsn = os.environ.get("OTAKUNEKO_TEST_POSTGRES_DSN")
    postgres_required = args.work_package in {"Batch11-E", "Batch11-F"} or args.require_postgres
    if args.work_package == "Batch11-E":
        local_problems = _batch11_e_local_gate_problems(report)
        if local_problems:
            print(f"[sqlite-required] FAIL: {'; '.join(local_problems)}", file=sys.stderr)
            passed = False
        else:
            print(
                "[sqlite-required] PASS: HTTP, SQLite restore, performance and "
                "standalone cases executed"
            )
    if args.work_package == "Batch11-F":
        local_problems = _batch11_f_local_gate_problems(report)
        if local_problems:
            print(f"[synthetic-required] FAIL: {'; '.join(local_problems)}", file=sys.stderr)
            passed = False
        else:
            print(
                "[synthetic-required] PASS: bounded streaming, path safety, mapping, quarantine, "
                "batch resume and replay cases executed"
            )
    if args.work_package == "Batch12-server":
        local_problems = _missing_or_skipped_cases(report, BATCH12_SERVER_REQUIRED_TESTS)
        if local_problems:
            print(f"[mcp-required] FAIL: {'; '.join(local_problems)}", file=sys.stderr)
            passed = False
        else:
            print(
                "[mcp-required] PASS: OAuth mapping, delegation recheck, and loopback server "
                "contract cases executed"
            )
    if postgres_required and not postgres_dsn:
        print(
            "[postgres-required] FAIL: OTAKUNEKO_TEST_POSTGRES_DSN is unset; "
            "real PostgreSQL evidence is required",
            file=sys.stderr,
        )
        passed = False
    elif postgres_required or postgres_dsn:
        problems = _postgres_gate_problems(report, args.work_package, required=True)
        if problems:
            print(f"[postgres-required] FAIL: {'; '.join(problems)}", file=sys.stderr)
            passed = False
        else:
            print("[postgres-required] PASS: real PostgreSQL contract tests executed")
    print(f"\n{args.work_package} independent gate: {'PASS' if passed else 'FAIL'}")
    if not postgres_dsn:
        print("PostgreSQL integration: NOT RUN (OTAKUNEKO_TEST_POSTGRES_DSN is unset)")
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
