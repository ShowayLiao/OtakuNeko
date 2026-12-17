# Personal-P5 — Learning Settings, Analysis Tasks, and Run Outcomes

Status: **implementation complete; registered Personal-P5 gate result recorded below**

## Scope

Implements the third checkpoint of the Personal Agent Service plan:

- durable, versioned learning settings for the five learning switches;
- deterministic analysis-task planning over an exact frozen evidence range;
- one stable Task Query submission per analysis task through a submitter port
  (no Core import; the real Core adapter remains Core-P6b work);
- RunOutcome consumption that advances EvidenceProgress only after a terminal
  outcome with domain receipts and an exact analyzed-evidence range;
- contract/security tests and HTTP endpoints used by the Settings/Tasks UI.

The implementation deliberately keeps the Personal domain package independent of
`harness_core`. The Task Query submitter is a Protocol; tests use a fake. Real
integration with the Core dispatcher is deferred to Core-P6b after G2-S.

## Files

New:

- `backend/src/otakuneko_personal/learning_contracts.py`
- `backend/src/otakuneko_personal/settings.py`
- `backend/src/otakuneko_personal/tasks.py`
- `backend/src/otakuneko_personal/coordinator.py`
- `backend/src/otakuneko_personal/outcomes.py`
- `backend/src/otakuneko_personal_infrastructure/task_repository.py`
- `backend/tests/backend/personal_p5_support.py`
- `backend/tests/backend/contracts/test_learning_settings.py`
- `backend/tests/backend/integration/test_personal_task_outcome.py`
- `backend/tests/backend/security/test_learning_grants.py`

Changed:

- `backend/src/otakuneko_backend/composition.py` (learning repository/services in
  `BackendServices` and `build_services`)
- `backend/src/otakuneko_backend/http_api.py` (GET/PATCH learning settings,
  analysis task list/detail routes and Personal domain error mapping)

The migrations already existed and are reused without changes:
`backend/migrations/sqlite/0011_personal_learning_tasks.sql` and
`backend/migrations/postgresql/0010_personal_learning_tasks.sql`.

## Semantics

- Defaults: Online learning on, Incremental off, Dreaming on only for a new user
  initialised with informed consent, historical lookback off, external sources off.
  Legacy users never get Dreaming enabled retroactively; enabling it requires an
  explicit informed update.
- Settings updates require `expected_version` and an idempotency key. Replaying the
  same request returns the stored result; reusing the key with a different payload
  raises an idempotency conflict.
- `AnalysisTaskPlanner` freezes the exact source/evidence versions and refuses
  changed or missing versions. Non-user triggers are gated by the Online switch;
  dreaming/incremental lanes and historical lookback follow their own switches.
  Delegated contexts cannot request scopes beyond their grant.
- `AnalysisTaskCoordinator` dispatches one Task Query per analysis task using a
  stable key and request hash. An unknown submission is recorded and retried with
  the original key; a replay with different content conflicts.
- `RunOutcomeService` is idempotent per Run. Waiting/unknown outcomes keep the task
  waiting. A terminal success without receipts or analyzed evidence does not
  advance progress. Partial success advances only the analyzed evidence and returns
  the task to the queue. Analyzed evidence outside the frozen range is rejected.
  Progress rows are unique per task/evidence.

## HTTP contract (used by the frontend mock)

- `GET /api/v2/personal/learning-settings`
- `PATCH /api/v2/personal/learning-settings` with
  `{"expected_version": int, "changes": {switch: bool}, "informed": bool}` and
  `Idempotency-Key`
- `GET /api/v2/personal/analysis-tasks?limit=&cursor=&status=`
- `GET /api/v2/personal/analysis-tasks/{task_id}`

Errors map to the existing service codes: `revision_mismatch` (with
`current_revision`), `request_key_reused`, `conflict`, `permission_denied`,
`invalid_arguments`, `not_found`.

## Verification

Commands are run from `backend/` with `uv run --locked`, `UV_CACHE_DIR` under
`backend/.artifacts/uv-cache`, and proxy variables unset.

| Command | Result |
| --- | --- |
| `python -m pytest tests/backend/contracts/test_learning_settings.py tests/backend/integration/test_personal_task_outcome.py tests/backend/security/test_learning_grants.py` | PASS — 16 passed, 1 skipped (`OTAKUNEKO_TEST_POSTGRES_DSN` not configured). Includes the review regression tests for atomic settings+receipt persistence and outcome replay after the crash window. |
| `python -m mypy --strict --follow-imports=silent src/otakuneko_personal src/otakuneko_personal_infrastructure/task_repository.py src/otakuneko_backend/personal_context.py src/otakuneko_backend/mcp` | PASS |
| `python scripts/check_backend.py --work-package Personal-P5` | PASS on the pre-review tree — P2 31 passed/1 skipped, P3 19/1, P4 85/3, P5 99/4; PostgreSQL cases NOT RUN (no DSN). The post-review re-run was blocked by an unrelated untracked concurrent file (`src/otakuneko_personal/business_evidence.py`) failing the whole-package P4 strict mypy step; the P5 files themselves pass Ruff/format/mypy and all targeted tests. |
| Personal PostgreSQL contracts (`--extra postgresql`, Docker `otakuneko-db`) | PASS — 4/4: `test_personal_task_postgresql_contract`, `test_personal_p3_postgresql_contract`, `test_retrieval_postgresql_read_path_contract`, `test_personal_postgresql_repository_contract`. The last one needed a stale hard-coded migration-version assertion replaced with a "migration 0008 is present, latest >= 8" check. |

PostgreSQL contract tests were executed against the local Docker PostgreSQL via
`OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://otaku:password@127.0.0.1:5432/otakuneko`
(see the review follow-up below). Without a DSN the gate still reports them as
skipped.

## Review follow-up (2026-11-22)

- `LearningSettingsService.update` and the repository now persist the versioned
  settings row and its idempotency receipt in one transaction
  (`PersonalLearningRepository.apply_settings_update`), so a crash can no longer
  leave an applied version without the receipt that makes a retry idempotent.
- `RunOutcomeService.ingest` now reapplies the task transition when a retry finds
  the durable outcome row from an earlier attempt that crashed before the task
  update, instead of returning a stale waiting/queued task.
- Regression tests were added for both windows.

## Known limitations / follow-ups

- The real Task Query submitter adapter (Core dispatcher over HTTP/MCP) is not
  wired here; Personal-P5 uses a submitter port and tests use a fake. This is
  Core-P6b/G2-H work and is intentionally blocked on the Core side.
- The HTTP routes are exercised only through service-level tests in this report;
  browser acceptance of the Personal Settings/Tasks pages remains part of the
  Personal UI/verification follow-up.
- Auto-learning for real users must stay disabled until P6 (forget) and P7 (user
  control) gates are complete.
