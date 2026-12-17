# Personal-P8 — Standalone Business Deployment (G2-S)

> Work package: Personal-P8 (plan `docs/superpowers/plans/2026-11-16-personal-agent-service.md`)
> Branch: `refactor/unified-tool-registration`; HEAD at start: `20dd568`
> Scope: **G2-S only**. G2-H (Harness integration evaluation) is **NOT RUN** — it depends on
> G2-S and on the Core-P6b re-validation; it is not part of this report.
> Status: G2-S code + acceptance test + gate registration + report. See Verification for
> actual commands, exit codes, and test counts.

## Scope

`docs/migration/MIGRATION.md` defines G2-S as proving that the Personal business service is
independently deliverable without the Core: the business HTTP app and the Personal MCP app
must run in an environment where no `harness_*` package is installed or started, share the
same Personal service instance, and demonstrate SQLite/PostgreSQL storage, ACL/revocation,
forget constraints and source revocation visible in reads, applied migrations,
backup/restore, the standard client contract, and an independently runnable business wheel.
`docs/migration/MIGRATION.md` line 24: G2-S proves the business HTTP/MCP side is
independently deliverable; G2-H proves Harness integration after G1 + G2-S are ready; the
full G2 requires both.

Personal-P4 documented one deployment limitation: the standalone MCP `_serve()` and the
default HTTP `create_app()` built services with `build_services(config)` without a trusted
Session transcript client / source authority, so old-session search was unavailable and
bound-source evidence failed closed. That is an availability limitation (fail-closed), not
an authorization bypass. Personal-P8 removes the limitation for hosts that do run the
Session/Memory harness, without making the business package depend on harness packages.

## Files

Added:

- `backend/tests/backend/acceptance/test_personal_standalone.py` — G2-S synthetic-data
  acceptance suite (no Core).
- `docs/reports/Personal-P8.md`.

Modified:

- `backend/src/otakuneko_backend/composition.py` — added `PersonalServiceDependencies`
  (frozen dataclass holding an optional `CurrentSourceAuthority` and `TranscriptSearchPort`)
  and `apply_personal_dependencies(services, dependencies)`, which returns `services`
  unchanged when `dependencies is None`, keeps values already present on `BackendServices`
  (explicit services win), and otherwise fills only the missing fields with
  `dataclasses.replace`. Exported through `__all__`.
- `backend/src/otakuneko_backend/http_api.py` — `create_app` gained a keyword argument
  `personal_dependencies: PersonalServiceDependencies | None = None`; the runtime services
  are now built as
  `runtime_services = apply_personal_dependencies(services or build_services(runtime_config), personal_dependencies)`,
  so both the default build path and the explicit-services path accept host-injected
  trusted dependencies. Callers that pass `services` explicitly keep working unchanged.
- `backend/src/otakuneko_backend/mcp/server.py` — `create_mcp_app(services, settings,
  token_verifier, *, personal_dependencies=None)` applies the dependencies before
  registering the personal tools; `_serve(*, services=None, personal_dependencies=None)`
  builds services only when the host did not provide them and forwards the dependencies to
  `create_mcp_app`. `main()` is unchanged, so the stock CLI entry point keeps the
  documented fail-closed standalone behavior.
- `backend/src/otakuneko_infrastructure/database.py` — `SqlExecutor.id_value` now resolves a
  provenance-tagged trusted reference string (for example `session:<uuid>`, `request:<uuid>`,
  `mcp-<uuid>`) to the canonical UUID embedded in it when the dialect is PostgreSQL. The
  PostgreSQL personal migrations declare `audit_ref`/`authorization_ref` columns as `UUID`,
  while the trusted-context builders in `personal_context.py` keep readable provenance tags;
  previously every Personal write through the real HTTP/MCP entry point failed on PostgreSQL
  with `ValueError: badly formed hexadecimal UUID string`. SQLite behavior is unchanged
  (references are stored verbatim). See "PostgreSQL identity normalization" below.
- `backend/scripts/check_backend.py` — append-only Personal-P8 gate
  (`PERSONAL_P8_TEST_FILES`, `PERSONAL_P8_REQUIRED_FILES`, `PERSONAL_P8_REQUIRED_TESTS`,
  `PERSONAL_P8_POSTGRES_REQUIRED_TESTS`, `_personal_p8_gate` with `prior_gate=_personal_p7_gate`,
  `--work-package Personal-P8` choice and dispatch). Prior P5/P6/P7 constants were not
  rewritten.

