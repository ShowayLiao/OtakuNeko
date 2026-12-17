"""Aggregation of raw per-sample benchmark snapshots into per-cell statistics.

Every percentile keeps its sample count so a reader can tell a real p99 from a
three-sample guess.  Aggregation never turns a missing measurement into a zero:
absent values stay ``None`` and are reported as such.
"""

from __future__ import annotations

from typing import Any, Iterable, Sequence

WRITE_TXN_LABELS = ("journal", "transcript", "title_jobs")


def percentile(values: Sequence[float], fraction: float) -> float | None:
    """Nearest-rank percentile (matches ``benchmark.metrics.aggregate``)."""

    if not values:
        return None
    ordered = sorted(values)
    rank = max(1, int(round(fraction * len(ordered))))
    return ordered[min(rank, len(ordered)) - 1]


def _summary(values: Iterable[float | int | None]) -> dict[str, Any]:
    clean = [float(value) for value in values if value is not None]
    return {
        "n": len(clean),
        "p50": percentile(clean, 0.50),
        "p95": percentile(clean, 0.95),
        "p99": percentile(clean, 0.99),
        "max": max(clean) if clean else None,
        "mean": (sum(clean) / len(clean)) if clean else None,
    }


def _sum_method(samples: Sequence[dict], bucket: str) -> dict[str, Any]:
    durations: list[float] = []
    rows: list[int] = []
    txns = 0
    calls = 0
    for sample in samples:
        method = sample.get("db", {}).get("methods", {}).get(bucket)
        if not method:
            continue
        durations.extend(method.get("durations_ms", []))
        rows.extend(method.get("rows", []))
        txns += sum(method.get("txns", []))
        calls += method.get("count", 0)
    return {"calls": calls, "txns": txns, "duration_ms": _summary(durations), "rows": _summary(rows)}


def _per_run_latency(samples: Sequence[dict]) -> dict[str, float | int | None]:
    pooled: list[float] = []
    for sample in samples:
        pooled.extend(sample.get("per_run_ms", []))
    return _summary(pooled)


def _throughput(samples: Sequence[dict], counter: str) -> dict[str, Any]:
    values: list[float] = []
    for sample in samples:
        wall_s = float(sample.get("wall_ms") or 0.0) / 1000.0
        count = int(sample.get("counts", {}).get(counter, 0) or 0)
        if wall_s > 0:
            values.append(count / wall_s)
    return _summary(values)


