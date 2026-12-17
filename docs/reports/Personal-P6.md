# Personal-P6 — Forget Constraints, Read-Time Filtering, and Forgotten-Context Trimming

Status: **complete; canonical Personal-P6 gate PASS (exit 0)**

## Scope

Implements the sixth checkpoint of the Personal Agent Service plan:

- first-write ForgetConstraint with stable targets (memory / evidence / source +
  optional span / trusted information-type range) and bounded clarification for
  ambiguous free-text topics;
- one-transaction commit of the constraint, target state and forget receipt, with
  safe same-operation-key replay;
- immediate read-path filtering after the constraint commit: repository reads,
  search store, retrieval search/expand, L0 projection rebuild, evidence
  ingestion and task creation/cancellation;
- model-visible projection trimming for forgotten ranges: Core transcript stores
  treat `source.invalidated` outbox records as a revocation ledger so session
  projection, summaries/indexes and frozen in-flight history refs can no longer
  reintroduce a forgotten range;
- restart durability (SQLite and the PostgreSQL contract both executed; the
  canonical gate's PostgreSQL section is NOT RUN because no DSN is exported there)
  and conservative receipt semantics that never claim global erasure.

The Personal domain package still does not import `harness_core`; Personal-P6
only adds a `forget` service and keeps every consumer behind its existing ports.

## Files

New:

- `backend/src/otakuneko_personal/forget.py`
- `backend/tests/backend/personal_forget_support.py`
- `backend/tests/backend/contracts/test_memory_forget.py`
- `backend/tests/backend/integration/test_memory_forget_restart.py`
- `backend/tests/harness/security/test_forgotten_context.py`
- `docs/reports/Personal-P6.md`

Changed:

- `backend/src/otakuneko_personal_infrastructure/repository.py` — read-path forget
  index now derives hidden evidence ids for forgotten source identities and hidden
  memory ids for forgotten evidence; exact-evidence constraints only hide a row
  once the constraint has been applied (invalidated in the same transaction), so
  the P2 audit-only `add_forget_constraint` path keeps its previous behavior.
- `backend/src/harness_application/sessions/transcript.py` and
  `backend/src/harness_application/sessions/sqlite_transcript.py` — both transcript
  stores filter entries whose `(entry_id, source_version)` was invalidated from
  `snapshot`, `search_messages`, `get_owned_entry` and `find_owned_entry`.
- `backend/tests/backend/personal_retrieval_support.py` — `FakeReader` implements
  the new `is_forgotten_source_span` member of `MemoryProjectionReader` so the
  prior P4 support strict-mypy step stays green.
- `backend/scripts/check_backend.py` — appended `PERSONAL_P6_*` constants,
  `_personal_p6_gate`, the `Personal-P6` argparse choice and dispatch. The P5 and
  P7 blocks are untouched.

The remaining Personal-P6 work was carried in the working tree from the
interrupted previous attempt and was inspected, corrected and covered by the
tests below: `contracts.py`, `ports.py`, `errors.py`, `retrieval.py`,
`ingestion.py`, `memory_repository.py`, `search.py`, `mcp/personal_memory.py` and
`personal_context.py`. No migration is added; the existing schema is reused.

## Semantics

- Forget request resolution: memory and evidence targets use their stable version;
  a source target resolves to `owner_service:source_kind:source_id` and, when a
  span is supplied, to a span-scoped constraint; a type target requires an explicit
  type version. Unknown targets raise `PersonalNotFound`, a context without
  `personal.memory.forget` raises `PersonalAccessDenied`, and unresolvable free
  text raises `ForgetClarificationRequired` with bounded candidates instead of
  persisting a guess.
- Coordination: `apply_forget` inserts the constraint, revokes the targeted
  memories (status `revoked` plus a version snapshot), invalidates matching
  evidence (`valid_status = invalidated`), cancels queued / waiting-authorization
  analysis tasks and records the receipt intent in one database transaction.
  Replaying the same operation key returns the stored receipt with
  `replayed = true`; reusing the key with different content raises
  `ForgetConflict`.
- Immediate read filtering: repository `get_*` / `list_*` / `search_*` reads hide
  forgotten memories, sources, evidence and memory versions; retrieval search and
  expand return no excerpt (`verification = revoked`) for forgotten spans; the L0
  projection rebuild excludes forgotten rows; evidence ingestion checks
  `is_forgotten_source` before any protected source read and records
  `source_invalidated` without re-learning; task creation and task dispatch are
  blocked or cancelled for forgotten evidence ranges.
- Model-visible trimming: the Core transcript ledger filters invalidated sources
  from raw snapshots, so `SessionService._project_history`, authorized transcript
  reads and `SessionHistoryReader` resolve against the trimmed set. A summary or
  index built over a removed entry becomes stale by digest and is dropped before
  the next model request; a frozen in-flight history ref whose entry disappeared
  raises `HistoryReferenceUnavailable`, which the runtime maps to a controlled
  failure (no model request with the revoked content). With a configured
  ContextProvider, a revoked context source also fails closed with the provider's
  safe error code.
- Receipt semantics: `ForgetReceipt` lists the affected ids and the constraint
  id; it never claims physical deletion of original transcripts, journals or
  backups, which remains owner policy. The guarantee is bounded to identified
  stable ranges; semantic paraphrases are not falsely guaranteed (clarification is
  required instead).

## Verification

Commands are run from `backend/` with `uv run --locked`, `UV_CACHE_DIR` under
`backend/.artifacts/uv-cache`, and proxy variables unset.

| Command | Result |
| --- | --- |
| `python -m pytest tests/backend/contracts/test_memory_forget.py tests/backend/integration/test_memory_forget_restart.py tests/harness/security/test_forgotten_context.py` | PASS — 14 passed, 1 skipped in 3.23s. The skip is `test_forget_round_trip_postgres` (`OTAKUNEKO_TEST_POSTGRES_DSN` not configured). |
| `python -m pytest tests/backend/contracts/test_memory_forget.py tests/backend/contracts/test_personal_repository.py` | PASS — 21 passed, 2 skipped in 6.05s. The committed P2 restart/PG contract expectations stay green: read filtering is additive and only applies to materially applied constraints. |
| `python -m pytest tests/backend/contracts/test_personal_repository.py tests/backend/contracts/test_personal_types.py tests/backend/contracts/test_memory_retrieval.py tests/backend/contracts/test_mcp_projection.py tests/backend/contracts/test_memory_proposal.py tests/backend/contracts/test_learning_settings.py tests/backend/integration/test_evidence_ingestion.py tests/backend/integration/test_memory_projection.py tests/backend/integration/test_memory_search_expand.py tests/backend/integration/test_personal_memory_tool.py tests/backend/integration/test_personal_task_outcome.py tests/backend/security/test_memory_authority.py tests/backend/security/test_learning_grants.py` | PASS — 95 passed, 4 skipped in 10.22s (P2/P4/P5 personal regression; skips are PostgreSQL cases without a DSN). |
| `python -m pytest tests/harness/integration/test_transcript_outbox.py tests/harness/integration/test_batch04_session_restart.py tests/harness/integration/test_context_baseline.py tests/harness/integration/test_agent_api_sessions.py tests/harness/integration/test_batch202_session_admission.py tests/harness/acceptance/test_core_v2_autocompact.py tests/harness/acceptance/test_batch03_sessions.py tests/harness/acceptance/test_batch08_long_context.py tests/harness/security/test_core_v2_conversation_search.py tests/harness/security/test_forgotten_context.py` | P6 surfaces PASS — 63 passed; 1 failed at the time of this run because of the then-unfixed concurrent `EventProjector.model_failed()` signature change. The concurrent fix landed before the final full-suite run below, which is fully green. |
| `python -m pytest tests/backend/contracts tests/backend/security tests/backend/integration` | PASS — 371 passed, 15 skipped, 1 warning in 204.45s. Generated `backend/.artifacts/pytest-tmp-p6b-full`. All skips are PostgreSQL cases without a DSN. |
| `python -m pytest tests/backend/contracts/test_memory_forget.py::test_forget_round_trip_postgres` (with `--extra postgresql`, `OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://otaku:password@127.0.0.1:5432/otakuneko`, local Docker `otakuneko-db`) | PASS — 1 passed in 4.45s. |
| `python -m ruff check src/otakuneko_personal ... tests/harness/security/test_forgotten_context.py` (the P6 gate source list) | PASS — all checks passed. |
| `python -m ruff format --check src/otakuneko_personal ... tests/harness/security/test_forgotten_context.py` (the P6 gate source list) | PASS — 55 files already formatted. |
| `python -m mypy --strict --follow-imports=silent src/otakuneko_personal src/otakuneko_personal_infrastructure src/harness_adapters/memory src/harness_application/sessions/transcript.py src/harness_application/sessions/sqlite_transcript.py src/otakuneko_backend/personal_context.py src/otakuneko_backend/mcp/personal_memory.py` | PASS — "Success: no issues found in 34 source files"; `mypy --strict --follow-imports=silent tests/backend/personal_retrieval_support.py` also PASS. Earlier this step was blocked only by the concurrent `business_evidence.py` file, which the Lead fixed. |
| `python scripts/check_backend.py --work-package Personal-P6` | **PASS — exit 0.** P6 steps: `personal-p6-ruff` PASS, `personal-p6-ruff-format` PASS ("55 files already formatted"), `personal-p6-mypy` PASS ("Success: no issues found in 34 source files"), `personal-p6-business-wheel-build` PASS, `personal-p6-wheel-content` PASS, `personal-p6-contract-tests` PASS — **115 passed, 5 skipped** (skips are PostgreSQL cases without a DSN), `personal-p6-required` PASS, `personal-p6-postgres` NOT RUN (no DSN). Prior gates also PASS: P2 (31 passed, 1 skipped), P3 (32 passed, 2 skipped), P4 (85 passed, 3 skipped), P5 (101 passed, 4 skipped). `Personal-P6 independent gate: PASS`. (An earlier run on the same tree failed only because concurrent files `business_evidence.py` and `mcp/tools.py` were being edited; after the Lead fixed those, the canonical rerun is green.) |

PostgreSQL: the P6 contract `test_forget_round_trip_postgres` passes against the
local Docker PostgreSQL (`otakuneko-db`) when run with `--extra postgresql` and
`OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://otaku:password@127.0.0.1:5432/otakuneko`.
The canonical gate run reported above was executed without a DSN, so its
PostgreSQL section is recorded as NOT RUN.

## Residual issues

- The registered `Personal-P6` gate passes on the current tree. During work it was
  temporarily blocked by concurrent workstream files (untracked
  `src/otakuneko_personal/business_evidence.py` failing strict mypy and modified
  `src/otakuneko_backend/mcp/tools.py` failing Ruff format); the Lead fixed both
  outside this work package, after which the canonical rerun is green. This report
  does not claim those files.
- Test-level concurrent breakages observed earlier (composition `library_query` /
  `business_evidence` arguments, the MCP catalog exact-set assertion, the
  `EventProjector.model_failed()` signature mismatch) were fixed by their owners
  in the current tree; the final full suite is green.
- No HTTP or MCP endpoint exposes forget yet; that user-control surface is the
  Personal-P7 work. Personal-P6 covers the service/read/ingestion/transcript
  boundary.
- Physical deletion of original transcripts, journals and backups remains owner
  policy; receipts intentionally do not claim global erasure.
- Semantic paraphrases of a forgotten topic are not detected as equivalent; an
  ambiguous topic requires explicit clarification before a constraint exists.
