# Pre-Batch11-E Stage 04 — Provider Registry & Dual Database

- Date: 2026-11-05
- Status: **PASS — Gate 04**
- Scope: unified provider capability registration, independent-provider and search-only behavior, multi-source title provenance, local Library title override, and SQLite/PostgreSQL persistence evidence.
- No live provider/account write, production/shared database, or legacy user database was used.

## Applicable architecture baseline

- `ARCHITECTURE.md`: service ownership, dependency direction, and trusted request boundaries.
- `CONTRACTS.md`: server-constructed request context, ports, and untrusted-input rules.
- `docs/adr/ADR-0001.md`: accepted module boundaries and Core restrictions.
- `docs/migration/MIGRATION.md` and `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md`: staged migration and current Batch01–Batch16 plan.
- Business constraints: `docs/adr/ADR-0003-business-service-boundary.md`, `ADR-0005-media-identity-and-progress.md` through `ADR-0010-media-plans-calendar-and-legacy-schedule-import.md`, `ADR-0012-external-media-readonly-and-local-merge.md`, `docs/migration/backend-migration.md`, `docs/migration/backend-schema.md`, and `docs/compatibility/mcp-contract.md`.

## Implementation

- Account connectors now resolve through the same Provider Registry used for lookup. A connector is exposed only when its provider is enabled and its descriptor declares `account_connector`; registration rejects mismatched provider IDs or undeclared connector capabilities. Bangumi declares its OAuth/account scopes in its registration. Search/detail-only providers work without an account connector and account binding returns `Unsupported`.
- Added second-provider integration coverage through lookup search/detail, normalization, external-reference mapping, Library persistence, account snapshot/preview, explicit user confirmation, Merge, and local repository persistence. No provider-specific branches were added to Harness Core or shared identity rules; titles are not used to merge media identities.
- Added SQLite and PostgreSQL migration `0005_media_title_provenance`. Catalog title rows retain per-provider provenance and observation times. The canonical title follows the most recently observed source-primary title, with Provider ID as the deterministic tie-breaker. Existing title rows are preserved and backfilled; identical titles from separate providers remain representable.
- Library items support a user-owned `custom_title`. It overrides only that user's displayed Catalog title, uses the existing owner/revision/idempotency controls, survives Catalog refresh and Merge, and does not mutate shared Catalog metadata. Catalog views expose title source and observation provenance.
- Added SQLite file-backed integration coverage including online backup/restore. The restored database retains the custom Library title and Merge receipt.
- Search now drains visible local pages before provider pages, assigns each queried provider a bounded page quota, runs eligible provider requests concurrently, and advances a source cursor only after its returned candidates fit in the response. Small pages rotate provider quotas so a source is not starved.
- Added `docs/adr/ADR-0013-provider-registry-and-title-provenance.md` and updated provider, service-contract, and schema documentation.

## Central review

The Stage04 scoped review found no blocking issue in Registry/account connector resolution, title provenance, migrations, custom Library titles, or Merge preservation. A later repository-wide review found three cross-cutting defects: Batch11-C/D could falsely pass the strict PostgreSQL gate when its tests skipped; Catalog pagination could advance past unshown provider results; and provider requests were awaited sequentially despite the concurrent-search contract. All three were corrected. New regression tests first failed on the original behavior and passed after the fixes. SQLite backup/restore coverage checks both the custom title and Merge receipt. One non-blocking product behavior remains: Library search currently matches the canonical Catalog title, not the user's custom title.

## Gate 04

| Criterion | Result | Evidence |
|---|---|---|
| Provider capabilities are resolved from the unified trusted Registry | PASS | Registry capability checks and Bangumi registration integration tests |
| An independent fake provider traverses lookup, normalization, mapping, snapshot/preview, confirmation, Merge, and persistence | PASS | `test_stage04_provider_provenance.py` service-flow integration test |
| Search/detail-only provider operates without account capability | PASS | Search succeeds; account binding returns `Unsupported` |
| Shared Core/business identity rules have no provider-specific branch or title-based merge | PASS | Architecture review and independent-provider/title-identity tests |
| Multi-source canonical title provenance and deterministic conflict rule | PASS | Provider observation and Provider ID tie-break integration tests |
| SQLite migration, persistence, and backup/restore invariants | PASS | Migration tests and file-backed backup/restore integration test |
| Isolated PostgreSQL migrations/repository/ACL/CAS/idempotency/Merge/rollback/concurrency/backup verification | PASS | Four new isolated-schema PG integration tests (including same-tenant cross-owner ACL) plus the existing PostgreSQL Repository, migration/service-slice and Catalog tests; native `pg_dump`/`pg_restore` comparison below |
| Dual-database acceptance | PASS | Full SQLite/backend suite and strict real-PostgreSQL gate passed; backup/restore was verified for PostgreSQL |

## Initial verification (2026-11-04, before Docker PostgreSQL)

Python checks ran from `backend/` with the locked uv environment. `sys.executable` was `backend/.venv/Scripts/python.exe`.

| Check | Result |
|---|---|
| `uv sync --locked` | PASS, exit 0 |
| `uv run --locked python -c "import sys; print(sys.executable)"` | PASS; `backend/.venv/Scripts/python.exe` |
| Targeted provider/provenance, migration, Registry, Catalog, Merge, and account-connector tests | PASS, 43 passed, 1 skipped, exit 0 |
| `uv run --locked python -m pytest tests/backend -q --disable-warnings -p no:cacheprovider --basetemp=.artifacts/stage04-full-final/temp --junitxml=.artifacts/junit/stage04-final.xml` | PASS, 114 passed, 3 skipped, exit 0 |
| Ruff check on the 14 changed Python implementation/test files | PASS, exit 0 |
| Ruff format check on the 14 changed Python implementation/test files | PASS, 14 files already formatted, exit 0 |
| `uv run --locked python -m mypy src` | PASS, 136 source files, exit 0 |
| `git diff --check` | PASS, exit 0; Git emitted line-ending normalization warnings only |
| PostgreSQL integration tests | NOT RUN: `OTAKUNEKO_TEST_POSTGRES_DSN` is unset; 3 tests skipped with that reason |

