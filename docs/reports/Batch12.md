# Batch12 MCP Report

Date: 2026-11-10

Status: PASS for the Batch12 scope. Server/SDK, authenticated Claude Code read, direct MCP CLI, and Harness Host integration are recorded for all four read-only tools. Cursor and Codex remain optional and untested.

## Scope

Batch12 provides an authenticated read-only Business MCP Server and a separate
Harness MCP client/executor. It does not include Batch13 Memory work, external
account import, local writes, or real-user data operations.

## Review follow-up

On 2026-11-10, the user revised Batch12 client acceptance: SDK protocol tests and an authenticated Claude Code discovery/read call are required; Cursor and Codex checks are optional. Cursor remains NOT RUN and no compatibility claim is made. The user-provided screenshot shows the actual library_list(limit=5) call against the synthetic fixture. This follow-up completes the remaining per-tool Host/CLI requirement for all four tools.

The review fixes align OAuth resource-scope enforcement with the contract,
forward the catalog search cursor through both MCP schemas, identify truncated
projection collections and preserve available freshness metadata, and remove
the Batch11-F importer and MCP smoke-script paths from unrelated work-package
lint gates.

### Verification at the review-fix checkpoint (before per-tool Host completion)

- `uv --directory "backend" sync --locked`: exit `0`.
- `uv --directory "backend" sync --locked --extra business-mcp`: exit `0`.
- `uv --directory "backend" run --locked --extra business-mcp python -c "import sys, importlib.metadata; print(sys.executable); print(importlib.metadata.version('mcp'))"`: exit `0`; executable is `backend/.venv/Scripts/python.exe`, SDK is `2.3.0`. The restricted attempt failed on uv cache permissions (exit `1`); the retry used the authorized non-sandbox path.
- `uv --directory "backend" run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-b12-review-green2 tests/backend/contracts/test_mcp_mapping.py tests/backend/contracts/test_mcp_projection.py tests/backend/integration/test_mcp_server.py tests/backend/unit/test_backend_gate.py tests/harness/contracts/test_batch12_mcp.py tests/harness/integration/test_batch12_mcp_read.py -q`: exit `0`, `23 passed`.
- `uv --directory "backend" run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-b12-gate-independence tests/backend/unit/test_backend_gate.py -q`: exit `0`, `4 passed`.
- `uv --directory "backend" run --locked --extra business-mcp python scripts/check_backend.py --work-package Batch12-server`: final exit `0`; `175 passed, 17 skipped`. An earlier rerun stopped at Ruff formatting (exit `1`); after formatting and making lint paths work-package-specific, the final gate passed wheel build/content, Ruff, format, strict mypy, required tests, and backend tests. PostgreSQL cases were skipped because `OTAKUNEKO_TEST_POSTGRES_DSN` is unset; six long performance cases belong to the Batch11-E gate.
- `uv --directory "backend" run --locked --extra business-mcp python scripts/check.py --batch Batch12`: exit `0`; `594 passed, 2 skipped`, with required-file checks, Ruff, format, mypy, wheel build, isolated installation, and import outside the repository passing.

### Verification after per-tool Host/CLI completion

- `uv --directory "backend" sync --locked --extra business-mcp`: exit `0`.
- `uv --directory "backend" run --locked --extra business-mcp python -c "import sys; print(sys.executable)"`: exit `0`; `backend/.venv/Scripts/python.exe`.
- `uv --directory "backend" run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-b12-host-per-tool tests/harness/integration/test_batch12_mcp_host_fixture.py tests/harness/integration/test_batch12_mcp_read.py tests/backend/integration/test_mcp_client_fixture.py -q`: exit `0`, `12 passed`. The four parameterized cases each run one MCP tool through the complete Host path against the actual Business MCP application and temporary synthetic SQLite database.
- The fixture command `uv --directory "backend" run --locked --extra business-mcp python scripts/mcp_client_fixture.py --port 18973` started the authenticated synthetic server. `scripts/mcp_smoke.py --mode read-only` was run once for each of `media_search`, `media_get_detail`, `library_list`, and `progress_get`; all four printed `MCP smoke passed: <tool>` and exited `0`. Temporary no-BOM configs and the test token were removed/not persisted. A first config attempt exited `2` because PowerShell wrote a UTF-8 BOM; the corrected no-BOM configs all passed. The fixture shut down cleanly after Ctrl+C; the PTY wrapper returned exit `1` for the interrupt.
- `uv --directory "backend" run --locked --extra business-mcp python scripts/check_backend.py --work-package Batch12-server`: exit `0`; `184 passed, 17 skipped`; wheel build/content, Ruff, format, strict mypy, required tests and architecture checks passed. PostgreSQL integration was NOT RUN because `OTAKUNEKO_TEST_POSTGRES_DSN` is unset; six long performance cases remain assigned to the Batch11-E gate.
- `uv --directory "backend" run --locked --extra business-mcp python scripts/check.py --batch Batch12`: exit `0`, overall PASS; `628 passed, 2 skipped`; required files, Ruff, format, mypy, tests, wheel build, isolated installation, and import outside the repository passed. The two skips are the existing Batch01 contracts without `schema_version`.

