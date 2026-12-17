# Personal Learning Activation Report

Date: 2026-11-26

## Applicable baseline

- `ARCHITECTURE.md`
- `CONTRACTS.md`
- `docs/adr/ADR-0001.md`
- `docs/adr/ADR-0018-personal-memory-continuous-learning.md`
- `docs/contracts/personal-memory-learning-v2.md`
- `docs/migration/MIGRATION.md`
- `docs/superpowers/plans/2026-11-16-personal-agent-service.md`
- `docs/reports/G2-H.md`
- `frontend/AGENTS.md` and `.agents/skills/frontend-qa/SKILL.md` (checked for the Personal page changes)

The ADR and contract boundaries support the planned direction: the application composes
Personal Memory, Session owns authorized transcript reads, user consent is lane-specific,
and background execution uses the existing durable Task Query path. No contract or ADR
change was needed for the Online/background-lane correction below.

## Implemented in this work period

- Browser Agent composition now binds a `PersonalMemoryClient` backed by the Personal
  retrieval service and `SessionPersonalTranscriptClient`. Current Personal scope is
  rechecked against the identity store. Transcript reads fail closed when source version
  or owner authorization cannot be confirmed.
- Browser Agent registers a Personal proposal capability through the unified Harness tool
  executor. The application bridge derives trust from Runtime `ExecutionContext`, checks
  current write authorization and settings, binds evidence to the committed current user
  message, replaces model-supplied source/evidence references, and uses a stable operation
  key from the tool invocation. Explicit “remember” intent can authorize a user assertion
  when Online learning is disabled.
- The synchronous Personal source validator is bridged to the asynchronous Session owner
  client from the worker thread used by the Memory Service.
- The default HTTP composition now idempotently registers the app-owned built-in memory
  types at startup. A new Fake Model / real HTTP test completes an explicit memory proposal
  through pending approval, proves stale approval state receives `409`, approves against
  the latest state, resumes the Run, checks that committed user-message evidence replaced
  model-forged source/evidence refs, and reads the saved preference in a second session
  with Online learning disabled.
- Browser Agent now registers native, read-only `memory.search` and `memory.expand` through
  the unified Harness Tool Executor when the Personal reader is available. Both tools use
  the same `PersonalRetrievalService` policy as Personal MCP, derive their subject from the
  trusted `ExecutionContext`, require the separate Personal search/read scopes, and return
  bounded untrusted fragments with stable references. `expand` rechecks current memory,
  Forget, source-version, and owner authorization through Retrieval and Session.
- A Fake Model / authenticated HTTP test invokes search and then expands the saved memory;
  the next model request receives both tool results. A second authenticated user cannot
  receive the owner's injected memory or expand its reference. The first run exposed that
  Core's JSON Schema subset does not support `maxItems`; the tool schema now stays within
  the supported subset, with list length enforced in the adapter/service.
- Removed the extra `online_enabled` check from `AnalysisTaskPlanner`. Incremental and
  Dreaming background work is now controlled by its own persisted lane setting; disabling
  Online no longer revokes a separately enabled lane.
- The HTTP lifespan now runs a bounded owner scan over consented subjects and consumes the
  committed Session Outbox through `EvidenceIngestionService`. Enabling a learning lane
  checkpoints the current Outbox position in the settings PATCH flow, so old
  messages are not backfilled implicitly and subsequent committed events are not skipped.
- Historical lookback is now implemented for the consented session source. Enabling
  `historical_lookback_enabled` creates a `personal_history_backfill_cursors` row whose
  anchor is the current realtime Outbox position (never newer than the realtime cursor, so
  realtime replay cannot stall), and the lifespan passes `personal.learning.history` only
  while that setting is on. `EvidenceIngestionService.backfill` replays a bounded page of
  older authorized events into the same `personal_source_event_progress` rows, so realtime
  consumption and backfill de-duplicate by event id, and `commit_history_event_progress`
  advances the history cursor without ever touching `personal_source_event_cursors`.
  Disabling the setting stops further backfill; the temporary read-only conversation search
  keeps using its existing session authorization.
- Registered evidence remains discoverable after restart until an exact
  `EvidenceProgress` row settles it. Incremental task IDs derive from the owner and exact
  evidence version; the scanner submits at most one pending evidence item per owner pass,
  reuses the durable Task Query submission key, and reconciles terminal outcomes before
  advancing evidence progress. Parallel task creation accepts only the exact deterministic
  task already committed by another scanner.
- A real HTTP/Fake Model regression now enables Incremental, creates a conversation without
  page polling, observes the lifespan-created task, and waits for its terminal result. It
  exposed a mismatch between the default Task Run output budget and Browser ContextBuilder's
  reserved output tokens; the default Task Query budget now permits two conservative
  reserved-output calls so the proposal can be followed by a completion call when model
  usage is unknown.
