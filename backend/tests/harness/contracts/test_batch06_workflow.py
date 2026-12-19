"""Keep the offline CI workflows aligned with the implemented release gates."""

from __future__ import annotations

from pathlib import Path


def _workflow_text(repository_root: Path, name: str) -> str:
    return (repository_root / ".github" / "workflows" / name).read_text(encoding="utf-8")


def test_offline_workflow_runs_gates_and_keeps_safe_summary() -> None:
    repository_root = Path(__file__).resolve().parents[4]
    workflow = _workflow_text(repository_root, "harness-offline.yml")

    assert "on:\n  workflow_call:\n" in workflow
    assert "\n  pull_request:" not in workflow
    assert "\n  push:" not in workflow
    assert "scripts/check.py --batch CCO-R1.2" in workflow
    assert "scripts/evaluate.py context run" in workflow
    assert "--suite ../benchmarks/otakuneko-context-quality-v1/suite.json" in workflow
    assert "--profile full" in workflow
    assert "--mode offline" in workflow
    assert "scripts/evaluate.py context evaluate" in workflow
    assert "--gate ../benchmarks/otakuneko-context-quality-v1/gate.json" in workflow
    assert "tests/harness/benchmark/test_context_quality.py" in workflow
    assert "CCO-R1.2 offline gate: $GATE_RESULT" in workflow
    assert "C5 offline context quality gate: $GATE_RESULT" in workflow
    assert "GITHUB_STEP_SUMMARY" in workflow
    assert "upload-artifact" not in workflow
    assert "retention-days" not in workflow
    assert "backend/.artifacts/junit/CCO-R1.2.xml" not in workflow
    assert "backend/.artifacts/context-quality/**" not in workflow
    assert "| tee" not in workflow
    assert "C5 context report:" not in workflow


def test_business_workflow_requires_real_postgresql_service_and_gate() -> None:
    repository_root = Path(__file__).resolve().parents[4]
    workflow = _workflow_text(repository_root, "business-offline.yml")

    assert "on:\n  workflow_call:\n" in workflow
    assert "\n  pull_request:" not in workflow
    assert "\n  push:" not in workflow
    assert "runs-on: ubuntu-24.04" in workflow
    assert "image: postgres:16" in workflow
    assert "pg_isready -U otakuneko_test -d otakuneko_test" in workflow
    assert "POSTGRES_DB: otakuneko_test" in workflow
    assert "POSTGRES_USER: otakuneko_test" in workflow
    assert "POSTGRES_PASSWORD: placeholder" in workflow
    assert "uv sync --locked --extra postgresql" in workflow
    assert (
        "OTAKUNEKO_TEST_POSTGRES_DSN: postgresql://otakuneko_test:placeholder@127.0.0.1:5432/otakuneko_test"
        in workflow
    )
    assert "--work-package Batch11-B" in workflow
    assert "--require-postgres" in workflow
    assert "Batch11-B business gate: $GATE_RESULT" in workflow
    assert "GITHUB_STEP_SUMMARY" in workflow
    assert "upload-artifact" not in workflow
    assert "retention-days" not in workflow
    assert "backend/.artifacts/junit/Batch11-B.xml" not in workflow
    assert "backend/.artifacts/business-wheel/**" not in workflow


def test_frontend_workflow_covers_unit_offline_playwright_and_inspector() -> None:
    repository_root = Path(__file__).resolve().parents[4]
    workflow = _workflow_text(repository_root, "frontend-quality.yml")

    assert "on:\n  workflow_call:\n" in workflow
    assert "\n  pull_request:" not in workflow
    assert "\n  push:" not in workflow
    for command in ("pnpm lint", "pnpm typecheck", "pnpm test", "pnpm build"):
        assert command in workflow
    assert "playwright install --with-deps chromium" in workflow
    assert "playwright test --config=offline.config.ts" in workflow
    assert "playwright test --config=offline-inspector.config.ts" in workflow
    assert "run-inspector" in workflow
    assert "version: 11.0.9" in workflow
    assert "corepack pnpm@10.15.1 install --frozen-lockfile" in workflow
    assert workflow.count("node-version: 24.12.0") == 3
    assert (repository_root / "frontend/offline.config.ts").is_file()
    assert (repository_root / "frontend/offline-inspector.config.ts").is_file()
    assert "upload-artifact" not in workflow
    assert "retention-days" not in workflow
    assert "frontend/.runtime/frontend-qa/**" not in workflow
    assert "frontend/.runtime/inspector-qa/**" not in workflow


def test_ci_workflows_keep_minimal_permissions_and_never_mask_failures() -> None:
    repository_root = Path(__file__).resolve().parents[4]
    for name in (
        "harness-offline.yml",
        "business-offline.yml",
        "frontend-quality.yml",
    ):
        workflow = _workflow_text(repository_root, name)
        assert "permissions:\n  contents: read" in workflow
        assert "persist-credentials: false" in workflow
        assert "timeout-minutes:" in workflow
        assert "secrets." not in workflow
        assert "continue-on-error" not in workflow
        assert "|| true" not in workflow
        assert "upload-artifact" not in workflow
        assert "retention-days" not in workflow
