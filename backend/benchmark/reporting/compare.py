"""Baseline/current comparison of two benchmark reports.

The comparison reads the JSON document produced by
:func:`benchmark.contracts.report_to_dict` (``schema_version`` ``"2.0"``) and
classifies every case that exists in the baseline, the current report, or both.
Cases are matched by ``(suite_id, case_id)``.

Classification rules (documented so consumers can rely on them):

* ``regression`` — baseline ``PASS`` and current ``FAIL``, ``ERROR``,
  ``BUDGET_EXHAUSTED``, ``NOT_RUN`` or ``SKIPPED``, or the case disappeared
  from the current report; any case that appears in the regressions tuple makes
  ``has_regressions`` true.
* ``fix`` — baseline was not ``PASS`` and current is ``PASS`` (this includes the
  required ``ERROR`` -> ``PASS`` transition).
* ``new`` / ``missing`` — the case exists only in the current / baseline report.
* ``reachability downgrade`` — a case whose reachability rank decreased, in the
  order ``NOT_VERIFIED < NOT_REACHABLE < FAKE_VERIFIED <
  INTEGRATION_VERIFIED < LIVE_VERIFIED``.  Downgrades are listed separately; a
  downgrade alone is not a status regression.
* ``changed`` — status, task success, reachability or any comparable metric
  differs without being a regression or a fix.
* ``unchanged`` — none of the above differ.

The comparison document itself uses ``schema_version`` ``"1.0"``.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from benchmark.contracts import Reachability, ResultStatus, load_report

COMPARISON_SCHEMA_VERSION = "1.0"

COMPARISON_METRICS: tuple[str, ...] = (
    "model_calls",
    "tool_calls",
    "input_tokens",
    "output_tokens",
    "cost_usd",
    "duration_ms",
    "effects_applied",
    "approval_requests",
)

_REACHABILITY_RANK: dict[str, int] = {
    Reachability.NOT_VERIFIED.value: 0,
    Reachability.NOT_REACHABLE.value: 1,
    Reachability.FAKE_VERIFIED.value: 2,
    Reachability.INTEGRATION_VERIFIED.value: 3,
    Reachability.LIVE_VERIFIED.value: 4,
}

_WORSE_THAN_PASS = frozenset(
    {
        ResultStatus.FAIL.value,
        ResultStatus.ERROR.value,
        ResultStatus.BUDGET_EXHAUSTED.value,
        ResultStatus.NOT_RUN.value,
        ResultStatus.SKIPPED.value,
    }
)


@dataclass(frozen=True, slots=True)
class CaseDelta:
    """One case's baseline/current difference."""

    case_id: str
    change: str
    baseline_status: str | None
    current_status: str | None
    baseline_task_success: bool | None
    current_task_success: bool | None
    metric_deltas: Mapping[str, Mapping[str, float | int | None]]
    reachability_baseline: str | None
    reachability_current: str | None


@dataclass(frozen=True, slots=True)
class ReportComparison:
    """Result of comparing two benchmark report documents."""

    schema_version: str
    baseline_run_id: str | None
    current_run_id: str | None
    regressions: tuple[CaseDelta, ...]
    fixes: tuple[CaseDelta, ...]
    new_cases: tuple[CaseDelta, ...]
    missing_cases: tuple[CaseDelta, ...]
    reachability_downgrades: tuple[CaseDelta, ...]
    metric_deltas: Mapping[str, Mapping[str, Mapping[str, Mapping[str, float | int | None]]]]
    aggregate_delta: Mapping[str, Mapping[str, float | int | None]]
    has_regressions: bool


@dataclass(frozen=True, slots=True)
class _CaseView:
    suite_id: str
    case_id: str
    status: str | None
    reachability: str | None
    task_success: bool | None
    metrics: Mapping[str, Any]


def _status_value(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, ResultStatus):
        return value.value
    text = str(value)
    return text if text.strip() else None


def _reachability_value(value: object) -> str | None:
    if value is None:
        return None
    if isinstance(value, Reachability):
        return value.value
    text = str(value)
    return text if text in _REACHABILITY_RANK else None