- The Incremental `personal.analysis` Profile now submits a low-impact preference/fact/habit
  proposal when the frozen evidence directly supports it. A task-bound authority rechecks
  the current lane grant, exact source/evidence versions and Forget state, replaces forged
  references with server-owned refs and stable operation identity, and removes the
  interactive user-assertion scope. The existing Personal Service commits the result with
  `model_inference` provenance; the HTTP/Fake Model test reads the record in another Session.
- The proposal adapter now reconciles an uncertain tool result by querying the original
  Memory OperationReceipt and returns its safe projection only when that receipt exists.
  It does not replay an uncertain write. The adapter contract test covers receipt recovery.
- Added an authenticated HTTP composition test proving a second session for the same user
  receives a synthetic Personal memory, a different authenticated user does not, and a
  later session no longer receives the memory after the Forget API is used.
- Added a task contract test for Online disabled + Incremental enabled, while retaining the
  test that Incremental disabled blocks its event task.
- Added the built-in `temporary_note` memory type and authenticated, subject-scoped
  `/api/v2/personal/memories` list/create/update/delete routes for preferences and notes.
  User writes create stable app-owned SourceRef/Evidence records and commit through
  `PersonalMemoryService` with a Receipt. Explicit UI edits mark the submitted assertion as
  user-confirmed; model proposals continue through the existing proposal authorization path.
- Preference correction and note rescheduling use the displayed `expected_version`; the
  existing Forget flow now accepts that expected version and the repository rechecks the
  memory version inside its transaction before applying the Forget constraint.
- `PersonalMemoryClient.provide` now queries bounded preference, temporary-note and related
  long-term groups in that order. Preference reads do not require a keyword hit; notes carry
  their expiry in the untrusted Context fragment and are filtered by the Personal Reader at
  each request. The browser source authority recognizes only the app-owned, subject-bound
  user-management source kind.
- The Personal page now lists, creates and corrects preferences, and creates, reschedules,
  marks expired and confirms revocation of temporary notes. Both flows refresh from the API;
  a version conflict reloads the latest record before the user retries.
- Learned preferences with `model_inference` provenance now carry a visible “模型推断，待你确认”
  label. Refreshing analysis tasks also reloads the preference/note lists so completed
  background writes become visible without navigating away. The page still needs a direct
  memory-receipt detail link and browser acceptance.
- Added real HTTP/Fake Model coverage for same-user cross-Session priority injection, other
  user isolation, preference correction, note rescheduling, stale version rejection and
  immediate removal from later Context after Forget.

## Stage status

| Stage | Status | Remaining work |
| --- | --- | --- |
| 1. Cross-session read and Online learning | Complete | HTTP composition now verifies proposal, stale-version conflict, latest-version approval, Run resume, durable write, another-session readback, isolation, Online-off explicit authorization, and Forget behavior. |
| 2. Settings, consent, source, and background budget | Partial | PATCH CAS/idempotency, first informed time, lane-specific revocation, frozen settings/source/evidence scope, per-subject UTC daily quota reservations, paired migrations, and the production Task Query dispatch/Run-start path are now exercised by HTTP/Fake Model integration. PostgreSQL migration acceptance and broader quota/revocation concurrency cases remain; PostgreSQL DSN was unavailable. |
| 3. Incremental analysis | Partial | The lifespan coordinator consumes consented committed Outbox events, persists evidence/cursors, creates deterministic bounded AnalysisTasks, dispatches through durable Task Query, rechecks owner/lane/source/Forget authorization at Run start, and settles terminal task outcomes. The HTTP/Fake Model path now invokes the controlled proposal tool, commits a low-impact `preference` memory with server-frozen evidence and `model_inference` provenance, closes the task, and reads the result in another Session. This proves the supported low-impact write path; it does not yet cover every L0-L3 type or all recovery/revocation permutations. |
| 4. Dreaming, history, and external sources | Partial | Daily 03:00 UTC due-window Dreaming now creates one stable schedule task per subject/day, skips before due or without eligible evidence, filters evidence already held by queued/running tasks, shares successful EvidenceProgress and atomic daily dispatch quota with Incremental, and dispatches through a separately registered `personal.dreaming` Profile. Historical backfill now uses an independent persisted cursor (`personal_history_backfill_cursors`) anchored to the realtime Outbox position when `historical_lookback_enabled` is turned on (the anchor never exceeds the realtime cursor), a bounded `EvidenceIngestionService.backfill` that reuses per-event `personal_source_event_progress` for de-duplication, a source-agnostic `PersonalHistoryClient` port with a `TranscriptHistoryClient` for the session source, and the `personal.learning.history` scope in the background loop so disabling the setting stops further backfill. The Bangumi account-snapshot source is now wired through a source-agnostic `AccountSnapshotEvidenceClient`: it re-validates the subject's active `bangumi.account` binding and latest complete persisted snapshot, registers only item digests as `account_sync` sources/evidence under the `personal.source.bangumi.account.read` scope, invalidates derived evidence when the connection disappears or the snapshot version rotates, and the settings PATCH invalidates all derived evidence when `external_sources_enabled` is turned off. No real account or historical data was read. |
| 5. Page and long-term memory management | Partial | Page now manages preferences and temporary notes through subject-scoped memory routes, including correction, rescheduling, version conflicts and Forget refresh. API availability now reflects whether the composed background Runtime has an explicit server model; task receipt refresh/credentials, full L1 memory browser, and Playwright acceptance remain. |
| 6. Unified acceptance | Partial | Required backend gates were attempted. Focused checks passed as listed below; G2-H and Personal-P8 overall gates failed. Frontend Vitest, Playwright, PostgreSQL contracts, and complete Personal-learning acceptance were not run. |