## Applicable baseline

- `ARCHITECTURE.md` keeps Business Services as the shared authority and MCP
  adapters outside Harness Core.
- `CONTRACTS.md` and `docs/adr/ADR-0001.md` require server-constructed trusted
  identity and prevent model input, MCP metadata, or tool arguments from
  granting identity or permission.
- `docs/adr/ADR-0008-identity-authentication-and-delegation.md` and the
  Business Service contracts require current local identity, resource ACL, and
  delegation checks on each operation.
- `docs/compatibility/mcp-contract.md` defines the authenticated Streamable
  HTTP boundary, bounded schemas, safe envelopes, and no cloud writes.
- `docs/migration/MIGRATION.md` and
  `docs/superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md` select
  Batch12 and require separate server and Harness evidence. `docs/migration/backend-migration.md`,
  ADR-0003, ADR-0005 through ADR-0010, and the Service Contract define the
  business identity, ACL, provider, and data boundaries consumed here.

## Business MCP Server

Implemented authenticated Streamable HTTP at `/mcp` with OAuth introspection,
verified local identity mapping, live delegation checks, and four bounded
read-only tools: `media_search`, `media_get_detail`, `library_list`, and
`progress_get`. Unknown arguments fail closed. Responses use allowlisted
projections and safe error envelopes. The service ACL validates active local
users, tenant/owner, scopes, and current delegation on every access. Remote
binds require HTTPS and TLS credentials.

At the initial implementation checkpoint, the backend gate built and inspected
the Business wheel, checked Ruff and formatting, ran strict mypy, and executed
the full backend suite. Result:
`Batch12-server independent gate: PASS` (exit 0); `168 passed, 17 skipped`.
The required OAuth mapping, delegation revocation, and loopback server cases
all executed. The 11 PostgreSQL cases were skipped because
`OTAKUNEKO_TEST_POSTGRES_DSN` is unset; six long performance cases only run in
the Batch11-E gate. The server integration tests use a temporary synthetic
SQLite database.

Command:

```powershell
uv --directory "backend" run --locked --extra business-mcp python scripts/check_backend.py --work-package Batch12-server
```

Exit code: `0`.

The initial full server-gate attempt failed (exit 1) on new Ruff formatting and
strict-mypy findings and selected a stale wheel for the standalone test. Those
Batch12 issues were corrected; the gate then rebuilt the wheel and passed.

## Harness adapter

Implemented a Core-external MCP directory, identity binding, and executor. It
accepts only a configured server ID and exact tool/input-schema directory;
binds the invocation's trusted principal, subject, tenant, delegation, scopes,
and run ID to `ExecutionContext`; and forwards only the intersection of
read-only scopes. It does not derive authority from MCP arguments or metadata.
The MCP client uses Streamable HTTP, bounded timeouts, and safe result/error
mapping.

At the initial implementation checkpoint, the cumulative Harness gate passed
required-file checks, Ruff, format, mypy, all tests, required-test execution,
wheel build, isolated wheel installation, and import outside the repository.
Result: `overall: PASS` (exit 0), with
`589 passed, 2 skipped`. The two skips are the existing Batch01 cases for
contracts without `schema_version`.

Command:

```powershell
uv --directory "backend" run --locked --extra business-mcp python scripts/check.py --batch Batch12
```

