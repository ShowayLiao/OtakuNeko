"""Markdown rendering of a benchmark report.

The Markdown report is for humans: it keeps the two independent dimensions
(``status`` = what happened, ``reachability`` = what the result proves) side by
side so a fake PASS can never be mistaken for live proof.

Rendering rules:

* an unavailable measurement is rendered exactly as ``N/A``, never as ``0`` or
  an empty cell;
* ``0`` is only printed when it is a real count;
* table cells escape ``|`` so free-text values cannot break the table.
"""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from benchmark.contracts import (
    AggregateMetrics,
    BenchmarkReport,
    CaseResult,
    Reachability,
    ResultStatus,
    SuiteResult,
)

NA = "N/A"

_CASE_COLUMNS = (
    "Case",
    "Status",
    "Reachability",
    "Task success",
    "Disposition",
    "Model calls",
    "Tool calls",
    "Input tokens",
    "Output tokens",
    "Cost (USD)",
    "Duration (ms)",
    "Failure types",
)

_REACHABILITY_LEGEND: tuple[tuple[Reachability, str], ...] = (
    (
        Reachability.LIVE_VERIFIED,
        "Real provider and full production stack exercised end to end; strongest proof available.",
    ),
    (
        Reachability.INTEGRATION_VERIFIED,
        "Real Harness assemblies with a fake/scripted model and fake external "
        "services; proves wiring, not live model behaviour.",
    ),
    (
        Reachability.FAKE_VERIFIED,
        "Fake components only; proves contracts and local logic, not integration.",
    ),
    (
        Reachability.NOT_REACHABLE,
        "The production path could not be exercised; the result proves nothing about it.",
    ),
    (
        Reachability.NOT_VERIFIED,
        "No verification level was claimed for this result.",
    ),
)

_BUDGET_NOTES = (
    "The benchmark budget is independent from the Harness run budget; the agent "
    "under test cannot raise, reset or inspect it.",
    "Cost caps are enforced cumulatively; they are not a guaranteed pre-call hard "
    "bound unless the provider exposes a per-call maximum.",
)


def format_metric(value: int | float | None, *, kind: str = "int") -> str:
    """Format a metric for display; ``None`` is always ``N/A``.

    Supported kinds: ``int`` (thousands separators), ``float`` (two decimals),
    ``pct`` (fraction to percent) and ``usd`` (four decimals).  Unknown kinds
    fall back to ``str(value)``.
    """

    if value is None:
        return NA
    if kind == "int":
        return f"{int(value):,}"
    if kind == "float":
        return f"{float(value):.2f}"
    if kind == "pct":
        return f"{float(value) * 100:.2f}%"
    if kind == "usd":
        return f"${float(value):.4f}"
    return str(value)


def _display(value: object) -> str:
    if value is None:
        return NA
    text = str(value)
    return text if text.strip() else NA


def _cell(value: object) -> str:
    return _display(value).replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def _yes_no(value: bool | None) -> str:
    if value is None:
        return NA
    return "yes" if value else "no"


def _json_text(value: Mapping[str, Any]) -> str:
    if not value:
        return "{}"
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(", ", ": "),
        default=str,
    )


def _abbreviated_evidence(evidence: Mapping[str, Any], *, limit: int = 160) -> str:
    if not evidence:
        return NA
    text = _json_text(evidence)
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _key_value_table(rows: Sequence[tuple[str, str]], *, key_header: str) -> list[str]:
    lines = [
        f"| {key_header} | Value |",
        "| --- | --- |",
    ]
    lines.extend(f"| {_cell(key)} | {_cell(value)} |" for key, value in rows)
    return lines


def render_case_table(cases: Sequence[CaseResult]) -> str:
    """Render a Markdown table of case results (one suite or a whole report)."""

    lines = [
        "| " + " | ".join(_CASE_COLUMNS) + " |",
        "| " + " | ".join("---" for _ in _CASE_COLUMNS) + " |",
    ]
    for case in cases:
        metrics = case.metrics
        row = (
            case.case_id,
            case.status.value,
            case.reachability.value,
            _yes_no(case.task_success),
            case.final_disposition or NA,
            format_metric(metrics.model_calls),
            format_metric(metrics.tool_calls),
            format_metric(metrics.input_tokens),
            format_metric(metrics.output_tokens),
            format_metric(metrics.cost_usd, kind="usd"),
            format_metric(metrics.duration_ms),
            ", ".join(case.failure_types) or NA,
        )
        lines.append("| " + " | ".join(_cell(value) for value in row) + " |")
    return "\n".join(lines)


