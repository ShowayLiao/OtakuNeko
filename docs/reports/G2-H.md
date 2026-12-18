# G2-H — Personal service through the unified runtime

**Status: G2-H acceptance PASS (targeted cases); batch gate FAIL, blocked only by unrelated in-flight Core `engine.py` work — see Verdict.**

## Scope

G2-H proves the acceptance criterion from
`docs/superpowers/plans/2026-11-16-personal-agent-service.md` (Personal-P8) and
`docs/migration/MIGRATION.md` line 24: *the Personal service works through the unified
Harness runtime*, i.e. an Analysis Task Query is dispatched by the Host, the task Run
executes the real Personal memory-proposal tool bundle through the ordinary
approval/idempotency machinery, and the Personal outcome bridge reconciles the Run
result into `RunOutcome` / `EvidenceProgress` and task status transitions.

G2-H depends on G2-S (standalone business entrypoints) and Core-P6b (task-query
adapters and memory/context ports). G2-S is **PASS** (see `docs/reports/Personal-P8.md`).
G2-H was deferred in the Core-P6b report until G2-S passed; this report executes the
deferred acceptance against the current in-flight Core-P6b implementation, which is
still uncommitted.

## Files

- Added `backend/tests/harness/acceptance/test_personal_runtime_e2e.py` — end-to-end
  G2-H acceptance (SQLite, offline, scripted fake model; no MCP transport, no network).
- Appended `"G2-H"` entry to `backend/scripts/batches.json` (append-only; existing
  entries untouched).
- Added this report `docs/reports/G2-H.md`.

No production source was modified by G2-H; the only shared files edited while working
on this gate are the test file, `scripts/batches.json`, and this report.

## What the acceptance test covers

The test uses the real components on both sides of the boundary:

- Personal side: real `SqliteDatabase` + migrations, `PersonalRepository` /
  `PersonalLearningRepository` / `MemoryRepository`, `PersonalMemoryService`,
  `PersonalMemoryProposalToolService`, `AnalysisTaskCoordinator`,
  `PersonalTaskQuerySubmitter`, `PersonalTaskOutcomeBridge`, `PersonalRetrievalService`,
  `PersonalForgetService`, `PersonalMemoryClient`.
- Harness side: ordinary offline `build_host(...)` composition, `SessionService`
  task-run approval (`approve_task_run`), the real task dispatch loop, real journal
  (SQLite), `personal.analysis` Profile + trusted task context factory, real
  `personal.memory.propose` tool bundle, scripted fake model (`ScriptedModel`).

| # | Test | Requirement covered |
|---|------|---------------------|
| 1 | `test_personal_memory_proposal_runs_through_task_run_approval` | Task Query dispatch through `host.task_query_admission`; Run pauses for approval on the write proposal; `SessionService.approve_task_run` approves with the trusted task actor; resumed Run executes the real proposal via the Personal tool service; `OperationReceipt` committed; Run reaches `SUCCEEDED`; `PersonalTaskOutcomeBridge.reconcile` writes `RunOutcome`/`EvidenceProgress`; task becomes `succeeded`; idempotent dispatch (second `dispatch` reuses the same linked query) |
| 2 | `test_duplicate_dispatch_is_idempotent_and_restart_does_not_duplicate_outcome` | Restart on the same SQLite database: a new Host sees the closed query, reconcile returns the same outcome, no duplicate progress rows and no new outcome record |
| 3 | `test_closed_query_without_run_result_stays_unknown_and_fails_closed` | Unknown-outcome path: CLOSED query without a loadable `RunResult` ingests `"unknown"` and leaves the task non-terminal (`waiting_run`) with no evidence progress; repeated unknown reconcile is idempotent; a later terminal result cannot silently overwrite the recorded unknown outcome (`IdempotencyConflict`, fail-closed) |
| 4 | `test_forgotten_source_fails_closed_for_retrieval_and_proposals` | Forget/source invalidation visibility end to end: retrieval fragments disappear, `PersonalMemoryClient` context provider returns no fragments, the memory is only visible with `include_forgotten=True`, and a new proposal over the revoked source is rejected (fail-closed) |
| 5 | `test_host_without_personal_service_keeps_fake_noop_defaults` | Core without Personal service still builds and runs with Fake/No-op defaults: `ScopedFakeMemory`, no context provider, no task-query admission/dispatcher |

The task context passed to the Run is built by `personal_context_from_execution`, so
the trusted identity is derived by the server from the `ExecutionContext`; the model
and the tool arguments never grant identity.

## Commands and results

Working directory `backend/`; `UV_CACHE_DIR=backend/.artifacts/uv-cache`; proxy
variables cleared; `uv run --locked`.

1. Targeted acceptance tests:

    ```powershell
    uv run --locked python -m pytest tests/harness/acceptance/test_personal_runtime_e2e.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-g2h
    ```

    Result: **5 passed, 1 warning in 1.63s, exit 0** (warning is the pre-existing
    unknown-config warning, not a failure).

2. Lint/format of the new test:

    ```powershell
    uv run --locked python -m ruff format --check tests/harness/acceptance/test_personal_runtime_e2e.py
    uv run --locked python -m ruff check tests/harness/acceptance/test_personal_runtime_e2e.py
    ```

    Result: format check PASS; `All checks passed!` (exit 0).

