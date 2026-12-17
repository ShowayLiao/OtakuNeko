# Pre-Batch11-E Stage 05 — Adapter Readiness

- Date: 2026-11-05
- Status: **PASS — Gate 05**
- Scope: thin test adapters for HTTP, MCP, and Harness paths; verify shared business Services, trusted identity mapping, ACL enforcement, and separate credential/confirmation channels.
- No production HTTP/MCP endpoint, Batch12 MCP Server, live Provider call, production database, or legacy user data was used.

## Applicable architecture baseline

- `ARCHITECTURE.md`: dependency direction, Service ownership, and trusted application boundary.
- `CONTRACTS.md` §§ A.3 and A.9: authenticated actor and authorization subject are distinct; user subject defaults to actor; Harness receives server-constructed `ExecutionContext`.
- `docs/adr/ADR-0001.md`: Core contracts and inward dependency rules.
- `docs/adr/ADR-0008-identity-authentication-and-delegation.md`: `principal_kind`, subject/delegation references, and Service-owned ACL checks.
- `docs/adr/ADR-0003-business-service-boundary.md`, ADR-0005–0010, ADR-0012, `docs/migration/backend-migration.md`, and `docs/compatibility/mcp-contract.md`: shared business Services, local Merge authority, and MCP argument/credential boundaries.
- `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md` § Pre-Batch11-E, especially Gate 05 and the cumulative acceptance rule.

## Implementation

- Added test-only HTTP, MCP, and Harness adapter fakes over one `BackendServices` composition. They invoke the same Library, Account Sync, and Media Merge Services; no business ACL or confirmation decision is implemented in a production Handler.
- Added `principal_kind`, `authorization_subject_ref`, and `delegation_ref` to `ExecutionContext` and `AuthenticatedIdentity` propagation. A regular user defaults to self as the authorization subject; a system actor has no subject unless explicitly supplied. HostConfig marks its local operator as a user.
- Preserved loading of pre-ADR-0008 v1.0 serialized contexts: those payloads could only represent user actors, so deserialization supplies `principal_kind="user"`; normal user subject defaulting then supplies the actor reference. New serialization writes all three fields explicitly.
- Adapter tests verify that owner ACL remains enforced, a valid delegated read uses the delegated subject, and caller-provided identity fields are rejected. Provider credentials and Merge confirmation are passed through separate trusted channels; tool arguments cannot contain a credential, confirmation reference, or approval boolean. HTTP, MCP, and Harness fakes replay the same confirmed Merge operation and receive the same completed receipt.

## Gate 05

| Criterion | Result | Evidence |
|---|---|---|
| HTTP, MCP, and Harness use cases share the business Service composition | PASS | `test_http_mcp_and_harness_fakes_share_service_and_preserve_acl`; all three fakes hold the same `BackendServices` instance |
| Trusted identity reaches the Harness boundary and Service ACL remains authoritative | PASS | Owner, cross-owner denial, delegated subject, and delegation reference checks in the adapter contract test |
| Credentials are absent from tool arguments and results | PASS | Fake MCP snapshot contract rejects a credential argument and confirms the fake connector receives the separate credential channel |
| Confirmation is outside tool arguments and validated by the Merge Service | PASS | Fake MCP rejects `confirmation_ref` and `approved`; the shared Service returns one completed idempotent receipt |
| Thin Fake Adapter contract passes | PASS | `tests/backend/contracts/test_adapter_readiness.py`; no production HTTP/MCP endpoint is claimed |

## Review findings

- **Closed:** after making `principal_kind` explicit, HostConfig still constructed the local identity using the old shape. HostConfig now supplies `user`, and the Harness suite covers it.
- **Closed:** existing v1.0 serialized Run contexts lacked the ADR-0008 identity fields. Backward-compatible deserialization and a regression test preserve those stored contexts while all newly serialized contexts include the explicit fields.
- **Closed:** a partial newer identity payload without `principal_kind` could have been mistaken for a legacy user payload. Legacy inference now applies only when both optional identity references are absent; partial new payloads are rejected.
- **Closed:** the Fake MCP argument check accepted missing required keys until a later lookup failed. It now rejects both missing and extra keys as `invalid_arguments`.
- **G1 follow-up, outside Gate 05:** the existing Runtime `ToolInvocation`/Approval records do not yet bind the full actor/subject/delegation tuple required by ADR-0008 §4 / `CONTRACTS.md` §A.9. The test-only Harness Fake does not claim to cover that real Core Runtime path. Keep full Core identity binding in the G1/Harness security work; it does not block the backend-only Batch11-E gate, but remains a prerequisite for claiming complete Core delegation/audit binding.
- No blocking finding remains for Gate 05.

## Verification

Python checks used the locked `backend/` uv environment.

| Command / check | Result |
|---|---|
| `uv --directory 'backend' sync --locked` | PASS, exit 0 |
| `uv --directory 'backend' run --locked python -c "import os,sys; print(sys.executable); print(os.getcwd())"` | PASS, exit 0; `backend/.venv/Scripts/python.exe`, cwd is `backend/` |
| `uv --directory 'backend' run --locked python -m pytest tests/backend/contracts/test_adapter_readiness.py tests/harness/contracts/test_batch01_contracts.py tests/harness/integration/test_batch04_atomicity.py tests/harness/integration/test_batch04_session_restart.py -q -p no:cacheprovider --basetemp=.artifacts/stage05-final-focused --junitxml=.artifacts/junit/stage05-final-focused.xml` | PASS, exit 0; 133 passed, 2 skipped |
| `uv --directory 'backend' run --locked python -m pytest tests/harness -q -p no:cacheprovider --basetemp=.artifacts/stage05-final-harness --junitxml=.artifacts/junit/stage05-final-harness.xml` | PASS, exit 0; 462 passed, 2 skipped |
| `uv --directory 'backend' run --locked python -m pytest tests/backend -q -p no:cacheprovider --basetemp=.artifacts/stage05-final-backend --junitxml=.artifacts/junit/stage05-final-backend.xml` | PASS, exit 0; 124 passed, 7 skipped because `OTAKUNEKO_TEST_POSTGRES_DSN` was unset in this run |
| `uv --directory 'backend' run --locked python -m pytest tests/harness/architecture tests/backend/architecture -q -p no:cacheprovider --basetemp=.artifacts/stage05-final-architecture --junitxml=.artifacts/junit/stage05-final-architecture.xml` | PASS, exit 0; 5 passed |
| `uv --directory 'backend' run --locked python -m ruff check src tests` | PASS, exit 0 |
| `uv --directory 'backend' run --locked python -m ruff format --check src tests` | PASS, exit 0; 227 files already formatted |
| `uv --directory 'backend' run --locked python -m mypy src` | PASS, exit 0; 136 source files |
| `git diff --check` | PASS, exit 0; Git reported only line-ending normalization notices |

The seven PostgreSQL skips in this Stage 05 aggregate run do not replace or invalidate Gate 04 evidence. The final Gate 04 report records a strict real-PostgreSQL run with 126 passed, zero skipped, four dedicated Gate 04 tests, and a PostgreSQL backup/restore comparison.

## Decision

Gate 05 is **PASS**. Stage 05 validates test-only adapter boundaries; it does not implement Batch11-E's production HTTP service, deployment, backup/restore, or performance acceptance. Batch11-E remains **NOT STARTED** pending the cumulative report.
