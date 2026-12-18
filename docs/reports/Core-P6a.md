# Core-P6a — Host Task Query Dispatch Composition (Offline)

**Status:** implementation complete; registered Core-P6a gate result is recorded below.

## Scope and baselines

This report covers only the first half of Core-P6 from [the unified Runtime plan](../superpowers/plans/2026-11-16-unified-runtime-core.md): offline Host composition of Task Query production, dispatch, and execution. Real Personal adapter wiring, `harness_adapters/personal/` integration, and the G2-H boundary remain Core-P6b and were explicitly out of scope.

Applicable repository baselines read for this package:

- [`ARCHITECTURE.md`](../../ARCHITECTURE.md)
- [`CONTRACTS.md`](../../CONTRACTS.md)
- [`ADR-0001`](../adr/ADR-0001.md)
- [`ADR-0017`](../adr/ADR-0017-personal-memory-learning-and-subagent.md)
- [`ADR-0019`](../adr/ADR-0019-unified-runtime-task-query-and-context.md)
- [`MIGRATION.md`](../migration/MIGRATION.md)
- [Core-P5 report](Core-P5.md) — latest recorded package state and gate-blocker class.

No live model, network write, production database, or Personal data was used. All checks below are offline fakes and temporary SQLite files.

## Implementation

- `SessionService.start_reserved_task_run(run_id)` is the public host entry for one dispatched reservation. It honors the execution gate, requires a durable Run with `run_kind == "task"`, and delegates to the existing `_recover_task_run` binding validation (RUN_BOUND Query, exact `TaskRunStart`, trusted context factory). The method returns `None` because the started Run executes as a background session task.
- `_recover_task_run` gained an explicit `start_fresh: bool = False` switch so the two callers keep their contracts:
  - `recover_run` passes the default `False` and therefore keeps the pre-existing `AgentRuntime.resume_task(...)` semantics for every status, including a `QUEUED` reservation (the existing recovery-entry-point test records exactly this call);
  - `start_reserved_task_run` passes `True`; a fresh dispatch reservation (`QUEUED`, checkpoint `strategy_id="task-reservation"`, version `1.0`) starts through `AgentRuntime.run_task(...)`, while any other non-terminal status still resumes.
  - Rationale: `resume()` validates the persisted loop-checkpoint authority, and a dispatch reservation checkpoint cannot satisfy it — the first red test failed with `RecoveryError: Loop strategy version changed since the checkpoint`. `run_task` is the Runtime's documented entry for a durable reserved `QUEUED` Task Run and revalidates the same RUN_BOUND Query/start/context before writing `RUN_STARTED`.
- New `harness_host/task_dispatch.py`: `TaskDispatchCoordinator(dispatcher, sessions, poll_interval_s=0.05)` with `dispatch_once()`, `start()`, `stop()`. The background loop wakes on an `asyncio.Event` with a poll timeout, isolates per-reservation failures with `logger.exception`, and lets `CancelledError`/`BaseException` propagate.
- `harness_host/composition.py`: when a `task_context_factory` is supplied, `build_host` constructs `TaskQueryAdmission`, `TaskQueryDispatcher`, and `TaskDispatchCoordinator`; the queue is `task_queries or journal` because the Journal already implements `TaskQueryQueuePort`, and that queue is passed to `SessionService`. `HostComposition` exposes `task_query_admission`, `task_dispatcher`, `task_dispatch`, and `dispatch_once()`. `startup()` starts the dispatch loop after the supervisor; `aclose()` stops it before supervisor shutdown. Without a context factory the Host is byte-for-byte behaviorally unchanged (all three collaborators are `None`).

## Verification record

All Python verification below was run from `backend/` with the locked `backend/.venv` environment and the proxy variables cleared. The interpreter check printed `backend/.venv/Scripts/python.exe`.

Environment note: the agent shell injects duplicate-case `HTTP_PROXY`/`HTTPS_PROXY`/`NO_PROXY` variables (`NO_PROXY` contains `[::1]`, which the installed httpx version parses as an invalid port). Emptying them with `$env:NAME=''` does not remove the case-duplicated entries, so the commands below first remove both case variants with `[Environment]::SetEnvironmentVariable($name, $null)`. The 11 local-httpx tests otherwise fail inside the verification shell only (`httpx.InvalidURL: Invalid port: ':1]'`), unrelated to repository code; with the variables removed the full suite is green.