## User-prioritized execution order

| # | Work item | Status |
| --- | --- | --- |
| 1 | Conversation proposal, approval/resume, durable write, and cross-session readback | Complete |
| 2 | Native cross-session `memory.search` / `memory.expand` and owner isolation | Complete |
| 3 | Preferred basic memories and temporary notes panel | Complete |
| 4 | Background controls, budget, task and long-term memory management | Partial |
| 5 | Incremental evidence consumer and Task Query coordinator | Partial; HTTP/Fake Model now commits a supported model-inferred preference and another Session reads it. Broader recovery, no-proposal and multi-evidence cases remain to verify. |
| 6 | Scheduled Dreaming | Partial; stable UTC due-window trigger, no-evidence skip, active-evidence exclusion, independent Profile and shared Task Query/quota path implemented. Broader concurrency, quota exhaustion and revoked-consent cases remain. |
| 7 | Historical/Bangumi sources and unified capability display | Partial; conversation-source historical backfill and Bangumi account-snapshot learning are implemented and verified (independent anchored cursor, bounded replay, de-duplication, disable stops backfill; active-binding/complete-snapshot revalidation, digest-only evidence, revocation and version-rotation invalidation). The unified capability display remains. |

## Verification record

All Python commands ran from `backend/` through the locked `uv` environment. The environment
reported `backend/.venv/Scripts/python.exe`.

