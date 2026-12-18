# Core-P6b — Real Personal adapters and G2-H boundary wiring

- Status: implementation complete; registered Core-P6b gate PASS (see
  Verification).
- Plan: `docs/superpowers/plans/2026-11-16-unified-runtime-core.md` (Core-P6, second
  half: real Personal integration after the offline Core-P6a delivery).
- Scope: Core-side adapters only. Personal domain packages do not import
  `harness_core`; the direction is enforced by the architecture import gate.

## New and changed files

- `backend/src/harness_adapters/personal_task_query.py` (new)
  - `PersonalTaskQuerySubmitter`: maps a Personal `TrustedPersonalContext` +
    `AnalysisTaskDispatch` onto the trusted Core `TaskQueryAuthority` /
    `TaskQueryRequest` envelope and submits through `TaskQueryAdmission`.
    Conflict -> `IdempotencyConflict`; queue full -> `TaskSubmissionUnknown`
    (Personal keeps the AnalysisTask queued and retries with the stable key).
    Personal budget snapshots are mapped to `RunBudget` field-by-field; business
    keys such as `max_evidence_items_per_run` are never forwarded.
  - `PersonalTaskOutcomeBridge`: reads the Core Task Query receipt (`CLOSED`
    requires a `RunResult`; `RUN_BOUND` without a result stays `unknown`;
    `REJECTED`/`CANCELLED` become terminal failures) and hands a
    `RunOutcome` to `RunOutcomeService.ingest`. Business receipt and analyzed
    evidence interpretation stays with the caller through injectable resolvers.
- `backend/src/harness_adapters/memory/personal_client.py` (existing, now
  exercised): `PersonalMemoryClient` maps Personal retrieval into untrusted
  `MemoryRecord`/`ContextFragment` values.
- `backend/src/harness_host/composition.py`: `build_host` accepts and forwards
  `context_provider` to `AgentRuntime`; when absent the Host keeps the Fake/No-op
  defaults (`ScopedFakeMemory`, no provider).
- `backend/tests/harness/architecture/import_scan.py` and
  `test_core_dependencies.py`: forbid `otakuneko_personal` /
  `otakuneko_personal_infrastructure` imports from `harness_core`.
- `backend/tests/harness/integration/test_personal_boundary.py` (new).
- `backend/scripts/batches.json`: registered `Core-P6b`.
- `docs/reports/Core-P6b.md` (this report).

## Behaviour covered by the boundary tests

1. Real Personal SQLite repository + `AnalysisTaskPlanner` -> adapter submitter
   -> Core `TaskQueryAdmission` -> same `AgentRuntime` Task Run -> `CLOSED`
   receipt (`run-result:<run_id>`), then outcome bridge -> Personal
   `RunOutcome` -> `succeeded` with `personal_evidence_progress` rows; a
   replayed reconcile is idempotent.
2. Revoked authorization: `task_context_factory` returns `None`, the dispatcher
   rejects the Query without reserving a Run, and the Personal task ends
   `failed` with no `run_id`/`result_ref`.
3. `PersonalMemoryClient.query` and `.provide` map real retrieval to untrusted
   memory records/fragments (source `memory`, trust `UNTRUSTED_DATA`); a
   non-memory allowed source set returns no fragments.
4. A Host built without a Personal service keeps the Fake/No-op defaults and no
   Task Query admission/dispatcher.
5. Personal budget snapshots map only the Core `RunBudget` fields.

## Verification

Commands (from `backend/`, `UV_CACHE_DIR=backend/.artifacts/uv-cache`, proxy
variables cleared):

- `uv run --locked python -m pytest tests/harness/integration/test_personal_boundary.py tests/harness/architecture/test_core_dependencies.py tests/harness/integration/test_task_dispatch_loop.py tests/harness/acceptance/test_unified_runtime.py -q`
  → 12 passed.
- `uv run --locked python .artifacts/run_gate_clean.py` (same registered gate
  command, launched with proxy variables stripped from the child environment)
  → `overall: PASS`: required files PASS; ruff check / format PASS (300 files);
  mypy PASS (144 source files); pytest 1046 passed, 4 skipped (2 Batch01 schema
  skips, 2 live-model skips); required tests executed; wheel build; harness
  wheel excludes business packages; isolated venv; wheel install; out-of-repo
  import all PASS.

Environment note: the interactive host process carries duplicate case-variant
proxy variables (`HTTPS_PROXY`/`https_proxy` etc.) whose `NO_PROXY` value
contains the invalid httpx pattern `[::1]`. Those cannot be removed in place via
PowerShell/.NET (duplicate keys), so a direct `check.py` run fails 11
pre-existing `acceptance/test_model_faults_p1.py` / `test_model_host_p1.py`
httpx-client tests before reaching this package's tests. The gate was therefore
run through `.artifacts/run_gate_clean.py`, which builds a child environment
without any `*proxy*` key; the gate itself is unchanged.

## Known limits

- Personal-P8 G2-S is still not passed, so the formal G2-H acceptance remains
  deferred; this package proves the Core-side boundary in isolation only.
- Task Run approval through `AgentRuntime.submit_approval` currently lacks the
  Task Query record argument (`validate_approval_actor` needs it); waiting,
  rejection and outcome handling are covered, task-run approval is a known gap
  for a follow-up command-path change.
- Restart recovery of an in-flight Personal task (queued submission or
  `RUN_BOUND` Run) relies on Core-P6a's recovery path and the existing
  supervision lease; it is not re-exercised in this package.
- Forgetting/revocation during a running task is represented by the
  adapter-level fail-closed path (context factory returning `None`); the
  Personal read side relies on the Personal-P4 read-time filters.
- The Personal MCP read server already exposes retrieval; Core consumes the
  same `PersonalRetrievalService` through the adapter, no MCP transport is used
  for the Provider path.
- PostgreSQL is not exercised by this package.