| Command | Exit | Result |
|---|---:|---|
| `uv run --locked python -c "import sys; print(sys.executable)"` | 0 | PASS — `backend/.venv/Scripts/python.exe`. |
| Focused implementation tests: `uv run --locked python -m pytest tests/harness/integration/test_task_dispatch_loop.py tests/harness/acceptance/test_unified_runtime.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-p6a-tmp` | 0 | PASS — 4 passed. |
| Existing-recovery regression: `uv run --locked python -m pytest tests/harness/integration/test_recovery_entry_points.py tests/harness/integration/test_task_dispatch_loop.py tests/harness/acceptance/test_unified_runtime.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-targeted` | 0 | PASS — 11 passed (no change to `recover_run` semantics). |
| `uv run --locked python -m ruff check src/harness_host src/harness_application/sessions/service.py tests/harness/integration/test_task_dispatch_loop.py tests/harness/acceptance/test_unified_runtime.py` | 0 | PASS — all checks passed. |
| `uv run --locked python -m ruff format --check <same paths>` | 0 | PASS — 17 files already formatted. |
| `uv run --locked python -m mypy --strict --follow-imports=silent src/harness_host src/harness_application/sessions/service.py` | 0 | PASS — no issues in 15 source files. |
| `uv run --locked python scripts/check.py --batch Core-P6a` | 0 | PASS — required files, ruff check, ruff format, mypy, pytest, required tests executed, wheel build, wheel exclusion, isolated venv, wheel install, and outside-repo import all PASS. Pytest: 1045 collected, 1041 passed, 4 skipped (pre-existing environment-gated skips), 0 failures. |

### New tests

- `tests/harness/integration/test_task_dispatch_loop.py`
  - `test_queued_task_query_is_dispatched_started_and_closed` — submit via `host.task_query_admission`, `host.startup()`, `host.dispatch_once() == 1`, poll until the Query reaches `CLOSED`; asserts `run_kind == "task"`, `SUCCEEDED`, durable `RunResult`, `result_ref == "run-result:<run_id>"`, and exactly one `RUN_RESERVED` event.
  - `test_dispatch_once_without_candidates_returns_zero` — empty queue returns 0.
- `tests/harness/acceptance/test_unified_runtime.py`
  - `test_task_query_runs_on_the_same_runtime_without_a_session` — offline fake-producer → dispatcher → `SessionService` → fake model → Journal `CLOSED` path on one `AgentRuntime`; asserts no Session exists, no second Run is dispatched, and a replayed `submission_key` returns the identical scoped receipt.
  - `test_restart_recovery_reuses_recover_bound_and_the_same_run` — reserve a Run in Host A without starting it, close A, then with new Host B / dispatcher / `SessionService` instances assert the Supervisor leaves the `QUEUED` Run to dispatch, `dispatch_once()` returns 0, `recover_bound` returns the original reservation, `start_reserved_task_run` completes it, and no second Run is created.

## Changed files

- `backend/scripts/batches.json`
- `backend/src/harness_application/sessions/service.py`
- `backend/src/harness_host/composition.py`
- `backend/src/harness_host/task_dispatch.py` (new)
- `backend/tests/harness/acceptance/test_unified_runtime.py` (new)
- `backend/tests/harness/integration/test_task_dispatch_loop.py` (new)
- `docs/reports/Core-P6a.md` (this report)

## Risks and follow-up

- Core-P6b still owns real Personal adapter wiring and the G2-H boundary; this package only composes offline fakes.
- Restart of a RUN_BOUND `QUEUED` reservation is manual in this package. `RunSupervisor` deliberately leaves `QUEUED` Runs to `task_dispatch`, and `TaskDispatchCoordinator` only starts reservations returned by `dispatch_available()`; it does not poll `list_run_bound()`/`recover_bound` on startup. The acceptance test drives that recovery explicitly with new Host/dispatcher/`SessionService` instances. Automatic startup recovery is deferred.
- `required_tests` in `scripts/batches.json` are file paths, not `path::test_name` node ids: `scripts/check.py` validates every `required_tests` entry as an existing file and matches JUnit cases by module name, so node-id suffixes would fail the registered gate.
- A single failed `start_reserved_task_run` is logged and skipped for that dispatch pass; the Query remains `RUN_BOUND` and is not automatically retried or rolled back in this package.
- The dispatch loop polls every 0.05 s by default and has no dedicated metrics/trace projection; Task Run execution itself is traced by the existing Runtime events.

**Next package:** Core-P6b; not started.