| Command | Result |
| --- | --- |
| `uv sync --locked` | PASS, exit 0 (0 packages changed) |
| `Get-Location` and `uv run --locked python -c "import sys; print(sys.executable)"` | PASS; cwd is `backend/`, interpreter is `backend/.venv` |
| `uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-personal-read-final` | PASS, exit 0; 1 passed, 1 Starlette deprecation warning |
| `uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_can_write_explicit_personal_memory_with_online_off tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session -q -p no:cacheprovider --basetemp=<unique backend/.artifacts directory>` | PASS, exit 0; 2 passed, 1 Starlette deprecation warning. The first attempt using pytest's default `pytest-of-<USER>` directory failed during fixture setup with `PermissionError`; rerunning in an isolated `.artifacts` directory passed. |
| `uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_can_search_and_expand_cross_session_personal_memory -q --tb=short --basetemp=<unique backend/.artifacts directory>` | PASS, exit 0; 1 passed, 1 Starlette deprecation warning. Fake Model used both native tools; another authenticated user could not inject or expand the owner's memory. |
| `uv run --locked python -m pytest tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_can_write_explicit_personal_memory_with_online_off tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_can_search_and_expand_cross_session_personal_memory tests/backend/integration/test_http_agent_api.py::test_personal_memory_management_lists_updates_and_forgets_owner_records tests/backend/integration/test_http_agent_api.py::test_saved_preference_and_temporary_note_are_prioritized_across_sessions tests/backend/integration/test_personal_memory_tool.py tests/backend/integration/test_personal_memory_browser_bridge.py tests/backend/integration/test_memory_projection.py tests/backend/integration/test_memory_search_expand.py tests/backend/integration/test_personal_forget_http.py tests/backend/integration/test_memory_forget_restart.py -q --tb=short --basetemp <unique backend/.artifacts directory> -p no:cacheprovider` | PASS, exit 0; 40 passed, 1 Starlette deprecation warning in 21.03s. Covers write/read, owner isolation, priority ordering, expiry, source checks, CAS, Forget and restart behavior. |
| `pnpm --dir frontend exec vitest run src/features/Personal/PersonalSettingsPage.test.tsx` | PASS, exit 0; 10 passed. Covers page load, note creation and preference correction. |
| `pnpm --dir frontend typecheck` | PASS, exit 0. |
| `pnpm --dir frontend exec eslint src/features/Personal/PersonalSettingsPage.tsx src/features/Personal/PersonalSettingsPage.test.tsx src/services/v2/personal.ts` | PASS, exit 0. |
| `pnpm --dir frontend exec prettier --check src/features/Personal/PersonalSettingsPage.tsx src/features/Personal/PersonalSettingsPage.test.tsx src/services/v2/personal.ts` | PASS, exit 0 after formatting the two JSX/test files. |
| `uv sync --locked` from `backend/` and `uv run --locked python -c "import sys; print(sys.executable)"` | PASS, exit 0; 0 packages changed; interpreter is `backend/.venv/Scripts/python.exe`. |
| `uv run --locked python -m pytest --basetemp=.artifacts/dreaming-red-temp -p no:cacheprovider tests/backend/integration/test_personal_incremental_coordinator.py tests/backend/integration/test_personal_task_query_bridge.py tests/backend/integration/test_personal_memory_tool.py tests/backend/integration/test_browser_agent_tools.py -q` | PASS, exit 0; 11 passed, 1 existing Starlette deprecation warning. Covers due-window scheduling, repeat scan idempotency, pre-due/no-evidence skip, Incremental/Dreaming evidence de-duplication, Dreaming Profile mapping, proposal-tool authorization regression, and HTTP Fake Model task execution. |
| `uv run --locked python -m ruff check` on the eight changed Python files | PASS, exit 0. |
| `uv run --locked python -m mypy src/otakuneko_backend/personal_learning_runtime.py src/otakuneko_backend/browser_agent.py src/otakuneko_backend/http_api.py src/otakuneko_backend/personal_memory_tools.py src/otakuneko_personal/coordinator.py src/harness_adapters/personal_task_query.py` | PASS, exit 0; 6 source files checked. |
| `uv run --locked python -m ruff format --check` on the coordinator, adapter, proposal service and two changed test files | PASS, exit 0; 6 files already formatted. Full-file format check on the already-dirty `browser_agent.py` and `http_api.py` still reports unrelated pre-existing formatting sites; those lines were left untouched. |
| Initial pytest attempts using the default `pytest-of-<USER>` and system temp paths | FAIL before test setup, exit 1 (`WinError 5` creating/listing those roots). The successful run used the repo's `backend/.artifacts` temp mechanism and disabled pytest's cache provider. |
| `uv run --locked python -m ruff check src/harness_adapters/memory/personal_client.py src/otakuneko_backend/personal_memory_tools.py src/otakuneko_backend/personal_memory_management.py src/otakuneko_backend/http_api.py src/otakuneko_personal/types.py src/otakuneko_personal/contracts.py src/otakuneko_personal/forget.py src/otakuneko_personal/ports.py src/otakuneko_personal/service.py src/otakuneko_personal_infrastructure/repository.py tests/backend/integration/test_http_agent_api.py` | PASS, exit 0. |
| `uv run --locked python -m mypy src/harness_adapters/memory/personal_client.py src/otakuneko_backend/personal_memory_tools.py src/otakuneko_backend/personal_memory_management.py src/otakuneko_backend/http_api.py src/otakuneko_personal/types.py src/otakuneko_personal/contracts.py src/otakuneko_personal/forget.py src/otakuneko_personal/ports.py src/otakuneko_personal/service.py src/otakuneko_personal_infrastructure/repository.py` | PASS, exit 0; 10 files checked. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_task_outcome.py::test_online_off_does_not_revoke_separately_authorized_incremental_lane tests/backend/integration/test_personal_task_outcome.py::test_incremental_off_with_dreaming_on_only_ingests_authorized_range -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-online-lane-green` | PASS, exit 0; 2 passed |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_memory_tool.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-personal-tool-existing` | PASS, exit 0; 1 passed (existing unified tool/approval contract) |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_memory_browser_bridge.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-personal-browser-bridge-final` | PASS, exit 0; explicit user statement is bound to server-owned source/evidence, Online-off inferred proposal is denied |
| Final combined focused run (`test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session`, both lane tests, `test_personal_memory_tool.py`, and `test_personal_memory_browser_bridge.py`) | PASS, exit 0; 5 passed, 1 Starlette deprecation warning |
| `uv run --locked python -m mypy --strict --follow-imports=silent tests/backend/integration/test_personal_memory_browser_bridge.py` | PASS, exit 0 |
| `uv run --locked python -m ruff check tests/backend/integration/test_personal_memory_browser_bridge.py` and `uv run --locked python -m ruff format --check tests/backend/integration/test_personal_memory_browser_bridge.py` | PASS, exit 0 |
| `git diff --check` | FAIL, exit 1 because the already-dirty worktree contains trailing blank lines in several unrelated files; it also reports the pre-existing `test_http_agent_api.py` diff at EOF. No unrelated files were changed to clean this up. |
| `uv run --locked python -m ruff check src/otakuneko_backend/browser_agent.py src/otakuneko_backend/http_api.py src/otakuneko_backend/personal_memory_tools.py src/otakuneko_personal/tool.py src/otakuneko_personal/tasks.py tests/backend/integration/test_http_agent_api.py tests/backend/integration/test_personal_task_outcome.py` | PASS, exit 0 |
| `uv run --locked python -m mypy src/otakuneko_backend/browser_agent.py src/otakuneko_backend/personal_memory_tools.py src/otakuneko_personal/tool.py src/otakuneko_personal/tasks.py` | PASS, exit 0; 4 production source files checked |
| `uv run --locked python -m pytest tests/backend/contracts/test_learning_settings.py tests/backend/integration/test_personal_task_outcome.py tests/backend/acceptance/test_personal_standalone.py -q --basetemp .artifacts/personal-stage4-final` | PASS, exit 0; 26 passed, 2 skipped because no isolated PostgreSQL DSN was configured; 2 existing Starlette/pytest-cache warnings. |
| `uv sync --locked` and `uv run --locked python -c "import sys; print(sys.executable)"` | PASS, exit 0; current directory was `backend/`, interpreter was `backend/.venv`. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_task_query_bridge.py tests/backend/integration/test_personal_task_outcome.py -q -p no:cacheprovider --basetemp .artifacts/personal-task-query-recovery-final` | PASS, exit 0; 14 passed. Added regression coverage after finding that retrying an AnalysisTask recalculated its Task Query deadline, changing the request digest under the same stable key. The deadline now derives from persisted task creation time, and the submitter queries the existing stable key before admission. |
| `uv run --locked python -m mypy src/harness_adapters/personal_task_query.py` | PASS, exit 0. |
| `uv run --locked python -m ruff check src/harness_adapters/personal_task_query.py tests/backend/integration/test_personal_task_query_bridge.py` and `uv run --locked python -m ruff format --check ...` | PASS after sorting imports; no code changes outside the Personal Task Query adapter/test. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_task_query_bridge.py tests/backend/integration/test_personal_task_outcome.py -q -p no:cacheprovider --basetemp .artifacts/personal-task-start-gate` | PASS, exit 0; 14 passed after adding the coordinator's actual-Run authorization recheck and forgotten-span filter. This verifies existing paths but does not yet prove the Host invokes that gate. |
| `uv run --locked python -m ruff check src/otakuneko_personal/coordinator.py src/otakuneko_personal_infrastructure/task_repository.py src/harness_adapters/personal_task_query.py tests/backend/integration/test_personal_task_query_bridge.py` | PASS, exit 0. |
| `uv run --locked python -m pytest tests/backend/integration/test_browser_agent_tools.py tests/backend/integration/test_personal_task_outcome.py -q -p no:cacheprovider --basetemp .artifacts/personal-browser-tools-fixed` | PASS, exit 0; 17 passed after updating the stale Browser Agent tool-list expectation to include the three registered Personal capabilities; one existing Starlette deprecation warning. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_task_query_bridge.py tests/backend/integration/test_personal_task_outcome.py tests/backend/integration/test_browser_agent_tools.py -q -p no:cacheprovider --basetemp .artifacts/personal-evidence-task-input` | PASS, exit 0; 18 passed. Added a TaskInputReader that resolves only the exact frozen task evidence, rechecks owner, evidence/source versions and Forget state, then reads the current user transcript through the authorized Session client. |
| `uv run --locked python -m ruff check src/harness_adapters/personal_task_query.py` and `uv run --locked python -m mypy src/harness_adapters/personal_task_query.py` | PASS, exit 0. |
| `uv run --locked python -m mypy src/otakuneko_backend/browser_agent.py src/otakuneko_personal/coordinator.py src/otakuneko_personal_infrastructure/task_repository.py` | PASS, exit 0 after adding optional Task Query Dispatcher/InputReader ports to Browser Agent composition. The app lifespan still does not pass a production task context factory or evidence input reader, so this is a composition seam, not active background execution. |
| `uv run --locked python scripts/check_backend.py --work-package Personal-P8` | FAIL, exit 1. Personal-P8 focused contracts: 118 passed, 6 skipped; Ruff, mypy, and wheel build passed. Ruff format failed on existing `composition.py`, `test_dependencies.py`, and `test_memory_search_expand.py` lines. PostgreSQL cases were skipped because `OTAKUNEKO_TEST_POSTGRES_DSN` is unset. Earlier P2/P3/P4/P7 slices also report pre-existing format failures. |
| `uv run --locked python scripts/check.py --batch G2-H` | FAIL, exit 1. Harness mypy passed; Ruff and format checks failed on existing Harness files. Tests: 1,354 passed, 4 skipped, 5 failed in existing model tool argument/schema validation cases (`test_model_remaining_p0.py`, `test_model_tools_p0.py`, `test_batch09_streaming.py`). |
| `uv sync --locked` plus `uv run --locked python -c "import sys; print(sys.executable)"` | PASS, exit 0; cwd was `backend/`, interpreter was `backend/.venv`. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_task_query_bridge.py tests/backend/integration/test_personal_task_outcome.py tests/backend/integration/test_browser_agent_tools.py tests/backend/integration/test_http_agent_api.py::test_authenticated_agent_run_reads_personal_memory_from_another_session -q -p no:cacheprovider --basetemp .artifacts/personal-task-runtime-bridge` | PASS, exit 0; 19 passed, one Starlette deprecation warning. Covers existing task submission/recheck/outcome contracts, Browser Agent composition, runtime availability with a server-injected Fake Model, and cross-session memory read. It does not yet exercise a production-composed Task Query through terminal outcome reconciliation. |
| `uv run --locked python -m pytest tests/backend/integration/test_browser_agent_tools.py::test_browser_agent_runs_conversation_search_tool_end_to_end tests/backend/acceptance/test_personal_standalone.py -q -p no:cacheprovider --basetemp .artifacts/personal-task-context` | PASS, exit 0; 6 passed, 1 skipped because no isolated PostgreSQL DSN was configured; one Starlette warning. The no-server-model settings response reports `server_model_not_configured`; injected server Fake Model reports background runtime available. |
| `uv run --locked python -m ruff check src/otakuneko_backend/browser_agent.py src/otakuneko_backend/http_api.py tests/backend/integration/test_browser_agent_tools.py tests/backend/acceptance/test_personal_standalone.py` | PASS, exit 0. |
| `uv run --locked python -m mypy src/otakuneko_backend/browser_agent.py src/otakuneko_backend/http_api.py` | PASS, exit 0; 2 files checked. |
| `uv sync --locked`; `Get-Location`; `uv run --locked python -c "import sys; print(sys.executable)"` | PASS, exit 0; cwd was `backend/`, interpreter was `backend/.venv`. |
| `uv run --locked python -m pytest tests/backend/integration/test_browser_agent_tools.py::test_settings_patch_starts_incremental_task_without_page_polling tests/backend/integration/test_personal_incremental_coordinator.py tests/backend/integration/test_evidence_ingestion.py tests/backend/integration/test_personal_task_query_bridge.py tests/backend/integration/test_personal_task_outcome.py -q --basetemp=.artifacts/personal-incremental-contracts -o cache_dir=.artifacts/pytest-cache-contracts` | PASS, exit 0; 28 passed, one Starlette deprecation warning. Covers settings PATCH, lifespan Outbox consumption, restart-safe evidence discovery, deterministic task admission, Task Query submission and terminal outcome reconciliation. |
| `uv run --locked python -m ruff check src/otakuneko_backend/http_api.py src/otakuneko_backend/personal_learning_runtime.py src/harness_adapters/personal_task_query.py src/otakuneko_personal_infrastructure/task_repository.py tests/backend/integration/test_browser_agent_tools.py tests/backend/integration/test_personal_incremental_coordinator.py tests/backend/integration/test_evidence_ingestion.py` | PASS, exit 0. |
| `uv run --locked python -m mypy src/otakuneko_backend/http_api.py src/otakuneko_backend/personal_learning_runtime.py src/harness_adapters/personal_task_query.py src/otakuneko_personal_infrastructure/source_clients.py src/otakuneko_personal_infrastructure/task_repository.py` | PASS, exit 0; 5 source files checked. |
| `uv run --locked python -m mypy src` | FAIL, exit 1; 24 errors in 9 files across infrastructure, business jobs, archive, collection sync, and service typing. The changed Incremental modules pass the targeted mypy command above; the full-source gate remains unresolved. |
| `uv sync --locked` followed by `uv run --locked python -c "import sys; print(sys.executable)"` | PASS, exit 0; cwd `backend/`, interpreter `backend/.venv`. |
| `uv run --locked python -m pytest tests/backend/integration/test_browser_agent_tools.py::test_incremental_task_commits_memory_and_next_session_reads_it -q -p no:cacheprovider --basetemp=.artifacts/personal-learning-focused-20261126c` | PASS, exit 0; 1 passed. The real app lifespan creates the task, Fake Model calls `personal.memory.propose`, task receipt closes, and the next Session context contains the committed preference. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_task_query_bridge.py tests/backend/integration/test_personal_task_outcome.py tests/backend/integration/test_personal_memory_browser_bridge.py tests/backend/integration/test_evidence_ingestion.py -q -p no:cacheprovider --basetemp=.artifacts/personal-learning-bridge-tests-20261126` | PASS, exit 0; 27 passed. |
| Combined Personal learning regression: `test_browser_agent_tools.py`, Task Query/Outcome, proposal bridge, evidence ingestion, cross-session read/search/expand, explicit write with Online off, and memory management HTTP cases | PASS, exit 0; 36 passed, 1 existing Starlette deprecation warning. |
| `uv run --locked python -m ruff check` on the six modified Python source/test files | PASS, exit 0. |
| `uv run --locked python -m mypy src/otakuneko_backend/personal_memory_tools.py src/harness_adapters/personal_task_query.py src/harness_adapters/personal_memory.py src/otakuneko_personal/tool.py` | PASS, exit 0; 4 files checked. |
| `uv run --locked python -m ruff format --check` on the six modified Python files | PASS, exit 0; 6 files already formatted. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_memory_tool.py::test_harness_memory_proposal_requires_approval_then_reaches_service tests/backend/integration/test_browser_agent_tools.py::test_incremental_task_commits_memory_and_next_session_reads_it -q -p no:cacheprovider --basetemp=.artifacts/personal-memory-reconcile-final-20261126` | PASS, exit 0; 2 passed. Covers committed OperationReceipt reconciliation and Incremental model-inference write/readback across Sessions. |
| Final rerun of those two integration tests, with six-file Ruff, four-file mypy, and six-file Ruff format checks | PASS, exit 0; 2 passed, one existing Starlette deprecation warning; all static checks passed. |
| `pnpm.cmd --dir <workspace>/frontend exec vitest run src/features/Personal/PersonalSettingsPage.test.tsx` | PASS, exit 0; 10 passed. Covers model-inference label and task refresh behavior along with existing page settings/memory flows. |
| `pnpm.cmd --dir <workspace>/frontend typecheck` | PASS, exit 0. |
| `pnpm.cmd --dir <workspace>/frontend exec eslint src/features/Personal/PersonalSettingsPage.tsx src/features/Personal/PersonalSettingsPage.test.tsx` | PASS, exit 0. |
| `pnpm.cmd --dir <workspace>/frontend exec prettier --check src/features/Personal/PersonalSettingsPage.tsx src/features/Personal/PersonalSettingsPage.test.tsx` | PASS, exit 0 after formatting `PersonalSettingsPage.tsx`. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_history_backfill.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-history` | PASS, exit 0; 4 passed. Covers pre-consent evidence backfill without moving the realtime Outbox cursor, anchor-bounded replay, refusal without the history scope, cursor bound checks, and idempotent replay through `commit_history_event_progress`. |
| `uv run --locked python -m pytest tests/backend/integration/test_personal_incremental_coordinator.py tests/backend/integration/test_personal_history_backfill.py tests/backend/contracts/test_learning_settings.py tests/backend/security/test_learning_grants.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-history-related` | PASS, exit 0; 18 passed, 1 skipped (`OTAKUNEKO_TEST_POSTGRES_DSN is not configured`). |
| `uv run --locked python -m pytest tests/backend/acceptance/test_personal_standalone.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-personal-acceptance2` | PASS, exit 0; 5 passed, 1 skipped (PostgreSQL DSN). |
| `uv run --locked python -m ruff check src/otakuneko_personal src/otakuneko_personal_infrastructure src/otakuneko_backend/personal_learning_runtime.py src/otakuneko_backend/http_api.py tests/backend/integration/test_personal_history_backfill.py` | PASS, exit 0; `All checks passed!`. |
| `uv run --locked python -m mypy src/otakuneko_personal src/otakuneko_personal_infrastructure src/otakuneko_backend/personal_learning_runtime.py src/otakuneko_backend/http_api.py` | PASS, exit 0; 30 source files checked. |
| Enabling `historical_lookback_enabled` through PATCH in a standalone acceptance app | NOT COVERED AT HTTP LEVEL. The cursor-initialization branch requires a composed Browser Agent transcript, which the standalone app does not build (`background_runtime` reports `server_model_not_configured`); the integration test initializes the same anchored cursor shape directly. Production serve composition provides the transcript. |
| Initial pytest attempts with the default `pytest-of-<USER>` temp root | FAIL before test setup, exit 1 (`PermissionError: [WinError 5]`). The `diagnose-windows-sandbox-acl` audit reported the path `UNREADABLE` and made no changes; all later runs used `-p no:cacheprovider --basetemp=.artifacts/pytest-*`. |
| `uv run --locked python -m pytest tests/backend/integration/test_account_snapshot_evidence.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-snapshot` | PASS, exit 0; 7 passed. Covers active-snapshot evidence registration and an Incremental task frozen with `requires_external_source=True` plus the provider scope, idempotent replay without new evidence, refusal without the external scope, revocation invalidating derived evidence, snapshot version rotation invalidating stale evidence, and bounded item limits. |
| `uv run --locked python -m pytest` over `test_account_snapshot_evidence.py`, `test_personal_incremental_coordinator.py`, `test_personal_history_backfill.py`, `test_evidence_ingestion.py`, `test_personal_task_outcome.py`, `test_learning_settings.py`, `test_learning_grants.py` | PASS, exit 0; 50 passed, 1 skipped (`OTAKUNEKO_TEST_POSTGRES_DSN is not configured`). |
| `uv run --locked python -m pytest tests/backend/acceptance/test_personal_standalone.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-personal-acceptance` | PASS, exit 0; 5 passed, 1 skipped (PostgreSQL DSN). |
| `uv run --locked python -m ruff check` on `account_snapshot_evidence.py`, `ingestion.py`, `ports.py`, `repository.py`, `task_repository.py`, `account_sync_repository.py`, `personal_learning_runtime.py`, `composition.py`, `http_api.py`, `test_account_snapshot_evidence.py` | PASS, exit 0; `All checks passed!`. |
| `uv run --locked python -m mypy` on the same nine source modules | PASS, exit 0; 9 source files checked after changing `invalidate_account_snapshot_evidence` to return `int(invalidated.rowcount)`. |
| `uv run --locked python -m pytest "tests/backend/integration/test_browser_agent_tools.py::test_settings_patch_starts_incremental_task_without_page_polling" -q -p no:cacheprovider --basetemp=.artifacts/pytest-composition-check` | PASS, exit 0; 1 passed. The real composed app still builds the new `AccountSnapshotEvidenceClient` adapter and the settings-PATCH path works. |
| `uv run --locked python -m ruff format --check src/otakuneko_personal/account_snapshot_evidence.py tests/backend/integration/test_account_snapshot_evidence.py` | PASS after formatting the two new files; `test_account_snapshot_evidence.py` then re-ran 7 passed. |