Post-review verification, also from `backend/` with locked uv:

| Check | Result |
|---|---|
| `uv run --locked python scripts/check_backend.py --work-package Batch11-D` | PASS, exit 0; Ruff, format, mypy (40 sources), 119 passed, 3 PostgreSQL skips, business wheel/content |
| `uv run --locked python -m pytest tests/backend -q -p no:cacheprovider --basetemp=.artifacts/review-warnings/temp` | PASS, exit 0; 119 passed, 3 PostgreSQL skips |
| `uv run --locked python scripts/check_backend.py --work-package Batch11-D --require-postgres` | Expected FAIL, exit 2: isolated PostgreSQL DSN is unset |

Environment inspection found no `psql`, `pg_ctl`, `postgres`, or `podman` executable. Docker CLI was present, but `docker ps` could not connect because the Docker Desktop Linux Engine pipe was unavailable. No database connection was attempted. PostgreSQL migration 0005 and the PostgreSQL transactional/locking invariants therefore remain unverified.

## Initial decision

At the initial verification, Gate 04 was **BLOCKED** because no isolated PostgreSQL test instance was available. The 2026-11-04 Docker reassessment below then confirmed that PostgreSQL was available but critical-invariant coverage was incomplete. That interim status is superseded by the final verification below. Stage05 and Batch11-E have **not** started.

## Interim reassessment (2026-11-04, Docker PostgreSQL)

The earlier environment note above records the initial check. Docker Desktop was subsequently started and a dedicated loopback-only PostgreSQL 15 test container with a tmpfs data directory was used; the existing `otakuneko-db` container and its persistent data were not accessed. The temporary test container was stopped and removed after verification.

| Check | Result |
|---|---|
| `uv run --locked python scripts/check_backend.py --work-package Batch11-D --require-postgres` | PASS, exit 0; 122 passed, 0 skipped; the strict gate confirmed real PostgreSQL cases executed |
| Real PostgreSQL integration cases | PASS: empty-schema migrations and Identity/Library/Progress service slice; repository contract including basic transaction rollback; Catalog import/search |

At that point the PostgreSQL availability blocker was removed, but the critical-invariant matrix was still incomplete. The following final verification fills those gaps.

## Final verification (2026-11-05)

The new tests use a random temporary schema per test, run the real Merge and Repository services against PostgreSQL, and drop only the schema they created. They cover a populated v4 schema upgraded through migration 0005, same-tenant cross-owner ACL and stale-preview CAS, Merge transaction rollback with a pending receipt, same-key replay and changed-selection rejection, and concurrent replay against PostgreSQL row locks. The test run also exposed and fixed a dialect bug: psycopg returns decoded JSONB scalar strings, so PostgreSQL JSONB results must not be passed through `json.loads` again.

| Check | Result |
|---|---|
| `uv sync --locked` | PASS, exit 0 |
| `uv run --locked python -c "import sys; print(sys.executable)"` | PASS; `backend/.venv/Scripts/python.exe` |
| `uv run --locked python scripts/check_backend.py --work-package Batch11-D --require-postgres` | PASS, exit 0; Ruff, format, mypy (40 source files), 126 passed, 0 skipped (one pytest warning), real PostgreSQL gate PASS, business wheel/content PASS |
| `uv run --locked python -m pytest tests/backend -q -p no:cacheprovider --basetemp=.artifacts/stage04-final --junitxml=.artifacts/junit/Stage04-final.xml` | PASS, exit 0; 126 passed, no warnings |
| `uv run --locked python -m pytest tests/backend/integration/test_postgres_gate04.py -q -p no:cacheprovider --basetemp=.artifacts/stage04-pg-final --junitxml=.artifacts/junit/stage04-pg-final.xml` | PASS, exit 0; 4 real PostgreSQL Gate04 tests passed after same-tenant ACL strengthening |
| PostgreSQL integration cases | PASS, 7 real DB cases: repository contract, empty-schema migration/service slice, Catalog import/search, and all 4 new Gate04 cases |
| PostgreSQL backup/restore | PASS; PostgreSQL 15.15 custom-format `pg_dump`, restored with `pg_restore --exit-on-error` into a new temporary database. Source and restored fixed query matched: schema version 5; users/media/library/merge operation/item receipt/decision counts `10/8/7/1/1/1`; marker Merge result `completed:completed:9` |
| Restored PostgreSQL integrity | PASS; 79 foreign keys, 0 unvalidated foreign keys, 0 orphaned Library media refs, 0 orphaned Progress media refs in both source and restore |

All PostgreSQL checks used a dedicated loopback-only PostgreSQL 15 container with tmpfs storage. It was removed after verification. The existing `otakuneko-db` and its persistent data were not accessed. No provider/account cloud writes or production/shared database were used.

## Decision

Gate 04 is **PASS**. The interim PostgreSQL coverage gaps are resolved and the SQLite/PostgreSQL evidence is recorded above. Stage05 and Batch11-E remain **NOT STARTED**; this result does not assert that the other Pre-E gates or cumulative acceptance have passed.
