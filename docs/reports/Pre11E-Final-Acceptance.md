# Pre-Batch11-E Cumulative Acceptance

- Date: 2026-11-05
- Status: **PASS — Pre-E acceptance**
- Decision: **Batch11-E may start; this report does not start it.**

## Gate matrix

| Gate | Result | Evidence |
|---|---|---|
| 01 Architecture | PASS | [Pre11E-01-Architecture.md](Pre11E-01-Architecture.md) |
| 02 Trusted Bangumi read | PASS | [Pre11E-02-Bangumi-Readonly.md](Pre11E-02-Bangumi-Readonly.md) |
| 03 Local Merge | PASS | [Pre11E-03-Media-Merge.md](Pre11E-03-Media-Merge.md) |
| 04 Independent Provider + SQLite/PostgreSQL | PASS | [Pre11E-04-Provider-DB.md](Pre11E-04-Provider-DB.md), including strict real-PostgreSQL Merge/ACL/CAS/idempotency/concurrency and backup/restore evidence |
| 05 Adapter readiness | PASS | [Pre11E-05-Adapter-Readiness.md](Pre11E-05-Adapter-Readiness.md) |

## Cumulative regression and architecture checks

All Python commands ran in the locked `backend/` uv project. The active interpreter was `backend/.venv/Scripts/python.exe`; `uv sync --locked` exited 0.

| Check | Result |
|---|---|
| Full Harness suite | PASS, 462 passed, 2 skipped |
| Full business backend suite | PASS, 124 passed, 7 PostgreSQL cases skipped because `OTAKUNEKO_TEST_POSTGRES_DSN` was unset for this aggregate run |
| Harness Core and backend dependency architecture tests | PASS, 5 passed |
| Ruff check / format check | PASS; 227 Python files formatted |
| mypy | PASS; 136 source files |
| `git diff --check` | PASS |

The aggregate run's PostgreSQL skips do not stand in for real-database evidence: Gate 04's final strict run executed its PostgreSQL tests with zero skips and separately verified PostgreSQL backup/restore. No business repository or migration code changed in Stage 05.

## Finding status

| Finding | Status | Resolution / boundary |
|---|---|---|
| Harness identity mapping omitted `principal_kind`, authorization subject, and delegation reference | CLOSED | Added fields to `ExecutionContext` and `AuthenticatedIdentity`; HostConfig and adapter tests supply/verify the trusted identity explicitly |
| New identity fields could reject existing v1.0 Run contexts | CLOSED | Legacy deserialization infers the previously representable user actor and applies the documented user-subject default; new serialization is explicit |
| Partial new identity payload without `principal_kind` could be inferred as a legacy user | CLOSED | Legacy inference is allowed only when both optional identity references are absent; partial new payloads are rejected |
| Fake MCP omitted required-key validation | CLOSED | The test adapter requires the exact argument-key set and returns `invalid_arguments` for missing or extra keys |
| Runtime ToolInvocation/Approval do not yet bind actor, subject, and delegation together | OPEN — G1/Harness follow-up | Outside the backend-only Batch11-E gate; do not claim complete Core identity binding. Close before the corresponding G2-H/delegated-effect acceptance |
| Real Bangumi OAuth/account API smoke | NOT RUN | Intentionally outside the Pre-E Gate criteria; Gate 02 validates the fixed Fake/contract boundary without live account data |
| Production HTTP endpoints, Batch12 MCP Server, full deployment, restore drill, and performance acceptance | NOT RUN | These are Batch11-E/Batch12 deliverables; Stage05 intentionally validates only thin Fake Adapters |

## Scope and decision

All five required Pre-E Gates and cumulative regression checks pass, with no blocking finding open. The current aggregate's PostgreSQL tests were skipped due to an unset DSN, but Gate 04's final report contains the required real isolated PostgreSQL evidence. Therefore the Pre-Batch11-E plan's cumulative acceptance condition is met, and Batch11-E is eligible to begin.

Batch11-E itself remains **NOT STARTED**. No production deployment, real Provider request, cloud write, legacy database access/import, or Batch12 MCP server work was performed here.
