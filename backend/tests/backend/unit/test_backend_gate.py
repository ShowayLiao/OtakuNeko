from __future__ import annotations

from scripts import check_backend


def test_batch11_gate_excludes_batch12_optional_dependencies() -> None:
    mcp_tests = {
        "tests/backend/contracts/test_mcp_mapping.py",
        "tests/backend/contracts/test_mcp_projection.py",
        "tests/backend/integration/test_mcp_client_fixture.py",
        "tests/backend/integration/test_mcp_server.py",
        "tests/backend/security/test_mcp_delegation.py",
    }

    batch11_e_excludes = set(check_backend._backend_test_excludes("Batch11-E"))
    batch11_f_excludes = set(check_backend._backend_test_excludes("Batch11-F"))
    batch12_excludes = set(check_backend._backend_test_excludes("Batch12-server"))
    batch11_mypy = check_backend._mypy_backend_args("Batch11-F")
    batch12_mypy = check_backend._mypy_backend_args("Batch12-server")

    assert batch11_e_excludes == mcp_tests | {"tests/backend/migration"}
    assert batch11_f_excludes == mcp_tests
    assert batch12_excludes == {"tests/backend/migration"}
    assert "--exclude" in batch11_mypy
    assert "--exclude" not in batch12_mypy


def test_batch12_server_gate_is_independent_of_batch11_f_importer() -> None:
    batch12_paths = check_backend._source_paths_for_work_package("Batch12-server")
    batch11_f_paths = check_backend._source_paths_for_work_package("Batch11-F")

    assert not any(
        path.startswith("src/otakuneko_migration/") or path == "scripts/import_legacy.py"
        for path in check_backend.REQUIRED_FILES_BATCH12_SERVER + tuple(batch12_paths)
    )
    assert "scripts/mcp_smoke.py" in batch12_paths
    assert "scripts/mcp_client_fixture.py" in batch12_paths
    assert "scripts/mcp_client_fixture.py" in check_backend.REQUIRED_FILES_BATCH12_SERVER
    assert "src/otakuneko_migration" in batch11_f_paths
    assert "scripts/import_legacy.py" in batch11_f_paths
    assert "scripts/mcp_smoke.py" not in batch11_f_paths
    assert "scripts/mcp_client_fixture.py" not in batch11_f_paths


def test_postgres_gate_rejects_skipped_cases_for_every_work_package(tmp_path):
    report = tmp_path / "postgres-skipped.xml"
    report.write_text(
        "<testsuite>"
        '<testcase classname="tests.backend.contracts.test_repository_contract" '
        'name="test_postgresql_repository_contract"><skipped/></testcase>'
        '<testcase classname="tests.backend.integration.test_repositories" '
        'name="test_postgres_migration_opens_empty_schema_and_supports_service_slice">'
        "<skipped/></testcase>"
        '<testcase classname="tests.backend.integration.test_catalog_routing" '
        'name="test_postgres_catalog_import_and_search"><skipped/></testcase>'
        '<testcase classname="tests.backend.integration.test_postgres_migrations" '
        'name="test_postgres_migration_ledger_and_backup_restore"><skipped/></testcase>'
        '<testcase classname="tests.backend.integration.test_postgres_migrations" '
        'name="test_postgres_search_migration_normalizes_legacy_local_titles">'
        "<skipped/></testcase>"
        '<testcase classname="tests.backend.integration.test_postgres_gate04" '
        'name="test_postgresql_merge_commit_rolls_back_atomically_and_replays_receipt">'
        "<skipped/></testcase>"
        '<testcase classname="tests.backend.integration.test_postgres_gate04" '
        'name="test_postgresql_merge_enforces_owner_acl_and_compare_and_swap">'
        "<skipped/></testcase>"
        '<testcase classname="tests.backend.integration.test_postgres_gate04" '
        'name="test_postgresql_concurrent_merge_replay_applies_one_decision">'
        "<skipped/></testcase>"
        '<testcase classname="tests.backend.integration.test_postgres_gate04" '
        'name="test_postgresql_upgrade_preserves_populated_v4_title_and_library_rows">'
        "<skipped/></testcase>"
        "</testsuite>",
        encoding="utf-8",
    )

    for work_package in ("Batch11-B", "Batch11-C", "Batch11-D", "Batch11-E"):
        problems = check_backend._postgres_gate_problems(report, work_package, required=True)
        assert any("test_postgresql_repository_contract: skipped" in item for item in problems)
        if work_package in {"Batch11-C", "Batch11-D", "Batch11-E"}:
            assert any(
                "test_postgres_catalog_import_and_search: skipped" in item for item in problems
            )
        if work_package == "Batch11-E":
            for required_case in check_backend.POSTGRES_E_REQUIRED_TESTS:
                assert any(
                    required_case.split("::", 1)[1] + ": skipped" in item for item in problems
                )
            assert any(
                "test_postgres_migration_ledger_and_backup_restore: skipped" in item
                for item in problems
            )


def test_batch11_e_local_gate_rejects_skipped_restore_case(tmp_path):
    report = tmp_path / "batch11-e-skipped.xml"
    report.write_text(
        "<testsuite>"
        '<testcase classname="tests.backend.integration.test_schema_lifecycle" '
        'name="test_sqlite_schema_ledger_is_idempotent_and_backup_restores_service_data">'
        "<skipped/></testcase>"
        "</testsuite>",
        encoding="utf-8",
    )

    problems = check_backend._batch11_e_local_gate_problems(report)

    assert any(
        "test_sqlite_schema_ledger_is_idempotent_and_backup_restores_service_data: skipped" in item
        for item in problems
    )


def test_batch11_f_postgres_gate_rejects_skipped_backup_restore_case(tmp_path):
    report = tmp_path / "batch11-f-skipped-postgres-restore.xml"
    report.write_text(
        "<testsuite>"
        '<testcase classname="tests.backend.contracts.test_repository_contract" '
        'name="test_postgresql_repository_contract"/>'
        '<testcase classname="tests.backend.integration.test_repositories" '
        'name="test_postgres_migration_opens_empty_schema_and_supports_service_slice"/>'
        '<testcase classname="tests.backend.integration.test_catalog_routing" '
        'name="test_postgres_catalog_import_and_search"/>'
        '<testcase classname="tests.backend.migration.test_legacy_import" '
        'name="test_synthetic_import_postgresql"/>'
        '<testcase classname="tests.backend.migration.test_legacy_import" '
        'name="test_postgresql_source_snapshot_is_read_only_and_fingerprinted"/>'
        '<testcase classname="tests.backend.integration.test_postgres_migrations" '
        'name="test_postgres_migration_ledger_and_backup_restore"><skipped/></testcase>'
        "</testsuite>",
        encoding="utf-8",
    )

    problems = check_backend._postgres_gate_problems(report, "Batch11-F", required=True)

    assert any(
        "test_postgres_migration_ledger_and_backup_restore: skipped" in item for item in problems
    )
