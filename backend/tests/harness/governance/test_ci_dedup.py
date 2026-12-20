"""Static and negative tests for the deduplicated CI workflow gate."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]
GATE_SCRIPT = REPO_ROOT / "scripts" / "ci_gate.py"
WORKFLOW_DIR = REPO_ROOT / ".github" / "workflows"


def _load_gate_module():
    spec = importlib.util.spec_from_file_location("ci_gate_under_test", GATE_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def gate():
    return _load_gate_module()


def _workflow(name: str) -> str:
    return (WORKFLOW_DIR / name).read_text(encoding="utf-8")


def _scope_outputs(
    gate_module,
    mode: str,
    summary_kind: str,
    components: set[str],
) -> dict[str, str]:
    outputs = {"mode": mode, "summary_kind": summary_kind}
    for flag, component in gate_module.SCOPE_FLAG_COMPONENTS.items():
        outputs[flag] = "true" if component in components else "false"
    return outputs


def _jobs_payload(entries: dict[str, str], *, total_count: int | None = None) -> dict[str, object]:
    jobs = [{"name": name, "conclusion": conclusion} for name, conclusion in entries.items()]
    count = len(jobs) if total_count is None else total_count
    return {"total_count": count, "jobs": jobs}


_API_PREFIXES = {
    "Frontend lint typecheck unit build": "Frontend gates",
    "Frontend offline Playwright": "Frontend gates",
    "Inspector build unit and browser": "Frontend gates",
    "Batch11-B real PostgreSQL business gate": "Business gates",
    "CCO-R1.2 offline cumulative": "Harness gates",
    "C5 offline context quality": "Harness gates",
}


def _api_job_name(leaf_name: str) -> str:
    prefix = _API_PREFIXES.get(leaf_name)
    return f"{prefix} / {leaf_name}" if prefix else leaf_name


def _all_component_successes() -> dict[str, str]:
    return {
        _api_job_name("Frontend lint typecheck unit build"): "success",
        _api_job_name("Frontend offline Playwright"): "success",
        _api_job_name("Inspector build unit and browser"): "success",
        _api_job_name("Batch11-B real PostgreSQL business gate"): "success",
        _api_job_name("CCO-R1.2 offline cumulative"): "success",
        _api_job_name("C5 offline context quality"): "success",
        "Governance static checks": "skipped",
        "CI scope": "success",
        "CI required summary": "",
    }


REQUIRED_NEEDS = {
    "scope": "success",
    "frontend": "success",
    "harness": "success",
    "business": "success",
    "governance": "skipped",
}


@pytest.mark.parametrize(
    ("event", "ref", "pr_draft", "expected_mode", "expected_kind"),
    [
        ("push", "refs/heads/main", False, "full", "main"),
        ("push", "refs/tags/v2.0.0-beta.1", False, "full", "release"),
        ("push", "refs/heads/feature-x", False, "lightweight", "lightweight"),
        ("pull_request", "refs/pull/16/merge", True, "draft", "draft"),
        ("pull_request", "refs/pull/16/merge", "true", "draft", "draft"),
        ("pull_request", "refs/pull/16/merge", False, "full", "required"),
        ("merge_group", "refs/heads/gh-readonly-queue/main/pr-1", False, "full", "required"),
        ("workflow_dispatch", "refs/heads/main", False, "full", "manual"),
        ("workflow_dispatch", "refs/heads/feature-x", False, "full", "manual"),
    ],
)
def test_event_matrix(gate, event, ref, pr_draft, expected_mode, expected_kind) -> None:
    assert gate.classify_event(event, ref, pr_draft) == (expected_mode, expected_kind)


@pytest.mark.parametrize(
    ("changed_file", "expected_components"),
    [
        ("docs/report.md", {"governance"}),
        (".agents/skills/verification/SKILL.md", {"governance"}),
        ("AGENTS.md", {"governance"}),
        (".github/PULL_REQUEST_TEMPLATE.md", {"governance"}),
        ("backend/tests/harness/governance/test_ci_dedup.py", {"governance"}),
        (
            "frontend/src/pages/index.tsx",
            {"frontend_lint", "frontend_playwright", "inspector"},
        ),
        ("run-inspector/src/main.ts", {"inspector"}),
        ("backend/src/otakuneko_core/service.py", {"business"}),
        ("backend/business/catalog.py", {"business"}),
        ("backend/migrations/0001.sql", {"business"}),
        ("backend/tests/backend/test_service.py", {"business"}),
        ("backend/scripts/check_backend.py", {"business"}),
        ("backend/src/harness_core/context/builder.py", {"cco", "c5"}),
        ("backend/tests/harness/context/test_cache.py", {"cco", "c5"}),
        ("benchmarks/otakuneko-context-quality-v1/suite.json", {"cco", "c5"}),
        ("backend/scripts/check.py", {"cco", "c5"}),
        ("backend/scripts/batches.json", {"cco", "c5"}),
    ],
)
def test_draft_path_scope_positive_cases(gate, changed_file, expected_components) -> None:
    assert gate.scope_from_files([changed_file]) == frozenset(expected_components)


@pytest.mark.parametrize(
    "changed_file",
    [
        ".github/workflows/ci.yml",
        ".github/workflows/new.yml",
        "backend/pyproject.toml",
        "backend/uv.lock",
        "scripts/ci_gate.py",
        "scripts/check_commit.py",
        "unknown-root-file.bin",
        "backend/tests/harness_unknown/test_x.py",
    ],
)
def test_draft_path_scope_unknown_escalates_to_full(gate, changed_file) -> None:
    assert gate.scope_from_files([changed_file]) == frozenset(gate.ALL_COMPONENTS)


def test_full_scope_rules_take_priority_over_overlapping_doc_paths(gate) -> None:
    for changed_file in (
        "scripts/example.md",
        "scripts/nested/guide.md",
        ".github/README.md",
        "scripts/ci_gate.py",
    ):
        assert gate.scope_from_files([changed_file]) == frozenset(gate.ALL_COMPONENTS)
    for changed_file in (
        "docs/scripts/example.md",
        "frontend/README.md",
        "backend/README.md",
        ".github/ISSUE_TEMPLATE/bug_report.md",
        ".github/PULL_REQUEST_TEMPLATE.md",
        "backend/tests/harness/governance/test_ci_dedup.py",
    ):
        assert gate.scope_from_files([changed_file]) == frozenset({"governance"})


def test_concurrency_group_isolates_events_and_cancels_stale_runs(gate) -> None:
    push = gate.concurrency_group("push", "ci", "refs/heads/feature-x", "101")
    merge_group = gate.concurrency_group("merge_group", "ci", "refs/heads/feature-x", "102")
    dispatch = gate.concurrency_group("workflow_dispatch", "ci", "refs/heads/feature-x", "103")
    assert len({push[0], merge_group[0], dispatch[0]}) == 3
    assert push[1] is True and merge_group[1] is True and dispatch[1] is True

    branch_old = gate.concurrency_group("push", "ci", "refs/heads/feature-x", "104")
    branch_new = gate.concurrency_group("push", "ci", "refs/heads/feature-x", "105")
    assert branch_old[0] == push[0] == branch_new[0]
    assert branch_old[1] is True and branch_new[1] is True

    pr_old = gate.concurrency_group("pull_request", "ci", "refs/pull/17/merge", "201")
    pr_new = gate.concurrency_group("pull_request", "ci", "refs/pull/17/merge", "202")
    assert pr_old[0] == pr_new[0]
    assert pr_old[1] is True and pr_new[1] is True

    pr_dispatch = gate.concurrency_group("workflow_dispatch", "ci", "refs/pull/17/merge", "203")
    assert pr_dispatch[0] != pr_old[0]

    main_old = gate.concurrency_group("push", "ci", "refs/heads/main", "301")
    main_new = gate.concurrency_group("push", "ci", "refs/heads/main", "302")
    tag_old = gate.concurrency_group("push", "ci", "refs/tags/v2.0.0-beta.1", "401")
    tag_new = gate.concurrency_group("push", "ci", "refs/tags/v2.0.0-beta.1", "402")
    assert main_old[0] != main_new[0] and tag_old[0] != tag_new[0]
    assert "301" in main_old[0] and "401" in tag_old[0]
    for result in (main_old, main_new, tag_old, tag_new):
        assert result[1] is False


def test_draft_path_scope_multi_family_and_empty_are_fail_closed(gate) -> None:
    multi_family = gate.scope_from_files(["docs/a.md", "frontend/src/a.tsx"])
    assert multi_family == frozenset(gate.ALL_COMPONENTS)
    cross_backend = gate.scope_from_files(
        ["backend/src/otakuneko_core/a.py", "backend/src/harness_core/b.py"]
    )
    assert cross_backend == frozenset(gate.ALL_COMPONENTS)
    assert gate.scope_from_files([]) == frozenset({"governance"})
    assert gate.scope_from_files(["frontend/src/a.tsx", "run-inspector/src/b.ts"]) == frozenset(
        {"frontend_lint", "frontend_playwright", "inspector"}
    )


def test_decide_scope_lightweight_and_full(gate) -> None:
    lightweight = gate.decide_scope(event="push", ref="refs/heads/feature-x")
    assert lightweight["mode"] == "lightweight"
    assert lightweight["summary_kind"] == "lightweight"
    assert lightweight["run_governance"] == "true"
    for flag in ("run_frontend", "run_playwright", "run_inspector", "run_business", "run_cco"):
        assert lightweight[flag] == "false"

    main_scope = gate.decide_scope(event="push", ref="refs/heads/main")
    assert main_scope["mode"] == "full"
    assert main_scope["summary_kind"] == "main"
    assert main_scope["run_governance"] == "false"
    for flag in (
        "run_frontend",
        "run_playwright",
        "run_inspector",
        "run_business",
        "run_cco",
        "run_c5",
    ):
        assert main_scope[flag] == "true"


def test_decide_scope_draft_uses_changed_files_and_falls_back_to_full(gate) -> None:
    docs = gate.decide_scope(
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        changed_files=["docs/guide.md"],
    )
    assert docs["mode"] == "draft"
    assert docs["summary_kind"] == "draft"
    assert docs["run_governance"] == "true"
    assert docs["run_frontend"] == "false"

    frontend = gate.decide_scope(
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        changed_files=["frontend/src/App.tsx"],
    )
    assert frontend["run_frontend"] == "true"
    assert frontend["run_playwright"] == "true"
    assert frontend["run_inspector"] == "true"
    assert frontend["run_business"] == "false"

    fallback = gate.decide_scope(
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        base_sha="not-a-sha",
        head_sha="",
    )
    assert fallback["mode"] == "draft"
    assert fallback["summary_kind"] == "draft"
    for flag in (
        "run_frontend",
        "run_playwright",
        "run_inspector",
        "run_business",
        "run_cco",
        "run_c5",
    ):
        assert fallback[flag] == "true"
    assert fallback["run_governance"] == "false"


def test_decide_scope_git_failure_falls_back_to_full(gate, tmp_path) -> None:
    outputs = gate.decide_scope(
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        base_sha="a" * 40,
        head_sha="b" * 40,
        repo_root=tmp_path,
    )
    assert outputs["mode"] == "draft"
    assert outputs["run_frontend"] == "true"
    assert outputs["run_business"] == "true"
    assert outputs["run_cco"] == "true"


def test_scope_cli_writes_github_output(gate, tmp_path, capsys) -> None:
    changed = tmp_path / "changed.txt"
    changed.write_text("frontend/src/App.tsx\n", encoding="utf-8")
    output_file = tmp_path / "github_output.txt"
    exit_code = gate.main(
        [
            "scope",
            "--event",
            "pull_request",
            "--ref",
            "refs/pull/18/merge",
            "--pr-draft",
            "true",
            "--changed-files-file",
            str(changed),
            "--out-file",
            str(output_file),
        ]
    )
    assert exit_code == 0
    written = output_file.read_text(encoding="utf-8")
    assert "mode=draft\n" in written
    assert "summary_kind=draft\n" in written
    assert "run_frontend=true\n" in written
    assert "run_inspector=true\n" in written
    assert "run_business=false\n" in written
    assert "mode=draft" in capsys.readouterr().out


def test_summary_required_success_allows_skipped_governance(gate) -> None:
    outcome = gate.evaluate_summary(
        kind="required",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=False,
        scope_outputs=_scope_outputs(gate, "full", "required", set(gate.ALL_COMPONENTS)),
        needs_results=dict(REQUIRED_NEEDS),
        jobs_payload=_jobs_payload(_all_component_successes()),
    )
    assert outcome.ok, outcome.reasons
    assert set(outcome.expected) == set(gate.ALL_COMPONENTS)


def test_summary_lightweight_and_draft_docs_success(gate) -> None:
    lightweight = gate.evaluate_summary(
        kind="lightweight",
        event="push",
        ref="refs/heads/feature-x",
        pr_draft=False,
        scope_outputs=_scope_outputs(gate, "lightweight", "lightweight", {"governance"}),
        needs_results={
            "scope": "success",
            "governance": "success",
            "frontend": "skipped",
            "harness": "skipped",
            "business": "skipped",
        },
        jobs_payload=_jobs_payload(
            {
                "Governance static checks": "success",
                "CI scope": "success",
                "CI lightweight summary": "",
            }
        ),
    )
    assert lightweight.ok, lightweight.reasons

    draft_docs = gate.evaluate_summary(
        kind="draft",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        scope_outputs=_scope_outputs(gate, "draft", "draft", {"governance"}),
        needs_results={
            "scope": "success",
            "governance": "success",
            "frontend": "skipped",
            "harness": "skipped",
            "business": "skipped",
        },
        jobs_payload=_jobs_payload(
            {
                "Governance static checks": "success",
                _api_job_name("Frontend lint typecheck unit build"): "skipped",
                _api_job_name("Frontend offline Playwright"): "skipped",
                _api_job_name("Inspector build unit and browser"): "skipped",
                _api_job_name("Batch11-B real PostgreSQL business gate"): "skipped",
                _api_job_name("CCO-R1.2 offline cumulative"): "skipped",
                _api_job_name("C5 offline context quality"): "skipped",
                "CI scope": "success",
                "CI draft scope summary": "",
            }
        ),
    )
    assert draft_docs.ok, draft_docs.reasons
    assert draft_docs.expected == ("governance",)


def test_summary_draft_inspector_only_checks_internal_skips(gate) -> None:
    success = gate.evaluate_summary(
        kind="draft",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        scope_outputs=_scope_outputs(gate, "draft", "draft", {"inspector"}),
        needs_results={
            "scope": "success",
            "governance": "skipped",
            "frontend": "success",
            "harness": "skipped",
            "business": "skipped",
        },
        jobs_payload=_jobs_payload(
            {
                _api_job_name("Frontend lint typecheck unit build"): "skipped",
                _api_job_name("Frontend offline Playwright"): "skipped",
                _api_job_name("Inspector build unit and browser"): "success",
                "Governance static checks": "skipped",
                "CI scope": "success",
                "CI draft scope summary": "",
            }
        ),
    )
    assert success.ok, success.reasons

    # A skipped expected job inside a reusable workflow must not be masked
    # by the caller workflow's overall success.
    masked_skip = gate.evaluate_summary(
        kind="draft",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        scope_outputs=_scope_outputs(gate, "draft", "draft", {"inspector"}),
        needs_results={
            "scope": "success",
            "governance": "skipped",
            "frontend": "success",
            "harness": "skipped",
            "business": "skipped",
        },
        jobs_payload=_jobs_payload(
            {
                _api_job_name("Inspector build unit and browser"): "skipped",
                "CI scope": "success",
                "CI draft scope summary": "",
            }
        ),
    )
    assert not masked_skip.ok
    assert any("Inspector build unit and browser" in reason for reason in masked_skip.reasons)


_FULL_KIND_EVENTS = {
    "required": ("pull_request", "refs/pull/18/merge", False),
    "main": ("push", "refs/heads/main", False),
    "release": ("push", "refs/tags/v2.0.0-beta.1", False),
    "manual": ("workflow_dispatch", "refs/heads/infra/11-ci-dedup", False),
}


def _required_case(gate, entries, *, needs=None, scope=None, kind="required"):
    event, ref, pr_draft = _FULL_KIND_EVENTS[kind]
    return gate.evaluate_summary(
        kind=kind,
        event=event,
        ref=ref,
        pr_draft=pr_draft,
        scope_outputs=scope
        if scope is not None
        else _scope_outputs(gate, "full", kind, set(gate.ALL_COMPONENTS)),
        needs_results=dict(REQUIRED_NEEDS) if needs is None else needs,
        jobs_payload=_jobs_payload(entries),
    )


@pytest.mark.parametrize("kind", ["required", "main", "release", "manual"])
def test_summary_full_kinds_success(gate, kind) -> None:
    outcome = _required_case(gate, _all_component_successes(), kind=kind)
    assert outcome.ok, outcome.reasons
    assert set(outcome.expected) == set(gate.ALL_COMPONENTS)


@pytest.mark.parametrize("kind", ["required", "main", "release", "manual"])
def test_summary_full_kinds_block_on_component_failure(gate, kind) -> None:
    entries = _all_component_successes()
    entries[_api_job_name("CCO-R1.2 offline cumulative")] = "failure"
    outcome = _required_case(gate, entries, kind=kind)
    assert not outcome.ok
    assert any("CCO-R1.2 offline cumulative" in reason for reason in outcome.reasons)


def test_manual_event_cannot_use_required_kind(gate) -> None:
    outcome = gate.evaluate_summary(
        kind="required",
        event="workflow_dispatch",
        ref="refs/heads/infra/11-ci-dedup",
        pr_draft=False,
        scope_outputs=_scope_outputs(gate, "full", "required", set(gate.ALL_COMPONENTS)),
        needs_results=dict(REQUIRED_NEEDS),
        jobs_payload=_jobs_payload(_all_component_successes()),
    )
    assert not outcome.ok
    assert any("summary kind" in reason for reason in outcome.reasons)


@pytest.mark.parametrize(
    "conclusion",
    ["skipped", "failure", "cancelled", "timed_out", "neutral"],
)
def test_summary_expected_job_rejects_non_success(gate, conclusion) -> None:
    entries = _all_component_successes()
    entries[_api_job_name("CCO-R1.2 offline cumulative")] = conclusion
    outcome = _required_case(gate, entries)
    assert not outcome.ok
    assert any("CCO-R1.2 offline cumulative" in reason for reason in outcome.reasons)


def test_summary_missing_expected_job_fails(gate) -> None:
    entries = _all_component_successes()
    del entries[_api_job_name("C5 offline context quality")]
    outcome = _required_case(gate, entries)
    assert not outcome.ok
    assert any("expected job missing: C5 offline context quality" in r for r in outcome.reasons)


def test_summary_unexpected_failed_or_pending_job_never_masked(gate) -> None:
    failed_other = _all_component_successes()
    failed_other["Governance static checks"] = "failure"
    outcome = _required_case(gate, failed_other)
    assert not outcome.ok
    assert any("Governance static checks" in reason for reason in outcome.reasons)

    pending = _all_component_successes()
    pending["CI scope"] = ""
    outcome = _required_case(gate, pending)
    assert not outcome.ok
    assert any("jobs still pending" in reason for reason in outcome.reasons)


@pytest.mark.parametrize(
    "conclusion",
    ["neutral", "cancelled", "timed_out", "action_required", "startup_failure", "stale", "mystery"],
)
def test_summary_unexpected_job_must_be_success_or_skipped(gate, conclusion) -> None:
    entries = _all_component_successes()
    entries["Governance static checks"] = conclusion
    outcome = _required_case(gate, entries)
    assert not outcome.ok
    assert any("Governance static checks" in reason for reason in outcome.reasons)


def test_summary_scope_and_caller_failures_block(gate) -> None:
    bad_scope = _required_case(
        gate, _all_component_successes(), needs={**REQUIRED_NEEDS, "scope": "failure"}
    )
    assert not bad_scope.ok
    assert any("scope job result" in reason for reason in bad_scope.reasons)

    bad_caller = _required_case(
        gate,
        _all_component_successes(),
        needs={**REQUIRED_NEEDS, "frontend": "failure"},
    )
    assert not bad_caller.ok
    assert any("caller frontend" in reason for reason in bad_caller.reasons)

    mismatched_kind = gate.evaluate_summary(
        kind="draft",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=False,
        scope_outputs=_scope_outputs(gate, "full", "required", set(gate.ALL_COMPONENTS)),
        needs_results=dict(REQUIRED_NEEDS),
        jobs_payload=_jobs_payload(_all_component_successes()),
    )
    assert not mismatched_kind.ok
    assert any("summary kind" in reason for reason in mismatched_kind.reasons)


def test_summary_rejects_malformed_scope_outputs(gate) -> None:
    missing_flag = _scope_outputs(gate, "full", "required", set(gate.ALL_COMPONENTS))
    missing_flag["run_c5"] = "maybe"
    outcome = _required_case(gate, _all_component_successes(), scope=missing_flag)
    assert not outcome.ok
    assert any("run_c5" in reason for reason in outcome.reasons)

    draft_invalid = gate.evaluate_summary(
        kind="draft",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=True,
        scope_outputs=_scope_outputs(gate, "draft", "draft", {"frontend_lint"}),
        needs_results={
            "scope": "success",
            "frontend": "success",
            "harness": "skipped",
            "business": "skipped",
            "governance": "skipped",
        },
        jobs_payload=_jobs_payload(
            {
                _api_job_name("Frontend lint typecheck unit build"): "success",
                "CI scope": "success",
                "CI draft scope summary": "",
            }
        ),
    )
    assert not draft_invalid.ok
    assert any("invalid draft scope components" in reason for reason in draft_invalid.reasons)


def test_summary_rejects_incomplete_or_invalid_jobs_payload(gate) -> None:
    payload = _jobs_payload(_all_component_successes(), total_count=99)
    outcome = gate.evaluate_summary(
        kind="required",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=False,
        scope_outputs=_scope_outputs(gate, "full", "required", set(gate.ALL_COMPONENTS)),
        needs_results=dict(REQUIRED_NEEDS),
        jobs_payload=payload,
    )
    assert not outcome.ok
    assert any("jobs payload incomplete" in reason for reason in outcome.reasons)

    malformed = gate.evaluate_summary(
        kind="required",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=False,
        scope_outputs=_scope_outputs(gate, "full", "required", set(gate.ALL_COMPONENTS)),
        needs_results=dict(REQUIRED_NEEDS),
        jobs_payload=["not", "a", "mapping"],
    )
    assert not malformed.ok
    assert any("missing the jobs list" in reason for reason in malformed.reasons)


@pytest.mark.parametrize("total_count", [None, "9", 9.0, True, 8, 0])
def test_summary_rejects_missing_or_inconsistent_total_count(gate, total_count) -> None:
    payload: dict[str, object] = {
        "jobs": [
            {"name": name, "conclusion": conclusion}
            for name, conclusion in _all_component_successes().items()
        ]
    }
    if total_count is not None:
        payload["total_count"] = total_count
    outcome = gate.evaluate_summary(
        kind="required",
        event="pull_request",
        ref="refs/pull/18/merge",
        pr_draft=False,
        scope_outputs=_scope_outputs(gate, "full", "required", set(gate.ALL_COMPONENTS)),
        needs_results=dict(REQUIRED_NEEDS),
        jobs_payload=payload,
    )
    assert not outcome.ok
    assert any("jobs payload" in reason for reason in outcome.reasons)


def test_summary_cli_success_and_failure_exit_codes(gate, tmp_path, monkeypatch, capsys) -> None:
    jobs_file = tmp_path / "jobs.json"
    payload = _jobs_payload(
        {
            "Governance static checks": "success",
            "CI scope": "success",
            "CI lightweight summary": "",
        }
    )
    jobs_file.write_text(json.dumps(payload), encoding="utf-8")
    scope = _scope_outputs(gate, "lightweight", "lightweight", {"governance"})
    monkeypatch.setenv("EVENT_NAME", "push")
    monkeypatch.setenv("REF_NAME", "refs/heads/feature-x")
    monkeypatch.setenv("PR_DRAFT", "")
    monkeypatch.setenv("SCOPE_MODE", scope["mode"])
    monkeypatch.setenv("SCOPE_SUMMARY_KIND", scope["summary_kind"])
    for flag in gate.SCOPE_FLAGS:
        monkeypatch.setenv(f"SCOPE_{flag.upper()}", scope[flag])
    monkeypatch.setenv("NEEDS_SCOPE_RESULT", "success")
    monkeypatch.setenv("NEEDS_GOVERNANCE_RESULT", "success")
    monkeypatch.setenv("NEEDS_FRONTEND_RESULT", "skipped")
    monkeypatch.setenv("NEEDS_HARNESS_RESULT", "skipped")
    monkeypatch.setenv("NEEDS_BUSINESS_RESULT", "skipped")
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)

    assert gate.main(["summary", "--kind", "auto", "--jobs-file", str(jobs_file)]) == 0
    assert "CI lightweight summary: PASS" in capsys.readouterr().out

    failed_payload = _jobs_payload(
        {
            "Governance static checks": "failure",
            "CI scope": "success",
            "CI lightweight summary": "",
        }
    )
    jobs_file.write_text(json.dumps(failed_payload), encoding="utf-8")
    assert gate.main(["summary", "--kind", "auto", "--jobs-file", str(jobs_file)]) == 1
    assert "CI lightweight summary: FAIL" in capsys.readouterr().out


def test_ci_workflow_static_contract(gate) -> None:
    ci = _workflow("ci.yml")

    # Triggers and merge-result validation (pull_request uses the merge ref).
    assert 'on:\n  push:\n    branches:\n      - "**"\n    tags:\n      - "**"\n' in ci
    assert "  pull_request:\n    types:\n" in ci
    for action in ("opened", "synchronize", "reopened", "ready_for_review", "converted_to_draft"):
        assert f"      - {action}\n" in ci
    assert "\n  merge_group:\n" in ci
    assert "\n  workflow_dispatch:\n" in ci
    assert "\n    paths:" not in ci
    assert "\n    paths-ignore:" not in ci
    assert "fetch-depth: 0" in ci
    assert "PR_BASE_SHA" in ci and "PR_HEAD_SHA" in ci
    assert "ref: ${{ github.event.pull_request.head.sha }}" not in ci

    # One always-reported summary job; fixed required name only for Ready PR / merge_group.
    summary_names = (
        "CI lightweight summary",
        "CI draft scope summary",
        "CI required summary",
        "CI main summary",
        "CI release summary",
        "CI manual summary",
    )
    for name in summary_names:
        assert f"    name: {name}\n" not in ci
        assert f"'{name}'" in ci
    assert ci.count("'CI required summary'") == 1
    assert '    name: "${{' in ci
    assert (
        "((github.event_name == 'pull_request' && github.event.pull_request.draft == false) "
        "|| github.event_name == 'merge_group') && 'CI required summary'" in ci
    )
    assert (
        "((github.event_name == 'pull_request' && github.event.pull_request.draft == true) "
        "&& 'CI draft scope summary')" in ci
    )
    assert (
        "((github.event_name == 'push' && github.ref == 'refs/heads/main') "
        "&& 'CI main summary')" in ci
    )
    assert (
        "((github.event_name == 'push' && startsWith(github.ref, 'refs/tags/')) "
        "&& 'CI release summary')" in ci
    )
    assert "((github.event_name == 'push') && 'CI lightweight summary')" in ci
    assert "((github.event_name == 'workflow_dispatch') && 'CI manual summary')" in ci
    assert "format('CI summary (non-gate: {0})', github.event_name)" in ci
    assert gate.NON_GATE_SUMMARY_PREFIX == "CI summary (non-gate:"
    assert ci.count("needs: [scope, governance, frontend, harness, business]") == 1
    assert "    needs: [scope, governance, frontend, harness, business]\n    if: always()\n" in ci
    assert ci.count("if: always() &&") == 0
    assert "python3 scripts/ci_gate.py summary --kind auto" in ci
    jobs_api = (
        '"https://api.github.com/repos/${GITHUB_REPOSITORY}/actions/runs/'
        '${GITHUB_RUN_ID}/jobs?per_page=100"'
    )
    assert ci.count(jobs_api) == 1
    assert ci.count("curl --fail --silent --show-error") == 1
    assert ci.count("Authorization: Bearer ${{ github.token }}") == 1

    # Concurrency keeps main/tag runs unique and cancels stale PR/branch runs.
    assert (
        "  group: ${{ github.workflow }}-${{ github.event_name }}-${{ github.ref }}-${{ "
        "(github.ref == 'refs/heads/main' || startsWith(github.ref, 'refs/tags/')) "
        "&& github.run_id || 'shared' }}"
    ) in ci
    assert (
        "cancel-in-progress: ${{ !(github.ref == 'refs/heads/main' || "
        "startsWith(github.ref, 'refs/tags/')) }}" in ci
    )
    assert "python3 scripts/ci_gate.py scope" in ci

    # Minimal permissions, no secrets or failure masking.
    assert "permissions:\n  contents: read\n" in ci
    assert ci.count("    permissions:\n      actions: read\n      contents: read\n") == 1
    for forbidden in (
        "secrets.",
        "continue-on-error",
        "|| true",
        "upload-artifact",
        "retention-days",
    ):
        assert forbidden not in ci
    assert "uv run --locked python -m pytest tests/harness/governance -q" in ci

    for job_name in gate.COMPONENT_JOB_NAMES.values():
        if job_name == "Governance static checks":
            assert f"name: {job_name}" in ci
        else:
            reusable = (
                _workflow("frontend-quality.yml")
                + _workflow("harness-offline.yml")
                + _workflow("business-offline.yml")
            )
            assert f"name: {job_name}" in reusable


def test_reusable_workflows_accept_only_workflow_call(gate) -> None:
    frontend = _workflow("frontend-quality.yml")
    assert "on:\n  workflow_call:\n    inputs:\n" in frontend
    for input_name in ("run_frontend", "run_playwright", "run_inspector"):
        assert f"      {input_name}:\n" in frontend
    assert "if: inputs.run_frontend == 'true'" in frontend
    assert "if: inputs.run_playwright == 'true'" in frontend
    assert "if: inputs.run_inspector == 'true'" in frontend
    for name in ("frontend-quality.yml", "harness-offline.yml", "business-offline.yml"):
        workflow = _workflow(name)
        assert "on:\n  workflow_call:\n" in workflow
        assert "\n  pull_request:" not in workflow
        assert "\n  push:" not in workflow
        assert "\n  workflow_dispatch:" not in workflow
        assert "\nconcurrency:" not in workflow
