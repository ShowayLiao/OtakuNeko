"""Summarize Phase 1 readiness from recorded Batch01–10 reports."""

from __future__ import annotations

import argparse
import re
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
BATCHES = tuple(f"Batch{index:02}" for index in range(1, 11))


def _report_status(text: str) -> str:
    status_lines = [
        line
        for line in text.splitlines()
        if re.search(r"(?i)^\s*[-* ]*(?:验收状态|状态)\s*[:：]", line)
    ]
    if status_lines:
        evidence = status_lines[-1]
    else:
        gate_lines = [
            line
            for line in text.splitlines()
            if "|" in line and re.search(r"(?i)check\.py\s+--batch\s+Batch\d{2}\b", line)
        ]
        if not gate_lines:
            return "NOT RUN"
        evidence = gate_lines[-1]
    if re.search(r"\bFAIL\b", evidence, re.IGNORECASE):
        return "FAIL"
    if re.search(r"\bPASS\b", evidence, re.IGNORECASE):
        return "PASS"
    if re.search(r"\bPARTIAL\b", evidence, re.IGNORECASE):
        return "PARTIAL"
    return "NOT RUN"


def _provider_smoke_status(text: str) -> str:
    smoke_lines = [
        line
        for line in text.splitlines()
        if "provider" in line.casefold() and "smoke" in line.casefold()
    ]
    explicit_lines = [line for line in smoke_lines if "provider_smoke.py" in line.casefold()]
    if explicit_lines:
        evidence = explicit_lines[-1]
    elif smoke_lines:
        evidence = smoke_lines[-1]
    else:
        return "NOT RUN"
    if re.search(r"\bNOT RUN\b", evidence, re.IGNORECASE):
        return "NOT RUN"
    if re.search(r"\bFAIL\b", evidence, re.IGNORECASE):
        return "FAIL"
    if re.search(r"\bPASS\b", evidence, re.IGNORECASE):
        return "PASS"
    return "NOT RUN"


def _phase_report(
    reports_dir: Path,
) -> tuple[str, list[tuple[str, str]], list[str], dict[str, str]]:
    statuses: list[tuple[str, str]] = []
    blockers: list[str] = []
    for batch in BATCHES:
        path = reports_dir / f"{batch}.md"
        if not path.is_file():
            statuses.append((batch, "MISSING"))
            blockers.append(f"Missing required report: {path.name}")
            continue
        status = _report_status(path.read_text(encoding="utf-8"))
        statuses.append((batch, status))
        if status != "PASS":
            blockers.append(f"{batch} report status is {status}")

    provider_path = reports_dir / "Batch09.md"
    if provider_path.is_file():
        provider_text = provider_path.read_text(encoding="utf-8")
        provider_smoke_status = _provider_smoke_status(provider_text)
        if provider_smoke_status != "PASS":
            blockers.append(f"Batch09 real Provider smoke is {provider_smoke_status}")

    batch10_path = reports_dir / "Batch10.md"
    smoke_status = "NOT RUN"
    if batch10_path.is_file():
        smoke_line = next(
            (
                line
                for line in batch10_path.read_text(encoding="utf-8").splitlines()
                if "Host Smoke" in line
            ),
            "",
        )
        if re.search(r"\bPASS\b", smoke_line, re.IGNORECASE):
            smoke_status = "PASS"
    if smoke_status != "PASS":
        blockers.append(f"Batch10 standalone Host smoke is {smoke_status}")

    composition_path = REPO_ROOT / "backend" / "src" / "harness_host" / "composition.py"
    control_path = REPO_ROOT / "backend" / "src" / "harness_host" / "control_api.py"
    single_worker_status = "NOT RUN"
    if composition_path.is_file() and control_path.is_file():
        composition = composition_path.read_text(encoding="utf-8")
        control = control_path.read_text(encoding="utf-8")
        one_runtime_per_host = composition.count("AgentRuntime(") == 1
        shared_loop_commands = "run_coroutine_threadsafe" in control
        no_process_pool = "ProcessPoolExecutor" not in control
        if one_runtime_per_host and shared_loop_commands and no_process_pool:
            single_worker_status = "PASS"
    if single_worker_status != "PASS":
        blockers.append(f"Single-worker Host composition is {single_worker_status}")

    status = "PASS" if not blockers else "BLOCKED"
    return (
        status,
        statuses,
        blockers,
        {"host_smoke": smoke_status, "single_worker": single_worker_status},
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--phase", choices=("1",), required=True)
    parser.add_argument("--reports", type=Path, required=True)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    reports_dir = args.reports if args.reports.is_absolute() else REPO_ROOT / args.reports
    output = args.output
    if output is None:
        output = reports_dir / "PHASE1-ACCEPTANCE.md"
    elif not output.is_absolute():
        output = REPO_ROOT / output

    status, statuses, blockers, checks = _phase_report(reports_dir)
    lines = [
        "# Phase 1 Acceptance",
        "",
        f"Status: **{status}**",
        "",
        "This report is derived from the Batch01–Batch10 execution reports. "
        "It does not rewrite or infer historical batch results. Each report's latest "
        "appended status/evidence line is authoritative; earlier historical records are preserved.",
        "",
        "## Batch reports",
        "",
        "| Batch | Report status |",
        "|---|---|",
    ]
    lines.extend(f"| {batch} | {batch_status} |" for batch, batch_status in statuses)
    lines.extend(
        (
            "",
            "## G1 checks",
            "",
            "| Check | Status |",
            "|---|---|",
            f"| Standalone Host smoke | {checks['host_smoke']} |",
            f"| Single-worker Host composition | {checks['single_worker']} |",
        )
    )
    lines.extend(("", "## Blockers", ""))
    if blockers:
        lines.extend(f"- {blocker}." for blocker in blockers)
    else:
        lines.append("- None.")
    decision = (
        "G1 is accepted: all Batch01–Batch10 report statuses and the Host checks above are PASS."
        if status == "PASS"
        else (
            "G1 is not accepted while any Batch01–Batch10 report status is not PASS, "
            "or the Standalone Host smoke / single-worker Host composition check is not PASS."
        )
    )
    lines.extend(("", "## Decision", "", decision, ""))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(lines), encoding="utf-8")
    print(f"Phase 1: {status}; report: {output}")
    for blocker in blockers:
        print(f"BLOCKER: {blocker}")
    return 0 if status == "PASS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
