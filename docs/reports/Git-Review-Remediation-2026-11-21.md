# Git review remediation report (2026-11-21)

## Completed in the working tree

- Restored the four-tool default Business MCP catalog and kept Personal Memory tools behind a separate explicitly configured catalog and grants.
- Added server-side model target allowlisting for Browser Agent requests, with redirects disabled and checks shared by probe, run, resume, title, and AskUser paths.
- Bound provider continuations to an opaque SHA-256 identity over provider, normalized endpoint, and model, so switching endpoint/model degrades prior continuations safely without persisting the raw endpoint.
- Added SQLite session-delete admission markers to serialize deletion against new runs. Session deletion now emits durable `source.invalidated` outbox tombstones; transcript schema v9 removes the outbox foreign key so those tombstones survive session deletion.
- Mapped Session access denials to Personal access denials; added bounded Bangumi API/reviews response reads and capability coverage for AskUser.
- Isolated Playwright's Next.js dev output in `.next-playwright` when `PLAYWRIGHT_TEST=1`, so fake-backend tests can run beside a developer's regular `.next` server.
- Updated stale MCP scope and journal/transcript schema migration expectations.

## Verification

All Python commands ran from `backend/` using the locked uv environment. `uv sync --locked` exited 0. `sys.executable` was `backend/.venv/Scripts/python.exe`.

| Command | Result |
| --- | --- |
| `uv run --locked python -m pytest tests/backend tests/harness --basetemp=.artifacts/review-final2/pytest` | PASS, exit 0; 1349 passed, 24 skipped |
| `uv run --locked python -m ruff check src tests` | PASS, exit 0 |
| `uv run --locked python -m mypy src` | PASS, exit 0; 203 source files |
| `corepack pnpm exec vitest run` from `frontend/` | PASS, exit 0; 208 tests |
| `corepack pnpm typecheck` from `frontend/` | PASS, exit 0 |
| `corepack pnpm exec playwright test --project=fake-backend e2e/agent.fake.spec.ts` | PASS, exit 0; 6 tests, synthetic backend |
| `docker compose -f compose.local.yml config` with synthetic secrets | PASS, exit 0; rendered volume is `business-data` at `/data` |
| `git diff --check` | PASS, exit 0 |

PostgreSQL tests were skipped because `OTAKUNEKO_TEST_POSTGRES_DSN` was not configured. Live-provider tests were skipped by their explicit opt-in guard. Docker printed warnings that the user's Docker config file was not readable in the sandbox; Compose configuration still rendered successfully. The first Playwright attempt exposed an invalid local OpenSSL default config path and then a shared `.next/dev/lock`; using the installed Anaconda OpenSSL config and the isolated test `distDir` resolved both without stopping the existing server on port 3000.

## Evidence retention assessment

The accepted Loop fact retains private `_evidence.model_response` after application. Review confirmed this value is the normalized `ModelResponse.to_dict()` projection, which excludes `ProviderContinuation`, `reasoning_content`, and raw provider response bodies; the existing adapter test checks a reasoning canary is absent from that projection. This is durable replay evidence, not raw provider payload. Removing it is an optional data-minimization enhancement requiring an additive Contract/ADR and Journal migration that preserves pending-fact recovery, fact digests, idempotent replay, and old database readability.