The new approval test intentionally submits the pending state's earlier version after the
model stream commits; the API correctly returns `409`. It then fetches the latest Run state,
approves that version, and resumes successfully. An earlier fixture used a non-UUID memory
identifier and correctly failed repository validation; the final test uses a valid synthetic
UUID. The default app composition's missing built-in type registration was also fixed and is
covered by an assertion immediately after authenticated setup.

## Risks and next work

- Personal write failures still follow Harness's conservative unknown-outcome behavior;
  the proposal adapter now queries the stable Memory OperationReceipt before treating an
  uncertain write as complete. Run success alone does not substitute for that receipt.
- Incremental now persists supported low-impact model inferences and another Session can
  read them. The profile does not yet cover all L0-L3 classes, and the Personal task page
  does not yet expose the individual Memory OperationReceipt as a user-facing memory-change
  record. Server-side model configuration is required for background dispatch; browser BYOK
  credentials remain scoped to user-started Runs.
- No PostgreSQL DSN was configured, so paired migration behavior is unverified.
- No real Bangumi account, production database, paid model, or real historical data was used.
- Historical backfill only consumes the session transcript source registered today. The
  `PersonalHistoryClient` port and the source-agnostic cursor schema keep other sources
  addable; Bangumi account snapshots use their own source/evidence path rather than this
  cursor. The history anchor is frozen at the first authorization;
  disabling the setting removes the background history scope and stops further backfill,
  while already recorded evidence remains under the normal retention/Forget rules.