Exit code: `0`.

The initial Harness-gate attempt failed (exit 1) on adapter import ordering,
test formatting, and a missing schema type annotation. The suite already had
`589 passed`; after fixing those findings, the full gate passed.

The initial focused Batch12 contract/security/loopback suite passed: `14 passed`
(exit 0). Command:

```powershell
uv --directory "backend" run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-b12-finalfocused tests/backend/contracts/test_mcp_mapping.py tests/backend/security/test_mcp_delegation.py tests/backend/integration/test_mcp_server.py tests/harness/contracts/test_batch12_mcp.py tests/harness/integration/test_batch12_mcp_read.py -q
```

The full server and Harness gates include their contract, security,
integration, and architecture tests.

## Harness Host integration

The generic Host composition now accepts explicitly registered read-only
capabilities and their Core-external execution adapters. The Host still runs
them through its existing Registry, schema validation, Policy, Journal, and
Executor. Extra capabilities must have a matching adapter and cannot reuse the
built-in `anime` or `synthetic` IDs; the latter guard prevents a read-only
definition from being routed to the built-in synthetic write adapter. No
Harness Core code or Business Service was changed for this composition seam.

The contract Host integration test uses a scripted fake model, a fake token provider,
and a loopback synthetic Streamable HTTP MCP server. It verifies trusted actor,
subject, tenant, and scope binding; a successful MCP result becomes an internal
Observation and is included in the next Context; sensitive result keys are
removed; and the public event API emits the completion status and output digest
without the result, bearer token, or user/tenant identity. Separate composition
tests reject a capability without an adapter and an attempted `synthetic/write` shadow.
Existing adapter tests cover non-empty delegation binding, unknown server IDs,
and server-directory/schema drift.

The Host suite covers a directly authenticated local user, not a delegated Host
session. Non-empty delegation binding is covered at the adapter boundary. The
per-tool suite below uses an isolated temporary SQLite database and fixture-only
identity verifier; it does not use a live identity provider or production data.

### Per-tool Host and CLI integration

The per-tool Host tests use the actual `create_mcp_app`, Business Services,
MCP identity mapping, and temporary SQLite fixture from
`scripts/mcp_client_fixture.py`. A scripted Fake Model invokes one capability
per run through Host Registry, schema validation, Policy, Journal, Executor,
Business MCP Adapter, authenticated Streamable HTTP, and the Service. Each case
checks the trusted principal/subject/tenant/scope binding, successful Observation,
the result in the next Context, and safe public events. The fixture token is
synthetic and scoped to this test server; it is not a live OAuth token.

| MCP tool | Direct `mcp_smoke.py` CLI | Full Harness Host path | Result |
|---|---|---|---|
| `media_search` | PASS, exit 0 | PASS | PASS |
| `media_get_detail` | PASS, exit 0 | PASS | PASS |
| `library_list` | PASS, exit 0 | PASS | PASS |
| `progress_get` | PASS, exit 0 | PASS | PASS |

Focused Host command:

```powershell
uv --directory "backend" run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-b12-host-per-tool tests/harness/integration/test_batch12_mcp_host_fixture.py tests/harness/integration/test_batch12_mcp_read.py tests/backend/integration/test_mcp_client_fixture.py -q
```

Exit code: `0`; `12 passed` (including four separately named tool cases).

The direct CLI used a temporary no-BOM config per operation against
`http://127.0.0.1:18973/mcp`; each command exited `0`. Configs and fixture data
were temporary and removed when the fixture stopped. No Cursor test was run.

Focused command:

```powershell
uv run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-b12-host-final tests/harness/integration/test_batch12_mcp_read.py -q
```

Exit code: `0`; `6 passed`.

Final Batch12 command:

```powershell
uv run --locked --extra business-mcp python scripts/check.py --batch Batch12
```

Exit code: `0`; overall `PASS`, `628 passed, 2 skipped`. Ruff, format, mypy,
wheel build, isolated wheel installation, and import outside the repository
also passed. The two skips are the existing Batch01 contract fixtures without
`schema_version`.

## Dependency sync and environment

- `uv --directory "backend" sync --locked`: exit 0 on the authorized
  retry. The restricted attempt first returned exit 1 because the existing uv
  cache denied access; the retry used the repository-prescribed authorized
  execution path.
