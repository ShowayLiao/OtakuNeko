"""Static workload definition for the multi-run concurrency benchmark.

Everything that influences measurement is frozen here: the workload version string,
the concurrency matrix, warmup/measurement counts, seeds and the deterministic fake
provider/tool behaviour.  B0 must be reproducible from this file alone.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

#: Bumped whenever the measured workload behaviour changes; recorded in every artifact.
WORKLOAD_VERSION = "multi-run-concurrency-v1"

#: Harness implementation version (independent from backend/benchmark/BENCHMARK_VERSION).
HARNESS_VERSION = "concurrency-benchmark-1.0.0"

#: Default version tag; B0 is immutable once written.
DEFAULT_VERSION_TAG = "B0"

#: Deterministic RNG seed used by the workload (fake jitter only; no network).
DEFAULT_SEED = 20_261_028

#: Every measured cell runs WARMUPS warmup iterations then MEASURED_REPEATS measured ones.
WARMUP_ITERATIONS = 2
MEASURED_REPEATS = 5

#: Concurrency ladder used by scenarios that exercise the real multi-run path.
CONCURRENCY_LADDER: tuple[int, ...] = (1, 2, 4, 8, 16)

#: Production SSE poll interval (``agent_http_api._event_stream`` ``asyncio.sleep(0.25)``).
SSE_POLL_INTERVAL_S = 0.25
#: Keep-alive polls sampled in the explicit SSE steady-state window (Lead requirement).
STEADY_STATE_POLLS = 8

#: Fixed fake-provider shape.  Scripted turns never sleep in wall-clock time; only
#: asyncio.Event/Barrier gates hold runs open, so overlap is proven by synchronisation.
FAKE_MODEL_ID = "scripted-keyed"
FAKE_PROVIDER_ID = "fake-keyed"
FINAL_USAGE_INPUT_TOKENS = 10
FINAL_USAGE_OUTPUT_TOKENS = 5

#: Fixed mock-tool payload sizes (bytes of the deterministic search result payload).
FAKE_TOOL_PAYLOAD_BYTES = 128

#: Fixed per-run default budget for most scenarios.
DEFAULT_BUDGET: dict[str, int | None] = {
    "max_model_calls": 4,
    "max_tool_calls": 4,
    "max_steps": 8,
    "max_input_tokens": 4096,
    "max_output_tokens": 1024,
}

#: Production limits relevant to interpretation, recorded in environment.json.
PRODUCTION_LIMITS: dict[str, Any] = {
    "tool_scheduler_max_active_tools": 4,
    "tool_scheduler_scope": "workspace:<owner_ref>",
    "uvicorn_workers": 1,
    "global_active_run_cap": None,
    "sse_poll_interval_s": SSE_POLL_INTERVAL_S,
    "sse_steady_state_polls": STEADY_STATE_POLLS,
    "progress_events_per_run": 32,
    "progress_runs": 64,
}


@dataclass(frozen=True)
class CellSpec:
    """One (variant, concurrency) measurement cell."""

    variant: str
    concurrency: int
    value: dict[str, Any] = field(default_factory=dict)
    repeats: int | None = None


@dataclass(frozen=True)
class ScenarioSpec:
    scenario_id: str
    title: str
    cells: tuple[CellSpec, ...]
    status_hint: str = "AUTO"
    reason: str = ""


def _ladder(variant: str = "default") -> tuple[CellSpec, ...]:
    return tuple(CellSpec(variant=variant, concurrency=c) for c in CONCURRENCY_LADDER)


SCENARIOS: tuple[ScenarioSpec, ...] = (
    ScenarioSpec("B01", "Single-run Q&A", (CellSpec("single", 1),)),
    ScenarioSpec("B02", "Multi-session concurrent model calls", _ladder()),
    ScenarioSpec("B03", "Multi-run sustained model calls (2 calls/run)", _ladder()),
    ScenarioSpec("B04", "Multi-run slow mock tools", _ladder()),
    ScenarioSpec(
        "B05",
        "One run waiting approval while others progress",
        tuple(CellSpec("half-waiting-approval", c) for c in (2, 4, 8, 16)),
    ),
    ScenarioSpec("B06", "Multi-run concurrent journal writes", _ladder()),
    ScenarioSpec(
        "B07",
        "Multiple SSE connections continuously subscribed",
        tuple(CellSpec("sse", c) for c in CONCURRENCY_LADDER),
    ),
    ScenarioSpec(
        "B08",
        "SSE subscribe on long-history session",
        tuple(
            CellSpec(f"history={h},connections={c}", c, {"history_runs": h, "connections": c})
            for h, c in ((0, 1), (10, 1), (50, 1), (100, 1), (10, 2), (10, 4))
        ),
    ),
    ScenarioSpec(
        "B09",
        "Long run with committed events (journal commit/list cost)",
        tuple(
            CellSpec(f"events={t}", 1, {"target_events": t})
            for t in (100, 500, 1000, 2000)
        ),
        status_hint=None,
        reason=None,
    ),
    ScenarioSpec("B10", "Cancel/fail/retry isolation", _ladder()),
    ScenarioSpec(
        "B11",
        "Concurrent context compaction",
        tuple(CellSpec("half-compaction", c) for c in (2, 4, 8, 16)),
    ),
    ScenarioSpec(
        "B12",
        "Many runs created/destroyed (leak check)",
        tuple(CellSpec(f"runs={max(8, c * 4)}", c) for c in (2, 4, 8, 16)),
    ),
    ScenarioSpec(
        "B13",
        "Interactive run + background task",
        (),
        status_hint="NOT RUN",
        reason=(
            "No task-run fixture: the harness test tree has no TaskRunStart/completion "
            "counters or task-context factory wired for offline execution."
        ),
    ),
    ScenarioSpec(
        "B14",
        "Different model targets/credentials",
        tuple(CellSpec("two-fake-targets", c) for c in (2, 4, 8, 16)),
        status_hint="PARTIAL",
        reason=(
            "Two distinct fake model targets are routed per run and their provider ids are "
            "checked for cross-wiring.  Host credential/model-target resolution "
            "(harness_host.model_injection) needs the HTTP credential channel and is not exercised."
        ),
    ),
    ScenarioSpec(
        "B15",
        "Concurrent MCP calls",
        (),
        status_hint="NOT RUN",
        reason=(
            "No fake MCP JSON-RPC transport fixture exists in the offline test tree "
            "(audit T13 also NOT VERIFIED); adding one would be production-adjacent new work."
        ),
    ),
    ScenarioSpec(
        "B16",
        "Parent/child budget + cancel",
        (),
        status_hint="NOT RUN",
        reason=(
            "Child runs need a profile with child_delegation policy and CHILD_RUN invocation "
            "assembly; no such fixture exists and audit T16 is NOT VERIFIED."
        ),
    ),
    ScenarioSpec(
        "B17",
        "Frontend multi-session switching",
        (),
        status_hint="UNSUPPORTED",
        reason=(
            "Frontend behaviour (single ChatPage message/watch state) cannot be measured "
            "in this Python harness; browser/vitest execution is not available here "
            "(audit recorded vite spawn EPERM)."
        ),
    ),
    ScenarioSpec("B18", "Disconnect/reconnect/reload recovery", _ladder()),
)

SCENARIO_BY_ID: dict[str, ScenarioSpec] = {spec.scenario_id: spec for spec in SCENARIOS}


def scenario_ids() -> tuple[str, ...]:
    return tuple(spec.scenario_id for spec in SCENARIOS)


# Recorded in manifest.json/report.md when the journal dispatches SQL to a
# dedicated store-executor thread (P2). Kept identical across B2 runs so B2 is
# comparable to B1.
INSTRUMENTATION_NOTES: tuple[str, ...] = (
    "Per-method statement/row counters for journal/transcript WRITE methods are "
    "APPROXIMATE: they are recorded around the async wrapper while the SQL runs on "
    "the dedicated store thread. Per-transaction durations, BEGIN IMMEDIATE / COMMIT / "
    "rollback counts, transaction counts, event-loop lag, SSE delivery latency and "
    "correctness counters remain exact.",
    "Hybrid read design (P2b): journal read-only methods run inline on the event loop "
    "against a second WAL reader connection, so its statements are labelled "
    "journal-read and are NOT enqueued to the journal-store thread; journal writes are "
    "labelled journal. Read-path attribution therefore distinguishes journal-read "
    "from journal.",
    "Transcript writes run on the dedicated transcript-store thread; title_jobs shares "
    "that connection, so both surfaces count under the single transcript label.",
    "get_admission / owner_for_run remain internal-only journal methods; no public "
    "API surface used by this benchmark changed.",
    "Two daemon threads exist per system: journal-store and transcript-store; no new "
    "process, no new database, schema version unchanged.",
)

# Version-tag-specific disclosures rendered in manifest.json/report.md.
VERSION_NOTES: dict[str, tuple[str, ...]] = {
    "B4": (
        "P4 capacity limits are NOT exercised: the benchmark harness never sets the new "
        "HostConfig keys (max_active_root_runs, max_active_interactive_runs, "
        "max_active_background_runs, max_in_flight_model_calls, max_in_flight_tool_calls); "
        "all default to None (unlimited). B4 is a P4 no-regression measurement and should be "
        "statistically indistinguishable from B3b.",
        "Tool concurrency therefore still uses tool_scheduler_max_active_tools (default 4), "
        "and no RunCapacityExceeded/429 path is reachable from the harness.",
    ),
    "B2b": (
        "B2 is documented as environment-contaminated: it was measured while the host "
        "was under external disk/IO contention (~2x slower transaction durations even on "
        "untouched transcript transactions). B2 remains on disk for audit; B2b is the "
        "corrected executor-hop measurement.",
        "B2b measures the P2b hybrid design: journal reads inline on the event loop "
        "(journal-read), journal writes on journal-store, transcript writes on "
        "transcript-store.",
        "Expected shape: loop lag stays near the B2 level while throughput recovers "
        "toward B1 minus the store-hop write cost.",
    ),
}

# --------------------------------------------------------------------------- reduced plans
# Lead time-boxed runs: a plan maps scenario id -> set of (concurrency, value-marker)
# pairs.  The marker is the B08 history_runs / B09 target_events value; every other
# scenario uses None.  Cells not selected are reported as NOT RUN ("time-boxed by Lead")
# and scenarios with no selected cell are skipped with the same reason.
REDUCED_PLANS: dict[str, dict[str, set[tuple[int, int | None]]]] = {
    "b4": {
        "B01": {(1, None)},
        "B02": {(c, None) for c in (1, 4, 16)},
        "B03": {(c, None) for c in (1, 4, 16)},
        "B06": {(c, None) for c in (1, 4, 16)},
        "B07": {(1, None), (16, None)},
        "B08": {(1, 0), (1, 100)},
        "B09": {(1, 100), (1, 500)},
    },
    "b5": {
        "B07": {(1, None), (4, None), (16, None)},
        "B08": {(1, 0), (1, 10), (1, 50), (1, 100)},
    },
}


def cell_marker(cell: CellSpec) -> int | None:
    """Return the plan marker for a cell (history_runs / target_events), else None."""

    value = cell.value or {}
    for key in ("history_runs", "target_events"):
        marker = value.get(key)
        if marker is not None:
            return int(marker)
    return None


def cell_selected(plan: str, scenario_id: str, cell: CellSpec) -> bool:
    """Return whether ``cell`` belongs to the reduced plan for ``scenario_id``."""

    allowed = REDUCED_PLANS[plan].get(scenario_id)
    if not allowed:
        return False
    return (cell.concurrency, cell_marker(cell)) in allowed

VERSION_NOTES["B5"] = (
    "P5 changes no backend code; B5 is a multi-SSE regression check (B07 c1/c4/c16 plus "
    "B08 history 0/10/50/100 at c=1) against B4, run with the Lead time-boxed reduced "
    "profile (warmup=2, measured=3).",
)

VERSION_NOTES["B6"] = (
    "P6 final acceptance: full matrix identical to B3b (all runnable scenarios and cells), "
    "full profile (2 warmup + 5 measured), seed 20261028, no reduced plan. P4/P5 capacity "
    "limits remain unexercised (all HostConfig caps default None), so B6 is compared against "
    "B3b for P4/P5/P6 regressions and against B0 for the cumulative program delta.",
)