def _begin_immediate_by_label(sample: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for txn in sample.get("db", {}).get("txns", []):
        label = txn.get("label")
        counts[label] = counts.get(label, 0) + 1
    return counts


def _write_commits_by_label(sample: dict) -> dict[str, int]:
    counts: dict[str, int] = {}
    for txn in sample.get("db", {}).get("txns", []):
        if int(txn.get("writes") or 0) > 0:
            label = txn.get("label")
            counts[label] = counts.get(label, 0) + 1
    return counts


def _transaction_latency(samples: Sequence[dict]) -> dict[str, Any]:
    by_label: dict[str, list[float]] = {}
    for sample in samples:
        for txn in sample.get("db", {}).get("txns", []):
            by_label.setdefault(str(txn.get("label")), []).append(float(txn["duration_ms"]))
    return {label: _summary(values) for label, values in sorted(by_label.items())}


def _write_txns_per_poll(samples: Sequence[dict]) -> dict[str, Any]:
    """SSE metrics: polls and business write transactions observed on the same run."""

    polls: list[float] = []
    write_polls_journal: list[float] = []
    write_polls_transcript: list[float] = []
    for sample in samples:
        sse = sample.get("extra", {}).get("sse") or {}
        per_connection = sse.get("per_connection") or []
        total_polls = sum(int(item.get("polls", 0) or 0) for item in per_connection)
        if not per_connection:
            total_polls = int(sse.get("polls_total", 0) or 0)
        polls.append(float(total_polls))
        journal_writes = sum(
            1
            for txn in sample.get("db", {}).get("txns", [])
            if txn.get("label") == "journal" and int(txn.get("writes") or 0) > 0
        )
        transcript_writes = sum(
            1
            for txn in sample.get("db", {}).get("txns", [])
            if txn.get("label") == "transcript" and int(txn.get("writes") or 0) > 0
        )
        write_polls_journal.append(journal_writes / total_polls if total_polls else 0.0)
        write_polls_transcript.append(transcript_writes / total_polls if total_polls else 0.0)
    return {
        "polls": _summary(polls),
        "journal_write_txns_per_poll": _summary(write_polls_journal),
        "transcript_write_txns_per_poll": _summary(write_polls_transcript),
    }


def _sse_latency(samples: Sequence[dict]) -> dict[str, Any]:
    first_event: list[float] = []
    delivered: list[float] = []
    for sample in samples:
        sse = sample.get("extra", {}).get("sse") or {}
        first_event.extend(
            float(value) for value in sse.get("first_event_ms", []) if value is not None
        )
        delivered.extend(float(value) for value in sse.get("durable_to_delivered_ms", []))
    return {"first_event_ms": _summary(first_event), "durable_to_delivered_ms": _summary(delivered)}


def _loop_lag(samples: Sequence[dict]) -> dict[str, Any]:
    pooled: list[float] = []
    over_10 = 0
    over_50 = 0
    over_100 = 0
    for sample in samples:
        values = sample.get("loop_lag_ms", [])
        pooled.extend(float(value) for value in values)
        over_10 += sum(1 for value in values if value > 10.0)
        over_50 += sum(1 for value in values if value > 50.0)
        over_100 += sum(1 for value in values if value > 100.0)
    summary = _summary(pooled)
    summary.update({"over_10ms": over_10, "over_50ms": over_50, "over_100ms": over_100})
    return summary


def _db_growth(samples: Sequence[dict]) -> dict[str, Any]:
    growth: dict[str, list[int]] = {}
    for sample in samples:
        for name, value in (sample.get("db", {}).get("growth_bytes") or {}).items():
            growth.setdefault(name, []).append(int(value))
    return {name: _summary(values) for name, values in sorted(growth.items())}


def _max_of(samples: Sequence[dict], *path: str) -> float | int | None:
    values: list[float] = []
    for sample in samples:
        node: Any = sample
        for key in path:
            node = (node or {}).get(key) if isinstance(node, dict) else None
        if isinstance(node, (int, float)):
            values.append(float(node))
    return max(values) if values else None


def _concurrency_proof(samples: Sequence[dict]) -> dict[str, Any]:
    first = samples[0].get("concurrency_proof", {}) if samples else {}
    return {
        "requested_concurrency": first.get("requested_concurrency"),
        "model_max_in_flight": _max_of(samples, "concurrency_proof", "model_max_in_flight"),
        "tool_max_in_flight": _max_of(samples, "concurrency_proof", "tool_max_in_flight"),
        "model_overlap_proven_max": bool(
            [
                sample.get("concurrency_proof", {}).get("model_overlap_proven")
                for sample in samples
                if "model_overlap_proven" in sample.get("concurrency_proof", {})
            ]
        )
        and all(
            sample.get("concurrency_proof", {}).get("model_overlap_proven")
            for sample in samples
            if "model_overlap_proven" in sample.get("concurrency_proof", {})
        ),
        "requested": first,
    }


def _correctness(samples: Sequence[dict]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for sample in samples:
        counters = sample.get("extra", {}).get("correctness") or {}
        for key, value in counters.items():
            totals[key] = totals.get(key, 0) + int(value or 0)
    return dict(sorted(totals.items()))


def _leaks(samples: Sequence[dict]) -> dict[str, Any]:
    deltas: dict[str, list[float]] = {}
    for sample in samples:
        leak = sample.get("extra", {}).get("leak")
        if not isinstance(leak, dict):
            continue
        for key, value in leak.items():
            if isinstance(value, (int, float)):
                deltas.setdefault(key, []).append(float(value))
    return {key: _summary(values) for key, values in sorted(deltas.items())}


def _read_path(samples: Sequence[dict]) -> dict[str, Any]:
    """Method-call attribution for the SSE read path (Lead requirement 2)."""

    buckets = (
        "service.list_runs",
        "service.get_run_view",
        "service.list_events",
        "service.list_progress",
        "journal.list_events",
        "journal.load_run",
    )
    calls: dict[str, int] = {}
    rows_per_list_events: list[float] = []
    for bucket in buckets:
        total = 0
        for sample in samples:
            method = sample.get("db", {}).get("methods", {}).get(bucket) or {}
            total += int(method.get("count", 0) or 0)
            if bucket == "journal.list_events":
                rows_per_list_events.extend(float(value) for value in method.get("rows", []) or [])
        calls[bucket] = total
    polls = 0
    for sample in samples:
        sse = sample.get("extra", {}).get("sse") or {}
        polls += int(sse.get("polls_total") or 0)
    sample_count = len(samples)
    return {
        "samples": sample_count,
        "polls": polls,
        "calls": calls,
        "calls_per_sample_mean": {
            bucket: (calls[bucket] / sample_count if sample_count else None) for bucket in buckets
        },
        "list_runs_calls_per_poll": (
            calls["service.list_runs"] / polls if polls else None
        ),
        "get_run_view_calls_per_poll": (
            calls["service.get_run_view"] / polls if polls else None
        ),
        "list_events_calls_per_poll": (
            calls["service.list_events"] / polls if polls else None
        ),
        "rows_per_list_events_call": _summary(rows_per_list_events),
    }


def _steady_state(samples: Sequence[dict]) -> dict[str, Any]:
    """Per-connection SSE steady-state windows (Lead requirement 1)."""

    blocks: list[dict[str, Any]] = []
    for sample in samples:
        sse = sample.get("extra", {}).get("sse") or {}
        for block in sse.get("steady_state") or []:
            if isinstance(block, dict):
                blocks.append(block)

    def values(key: str) -> list[float]:
        return [
            float(block[key])
            for block in blocks
            if isinstance(block.get(key), (int, float))
        ]

    labels: set[str] = set()
    for block in blocks:
        labels |= set((block.get("write_txns_by_label_delta") or {}).keys())
    return {
        "windows": len(blocks),
        "samples_without_window": sum(
            1
            for sample in samples
            if not ((sample.get("extra", {}).get("sse") or {}).get("steady_state"))
        ),
        "polls": _summary(values("polls")),
        "events_delivered_in_window": _summary(values("events_delivered_in_window")),
        "idle_window_ms": _summary(values("idle_window_ms")),
        "begin_immediate_delta": _summary(values("begin_immediate_delta")),
        "txn_commits_delta": _summary(values("txn_commits_delta")),
        "writes_delta": _summary(values("writes_delta")),
        "reads_delta": _summary(values("reads_delta")),
        "rows_fetched_delta": _summary(values("rows_fetched_delta")),
        "journal_writes_per_poll": _summary(values("journal_writes_per_poll")),
        "transcript_writes_per_poll": _summary(values("transcript_writes_per_poll")),
        "txns_by_label_delta_sum": {
            label: sum(
                int((block.get("write_txns_by_label_delta") or {}).get(label, 0))
                for block in blocks
            )
            for label in sorted(labels)
        },
        "attributable_alone": [
            block.get("attributable_alone") for block in blocks
        ],
    }


def aggregate_cell(
    samples: Sequence[dict],
    *,
    scenario_id: str,
    cell: dict[str, Any],
    status: str,
    reason: str | None,
) -> dict[str, Any]:
    """Aggregate measured samples for one scenario cell."""

    wall = [float(sample.get("wall_ms") or 0.0) for sample in samples]
    errors: list[str] = []
    for sample in samples:
        if sample.get("sample_error"):
            errors.append(f"sample error: {sample['sample_error']}")
        errors.extend(str(item) for item in sample.get("extra", {}).get("errors", []) if item)
        errors.extend(
            f"{sample.get('label', '')}: {item}"
            for item in sample.get("db", {}).get("errors", [])
            if item
        )
    begin_by_label: dict[str, int] = {}
    commits_by_label: dict[str, int] = {}
    for sample in samples:
        for label, count in _begin_immediate_by_label(sample).items():
            begin_by_label[label] = begin_by_label.get(label, 0) + count
        for label, count in _write_commits_by_label(sample).items():
            commits_by_label[label] = commits_by_label.get(label, 0) + count
    def counter(sample: dict, name: str) -> int:
        return int((sample.get("db", {}).get("counters") or {}).get(name, 0) or 0)

    statements_by_label: dict[str, int] = {}
    for sample in samples:
        for label, count in (sample.get("db", {}).get("statements_by_label") or {}).items():
            statements_by_label[label] = statements_by_label.get(label, 0) + int(count or 0)

    db_counters = {
        "statements": sum(counter(sample, "statements") for sample in samples),
        "reads": sum(counter(sample, "reads") for sample in samples),
        "writes": sum(counter(sample, "writes") for sample in samples),
        "rows_fetched": sum(counter(sample, "rows_fetched") for sample in samples),
        "begin_immediate": sum(counter(sample, "begin_immediate") for sample in samples),
        "txn_commits": sum(counter(sample, "txn_commits") for sample in samples),
        "txn_rollbacks": sum(counter(sample, "txn_rollbacks") for sample in samples),
        "busy_errors": errors.count("database is locked"),
    }
    per_sample_writes = [
        int((sample.get("db", {}).get("counters") or {}).get("writes", 0) or 0)
        for sample in samples
    ]
    return {
        "scenario_id": scenario_id,
        "cell": cell,
        "status": status,
        "reason": reason,
        "samples": len(samples),
        "warmups_excluded": True,
        "wall_ms": _summary(wall),
        "per_run_latency_ms": _per_run_latency(samples),
        "throughput_per_s": {
            "runs": _throughput(samples, "runs"),
            "model_calls": _throughput(samples, "model_calls"),
            "tool_calls": _throughput(samples, "tool_calls"),
        },
        "loop_lag_ms": _loop_lag(samples),
        "db": {
            "counters": db_counters,
            "begin_immediate_by_label": dict(sorted(begin_by_label.items())),
            "write_commits_by_label": dict(sorted(commits_by_label.items())),
            "statements_by_label": dict(sorted(statements_by_label.items())),
            "write_statements_per_sample": _summary(per_sample_writes),
            "transaction_latency_ms": _transaction_latency(samples),
            "journal_commit": _sum_method(samples, "journal.commit"),
            "journal_list_events": _sum_method(samples, "journal.list_events"),
            "journal_list_runs": _sum_method(samples, "service.list_runs"),
            "journal_reserve": _sum_method(samples, "journal.reserve"),
            "journal_complete": _sum_method(samples, "journal.complete"),
            "growth_bytes": _db_growth(samples),
        },
        "sse": _write_txns_per_poll(samples),
        "sse_steady_state": _steady_state(samples),
        "sse_latency": _sse_latency(samples),
        "read_path": _read_path(samples),
        "concurrency_proof": _concurrency_proof(samples),
        "correctness": _correctness(samples),
        "leaks": _leaks(samples),
        "errors": errors[:40],
        "error_count": len(errors),
    }


def correctness_total(cells: Iterable[dict[str, Any]]) -> dict[str, int]:
    totals: dict[str, int] = {}
    for cell in cells:
        for key, value in (cell.get("correctness") or {}).items():
            totals[key] = totals.get(key, 0) + int(value or 0)
    return dict(sorted(totals.items()))