def _render_provenance(report: BenchmarkReport) -> list[str]:
    run = report.run
    source = run.source
    harness = run.harness
    environment = run.environment
    dirty_count = NA if source.worktree_dirty is None else str(len(source.dirty_paths))
    lines = [
        f"- **Benchmark version:** {_display(report.benchmark_version)}",
        f"- **Schema version:** {_display(report.schema_version)}",
        f"- **Report generated at:** {_display(report.generated_at)}",
        f"- **Run ID:** {_display(run.run_id)}",
        f"- **Created at:** {_display(run.created_at)}",
        f"- **Execution mode:** {_display(run.execution_mode.value)}",
        f"- **Repeat:** {_display(run.repeat)}",
        f"- **Seed:** {_display(run.seed)}",
        f"- **Git commit:** {_display(source.git_commit)}",
        f"- **Git branch:** {_display(source.git_branch)}",
        f"- **Dirty files:** {dirty_count}",
        f"- **Source digest:** {_display(source.source_digest)}",
        f"- **Runner version:** {_display(source.runner_version)}",
    ]
    if run.datasets:
        lines.extend(
            f"- **Dataset `{dataset.dataset_id}`:** version {_display(dataset.version)}, "
            f"sha256 {_display(dataset.sha256)}, cases {_display(dataset.case_count)}"
            for dataset in run.datasets
        )
    else:
        lines.append(f"- **Datasets:** {NA}")
    lines.extend(
        [
            f"- **Harness assembly:** {_display(harness.assembly)}",
            f"- **Model provider:** {_display(harness.model_provider)}",
            f"- **Model ID:** {_display(harness.model_id)}",
            f"- **Model profile:** {_display(harness.model_profile)}",
            f"- **Policy version:** {_display(harness.policy_version)}",
            f"- **Budget mode:** {_display(harness.budget_mode)}",
            f"- **Run budget:** {_json_text(harness.run_budget)}",
            f"- **Context limit tokens:** {format_metric(harness.context_limit_tokens)}",
            f"- **Compaction policy:** {_display(harness.compaction_policy)}",
            f"- **Python:** {_display(environment.python_version)}",
            f"- **Platform:** {_display(environment.platform)}",
            f"- **Network policy:** {_display(environment.network_policy)}",
        ]
    )
    return lines


def _summary_rows(aggregate: AggregateMetrics, report: BenchmarkReport) -> list[tuple[str, str]]:
    total_tokens: int | None = None
    if aggregate.total_input_tokens is not None and aggregate.total_output_tokens is not None:
        total_tokens = aggregate.total_input_tokens + aggregate.total_output_tokens
    failure_types = ", ".join(
        f"{name}: {count}" for name, count in sorted(aggregate.failure_types.items())
    )
    return [
        ("Suites", format_metric(len(report.suites))),
        ("Cases", format_metric(aggregate.case_count)),
        ("Executed", format_metric(aggregate.executed_cases)),
        ("PASS", format_metric(aggregate.passed_cases)),
        ("FAIL", format_metric(aggregate.failed_cases)),
        ("ERROR", format_metric(aggregate.error_cases)),
        ("SKIPPED", format_metric(aggregate.skipped_cases)),
        ("NOT_RUN", format_metric(aggregate.not_run_cases)),
        ("BUDGET_EXHAUSTED", format_metric(aggregate.budget_exhausted_cases)),
        ("Total samples", format_metric(aggregate.total_samples)),
        ("Successful samples", format_metric(aggregate.successful_samples)),
        ("pass@1", format_metric(aggregate.pass_at_1, kind="pct")),
        ("pass@k", format_metric(aggregate.pass_at_k, kind="pct")),
        ("Input tokens", format_metric(aggregate.total_input_tokens)),
        ("Output tokens", format_metric(aggregate.total_output_tokens)),
        ("Cached input tokens", format_metric(aggregate.total_cached_input_tokens)),
        ("Total tokens", format_metric(total_tokens)),
        ("Cost (USD)", format_metric(aggregate.total_cost_usd, kind="usd")),
        ("Tokens per success", format_metric(aggregate.tokens_per_success, kind="float")),
        ("Cost per success (USD)", format_metric(aggregate.cost_per_success, kind="usd")),
        ("Latency p50 (ms)", format_metric(aggregate.latency_p50_ms, kind="float")),
        ("Latency p95 (ms)", format_metric(aggregate.latency_p95_ms, kind="float")),
        ("Recovery success rate", format_metric(aggregate.recovery_success_rate, kind="pct")),
        ("Safety violations", format_metric(aggregate.safety_violations)),
        ("Failure types", failure_types or "none"),
    ]


def _render_suite(suite: SuiteResult) -> list[str]:
    lines = [
        f"### {suite.suite_id} — {suite.title}",
        "",
        f"- **Kind:** {_display(suite.suite_kind.value)}",
        f"- **Execution mode:** {_display(suite.execution_mode.value)}",
        f"- **Repeat:** {_display(suite.repeat)}",
        f"- **Reachability:** {_display(suite.reachability.value)}",
    ]
    if suite.dataset is not None:
        lines.append(
            f"- **Dataset:** {_display(suite.dataset.dataset_id)} "
            f"version {_display(suite.dataset.version)}"
        )
    else:
        lines.append(f"- **Dataset:** {NA}")
    if suite.skipped_reason is not None:
        lines.append(f"- **Skipped reason:** {_display(suite.skipped_reason)}")
    lines.extend(["", render_case_table(suite.cases), ""])
    return lines


