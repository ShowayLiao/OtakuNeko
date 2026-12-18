# Core-P3: Trusted Profiles and Child Runs

**Status: DONE WITH CONCERNS. Core-P3 behavior and required tests pass. The unified gate exits 1 only because two unrelated frontend protocol test files fail Ruff formatting.**

## Governing inputs

Implemented against [ARCHITECTURE.md](../../ARCHITECTURE.md), [CONTRACTS.md](../../CONTRACTS.md) sections 1.1–1.2, 1.6, 8.1, 8.5, 8.7 and Appendix A.3, [ADR-0001](../adr/ADR-0001.md), [ADR-0017](../adr/ADR-0017-personal-memory-learning-and-subagent.md), [ADR-0019](../adr/ADR-0019-unified-runtime-task-query-and-context.md), [MIGRATION.md](../migration/MIGRATION.md), and the selected [unified Runtime plan](../superpowers/plans/2026-11-16-unified-runtime-core.md).

## Delivered

- Added trusted, versioned Profile contracts and an append-only application registry. Session admission resolves and pins an exact version. Input and final output are validated against the Profile schemas; Profile capability/source requirements are intersected with trusted actor scope. Model output cannot register or expand a Profile.
- Added a Runtime task-root entry point that consumes an existing P2 Task Query reservation and its immutable `TaskRunStart`. A start digest binds the accepted input reference and version. A `TaskInputReader` port resolves that exact reference; resolved text remains untrusted data. Task Runs use the shared Runtime, Loop and Journal without creating a Session.
- Added durable `ChildRunIntent`, stable child Run identity, `waiting_child`, and structured result Observation. Scope derives from parent actor, permissions, sources, budgets and deadline; Profile recursion is off by default. Child success/failure/cancellation and approval wait/restart paths use the shared Runtime. Parent cancellation cancels the waiting child and its approval before recording the child outcome.
- Added parent-bound child approval identity/commands and checkpoint recovery of Profile/delegation hashes. Existing unknown tool effect reconciliation remains in the Runtime path and is covered by its regression test.
- Added optional ProfileRegistry and TaskInputReader injection to `build_host`; HostComposition exposes the same Runtime instance used by SessionService and task dispatch.

## TDD and validation

New contract, integration and security tests were added before completing the missing Runtime paths. The initial focused run exposed incomplete child intent dispatch/recovery; the fixtures were corrected to match capability and source-set contracts. The final verification used `backend/.venv/Scripts/python.exe` through locked `uv` from `backend/`.

The compatibility regression test `test_execution_context_omits_default_p3_fields_but_serializes_pinned_scope` was run red before the serializer change (1 failed, exit 1 on the expected default-field assertion). Conditional serialization fixed that failure while retaining populated child/Profile fields. The exact legacy cancel replay test and the P3 parent-child cancellation test then passed together.

| Command | Result |
|---|---|
| `uv sync --locked --extra business-mcp` | PASS, exit 0; resolved 55 packages and checked 52 |
| `uv run --locked --extra business-mcp python -c "import sys; print(sys.executable)"` | PASS, exit 0; `backend/.venv/Scripts/python.exe` |
| Regression pytest: Batch01 contract fixtures, P3 contracts/recovery/scope, Batch04 cancel replay, Batch07 effect windows, Core dependency architecture, P2 task dispatch/restart/authority and Batch06 approvals (unique `.artifacts` basetemp) | PASS, 206 passed, 2 expected skips, exit 0 |
| `uv run --locked --extra business-mcp python -m ruff check src/harness_core src/harness_adapters src/harness_application src/harness_host tests/harness scripts` | PASS, exit 0 |
| `uv run --locked --extra business-mcp python -m mypy src` | PASS, 184 source files, no issues, exit 0 |
| `uv run --locked --extra business-mcp python scripts/check.py --batch Core-P3` | DONE WITH CONCERNS, exit 1: required files PASS; Ruff check PASS; mypy PASS (118 Harness source files); pytest PASS (735 passed, 2 skipped, 51.26 seconds; all registered tests executed). Full Ruff format check fails on `tests/harness/contracts/test_frontend_protocol_v1_fixtures.py` and `tests/harness/security/test_frontend_protocol_v1_security_vectors.py`; the other 238 files are formatted. |
| Wheel build and isolated no-index install/import stage | NOT RUN: `check.py` returns before `_check_clean_install()` when an earlier gate fails; this run stopped on the two Ruff format findings above. |
| `git diff --check` | PASS, exit 0 |

## Limits

The host must inject an application-owned `TaskInputReader` that resolves the reserved input reference/version. Core does not claim cross-process takeover or exactly-once execution. No live model, external tool service, network write, production database, or real user data was used. The full gate's two Ruff-format findings are in unrelated frontend protocol tests and remain unmodified.

