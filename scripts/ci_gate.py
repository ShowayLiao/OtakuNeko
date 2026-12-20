#!/usr/bin/env python3
"""CI scope detection and fixed summary gate for `.github/workflows/ci.yml`.

Standard-library only so the scope and summary jobs can run without installing
project dependencies. Decisions are fail-closed: unknown events, unmatched
paths, malformed scope outputs, incomplete API payloads and any missing,
skipped, failed or cancelled expected job fail the gate.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

MODE_LIGHTWEIGHT = "lightweight"
MODE_DRAFT = "draft"
MODE_FULL = "full"

SUMMARY_LIGHTWEIGHT = "lightweight"
SUMMARY_DRAFT = "draft"
SUMMARY_REQUIRED = "required"
SUMMARY_MAIN = "main"
SUMMARY_RELEASE = "release"
SUMMARY_MANUAL = "manual"
FULL_SUMMARY_KINDS = frozenset({SUMMARY_REQUIRED, SUMMARY_MAIN, SUMMARY_RELEASE, SUMMARY_MANUAL})

GOVERNANCE = "governance"

ALL_COMPONENTS: tuple[str, ...] = (
    "frontend_lint",
    "frontend_playwright",
    "inspector",
    "business",
    "cco",
    "c5",
)

COMPONENT_JOB_NAMES: dict[str, str] = {
    "frontend_lint": "Frontend lint typecheck unit build",
    "frontend_playwright": "Frontend offline Playwright",
    "inspector": "Inspector build unit and browser",
    "business": "Batch11-B real PostgreSQL business gate",
    "cco": "CCO-R1.2 offline cumulative",
    "c5": "C5 offline context quality",
    "governance": "Governance static checks",
}

# Scope output flag -> component key.
SCOPE_FLAG_COMPONENTS: dict[str, str] = {
    "run_frontend": "frontend_lint",
    "run_playwright": "frontend_playwright",
    "run_inspector": "inspector",
    "run_business": "business",
    "run_cco": "cco",
    "run_c5": "c5",
    "run_governance": "governance",
}
SCOPE_FLAGS: tuple[str, ...] = tuple(SCOPE_FLAG_COMPONENTS)

FRONTEND_COMPONENTS: frozenset[str] = frozenset(
    {"frontend_lint", "frontend_playwright", "inspector"}
)
HARNESS_COMPONENTS: frozenset[str] = frozenset({"cco", "c5"})

ALLOWED_DRAFT_COMPONENTS: frozenset[frozenset[str]] = frozenset(
    {
        frozenset({GOVERNANCE}),
        FRONTEND_COMPONENTS,
        frozenset({"inspector"}),
        frozenset({"business"}),
        HARNESS_COMPONENTS,
        frozenset(ALL_COMPONENTS),
    }
)

SUMMARY_JOB_NAMES = frozenset(
    {
        "CI lightweight summary",
        "CI draft scope summary",
        "CI required summary",
        "CI main summary",
        "CI release summary",
        "CI manual summary",
    }
)
NON_GATE_SUMMARY_PREFIX = "CI summary (non-gate:"
FAILED_CONCLUSIONS = frozenset(
    {
        "failure",
        "cancelled",
        "timed_out",
        "action_required",
        "startup_failure",
        "stale",
        "neutral",
    }
)
PENDING_CONCLUSIONS = frozenset({"", "in_progress", "queued", "waiting", "pending"})
ALLOWED_UNEXPECTED_CONCLUSIONS = frozenset({"success", "skipped"})

MAX_CHANGED_FILES = 5000
MAX_DIFF_BYTES = 1_000_000
HEX_SHA_RE = re.compile(r"^[0-9a-f]{40}$")

ROOT_DOCS = frozenset(
    {
        "AGENTS.md",
        "CLAUDE.md",
        "CONTRIBUTING.md",
        "README.md",
        "ARCHITECTURE.md",
        "CONTRACTS.md",
    }
)
SHARED_FULL_FILES = frozenset({"backend/pyproject.toml", "backend/uv.lock"})
HARNESS_FILES = frozenset(
    {"backend/scripts/check.py", "backend/scripts/batches.json", "backend/scripts/evaluate.py"}
)
BUSINESS_FILES = frozenset({"backend/scripts/check_backend.py"})


class ScopeError(RuntimeError):
    """Raised when draft scope detection cannot safely determine changed files."""


def _normalize_path(path: str) -> str:
    return path.replace("\\", "/").strip("/")


def classify_path(path: str) -> tuple[str, frozenset[str]]:
    """Return (family, components) for one repository-relative path.

    A ``full`` family means the draft scope must escalate to all six gates.
    Full-scope rules take priority over overlapping documentation or code scopes.
    """
    normalized = _normalize_path(path)
    if normalized.startswith(".github/"):
        if (
            normalized.startswith(".github/ISSUE_TEMPLATE/")
            or normalized == ".github/PULL_REQUEST_TEMPLATE.md"
        ):
            return "governance", frozenset({GOVERNANCE})
        return "full", frozenset(ALL_COMPONENTS)
    if normalized in SHARED_FULL_FILES or normalized.startswith("scripts/"):
        return "full", frozenset(ALL_COMPONENTS)
    if (
        normalized.endswith(".md")
        or normalized.startswith(("docs/", ".agents/"))
        or normalized in ROOT_DOCS
        or normalized.startswith("backend/tests/harness/governance/")
    ):
        return "governance", frozenset({GOVERNANCE})
    if normalized.startswith("frontend/"):
        return "frontend", FRONTEND_COMPONENTS
    if normalized.startswith("run-inspector/"):
        return "frontend", frozenset({"inspector"})
    if (
        normalized.startswith("backend/src/otakuneko_")
        or normalized.startswith("backend/business/")
        or normalized.startswith("backend/migrations/")
        or normalized.startswith("backend/tests/backend/")
        or normalized in BUSINESS_FILES
    ):
        return "business", frozenset({"business"})
    if (
        normalized.startswith("backend/src/harness_")
        or normalized.startswith("backend/tests/harness/")
        or normalized in HARNESS_FILES
        or normalized.startswith(
            ("benchmarks/", "backend/benchmarks/", "backend/benchmark/", "backend/evals/")
        )
    ):
        return "harness", HARNESS_COMPONENTS
    return "full", frozenset(ALL_COMPONENTS)


def concurrency_group(event: str, workflow: str, ref: str, run_id: str) -> tuple[str, bool]:
    """Mirror the workflow concurrency expression for contract tests.

    Returns (group, cancel_in_progress). Main/tag runs carry run_id and never
    cancel; other runs share a group per workflow + event + ref and cancel stale
    runs, so same-ref push, merge_group and workflow_dispatch never cancel each
    other while a new pull_request synchronize cancels the stale PR run.
    """
    is_main_or_tag = ref == "refs/heads/main" or ref.startswith("refs/tags/")
    suffix = run_id if is_main_or_tag else "shared"
    return f"{workflow}-{event}-{ref}-{suffix}", not is_main_or_tag


def scope_from_files(files: Sequence[str]) -> frozenset[str]:
    if not files:
        return frozenset({GOVERNANCE})
    families: set[str] = set()
    components: set[str] = set()
    for raw_path in files:
        if not raw_path:
            continue
        family, path_components = classify_path(raw_path)
        if family == "full":
            return frozenset(ALL_COMPONENTS)
        families.add(family)
        components.update(path_components)
    if len(families) != 1 or not components:
        return frozenset(ALL_COMPONENTS)
    return frozenset(components)


def _as_bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if value is None:
        return False
    return str(value).strip().lower() == "true"


def classify_event(event: str, ref: str, pr_draft: object = False) -> tuple[str, str]:
    """Return (mode, summary_kind) for a workflow event; unknown events are full."""
    event_name = event.strip()
    ref_name = ref.strip()
    if event_name == "push":
        if ref_name == "refs/heads/main":
            return MODE_FULL, SUMMARY_MAIN
        if ref_name.startswith("refs/tags/"):
            return MODE_FULL, SUMMARY_RELEASE
        return MODE_LIGHTWEIGHT, SUMMARY_LIGHTWEIGHT
    if event_name == "pull_request":
        if _as_bool(pr_draft):
            return MODE_DRAFT, SUMMARY_DRAFT
        return MODE_FULL, SUMMARY_REQUIRED
    if event_name == "merge_group":
        return MODE_FULL, SUMMARY_REQUIRED
    if event_name == "workflow_dispatch":
        return MODE_FULL, SUMMARY_MANUAL
    return MODE_FULL, SUMMARY_MANUAL


def changed_files_from_git(base_sha: str, head_sha: str, repo_root: str | Path = ".") -> list[str]:
    base = base_sha.strip()
    head = head_sha.strip()
    if not HEX_SHA_RE.fullmatch(base) or not HEX_SHA_RE.fullmatch(head):
        raise ScopeError("missing or invalid base/head commit SHA")
    try:
        result = subprocess.run(
            [
                "git",
                "-C",
                str(repo_root),
                "diff",
                "--name-only",
                "--no-renames",
                "-z",
                f"{base}...{head}",
            ],
            capture_output=True,
            check=False,
            timeout=60,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise ScopeError(f"git diff failed to start: {exc}") from exc
    if result.returncode != 0:
        raise ScopeError("git diff failed")
    if len(result.stdout) > MAX_DIFF_BYTES:
        raise ScopeError("git diff output too large")
    changed = [
        item.decode("utf-8", "surrogateescape") for item in result.stdout.split(b"\0") if item
    ]
    if len(changed) > MAX_CHANGED_FILES:
        raise ScopeError("too many changed files")
    return changed


def decide_scope(
    *,
    event: str,
    ref: str,
    pr_draft: object = False,
    base_sha: str = "",
    head_sha: str = "",
    changed_files: Sequence[str] | None = None,
    repo_root: str | Path = ".",
) -> dict[str, str]:
    mode, summary_kind = classify_event(event, ref, pr_draft)
    if mode == MODE_FULL:
        components = frozenset(ALL_COMPONENTS)
    elif mode == MODE_LIGHTWEIGHT:
        components = frozenset({GOVERNANCE})
    else:
        try:
            files = (
                list(changed_files)
                if changed_files is not None
                else changed_files_from_git(base_sha, head_sha, repo_root)
            )
            components = scope_from_files(files)
        except Exception:
            # Fail closed: draft scope detection failures run the full gate.
            components = frozenset(ALL_COMPONENTS)
    outputs = {"mode": mode, "summary_kind": summary_kind}
    for flag, component in SCOPE_FLAG_COMPONENTS.items():
        outputs[flag] = "true" if component in components else "false"
    return outputs


@dataclass(frozen=True)
class SummaryOutcome:
    ok: bool
    kind: str
    mode: str
    expected: tuple[str, ...]
    reasons: tuple[str, ...]
    rows: tuple[tuple[str, bool, str], ...]


def _parse_scope_outputs(scope_outputs: Mapping[str, str]) -> tuple[frozenset[str], list[str]]:
    problems: list[str] = []
    components: set[str] = set()
    for flag, component in SCOPE_FLAG_COMPONENTS.items():
        raw = scope_outputs.get(flag)
        if raw not in {"true", "false"}:
            problems.append(f"scope output {flag} is malformed: {raw!r}")
            continue
        if raw == "true":
            components.add(component)
    return frozenset(components), problems


def evaluate_summary(
    *,
    kind: str,
    event: str,
    ref: str,
    pr_draft: object,
    scope_outputs: Mapping[str, str],
    needs_results: Mapping[str, str],
    jobs_payload: object,
) -> SummaryOutcome:
    expected_mode, expected_kind = classify_event(event, ref, pr_draft)
    reasons: list[str] = []
    if kind != expected_kind:
        reasons.append(
            f"summary kind {kind!r} does not match event classification {expected_kind!r}"
        )
    scope_mode = scope_outputs.get("mode", "")
    scope_kind = scope_outputs.get("summary_kind", "")
    if scope_mode != expected_mode:
        reasons.append(f"scope mode {scope_mode!r} does not match expected {expected_mode!r}")
    if scope_kind != expected_kind:
        reasons.append(
            f"scope summary_kind {scope_kind!r} does not match expected {expected_kind!r}"
        )
    scope_components, scope_problems = _parse_scope_outputs(scope_outputs)
    reasons.extend(scope_problems)
    if expected_kind == SUMMARY_LIGHTWEIGHT:
        expected = frozenset({GOVERNANCE})
        if scope_components != expected:
            reasons.append(
                f"lightweight scope components {sorted(scope_components)} != {sorted(expected)}"
            )
    elif expected_kind in FULL_SUMMARY_KINDS:
        expected = frozenset(ALL_COMPONENTS)
        if scope_components != expected:
            reasons.append(
                f"{expected_kind} scope components {sorted(scope_components)} != {sorted(expected)}"
            )
    else:
        expected = scope_components
        if expected not in ALLOWED_DRAFT_COMPONENTS:
            reasons.append(f"invalid draft scope components {sorted(expected)}")
            expected = frozenset(ALL_COMPONENTS)

    scope_result = needs_results.get("scope", "")
    if scope_result != "success":
        reasons.append(f"scope job result is {scope_result!r}")
    expected_callers: set[str] = set()
    if expected & FRONTEND_COMPONENTS:
        expected_callers.add("frontend")
    if expected & HARNESS_COMPONENTS:
        expected_callers.add("harness")
    if "business" in expected:
        expected_callers.add("business")
    if GOVERNANCE in expected:
        expected_callers.add("governance")
    for caller, result in needs_results.items():
        if caller == "scope":
            continue
        if result in FAILED_CONCLUSIONS:
            reasons.append(f"caller {caller} result is {result!r}")
    for caller in sorted(expected_callers):
        result = needs_results.get(caller, "")
        if result != "success":
            reasons.append(f"expected caller {caller} result is {result!r}")

    job_rows: dict[str, str] = {}
    jobs: list[Any] = []
    if not isinstance(jobs_payload, Mapping) or not isinstance(jobs_payload.get("jobs"), list):
        reasons.append("jobs payload is missing the jobs list")
    else:
        jobs = jobs_payload["jobs"]
        total = jobs_payload.get("total_count")
        if type(total) is not int or total != len(jobs):
            reasons.append(
                f"jobs payload incomplete or inconsistent: "
                f"total_count={total!r}, received={len(jobs)}"
            )
    component_job_names = set(COMPONENT_JOB_NAMES.values())
    pending_names: list[str] = []
    for raw_job in jobs:
        if not isinstance(raw_job, Mapping):
            reasons.append("jobs payload contains a non-object job")
            continue
        name = raw_job.get("name")
        conclusion = raw_job.get("conclusion")
        if not isinstance(name, str) or not name:
            reasons.append("jobs payload contains a job without a name")
            continue
        if name in SUMMARY_JOB_NAMES or name.startswith(NON_GATE_SUMMARY_PREFIX):
            continue
        conclusion_text = "" if conclusion is None else str(conclusion)
        leaf_name = name.rsplit(" / ", 1)[-1] if " / " in name else name
        if leaf_name in component_job_names:
            if leaf_name in job_rows and job_rows[leaf_name] != conclusion_text:
                reasons.append(f"duplicate component job {leaf_name!r} with conflicting results")
            job_rows[leaf_name] = conclusion_text
        if conclusion_text in FAILED_CONCLUSIONS:
            reasons.append(f"job {name!r} concluded {conclusion_text!r}")
        elif conclusion_text in PENDING_CONCLUSIONS:
            pending_names.append(name)
        elif conclusion_text not in ALLOWED_UNEXPECTED_CONCLUSIONS:
            reasons.append(f"job {name!r} concluded unexpected {conclusion_text!r}")
    if pending_names:
        reasons.append(f"jobs still pending: {sorted(set(pending_names))}")

    for component in sorted(expected):
        job_name = COMPONENT_JOB_NAMES[component]
        if job_name not in job_rows:
            reasons.append(f"expected job missing: {job_name}")
        elif job_rows[job_name] != "success":
            reasons.append(f"expected job {job_name} concluded {job_rows[job_name]!r}")

    rows = tuple(
        (job_name, component in expected, job_rows.get(job_name, "missing"))
        for component, job_name in sorted(COMPONENT_JOB_NAMES.items(), key=lambda item: item[1])
    )
    return SummaryOutcome(
        ok=not reasons,
        kind=kind,
        mode=expected_mode,
        expected=tuple(sorted(expected)),
        reasons=tuple(reasons),
        rows=rows,
    )


def render_summary(outcome: SummaryOutcome) -> str:
    lines = [
        f"### CI {outcome.kind} summary: {'PASS' if outcome.ok else 'FAIL'}",
        "",
        f"- mode: `{outcome.mode}`",
        f"- summary kind: `{outcome.kind}`",
        "",
        "| Job | Expected | Result |",
        "| --- | --- | --- |",
    ]
    for job_name, expected, result in outcome.rows:
        lines.append(f"| {job_name} | {'yes' if expected else 'no'} | {result} |")
    if outcome.reasons:
        lines.extend(["", "Reasons:", *[f"- {reason}" for reason in outcome.reasons]])
    return "\n".join(lines) + "\n"


def _write_outputs(path: str | None, outputs: Mapping[str, str]) -> None:
    text = "".join(f"{key}={value}\n" for key, value in outputs.items())
    if path:
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(text)
    else:
        sys.stdout.write(text)


def _read_changed_files_file(path: str) -> list[str]:
    if not path:
        return []
    return Path(path).read_text(encoding="utf-8").splitlines()


def _run_scope(args: argparse.Namespace) -> int:
    changed_files = (
        _read_changed_files_file(args.changed_files_file) if args.changed_files_file else None
    )
    outputs = decide_scope(
        event=args.event,
        ref=args.ref,
        pr_draft=args.pr_draft,
        base_sha=args.base_sha,
        head_sha=args.head_sha,
        changed_files=changed_files,
        repo_root=args.repo_root,
    )
    _write_outputs(args.out_file, outputs)
    print(f"CI scope mode={outputs['mode']} summary_kind={outputs['summary_kind']}")
    return 0


def _read_scope_outputs_from_env() -> dict[str, str]:
    scope_outputs = {
        "mode": os.environ.get("SCOPE_MODE", ""),
        "summary_kind": os.environ.get("SCOPE_SUMMARY_KIND", ""),
    }
    for flag in SCOPE_FLAGS:
        scope_outputs[flag] = os.environ.get(f"SCOPE_{flag.upper()}", "")
    return scope_outputs


def _run_summary(args: argparse.Namespace) -> int:
    try:
        jobs_payload = json.loads(Path(args.jobs_file).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        print(f"CI summary FAIL: cannot read jobs payload: {exc}")
        return 1
    needs_results = {
        "scope": os.environ.get("NEEDS_SCOPE_RESULT", ""),
        "frontend": os.environ.get("NEEDS_FRONTEND_RESULT", ""),
        "harness": os.environ.get("NEEDS_HARNESS_RESULT", ""),
        "business": os.environ.get("NEEDS_BUSINESS_RESULT", ""),
        "governance": os.environ.get("NEEDS_GOVERNANCE_RESULT", ""),
    }
    event = os.environ.get("EVENT_NAME", "")
    ref = os.environ.get("REF_NAME", "")
    pr_draft = os.environ.get("PR_DRAFT", "")
    kind = args.kind
    if kind == "auto":
        _, kind = classify_event(event, ref, pr_draft)
    outcome = evaluate_summary(
        kind=kind,
        event=event,
        ref=ref,
        pr_draft=pr_draft,
        scope_outputs=_read_scope_outputs_from_env(),
        needs_results=needs_results,
        jobs_payload=jobs_payload,
    )
    report = render_summary(outcome)
    sys.stdout.write(report)
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        try:
            with open(summary_path, "a", encoding="utf-8") as handle:
                handle.write(report)
        except OSError as exc:
            print(f"CI summary FAIL: cannot write step summary: {exc}")
            return 1
    return 0 if outcome.ok else 1


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CI scope and fixed summary gate.")
    subcommands = parser.add_subparsers(dest="command", required=True)
    scope = subcommands.add_parser("scope")
    scope.add_argument("--event", required=True)
    scope.add_argument("--ref", required=True)
    scope.add_argument("--pr-draft", default="false")
    scope.add_argument("--base-sha", default="")
    scope.add_argument("--head-sha", default="")
    scope.add_argument("--repo-root", default=".")
    scope.add_argument("--changed-files-file", default="")
    scope.add_argument("--out-file", default="")
    summary = subcommands.add_parser("summary")
    summary.add_argument(
        "--kind",
        required=True,
        choices=(
            "auto",
            SUMMARY_LIGHTWEIGHT,
            SUMMARY_DRAFT,
            SUMMARY_REQUIRED,
            SUMMARY_MAIN,
            SUMMARY_RELEASE,
            SUMMARY_MANUAL,
        ),
    )
    summary.add_argument("--jobs-file", required=True)
    args = parser.parse_args(argv)
    if args.command == "scope":
        return _run_scope(args)
    return _run_summary(args)


if __name__ == "__main__":
    raise SystemExit(main())