3. Batch gate (entry registered in `backend/scripts/batches.json`):

    ```powershell
    uv run --locked python scripts/check.py --batch G2-H
    ```

    Result: **exit 1, overall FAIL**; log `.artifacts/g2h-gate.log`. The gate ran
    `pytest tests/harness` (1056 tests): **52 failed, 1004 passed, 4 skipped** plus
    `ruff format --check` and `mypy` failures. **None of the failures is on a G2-H /
    Personal path**, and the five new acceptance cases all ran and passed in that same
    run (verified from `.artifacts/junit/G2-H.xml`: 5 cases, `failure=False`).

    Failure causes are an unrelated in-flight Core change:
    `backend/src/harness_core/runtime/engine.py` is modified in the working tree by
    a concurrent stream and calls `EventProjector.model_failed(limit=..., frames=...,
    content_bytes=...)` at `engine.py:7804` while `model_failed` does not accept those
    keywords. That produces the 3 mypy errors, the single `ruff format --check`
    failure (`engine.py:5427`) and 52 runtime failures spread over Core runtime,
    model-fault, batch02, batch05, batch12-MCP and related suites. G2-H did not fix
    that defect (explicitly out of scope) and did not modify `engine.py`.

    Failing files by count: `test_model_faults_p1.py` (8), `test_batch02_vertical_slice.py`
    (7), `test_batch12_mcp_read.py` (4), `test_batch05_restart.py` (4),
    `test_core_v2_stream_adapter.py` (3), `test_batch04_review_fixes.py` (3),
    `test_core_v2_early_dispatch.py` (3), `test_batch05_checkpoint.py` (3),
    `test_model_host_p1.py` (3), `test_core_v2_continuation.py` (2),
    `test_core_v2_tool_scheduler_runtime.py` (2), `test_core_v2_continuation.py` (2),
    and one each in `test_batch12_mcp.py`, `test_batch03_commands.py`,
    `test_batch06_approval.py`, `test_core_v2_reasoning_flow.py`,
    `test_core_v2_budget_restart.py`, `test_batch10_fault_matrix.py`,
    `test_core_v2_autocompact.py`, `test_core_v2_continuation_restart.py`.

## Verdict

- **G2-H acceptance (capability): PASS.** The five end-to-end cases pass together and
  cover dispatch, approval, idempotency, restart, unknown, forget fail-closed and the
  Core-without-Personal default path.
- **G2-H batch gate: FAIL (not green), blocked by unrelated in-flight Core work.**
  Required files and `ruff check` pass; the gate is red only because of the known
  `EventProjector.model_failed` keyword mismatch in the concurrently edited
  `src/harness_core/runtime/engine.py` (plus the dependent Core/model/MCP suites), which
  is outside G2-H scope. G2-H should be re-run by the Lead after that unrelated change
  settles and after Core-P6b re-validation; the G2-H-specific evidence is green.
- **G2-S: PASS** (see `docs/reports/Personal-P8.md`). G2-H was explicitly deferred in
  the Core-P6b report until G2-S passed; this report executes that deferred acceptance.


## Known limitations / residual risks

- The task-run approval race is a Core implementation detail: a streamed approval
  request becomes durable while the Loop is still finishing the model call. The test
  waits for `host.sessions._tasks[run_id]` to settle before approving, mirroring
  `tests/harness/integration/test_task_run_approval.py`. This is test-side
  synchronization; it does not change runtime semantics.
- The unknown-outcome path is fail-closed by design: `RunOutcomeService.ingest` records
  an `"unknown"` outcome for the run and refuses a later terminal outcome for the same
  run id with `IdempotencyConflict` rather than overwriting. The test asserts this
  behavior; it does not exercise a "late result heals the unknown" flow because the
  current contract does not define one.
- The Core-P6b boundary code is still uncommitted and in flight; this acceptance ran
  against the working tree. Core-P6b re-validation remains a dependency for the final
  gate decision.
- `backend/src/harness_core/runtime/engine.py:7804` (`EventProjector.model_failed`
  kwargs mismatch) is a known unrelated failure-path defect in a concurrent stream; it
  is not exercised by this test and was not fixed here. If the batch gate picks up that
  unrelated failure, it is reported as such.

## Follow-up (2026-11-22 late): projector mismatch fixed; remaining gate blockers are unrelated in-flight work

- The previously reported `EventProjector.model_failed` keyword mismatch is fixed by the Lead: `backend/src/harness_core/events/projector.py` now accepts optional `limit`, `frames`, `content_bytes` and includes them in payload only when present, matching `backend/src/harness_core/runtime/engine.py:7804`. Targeted `ruff format`, `ruff check`, `mypy --strict` on both files PASS.
- Re-ran `uv run --locked python scripts/check.py --batch G2-H`: `ruff check` PASS, `mypy` PASS (144 files), but the gate is still red for unrelated reasons in concurrently edited files:
  - `ruff format --check`: `src/harness_core/contracts/execution.py:587`, `src/harness_core/runtime/engine.py:7390` (whitespace only; concurrent in-flight edits).
  - `pytest tests/harness`: 1051 passed, 5 failed, 4 skipped, 1 deselected. The failures are all outside the G2-H path: `tests/harness/integration/test_batch12_mcp_read.py` (4: `server_directory_changed` vs expected `server_schema_changed` from in-flight MCP directory work), `tests/harness/integration/test_core_v2_stream_adapter.py::test_chat_completions_bounds_total_model_stream_buffer` and `tests/harness/integration/test_batch09_streaming.py::test_text_stream_drops_provider_reasoning_and_preserves_completion` (in-flight model streaming changes).
- G2-H acceptance itself remains green: `pytest tests/harness/acceptance/test_personal_runtime_e2e.py -q` → **5 passed in 1.46s** after the fix.