- `uv --directory "backend" sync --locked --extra business-mcp`: exit 0.
- `uv --directory "backend" run --locked --extra business-mcp python -c "import sys, importlib.metadata; print(sys.executable); print(importlib.metadata.version('mcp'))"`:
  exit 0; executable is `backend/.venv/Scripts/python.exe`, MCP SDK is
  `2.3.0`.
- Loopback negotiation asserted protocol version `2025-11-25`.

## Compatibility and architecture evidence

The backend architecture dependency test and Harness Core dependency tests ran
in the passing gates. The Business MCP SDK is an optional Business dependency;
the Harness Core wheel excludes all OtakuNeko business packages.

Claude Code CLI `2.1.197` was available at the initial check. On the later
manual setup check, its npm global shims and package binary were absent, while
the Claude Code VS Code extension's native `claude.exe` version `2.1.319`
launched successfully and supported `mcp add` with HTTP transport and headers.
The user's 2026-11-10 screenshot shows `otakuneko-b12` connected with four
tools and an actual `library_list(limit=5)` call returning one item titled
`Batch12 Synthetic Book`. Claude Code client discovery/read interoperability
against the authenticated synthetic fixture is PASS. This was an interactive
user-initiated model call; there is no shell exit code to record. Cursor and Codex client
discovery/read is NOT RUN and neither client is claimed compatible; neither client check is required for Batch12 acceptance.

To make those manual checks executable without a live identity provider, a
separate loopback-only client fixture now creates a temporary synthetic SQLite
database, one synthetic book and local user, and a random one-hour test bearer
token. Its test verifier is confined to the fixture process; production
`otakuneko-mcp` still requires OAuth introspection. The fixture is documented
in `docs/runbooks/mcp.md`. It does not demonstrate live identity-provider
introspection or external-client interoperability by itself.

- `uv --directory "backend" sync --locked`: restricted attempt exit `1` (uv user-cache permissions); authorized retry exit `0`.
- `uv --directory "backend" sync --locked --extra business-mcp`: exit `0`.
- `uv --directory "backend" run --locked --extra business-mcp python -c "import sys; print(sys.executable)"`: exit `0`, `backend/.venv/Scripts/python.exe`.
- `uv --directory "backend" run --locked --extra business-mcp python -m pytest -p no:cacheprovider --basetemp=.artifacts/pytest-b12-client-fixture-final tests/backend/integration/test_mcp_client_fixture.py -q`: exit `0`, `2 passed`. An authenticated client discovers exactly four read-only tools and reads the synthetic book; an unauthenticated request gets `401`.
- `uv --directory "backend" run --locked --extra business-mcp python scripts/mcp_smoke.py --config .artifacts/batch12-fixture-smoke.json --mode read-only`: exit `0`, `MCP smoke passed: library_list`, against the running fixture. The temporary config was removed.
- `uv --directory "backend" run --locked --extra business-mcp python scripts/check_backend.py --work-package Batch12-server`: exit `0`, `184 passed, 17 skipped`; wheel, Ruff, format, strict mypy, required tests and architecture checks passed. PostgreSQL remains NOT RUN without `OTAKUNEKO_TEST_POSTGRES_DSN`.
- `uv --directory "backend" run --locked --extra business-mcp python scripts/check.py --batch Batch12`: exit `0`, overall PASS, `628 passed, 2 skipped`; Ruff, format, mypy, required tests, wheel build, isolated install and import checks passed.

The fixture started at `http://127.0.0.1:8001/mcp`. `Ctrl+C` stopped Uvicorn
without a traceback and removed its temporary database. The PowerShell PTY
wrapper reported exit `1` for the interrupt; this is not recorded as a passing
command. OAuth introspection behavior remains checked with an offline mock
transport, not a live identity provider.

## Known limits and next work

No live identity-provider introspection, real PostgreSQL, real provider account, production user database, or provider write was used. The user made one Claude Code model call for the external-client check; all automated calls used offline fakes or the isolated synthetic SQLite fixture. External account preview and local writes are outside the four-tool catalog. Cursor/Codex checks are optional and remain NOT RUN with no compatibility claim. Batch13 Memory is next in the plan and has not been started.
