"""Pytest entry point for the WEB-R1 ``web-external-v1`` offline evaluation.

The benchmark itself lives in ``backend/benchmark/web_external_v1.py``; this
module is only the formal, CI-visible entry point required by the plan.  It
runs the real browser-Agent composition with a scripted model and an
``httpx.MockTransport`` provider, so it never touches the network.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from benchmark.web_external_v1 import DATASET_PATH, load_dataset, run_dataset

BACKEND_ROOT = Path(__file__).resolve().parents[3]
PLAN_SCENARIOS = (
    "W01",
    "W02",
    "W03",
    "W04",
    "W05",
    "W06",
    "W07",
    "W08",
    "W09",
    "W10",
)

# Checks that encode the plan's hard requirements; a green aggregate run is
# not sufficient, each of these has to hold on its own.
HARD_CONDITIONS: dict[str, tuple[str, ...]] = {
    "W01": (
        "web_tools_hidden",
        "catalog_stable",
        "system_prompt_stable",
        "message_prefix_stable",
        "no_provider_requests",
    ),
    "W02": (
        "tools_visible",
        "forced_approval",
        "only_web_tools_added",
        "tool_order_stable",
        "single_provider_request",
        "two_citations",
    ),
    "W03": (
        "two_provider_requests",
        "fact_not_in_search_snippet",
        "fact_present_in_observation",
        "fact_in_answer",
        "fetch_source_is_read",
        "no_unresolved",
    ),
    "W04": (
        "single_provider_request",
        "two_read_pages",
        "second_page_reads_beyond_preview",
        "two_reads_succeeded",
        "total_chars_match",
    ),
    "W05": (
        "single_provider_request",
        "three_local_failures",
        "only_sent_call_billing_is_unknown",
        "no_citations",
        "no_source_tokens_in_answer",
    ),
    "W06": (
        "unsafe_rows_dropped",
        "one_verified_citation",
        "fabricated_unresolved",
        "forged_url_not_clickable",
        "citations_are_https",
    ),
    "W07": (
        "manual_approval_route",
        "auto_approval_route",
        "full_access_approval_route",
        "manual_without_client_confirm_still_waits",
        "rejection_no_dispatch",
        "forced_rejection_no_dispatch",
        "revocation_no_dispatch",
        "restored_permission_no_replay",
        "restart_approval_revoked",
        "restart_no_redispatch",
    ),
    "W08": (
        "single_provider_request",
        "quota_failure_is_local",
        "persisted_quota_failure",
        "restart_no_redispatch",
        "restart_no_new_quota_consumption",
    ),
    "W09": (
        "waiting_reconciliation",
        "effect_started_before_loss",
        "billing_unknown",
        "task_not_completed",
        "restart_zero_increment",
        "persisted_unknown_outcome",
    ),
    "W10": (
        "compaction_triggered",
        "compaction_fact_persisted",
        "sse_catchup_matches",
        "inspector_tool_count",
        "authorized_reread",
        "cross_user_denied",
        "revoked_read_denied",
    ),
}


def _environment() -> dict[str, str]:
    env = dict(os.environ)
    parts = [str(BACKEND_ROOT), str(BACKEND_ROOT / "src")]
    existing = env.get("PYTHONPATH")
    if existing:
        parts.append(existing)
    env["PYTHONPATH"] = os.pathsep.join(parts)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _run_cli(artifacts_dir: Path, report_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "benchmark.web_external_v1",
            "--dataset",
            str(DATASET_PATH),
            "--artifacts-dir",
            str(artifacts_dir),
            "--report-md",
            str(artifacts_dir / "report.md"),
            "--report-json",
            str(report_path),
        ],
        cwd=BACKEND_ROOT,
        env=_environment(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=600,
        check=False,
    )


def test_dataset_declares_plan_scenarios() -> None:
    dataset = load_dataset()
    ids = tuple(str(case["id"]) for case in dataset["cases"])
    assert ids == PLAN_SCENARIOS
    for case in dataset["cases"]:
        assert case.get("title")
        assert case.get("kind")
        assert case.get("scenario")
        expect = case.get("expect")
        assert isinstance(expect, dict) and expect, f"{case['id']} declares no expectations"


def test_every_plan_scenario_passes_offline(tmp_path: Path) -> None:
    report = run_dataset(dataset_path=DATASET_PATH, artifacts_dir=tmp_path / "artifacts")

    summary = report["summary"]
    assert summary["cases"] == len(PLAN_SCENARIOS)
    assert summary["failed"] == 0
    assert summary["passed"] == len(PLAN_SCENARIOS)

    cases = {str(case["id"]): case for case in report["cases"]}
    assert tuple(cases) == PLAN_SCENARIOS
    for case_id, names in HARD_CONDITIONS.items():
        checks = cases[case_id]["checks"]
        for name in names:
            assert checks.get(name) is True, f"{case_id}.{name} is not satisfied"

    for case in report["cases"]:
        assert case["expectation_failures"] == [], (
            f"{case['id']} has unconsumed/mismatched expectations: "
            f"{[item['rendered'] for item in case['expectation_failures']]}"
        )

    digest = report["deterministic_digest"]
    assert isinstance(digest, str) and len(digest) == 64


def test_cold_replay_in_two_processes_shares_digest(tmp_path: Path) -> None:
    first_dir = tmp_path / "run-1"
    second_dir = tmp_path / "run-2"
    first = _run_cli(first_dir, first_dir / "report.json")
    second = _run_cli(second_dir, second_dir / "report.json")
    assert first.returncode == 0, first.stdout + first.stderr
    assert second.returncode == 0, second.stdout + second.stderr

    first_report = json.loads((first_dir / "report.json").read_text(encoding="utf-8"))
    second_report = json.loads((second_dir / "report.json").read_text(encoding="utf-8"))
    assert first_report["summary"]["failed"] == 0
    assert second_report["summary"]["failed"] == 0
    assert first_report["deterministic_digest"] == second_report["deterministic_digest"]
    assert len(first_report["deterministic_digest"]) == 64