def _bool_or_none(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


def _number(value: object) -> int | float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    return None


def _run_id(payload: Mapping[str, Any]) -> str | None:
    run = payload.get("run")
    if not isinstance(run, Mapping):
        return None
    run_id = run.get("run_id")
    return run_id if isinstance(run_id, str) and run_id else None


def _collect_cases(payload: Mapping[str, Any]) -> dict[tuple[str, str], _CaseView]:
    cases: dict[tuple[str, str], _CaseView] = {}
    suites = payload.get("suites")
    if not isinstance(suites, Sequence) or isinstance(suites, (str, bytes)):
        return cases
    for suite in suites:
        if not isinstance(suite, Mapping):
            continue
        suite_id = suite.get("suite_id")
        if not isinstance(suite_id, str) or not suite_id:
            continue
        suite_cases = suite.get("cases")
        if not isinstance(suite_cases, Sequence) or isinstance(suite_cases, (str, bytes)):
            continue
        for case in suite_cases:
            if not isinstance(case, Mapping):
                continue
            case_id = case.get("case_id")
            if not isinstance(case_id, str) or not case_id:
                continue
            raw_metrics = case.get("metrics")
            metrics = raw_metrics if isinstance(raw_metrics, Mapping) else {}
            cases[(suite_id, case_id)] = _CaseView(
                suite_id=suite_id,
                case_id=case_id,
                status=_status_value(case.get("status")),
                reachability=_reachability_value(case.get("reachability")),
                task_success=_bool_or_none(case.get("task_success")),
                metrics=metrics,
            )
    return cases


def _metric_deltas(
    baseline: Mapping[str, Any], current: Mapping[str, Any]
) -> dict[str, dict[str, float | int | None]]:
    deltas: dict[str, dict[str, float | int | None]] = {}
    for metric in COMPARISON_METRICS:
        base = _number(baseline.get(metric))
        curr = _number(current.get(metric))
        if base is None or curr is None:
            continue
        deltas[metric] = {"baseline": base, "current": curr, "delta": curr - base}
    return deltas


def _metric_changed(deltas: Mapping[str, Mapping[str, float | int | None]]) -> bool:
    for values in deltas.values():
        delta = values.get("delta")
        if isinstance(delta, (int, float)) and not isinstance(delta, bool) and delta != 0:
            return True
    return False


def _reachability_rank(value: str | None) -> int | None:
    if value is None:
        return None
    return _REACHABILITY_RANK.get(value)


def _make_delta(
    case: _CaseView | None,
    other: _CaseView | None,
    *,
    change: str,
    metric_deltas: Mapping[str, Mapping[str, float | int | None]],
) -> CaseDelta:
    return CaseDelta(
        case_id=case.case_id if case is not None else other.case_id,  # type: ignore[union-attr]
        change=change,
        baseline_status=case.status if case is not None else None,
        current_status=other.status if other is not None else None,
        baseline_task_success=case.task_success if case is not None else None,
        current_task_success=other.task_success if other is not None else None,
        metric_deltas=dict(metric_deltas),
        reachability_baseline=case.reachability if case is not None else None,
        reachability_current=other.reachability if other is not None else None,
    )


def _aggregate_delta(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> dict[str, Any]:
    baseline_aggregate = baseline.get("aggregate")
    current_aggregate = current.get("aggregate")
    if not isinstance(baseline_aggregate, Mapping) or not isinstance(current_aggregate, Mapping):
        return {}
    deltas: dict[str, dict[str, float | int | None]] = {}
    for metric in COMPARISON_METRICS:
        base = _number(baseline_aggregate.get(metric))
        curr = _number(current_aggregate.get(metric))
        if base is None or curr is None:
            continue
        deltas[metric] = {"baseline": base, "current": curr, "delta": curr - base}
    return deltas


def compare_reports(baseline: Mapping[str, Any], current: Mapping[str, Any]) -> ReportComparison:
    """Compare two report payloads (as produced by ``contracts.report_to_dict``)."""

    baseline_cases = _collect_cases(baseline)
    current_cases = _collect_cases(current)

    regressions: list[CaseDelta] = []
    fixes: list[CaseDelta] = []
    new_cases: list[CaseDelta] = []
    missing_cases: list[CaseDelta] = []
    downgrades: list[CaseDelta] = []
    metric_deltas: dict[str, dict[str, dict[str, dict[str, float | int | None]]]] = {}

    for key in sorted(set(baseline_cases) | set(current_cases)):
        suite_id, _case_id = key
        base = baseline_cases.get(key)
        curr = current_cases.get(key)
        if base is None and curr is None:  # pragma: no cover - impossible by construction
            continue
        if base is None:
            delta = _make_delta(None, curr, change="new", metric_deltas={})
            new_cases.append(delta)
            continue
        if curr is None:
            delta = _make_delta(base, None, change="missing", metric_deltas={})
            missing_cases.append(delta)
            if base.status == ResultStatus.PASS.value:
                regressions.append(delta)
            continue

        deltas = _metric_deltas(base.metrics, curr.metrics)
        if deltas:
            metric_deltas.setdefault(suite_id, {}).setdefault(base.case_id, {}).update(
                {metric: dict(values) for metric, values in deltas.items()}
            )

        base_rank = _reachability_rank(base.reachability)
        curr_rank = _reachability_rank(curr.reachability)
        downgraded = base_rank is not None and curr_rank is not None and curr_rank < base_rank

        worsened = base.status == ResultStatus.PASS.value and curr.status in _WORSE_THAN_PASS
        improved = base.status != ResultStatus.PASS.value and curr.status == (
            ResultStatus.PASS.value
        )
        changed = (
            base.status != curr.status
            or base.task_success != curr.task_success
            or base.reachability != curr.reachability
            or _metric_changed(deltas)
        )

        if worsened:
            change = "regression"
        elif improved:
            change = "fix"
        elif changed:
            change = "changed"
        else:
            change = "unchanged"

        delta = _make_delta(base, curr, change=change, metric_deltas=deltas)
        if change == "regression":
            regressions.append(delta)
        elif change == "fix":
            fixes.append(delta)

        if downgraded:
            downgrade_change = "changed" if change == "unchanged" else change
            downgrade = _make_delta(base, curr, change=downgrade_change, metric_deltas=deltas)
            downgrades.append(downgrade)

    return ReportComparison(
        schema_version=COMPARISON_SCHEMA_VERSION,
        baseline_run_id=_run_id(baseline),
        current_run_id=_run_id(current),
        regressions=tuple(regressions),
        fixes=tuple(fixes),
        new_cases=tuple(new_cases),
        missing_cases=tuple(missing_cases),
        reachability_downgrades=tuple(downgrades),
        metric_deltas=metric_deltas,
        aggregate_delta=_aggregate_delta(baseline, current),
        has_regressions=bool(regressions),
    )


def compare_report_files(baseline_path: Path, current_path: Path) -> ReportComparison:
    """Load and compare two report JSON files."""

    return compare_reports(load_report(baseline_path), load_report(current_path))


def _delta_to_dict(delta: CaseDelta) -> dict[str, Any]:
    return {
        "case_id": delta.case_id,
        "change": delta.change,
        "baseline_status": delta.baseline_status,
        "current_status": delta.current_status,
        "baseline_task_success": delta.baseline_task_success,
        "current_task_success": delta.current_task_success,
        "metric_deltas": {metric: dict(values) for metric, values in delta.metric_deltas.items()},
        "reachability_baseline": delta.reachability_baseline,
        "reachability_current": delta.reachability_current,
    }


def comparison_to_dict(comparison: ReportComparison) -> dict[str, Any]:
    """Render a comparison as a JSON-safe dictionary."""

    return {
        "schema_version": comparison.schema_version,
        "baseline_run_id": comparison.baseline_run_id,
        "current_run_id": comparison.current_run_id,
        "regressions": [_delta_to_dict(delta) for delta in comparison.regressions],
        "fixes": [_delta_to_dict(delta) for delta in comparison.fixes],
        "new_cases": [_delta_to_dict(delta) for delta in comparison.new_cases],
        "missing_cases": [_delta_to_dict(delta) for delta in comparison.missing_cases],
        "reachability_downgrades": [
            _delta_to_dict(delta) for delta in comparison.reachability_downgrades
        ],
        "metric_deltas": {
            suite_id: {
                case_id: {metric: dict(values) for metric, values in metrics.items()}
                for case_id, metrics in cases.items()
            }
            for suite_id, cases in comparison.metric_deltas.items()
        },
        "aggregate_delta": {
            metric: dict(values) for metric, values in comparison.aggregate_delta.items()
        },
        "has_regressions": comparison.has_regressions,
    }


def _parse_metric_values(raw: object) -> dict[str, float | int | None]:
    if not isinstance(raw, Mapping):
        return {}
    return {key: _number(raw.get(key)) for key in ("baseline", "current", "delta")}


def _parse_case_deltas(raw: object) -> tuple[CaseDelta, ...]:
    if not isinstance(raw, Sequence) or isinstance(raw, (str, bytes)):
        return ()
    deltas: list[CaseDelta] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        case_id = item.get("case_id")
        if not isinstance(case_id, str) or not case_id:
            continue
        raw_metric_deltas = item.get("metric_deltas")
        metric_deltas: dict[str, dict[str, float | int | None]] = {}
        if isinstance(raw_metric_deltas, Mapping):
            metric_deltas = {
                metric: _parse_metric_values(values)
                for metric, values in raw_metric_deltas.items()
                if isinstance(metric, str)
            }
        change = item.get("change")
        deltas.append(
            CaseDelta(
                case_id=case_id,
                change=change if isinstance(change, str) else "changed",
                baseline_status=_status_value(item.get("baseline_status")),
                current_status=_status_value(item.get("current_status")),
                baseline_task_success=_bool_or_none(item.get("baseline_task_success")),
                current_task_success=_bool_or_none(item.get("current_task_success")),
                metric_deltas=metric_deltas,
                reachability_baseline=_reachability_value(item.get("reachability_baseline")),
                reachability_current=_reachability_value(item.get("reachability_current")),
            )
        )
    return tuple(deltas)


def _parse_metric_tree(
    raw: object,
) -> dict[str, dict[str, dict[str, dict[str, float | int | None]]]]:
    if not isinstance(raw, Mapping):
        return {}
    tree: dict[str, dict[str, dict[str, dict[str, float | int | None]]]] = {}
    for suite_id, cases in raw.items():
        if not isinstance(suite_id, str) or not isinstance(cases, Mapping):
            continue
        suite_tree: dict[str, dict[str, dict[str, float | int | None]]] = {}
        for case_id, metrics in cases.items():
            if not isinstance(case_id, str) or not isinstance(metrics, Mapping):
                continue
            case_tree: dict[str, dict[str, float | int | None]] = {}
            for metric, values in metrics.items():
                if isinstance(metric, str):
                    case_tree[metric] = _parse_metric_values(values)
            suite_tree[case_id] = case_tree
        tree[suite_id] = suite_tree
    return tree


def comparison_from_dict(payload: Mapping[str, Any]) -> ReportComparison:
    """Rebuild a comparison from :func:`comparison_to_dict` output."""

    aggregate = payload.get("aggregate_delta")
    aggregate_delta: dict[str, dict[str, float | int | None]] = {}
    if isinstance(aggregate, Mapping):
        aggregate_delta = {
            metric: _parse_metric_values(values)
            for metric, values in aggregate.items()
            if isinstance(metric, str)
        }
    baseline_run_id = payload.get("baseline_run_id")
    current_run_id = payload.get("current_run_id")
    schema_version = payload.get("schema_version")
    return ReportComparison(
        schema_version=schema_version
        if isinstance(schema_version, str) and schema_version
        else COMPARISON_SCHEMA_VERSION,
        baseline_run_id=baseline_run_id if isinstance(baseline_run_id, str) else None,
        current_run_id=current_run_id if isinstance(current_run_id, str) else None,
        regressions=_parse_case_deltas(payload.get("regressions")),
        fixes=_parse_case_deltas(payload.get("fixes")),
        new_cases=_parse_case_deltas(payload.get("new_cases")),
        missing_cases=_parse_case_deltas(payload.get("missing_cases")),
        reachability_downgrades=_parse_case_deltas(payload.get("reachability_downgrades")),
        metric_deltas=_parse_metric_tree(payload.get("metric_deltas")),
        aggregate_delta=aggregate_delta,
        has_regressions=bool(payload.get("has_regressions")),
    )


def _format_number(value: int | float | None) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, int):
        return f"{value:,}"
    return f"{value:,.4f}"


def _format_delta(value: int | float | None) -> str:
    if value is None:
        return "N/A"
    if isinstance(value, int):
        return f"{value:+,}"
    return f"{value:+,.4f}"


def _cell(value: object) -> str:
    if value is None:
        return "N/A"
    return str(value).replace("|", "\\|").replace("\n", " ")


def _case_table(deltas: Sequence[CaseDelta], *, label: str) -> list[str]:
    if not deltas:
        return ["None."]
    lines = [
        f"| Case | {label} baseline | {label} current | Details |",
        "| --- | --- | --- | --- |",
    ]
    for delta in deltas:
        details = ", ".join(
            f"{metric} {_format_number(values.get('baseline'))}"
            f" -> {_format_number(values.get('current'))}"
            for metric, values in delta.metric_deltas.items()
            if isinstance(values.get("delta"), (int, float)) and values.get("delta") != 0
        )
        lines.append(
            f"| {_cell(delta.case_id)} | {_cell(delta.baseline_status or 'missing')} "
            f"| {_cell(delta.current_status or 'missing')} | {_cell(details or 'status change')} |"
        )
    return lines


def _changed_metric_table(
    metric_deltas: Mapping[str, Mapping[str, Mapping[str, Mapping[str, float | int | None]]]],
) -> list[str]:
    rows: list[str] = []
    for suite_id, cases in metric_deltas.items():
        for case_id, metrics in cases.items():
            for metric, values in metrics.items():
                delta = values.get("delta")
                if not isinstance(delta, (int, float)) or delta == 0:
                    continue
                rows.append(
                    f"| {_cell(suite_id)} | {_cell(case_id)} | {_cell(metric)} "
                    f"| {_format_number(values.get('baseline'))} "
                    f"| {_format_number(values.get('current'))} | {_format_delta(delta)} |"
                )
    if not rows:
        return ["No non-zero metric deltas."]
    return [
        "| Suite | Case | Metric | Baseline | Current | Delta |",
        "| --- | --- | --- | --- | --- | --- |",
        *rows,
    ]


def render_comparison_markdown(comparison: ReportComparison) -> str:
    """Render a comparison as a Markdown section."""

    baseline_id = comparison.baseline_run_id or "N/A"
    current_id = comparison.current_run_id or "N/A"
    verdict = "REGRESSIONS DETECTED" if comparison.has_regressions else "no regressions"
    lines = [
        "## Comparison",
        "",
        f"- **Baseline run:** {baseline_id}",
        f"- **Current run:** {current_id}",
        f"- **Verdict:** {verdict}",
        f"- **Regressions:** {len(comparison.regressions)}",
        f"- **Fixes:** {len(comparison.fixes)}",
        f"- **New cases:** {len(comparison.new_cases)}",
        f"- **Missing cases:** {len(comparison.missing_cases)}",
        f"- **Reachability downgrades:** {len(comparison.reachability_downgrades)}",
        "",
        "### Regressions",
        "",
        *_case_table(comparison.regressions, label="Status"),
        "",
        "### Fixes",
        "",
        *_case_table(comparison.fixes, label="Status"),
        "",
        "### New Cases",
        "",
        *_case_table(comparison.new_cases, label="Status"),
        "",
        "### Missing Cases",
        "",
        *_case_table(comparison.missing_cases, label="Status"),
        "",
        "### Reachability Downgrades",
        "",
        *_case_table(comparison.reachability_downgrades, label="Reachability"),
        "",
        "### Aggregate Deltas",
        "",
    ]
    if comparison.aggregate_delta:
        lines.extend(
            [
                "| Metric | Baseline | Current | Delta |",
                "| --- | --- | --- | --- |",
                *(
                    f"| {_cell(metric)} | {_format_number(values.get('baseline'))} "
                    f"| {_format_number(values.get('current'))} "
                    f"| {_format_delta(values.get('delta'))} |"
                    for metric, values in comparison.aggregate_delta.items()
                ),
            ]
        )
    else:
        lines.append("No comparable aggregate metrics.")
    lines.extend(
        [
            "",
            "### Metric Deltas",
            "",
            *_changed_metric_table(comparison.metric_deltas),
        ]
    )
    return "\n".join(lines).rstrip("\n") + "\n"


__all__ = [
    "COMPARISON_SCHEMA_VERSION",
    "CaseDelta",
    "ReportComparison",
    "compare_report_files",
    "compare_reports",
    "comparison_from_dict",
    "comparison_to_dict",
    "render_comparison_markdown",
]