`backend/business/pyproject.toml` needed no change: the business wheel already force-includes
only `otakuneko_services`, `otakuneko_infrastructure`, `otakuneko_backend`,
`otakuneko_personal`, `otakuneko_personal_infrastructure` and the migration trees, and no
harness package is required by the injection design.

## Design

`otakuneko_backend` must stay importable in a wheel that has no `harness_*` packages, so it
cannot import the concrete Session adapter `harness_adapters.memory.personal_client
.SessionPersonalTranscriptClient`. The previous composition accepted trusted dependencies
only through `build_services(...)`, which the standalone entry points do not call with those
arguments. Personal-P8 keeps dependency injection explicit and typed instead:

- Business code depends only on the protocol types already owned by `otakuneko_personal`
  (`CurrentSourceAuthority`, `TranscriptSearchPort`).
- A host that also runs the Session/Memory harness constructs its trusted adapters and passes
  them as `PersonalServiceDependencies` to `create_app(...)` or
  `create_mcp_app(..., personal_dependencies=...)` / `_serve(...)`.
- When nothing is injected, behavior is unchanged: sourced memories are hidden, evidence is
  hidden, no conversation is searched, and retrieval reports `unverified=True` with
  `warnings=("no_exact_source",)` — the P4 fail-closed behavior.
- Injection never grants authority: the access authority still re-validates the trusted
  `TrustedPersonalContext`, tenant/subject binding, delegation and scope on every read; the
  injected transcript only supplies Session-backed evidence, and an injected source authority
  only supplies current source versions.

### PostgreSQL identity normalization

The G2-S PostgreSQL acceptance flow surfaced a real pre-existing defect: every Personal write
through the real HTTP entry point failed with `ValueError: badly formed hexadecimal UUID
string`. `TrustedPersonalContext` is built by the business host with readable provenance tags
(`personal_context.py`: `authorization_ref = delegation_ref or f"session:{...}"`,
`audit_ref = f"request:{...}"`; the harness entry point uses `f"run:{run_id}"`, MCP uses
`request_id = f"mcp-{uuid4()}"`), but the PostgreSQL migrations declare
`audit_ref`/`authorization_ref` as `UUID` (`migrations/postgresql/0007`, `0008`, `0010`,
`0011`). SQLite stored the tagged strings, PostgreSQL raised on insert, and the P2–P7
PostgreSQL contract tests did not catch it because their fixture contexts carry canonical
UUIDs.

The fix keeps the business contract intact and converts at the persistence boundary:
`SqlExecutor.id_value` still converts a plain UUID string as before, and additionally accepts
a tagged reference by persisting the canonical UUID embedded in it. This is central (it
covers every repository that persists `authorization_ref`/`audit_ref` through `id_value`,
including goals, schedules, learning settings, receipts and forget constraints), requires no
new dependency, and leaves SQLite value compatibility untouched. Invalid reference strings
that contain no UUID still raise the original `ValueError`. The simplicity trade-off is that
PostgreSQL rows store the identity UUID without the provenance tag, while SQLite rows keep the
tagged text; the G2-S acceptance test asserts the PostgreSQL HTTP flow (settings, goals) works
end to end.

## Acceptance test

`backend/tests/backend/acceptance/test_personal_standalone.py` is a synthetic-data suite that
uses the real business composition, the real SQLite/PostgreSQL migrations, the real HTTP app
and the real Personal MCP app, with **no Core** (`harness_*`) modules imported or started by
the business app path. The test module itself may import harness packages only through
existing test helpers; the wheel-independence test proves the installed business wheel does
not.

1. `test_http_and_personal_mcp_share_injected_personal_dependencies` — builds the default
   `create_app(config)` services and asserts the fail-closed fields are `None`; seeds a
   session-owned memory; asserts retrieval without dependencies returns no fragments,
   `unverified=True`, `warnings=("no_exact_source",)`. Then rebuilds the same app with
   `PersonalServiceDependencies(source_authority=..., transcript=...)`, asserts the app state
   carries the injected dependencies, and exercises:
   - HTTP: `/readyz` ready, `/api/v2/me`, `/api/v2/personal/learning-settings`, an
     unauthenticated 401, and a revoked-session 401 (ACL/revocation over HTTP).
   - MCP: a downloaded personal catalog (13 tools), a personal search that returns
     `memory`, `evidence` and `conversation` fragments all marked `verified` with no
     warnings, and a business-only token denied with `permission_denied`.
   - Both surfaces share the same `BackendServices` instance (same `PersonalSearchStore`,
     same repositories).