- The Bangumi account-snapshot source consumes only digest-level items from the project's
  existing persisted `remote_snapshots` boundary; it never calls the provider, reads
  credentials, or copies item content into Personal evidence. It requires an active binding
  plus a complete stored snapshot, so a missing/partial/revoked connection records no new
  evidence and invalidates previously derived evidence. Revoking `external_sources_enabled`
  invalidates all `account_sync` evidence immediately rather than deleting it; deletion still
  follows the normal Forget/retention path. Only a synthetic in-memory reader was used.
- The new external source reuses the existing `personal_sources`/`personal_evidence`/
  `personal_evidence_progress` tables, so this increment added no migration. PostgreSQL
  behavior for these paths remains unverified without a DSN.
- The HTTP PATCH branch that initializes the history cursor only runs with a composed Browser
  Agent transcript, so it is not exercised by the standalone acceptance app. Environment
  limitation: the default pytest temp roots are ACL-unreadable (`WinError 5`), so every Python
  test command must pass `-p no:cacheprovider --basetemp=.artifacts/pytest-*`.

Next in the user-confirmed order is the unified capability display, then the remaining
Incremental/Dreaming retry, parallel scan, quota-exhaustion and revoked-consent coverage.
Playwright acceptance, PostgreSQL DSN, and the unified full gate were not available for this
increment.