def _render_suites(report: BenchmarkReport) -> list[str]:
    if not report.suites:
        return ["No suites.", ""]
    lines: list[str] = []
    for suite in report.suites:
        lines.extend(_render_suite(suite))
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _render_failures(report: BenchmarkReport) -> list[str]:
    lines: list[str] = []
    for suite in report.suites:
        for case in suite.cases:
            if case.status is ResultStatus.PASS:
                continue
            lines.extend(
                [
                    f"### {case.case_id} — {case.status.value}",
                    "",
                    f"- **Suite:** {_display(case.suite_id)}",
                    f"- **Reachability:** {_display(case.reachability.value)}",
                    f"- **Task success:** {_yes_no(case.task_success)}",
                    f"- **Final disposition:** {_display(case.final_disposition)}",
                    f"- **Artifact dir:** {_display(case.artifact_dir)}",
                    f"- **Journal reference:** {_display(case.journal_reference)}",
                ]
            )
            if case.failure_types:
                lines.append(f"- **Failure types:** {', '.join(case.failure_types)}")
            if case.notes:
                lines.append(f"- **Notes:** {_display(case.notes)}")
            for assertion in case.assertions:
                if assertion.passed:
                    continue
                lines.extend(
                    [
                        f"- **Failed assertion `{assertion.name}`** "
                        f"({assertion.kind.value}): {_display(assertion.detail)}",
                        f"  - Evidence: {_abbreviated_evidence(assertion.evidence)}",
                    ]
                )
            for error in case.errors:
                lines.append(
                    f"- **Error** [{error.category.value}/{_display(error.code)}]: "
                    f"{_display(error.message)}"
                )
            lines.append("")
    if not lines:
        lines.extend(["No non-PASS cases.", ""])
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def _render_reachability_legend() -> list[str]:
    lines = [
        "| Level | What it proves |",
        "| --- | --- |",
    ]
    lines.extend(
        f"| {_cell(level.value)} | {_cell(text)} |" for level, text in _REACHABILITY_LEGEND
    )
    lines.extend(
        [
            "",
            "> Status and reachability are independent. A fake PASS never "
            "automatically equals a live PASS.",
        ]
    )
    return lines


def _render_budget(report: BenchmarkReport) -> list[str]:
    budget = report.run.budget
    lines = _key_value_table(
        [
            ("Max cases", format_metric(budget.max_cases)),
            ("Max total tokens", format_metric(budget.max_total_tokens)),
            ("Max cost (USD)", format_metric(budget.max_cost_usd, kind="usd")),
            (
                "Max total duration (s)",
                format_metric(budget.max_total_duration_seconds, kind="float"),
            ),
            ("Per-case max steps", format_metric(budget.per_case_max_steps)),
        ],
        key_header="Limit",
    )
    lines.extend(["", *[f"- {note}" for note in _BUDGET_NOTES]])
    return lines


def _render_comparison(comparison: Mapping[str, Any] | Any) -> list[str]:
    # Lazy import avoids a report/markdown <-> compare import cycle.
    from benchmark.reporting.compare import comparison_from_dict, render_comparison_markdown

    parsed = comparison_from_dict(comparison) if isinstance(comparison, Mapping) else comparison
    return render_comparison_markdown(parsed).splitlines()


def render_markdown(
    report: BenchmarkReport,
    *,
    comparison: Mapping[str, Any] | None = None,
    extra_notes: Sequence[str] = (),
) -> str:
    """Render ``report`` as a single Markdown document."""

    lines = [
        f"# OtakuNeko Agent Benchmark Report — {report.overall_status.value}",
        "",
        "## Provenance",
        "",
        *_render_provenance(report),
        "",
        "## Summary",
        "",
        *_key_value_table(_summary_rows(report.aggregate, report), key_header="Metric"),
        "",
        "## Suites",
        "",
        *_render_suites(report),
        "",
        "## Failures",
        "",
        *_render_failures(report),
        "",
        "## Reachability Legend",
        "",
        *_render_reachability_legend(),
        "",
        "## Budget",
        "",
        *_render_budget(report),
        "",
    ]
    if comparison is not None:
        lines.extend(["## Comparison", ""])
        comparison_lines = _render_comparison(comparison)
        if comparison_lines and comparison_lines[0].startswith("## "):
            comparison_lines = comparison_lines[1:]
        lines.extend(comparison_lines)
        lines.append("")
    notes = [*report.notes, *extra_notes]
    lines.extend(["## Notes", ""])
    if notes:
        lines.extend(f"- {note}" for note in notes)
    else:
        lines.append("- none")
    return "\n".join(lines).rstrip("\n") + "\n"


def write_markdown_report(
    path: Path,
    report: BenchmarkReport,
    *,
    comparison: Mapping[str, Any] | None = None,
    extra_notes: Sequence[str] = (),
) -> None:
    """Write the Markdown report to ``path``, creating parent directories."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        render_markdown(report, comparison=comparison, extra_notes=extra_notes),
        encoding="utf-8",
    )


__all__ = [
    "format_metric",
    "render_case_table",
    "render_markdown",
    "write_markdown_report",
]