2. `test_serve_forwards_injected_dependencies` — verifies the MCP `_serve()` entry point
   forwards host-provided services and dependencies into `create_mcp_app` and builds services
   itself when the host did not provide them; `main()`/CLI behavior is untouched.
3. `test_forgotten_memory_and_revoked_source_are_hidden_from_reads` — seeds a memory through
   the real personal repository, forgets the memory (source-revocation constraints) and
   asserts the memory disappears from retrieval; forgetting the source hides all versions
   and a fresh retrieval returns nothing. This covers the forget + source-revocation read
   contract from the business read path.
4. `test_business_wheel_installs_and_imports_without_harness` — builds the `business/` wheel
   with `python -m build --no-isolation --wheel`, asserts the wheel contains no
   `harness_core`/`harness_application`/`harness_adapters`/`harness_host` top-level
   packages, installs it into an isolated target with
   `uv pip install --offline --no-cache --no-deps`, and runs the existing
   `HARNESS_BLOCKED_ENTRY_PROBE` (import blocker for `harness*`) against
   `otakuneko_backend.http_api` and `otakuneko_backend.mcp.server` from outside the
   repository.
5. `test_sqlite_backup_and_restore_preserve_personal_state` — asserts the SQLite schema was
   migrated, then after JSON HTTP writes (learning settings version CAS, goal, schedule,
   analysis task via the real planner) and a seeded memory, copies the SQLite database with
   the SQLite backup API (`wal_checkpoint`-safe; the file uses WAL) to a backup file, reopens
   a new app against the backup, and verifies memories/tasks/goals/schedules/learning
   settings all survive and the same session remains valid.
6. `test_standalone_postgres_service_and_http_smoke` (parametrized/skipped when
   `OTAKUNEKO_TEST_POSTGRES_DSN` is unset, via the existing `isolated_postgres_dsn` fixture)
   — builds services against PostgreSQL, runs the HTTP smoke flow (readyz, me, settings,
   goal create/list) and asserts the Personal service works with PostgreSQL storage. This
   test surfaced the pre-existing prefixed-reference/UUID defect described under
   "PostgreSQL identity normalization" and now covers its fix through the real HTTP path.

## Verification

Environment: `backend/`, `uv` managed venv (`.venv`); `UV_CACHE_DIR` under
`backend/.artifacts/uv-cache`; tool proxies cleared. PostgreSQL 15.15 was expected at
`postgresql://otaku:password@127.0.0.1:5432/otakuneko`.

| # | Command | Result |
| --- | --- | --- |
| 1 | `uv run --locked python -m pytest tests/backend/acceptance/test_personal_standalone.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-p8 -k "not postgres"` | PASS — 5 passed, 1 deselected, exit 0 |
| 2 | `uv run --locked --extra postgresql python -m pytest tests/backend/acceptance/test_personal_standalone.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-tmp-p8-pg` with `OTAKUNEKO_TEST_POSTGRES_DSN` set | PASS — 6 passed (5 SQLite + 1 PostgreSQL), exit 0 |
| 3 | `uv run --locked python -m ruff check tests/backend/acceptance/test_personal_standalone.py scripts/check_backend.py src/otakuneko_backend/composition.py src/otakuneko_backend/http_api.py src/otakuneko_backend/mcp/server.py`, then the same check with `src/otakuneko_infrastructure/database.py` added | PASS — All checks passed (both invocations) |
| 4 | `uv run --locked python -m ruff format --check src/otakuneko_backend/composition.py src/otakuneko_backend/mcp/server.py src/otakuneko_infrastructure/database.py scripts/check_backend.py tests/backend/acceptance/test_personal_standalone.py` | PASS — files already formatted |
| 5 | `uv run --locked python -m mypy --strict --follow-imports=silent src/otakuneko_backend/composition.py src/otakuneko_backend/mcp/server.py src/otakuneko_infrastructure/database.py` | PASS — Success: no issues found in 3 source files |
| 6 | `uv run --locked python scripts/check_backend.py --work-package Personal-P8` (canonical, no DSN; log `backend/.artifacts/personal-p8-gate-canonical.log`) | PASS — exit 0, `Personal-P8 independent gate: PASS`. P2 31 passed/1 skipped, P3 32/2, P4 85/3, P5 101/4, P7 107/5, all PASS; P8: ruff/format/mypy/business-wheel build/content PASS, `[personal-p8-contract-tests] PASS` 112 passed/6 skipped, `[personal-p8-required] PASS`, `[personal-p8-postgres] NOT RUN` (DSN unset) |
| 7 | `uv run --locked --extra postgresql python scripts/check_backend.py --work-package Personal-P8` with `OTAKUNEKO_TEST_POSTGRES_DSN=postgresql://otaku:password@127.0.0.1:5432/otakuneko` (log `backend/.artifacts/personal-p8-gate-postgres.log`) | PASS — exit 0, `Personal-P8 independent gate: PASS`. P2 32 passed, P3 34, P4 88, P5 105, P7 112, all with `[personal-pX-postgres] PASS: real PostgreSQL contracts executed`; P8: `[personal-p8-contract-tests] PASS` 118 passed, `[personal-p8-required] PASS`, `[personal-p8-postgres] PASS: real PostgreSQL contracts executed` |

