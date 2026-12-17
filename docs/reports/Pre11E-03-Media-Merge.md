# Pre-Batch11-E Stage 03 — Local Merge

- Date: 2026-11-04
- Status: **PASS — Gate 03**
- Scope: immutable account snapshots, local merge preview/selection/confirmation/commit/receipts, SQLite/PostgreSQL migrations, and related correctness/security fixes.
- No live Bangumi account, provider write, production/shared database, or legacy user database was used.

## Applicable architecture baseline

- `ARCHITECTURE.md`: business-service ownership, dependency direction and trusted request boundaries.
- `CONTRACTS.md`: server-constructed request context, ports and untrusted-input rules.
- `docs/adr/ADR-0001.md`: accepted module boundaries and core restrictions.
- `docs/migration/MIGRATION.md` and `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`: staged migration and current Batch01–Batch16 plan.
- Business-specific constraints were checked against `docs/adr/ADR-0003-business-service-boundary.md`, `ADR-0005-media-identity-and-progress.md` through `ADR-0010-media-plans-calendar-and-legacy-schedule-import.md`, `docs/adr/ADR-0012-external-media-readonly-and-local-merge.md`, `docs/migration/backend-migration.md`, `docs/migration/backend-schema.md`, and `docs/compatibility/mcp-contract.md`.

## Implementation

- Added `MediaMergeService` and transaction-scoped `MediaMergeRepository`, wired through the backend composition root. Snapshot and preview creation only persist observation/preview records; they do not mutate Library or Progress.
- Selection and one-use confirmation bind the exact preview, fields, choices, principal/subject/tenant, revisions, expiry and operation key. Confirmation issuance requires a direct authenticated user context with no delegation. The Service does not accept a client-supplied approval boolean or remote field value.
- Commits recheck current mapping and local revisions, apply only selected local fields, and persist the effect, decision/baseline/override, confirmation consumption and item receipt in one item transaction. Same-key concurrent commits serialize on the operation row and re-read receipt state before applying an item.
- Existing operations replay or resume after Preview expiry; a new operation still requires a live Preview and unconsumed confirmation. Receipts can be queried by operation ID or by the authenticated caller's request key, including while an operation is pending.
- Added the operation-key binding to the SQLite and PostgreSQL 0004 confirmation schemas. Extended Library provenance to `merge`; SQLite rebuilds Library/tag tables while preserving existing rows and tag links, and PostgreSQL expands the source constraint. Progress provenance remains `merge` as specified.
- Bangumi collection parsing now rejects malformed rows and absent/invalid/inconsistent `total` values as `invalid_response`; page cursors advance by the number of returned rows. Such responses cannot become a falsely complete snapshot.
- Confirmation and commit reject ambiguous sets containing multiple selections for the same item/field. Retired account push/apply/query methods remain explicit unsupported operations; the Bangumi connector has no business-write route.
- Updated Service Contracts and backend schema documentation for the confirmation issuer, request-key receipt query and `merge` provenance.

## Central review

One Stage03 review found a same-key concurrent receipt race, expiry-blocked replay/recovery, malformed Bangumi pagination accepted as complete, an unreachable confirmation scope, incorrect Library provenance and ambiguous duplicate selections. These were fixed and covered by regression tests. The review also identified the separate AccountSync/Provider Registry wiring as a Stage04 provider-registration concern; it remains in that stage's scope.

## Gate 03

| Criterion | Result | Evidence |
|---|---|---|
| Snapshot/Preview leave existing local business fields unchanged | PASS | Full `tests/backend` suite; Merge integration tests |
| Stale local revisions or mappings are not overwritten | PASS | Stale revision and mapping-change integration tests |
| Keep Local / Use Remote / Skip preserve their distinct semantics | PASS | Merge integration tests, including baseline/override assertions |
| Same-key replay, concurrent replay and changed-request key reuse behave correctly | PASS | Concurrent Use Remote test; request-key reuse test |
| Expired Preview cannot start a new operation, while an existing operation can replay/resume | PASS | Completed replay and pending-recovery tests after forcing Preview expiry |
| Business effect, decision, confirmation and receipt remain transactionally consistent | PASS | Fault-injection rollback test; full backend suite |
| Initial Library/Progress import is explicit and provenance is `merge` | PASS | New item/progress test and 0003→0004 Library/tag preservation test |
| Confirmation is bound to direct user, exact selection and operation key; duplicate fields are rejected | PASS | Wrong-operation-key, duplicate-field and direct-context tests |
| Partial/pending receipts can be queried without knowing operation ID | PASS | `get_receipt_by_key` tests |
| Provider business writes remain absent | PASS | Read-only transport tests and retired-operation tests; outbound route scan |

## Verification

Commands ran from `backend/` using the locked uv environment. `sys.executable` was `backend/.venv/Scripts/python.exe`.

| Check | Result |
|---|---|
| `uv sync --locked` | PASS, exit 0 |
| Targeted Merge/migration/Bangumi tests | PASS, 35 passed, exit 0 |
| Ruff check over business sources and `tests/backend` | PASS, exit 0 |
| Ruff format check over business sources and `tests/backend` | PASS, exit 0 |
| `mypy src` | PASS, 136 source files, exit 0 |
| Full `pytest tests/backend` suite | PASS, 109 passed, 3 skipped, exit 0 |
| `git diff --check` | PASS, exit 0; Git emitted only line-ending normalization warnings for already modified files |
| Real PostgreSQL tests | NOT RUN: `OTAKUNEKO_TEST_POSTGRES_DSN` is not configured |
| Live Bangumi OAuth/account request | NOT RUN by design |

The initial direct pytest invocation used pytest's default `backend/pytest-of-<USER>` directory and failed with `WinError 5`. The final targeted/full runs used temporary directories under `backend/.artifacts` as required by the repository instructions.

The PostgreSQL migration and locking SQL have not been executed against a real PostgreSQL instance; Stage04 requires that isolated-database evidence and must not claim dual-database acceptance without it.

## Decision

Gate 03 passes. Proceed to Stage 04 only; Batch11-E remains not started. The trusted HTTP confirmation endpoint is specified for the Stage05 adapter boundary; no MCP/Harness confirmation issuer is exposed by this Service implementation.
