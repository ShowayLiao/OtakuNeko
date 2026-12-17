"""Markdown reporting for the multi-run concurrency benchmark artifacts."""

from __future__ import annotations

from typing import Any, Iterable, Mapping


def _fmt(value: Any, digits: int = 2) -> str:
    if value is None:
        return "n/a"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def _cell_label(cell: Mapping[str, Any]) -> str:
    value = cell.get("value") or {}
    parts = [f"c={cell.get('concurrency')}"]
    for key in ("history_runs", "connections", "target_events", "total_runs"):
        if key in value:
            parts.append(f"{key}={value[key]}")
    return ", ".join(parts)


def _status_table(scenarios: Iterable[Mapping[str, Any]]) -> list[str]:
    lines = [
        "| Scenario | Title | Status | Cells run | Reason |",
        "| --- | --- | --- | --- | --- |",
    ]
    for scenario in scenarios:
        cells = scenario.get("cells") or []
        lines.append(
            "| {sid} | {title} | {status} | {cells} | {reason} |".format(
                sid=scenario.get("scenario_id"),
                title=scenario.get("title"),
                status=scenario.get("status"),
                cells=len(cells),
                reason=scenario.get("reason") or "",
            )
        )
    return lines


def _key_rows(cells: Iterable[Mapping[str, Any]]) -> list[str]:
    rows = [
        "| Scenario | Cell | Samples | Wall p50 ms | Per-run p50/p95 ms (n) | Throughput runs/s | "
        "Loop lag p99 ms | Journal write txns | Commit p50 ms | Rows/commit p50 | Correctness |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cell in cells:
        latency = cell.get("per_run_latency_ms") or {}
        db = cell.get("db") or {}
        commit = (db.get("journal_commit") or {}).get("duration_ms") or {}
        commit_rows = (db.get("journal_commit") or {}).get("rows") or {}
        correctness = {key: value for key, value in (cell.get("correctness") or {}).items() if value}
        rows.append(
            "| {sid} | {label} | {samples} | {wall} | {p50}/{p95} ({n}) | {throughput} | {lag} | "
            "{writes} | {commit} | {commit_rows} | {correctness} |".format(
                sid=cell.get("scenario_id"),
                label=_cell_label(cell.get("cell") or {}),
                samples=cell.get("samples"),
                wall=_fmt((cell.get("wall_ms") or {}).get("p50")),
                p50=_fmt(latency.get("p50")),
                p95=_fmt(latency.get("p95")),
                n=latency.get("n"),
                throughput=_fmt((cell.get("throughput_per_s") or {}).get("runs", {}).get("p50")),
                lag=_fmt((cell.get("loop_lag_ms") or {}).get("p99")),
                writes=_fmt(
                    (db.get("write_statements_per_sample") or {}).get("mean"), 1
                ),
                commit=_fmt(commit.get("p50"), 3),
                commit_rows=_fmt(commit_rows.get("p50"), 1),
                correctness=correctness or "all 0",
            )
        )
    return rows


def _sse_rows(cells: Iterable[Mapping[str, Any]]) -> list[str]:
    rows = [
        "| Scenario | Cell | Polls/sample | Journal write txns/poll | Transcript write txns/poll | "
        "First event p50 ms | Durable→delivered p50/p95 ms |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cell in cells:
        sse = cell.get("sse") or {}
        latency = cell.get("sse_latency") or {}
        first = (latency.get("first_event_ms") or {}).get("p50")
        delivered = latency.get("durable_to_delivered_ms") or {}
        if not sse.get("polls"):
            continue
        rows.append(
            "| {sid} | {label} | {polls} | {jw} | {tw} | {first} | {d50}/{d95} |".format(
                sid=cell.get("scenario_id"),
                label=_cell_label(cell.get("cell") or {}),
                polls=_fmt((sse.get("polls") or {}).get("mean"), 1),
                jw=_fmt((sse.get("journal_write_txns_per_poll") or {}).get("mean"), 3),
                tw=_fmt((sse.get("transcript_write_txns_per_poll") or {}).get("mean"), 3),
                first=_fmt(first),
                d50=_fmt(delivered.get("p50")),
                d95=_fmt(delivered.get("p95")),
            )
        )
    return rows


def _db_rows(cells: Iterable[Mapping[str, Any]]) -> list[str]:
    rows = [
        "| Scenario | Cell | BEGIN IMMEDIATE (journal/journal-read/transcript) | "
        "Write commits (journal/journal-read/transcript) | Statements (j/jr/t) | "
        "Commit p50/p95 ms | Rows per commit p50 | Rows per list_events p50 | list_events p50 ms |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cell in cells:
        db = cell.get("db") or {}
        begin = db.get("begin_immediate_by_label") or {}
        commits = db.get("write_commits_by_label") or {}
        statements = db.get("statements_by_label") or {}
        commit = (db.get("journal_commit") or {}).get("duration_ms") or {}
        commit_rows = (db.get("journal_commit") or {}).get("rows") or {}
        list_events = db.get("journal_list_events") or {}
        rows.append(
            "| {sid} | {label} | {j}/{jr}/{t} | {jc}/{jrc}/{tc} | {sj}/{sjr}/{st} | "
            "{p50}/{p95} | {r50} | {lr50} | {le50} |".format(
                sid=cell.get("scenario_id"),
                label=_cell_label(cell.get("cell") or {}),
                j=begin.get("journal", 0),
                jr=begin.get("journal-read", 0),
                t=begin.get("transcript", 0),
                jc=commits.get("journal", 0),
                jrc=commits.get("journal-read", 0),
                tc=commits.get("transcript", 0),
                sj=statements.get("journal", 0),
                sjr=statements.get("journal-read", 0),
                st=statements.get("transcript", 0),
                p50=_fmt(commit.get("p50"), 3),
                p95=_fmt(commit.get("p95"), 3),
                r50=_fmt(commit_rows.get("p50"), 1),
                lr50=_fmt((list_events.get("rows") or {}).get("p50"), 1),
                le50=_fmt(((list_events.get("duration_ms") or {}).get("p50")), 3),
            )
        )
    return rows


def _steady_state_rows(cells: Iterable[Mapping[str, Any]]) -> list[str]:
    rows = [
        "| Scenario | Cell | Windows | Polls/window | BEGIN IMMEDIATE Δ | Write txns Δ "
        "(journal/transcript) | Journal writes/poll | Transcript writes/poll | Attributable alone |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cell in cells:
        steady = cell.get("sse_steady_state") or {}
        if not steady.get("windows"):
            continue
        labels = steady.get("txns_by_label_delta_sum") or {}
        attributable = steady.get("attributable_alone") or []
        rows.append(
            "| {sid} | {label} | {windows} | {polls} | {begin} | {jw}/{tw} | {jpp} | {tpp} | {alone} |".format(
                sid=cell.get("scenario_id"),
                label=_cell_label(cell.get("cell") or {}),
                windows=steady.get("windows"),
                polls=_fmt((steady.get("polls") or {}).get("mean"), 1),
                begin=_fmt((steady.get("begin_immediate_delta") or {}).get("mean"), 1),
                jw=labels.get("journal", 0),
                tw=labels.get("transcript", 0),
                jpp=_fmt((steady.get("journal_writes_per_poll") or {}).get("mean"), 3),
                tpp=_fmt((steady.get("transcript_writes_per_poll") or {}).get("mean"), 3),
                alone=(
                    all(flag is True for flag in attributable)
                    if attributable
                    else "no"
                ),
            )
        )
    return rows


def _read_path_rows(cells: Iterable[Mapping[str, Any]]) -> list[str]:
    rows = [
        "| Scenario | Cell | SSE polls | list_runs calls | list_runs/poll | "
        "get_run_view calls | get_run_view/poll | service.list_events calls | "
        "journal.list_events calls | Rows/list_events p50/p95/max |",
        "| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for cell in cells:
        read_path = cell.get("read_path") or {}
        calls = read_path.get("calls") or {}
        if not read_path.get("polls"):
            continue
        rows_per_fetch = read_path.get("rows_per_list_events_call") or {}
        rows.append(
            "| {sid} | {label} | {polls} | {runs} | {rpp} | {grv} | {grvpp} | "
            "{sev} | {lsev} | {r50}/{r95}/{rmax} |".format(
                sid=cell.get("scenario_id"),
                label=_cell_label(cell.get("cell") or {}),
                polls=read_path.get("polls"),
                runs=calls.get("service.list_runs", 0),
                rpp=_fmt(read_path.get("list_runs_calls_per_poll"), 3),
                grv=calls.get("service.get_run_view", 0),
                grvpp=_fmt(read_path.get("get_run_view_calls_per_poll"), 3),
                sev=calls.get("service.list_events", 0),
                lsev=calls.get("journal.list_events", 0),
                r50=_fmt(rows_per_fetch.get("p50"), 1),
                r95=_fmt(rows_per_fetch.get("p95"), 1),
                rmax=_fmt(rows_per_fetch.get("max"), 1),
            )
        )
    return rows


def _fixture_build_rows(manifest: Mapping[str, Any]) -> list[str]:
    builds = manifest.get("fixture_builds") or []
    rows = [
        "| Scenario | Cell | Runs built | Wall ms | BEGIN IMMEDIATE | Write txns (journal/transcript) |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for build in builds:
        labels = build.get("write_txns_by_label") or {}
        rows.append(
            "| {sid} | {label} | {runs} | {wall} | {begin} | {j}/{t} |".format(
                sid=build.get("scenario_id"),
                label=build.get("cell_label"),
                runs=build.get("runs_built"),
                wall=_fmt(build.get("wall_ms")),
                begin=build.get("begin_immediate"),
                j=labels.get("journal", 0),
                t=labels.get("transcript", 0),
            )
        )
    return rows


def render_report(
    manifest: Mapping[str, Any],
    cells: list[dict[str, Any]],
    environment: Mapping[str, Any],
    *,
    comparisons: list[dict[str, Any]] | None = None,
) -> str:
    profile = manifest.get("profile") or {}
    scenarios = manifest.get("scenarios") or []
    lines: list[str] = []
    lines.append(f"# Multi-run concurrency benchmark — {manifest.get('version_tag', 'B0')}")
    lines.append("")
    lines.append(
        "> Generated by `backend/benchmarks/concurrency/runner.py`. Instrumentation lives only in "
        "the benchmark package; production code and production configuration were not modified."
    )
    lines.append("")
    lines.append("## Run identity")
    lines.append("")
    lines.append(f"- Version tag: `{manifest.get('version_tag')}`")
    lines.append(f"- Profile: `{profile.get('name')}` (warmups={profile.get('warmup')}, "
                 f"measured repeats={profile.get('measured_repeats')}, seed={manifest.get('seed')})")
    lines.append(f"- Workload version: `{manifest.get('workload_version')}`")
    lines.append(f"- Git HEAD: `{manifest.get('git_head')}` "
                 f"({environment.get('git', {}).get('dirty_path_count')} dirty paths reported, "
                 "none reverted)")
    lines.append(f"- Timestamp: {manifest.get('timestamp')}")
    lines.append(f"- Python: {environment.get('python', {}).get('version')} on "
                 f"{environment.get('os', {}).get('platform')}")
    lines.append("")
    lines.append("## Scenario status")
    lines.append("")
    lines.extend(_status_table(scenarios))
    lines.append("")
    lines.append("Statuses are honest: `NOT RUN`/`UNSUPPORTED`/`PARTIAL` mean the measured "
                 "evidence is missing or narrower than the scenario name, never PASS.")
    lines.append("")
    lines.append("## Key numbers")
    lines.append("")
    lines.extend(_key_rows(cells))
    lines.append("")
    lines.append("`Journal write txns` is the mean number of INSERT/UPDATE/DELETE statements per "
                 "sample; commit/latency columns use nearest-rank percentiles with the sample "
                 "count shown in the per-run column.")
    lines.append("")
    lines.append("## DB transaction detail")
    lines.append("")
    lines.extend(_db_rows(cells))
    lines.append("")
    lines.append("## SSE delivery detail")
    lines.append("")
    lines.extend(_sse_rows(cells))
    lines.append("")
    lines.append("Every SSE scenario drives the real production `_event_stream` loop with a fake "
                 "HTTP request object; polls are counted as keep-alives plus the final poll and "
                 "write transactions are split by sqlite connection label.")
    lines.append("")
    lines.append("## SSE steady-state windows")
    lines.append("")
    lines.extend(_steady_state_rows(cells))
    lines.append("")
    lines.append(
        "A steady-state window starts after the first durable event and spans the next "
        "`sse_steady_state_polls` keep-alive polls (8) on the same connection. A window is only "
        "attributable to a single connection when `connections=1`; with more connections the "
        "counters are shared by the sample and marked unattributable."
    )
    lines.append("")
    lines.append("## Read-path attribution")
    lines.append("")
    lines.extend(_read_path_rows(cells))
    lines.append("")
    lines.append("## History fixture builds")
    lines.append("")
    lines.extend(_fixture_build_rows(manifest))
    lines.append("")
    lines.append(
        "Fixture builds are recorded separately from measured cells: measured B08 samples copy "
        "the finished SQLite files and never pay the history-build write cost inside the measured "
        "window."
    )
    lines.append("")
    if comparisons:
        lines.append("## Comparison")
        lines.append("")
        for comparison in comparisons:
            lines.append(f"### {comparison.get('a')} vs {comparison.get('b')}")
            lines.append("")
            lines.append("| Metric | A | B | Delta (B-A) |")
            lines.append("| --- | --- | --- | --- |")
            for row in comparison.get("rows", []):
                lines.append(
                    f"| {row['metric']} | {_fmt(row['a'], 3)} | {_fmt(row['b'], 3)} | "
                    f"{_fmt(row['delta'], 3)} |"
                )
            lines.append("")
    lines.append("")
    skipped_cells = manifest.get("skipped_cells") or []
    if skipped_cells:
        lines.append("## Skipped cells (time-boxed by Lead)")
        lines.append("")
        lines.append("| Scenario | Cell | Status | Reason |")
        lines.append("| --- | --- | --- | --- |")
        for skipped in skipped_cells:
            lines.append(
                f"| {skipped.get('scenario_id')} | {skipped.get('cell_label')} | NOT RUN | "
                f"{skipped.get('reason')} |"
            )
        lines.append("")
    lines.append("## Version notes")
    lines.append("")
    version_notes = manifest.get("version_notes") or []
    if version_notes:
        for note in version_notes:
            lines.append(f"- {note}")
    else:
        lines.append("- none recorded")
    lines.append("")
    lines.append("## Instrumentation notes")
    lines.append("")
    notes = manifest.get("instrumentation_notes") or []
    if notes:
        for note in notes:
            lines.append(f"- {note}")
    else:
        lines.append("- none recorded")
    lines.append("")
    lines.append("## Known gaps")
    lines.append("")
    gaps = manifest.get("known_gaps") or []
    if gaps:
        for gap in gaps:
            lines.append(f"- {gap}")
    else:
        lines.append("- none recorded")
    lines.append("")
    lines.append("## Exact commands")
    lines.append("")
    for command in manifest.get("command_lines") or []:
        lines.append("```powershell")
        lines.append(command)
        lines.append("```")
    lines.append("")
    return "\n".join(lines) + "\n"


def compare_documents(a: Mapping[str, Any], b: Mapping[str, Any]) -> dict[str, Any]:
    """Compare two raw-results documents cell by cell on headline metrics."""

    def index(doc: Mapping[str, Any]) -> dict[tuple[str, str], Mapping[str, Any]]:
        result = {}
        for scenario in doc.get("scenarios") or []:
            for cell in scenario.get("cells") or []:
                key = (scenario.get("scenario_id"), cell.get("cell_label", ""))
                result[key] = cell
        return result

    left = index(a)
    right = index(b)
    rows: list[dict[str, Any]] = []
    for key in sorted(set(left) | set(right)):
        cell_a = left.get(key)
        cell_b = right.get(key)
        if cell_a is None or cell_b is None:
            rows.append(
                {
                    "metric": f"{key[0]} {key[1]}: cell only in "
                    f"{'A' if cell_a else 'B'}",
                    "a": None,
                    "b": None,
                    "delta": None,
                }
            )
            continue
        for label, path in (
            ("wall p50 ms", ("wall_ms", "p50")),
            ("per-run p50 ms", ("per_run_latency_ms", "p50")),
            ("throughput runs/s p50", ("throughput_per_s", "runs", "p50")),
            ("loop lag p99 ms", ("loop_lag_ms", "p99")),
            ("journal write statements mean", ("db", "write_statements_per_sample", "mean")),
            ("commit p50 ms", ("db", "journal_commit", "duration_ms", "p50")),
            ("rows per commit p50", ("db", "journal_commit", "rows", "p50")),
        ):
            value_a: Any = cell_a
            value_b: Any = cell_b
            for part in path:
                value_a = (value_a or {}).get(part) if isinstance(value_a, dict) else None
                value_b = (value_b or {}).get(part) if isinstance(value_b, dict) else None
            delta = (
                float(value_b) - float(value_a)
                if isinstance(value_a, (int, float)) and isinstance(value_b, (int, float))
                else None
            )
            rows.append(
                {
                    "metric": f"{key[0]} {key[1]}: {label}",
                    "a": value_a,
                    "b": value_b,
                    "delta": delta,
                }
            )
    return {"a": a.get("version_tag"), "b": b.get("version_tag"), "rows": rows}