## G2-S decision

**G2-S: PASS.** In an isolated business environment with no Core (`harness_*`) installed or
started, the real business HTTP app and the real Personal MCP app run against the same
`BackendServices` instance with real SQLite/PostgreSQL migrations, enforce ACL/revocation,
show forget constraints and source revocation in reads, survive SQLite backup/restore for
memories/tasks/goals/schedules/learning settings, pass the standard client contract over
HTTP + MCP, and the built business wheel imports and launches without any harness package.
The PostgreSQL variant executes for real with `OTAKUNEKO_TEST_POSTGRES_DSN` set (row 7).

## G2-H

**G2-H: NOT RUN.** G2-H (Fake Model / Fake-or-No-op Memory / actual isolated MCP service:
Task Query → Run → tool Proposal/Receipt → RunOutcome → EvidenceProgress, covering approval,
idempotency, unknown outcomes, restart and forget/source invalidation, then re-validation
against Core-P6b) depends on G2-S being complete and is not part of this work package.

## Known limitations / residual risks

- A canonical no-DSN gate run cannot prove the PostgreSQL variants execute; they are reported
  as `NOT RUN` unless `OTAKUNEKO_TEST_POSTGRES_DSN` is set. The PostgreSQL proof in this
  report (rows 2 and 7) was executed against the local
  `postgresql://otaku:password@127.0.0.1:5432/otakuneko`; CI must set the DSN to exercise it.
  The PostgreSQL acceptance test runs a reduced smoke flow (service+HTTP) and relies on the
  existing P2–P7 PostgreSQL contract tests for full repository coverage.
- PostgreSQL identity normalization is a deliberate persistence-boundary trade-off:
  PostgreSQL identity columns store the canonical UUID embedded in a tagged trusted reference
  (`request:<uuid>`, `session:<uuid>`, `mcp-<uuid>`, `run:<uuid>`), while SQLite keeps the
  tagged text. The P2–P7 PostgreSQL contract tests did not previously exercise a
  `personal_context`-derived tagged reference through the real HTTP path, which is why the
  defect reached this work package; the new P8 PostgreSQL acceptance test now covers it.
  Tagged references that contain no UUID still fail loudly (`ValueError`) rather than being
  silently rewritten.
- `backend/src/otakuneko_backend/http_api.py` is registered as a required P8 file and is
  exercised by the acceptance tests, but it is deliberately excluded from the P8 gate's
  lint/type `source_paths` because the shared worktree currently contains pre-existing
  unrelated `ruff format` and strict-mypy findings in that file from other in-flight
  streams; the P8 edit itself is covered by the manual `ruff check` in row 3 and by the HTTP
  acceptance tests.
- The business wheel still cannot search Session transcripts by itself; standalone
  deployments without a host-provided transcript keep the fail-closed behavior, by design.
- G2-H has not been run; no claim is made about Harness integration, approval/idempotency/
  restart semantics on the MCP service, or Core-P6b re-validation.
