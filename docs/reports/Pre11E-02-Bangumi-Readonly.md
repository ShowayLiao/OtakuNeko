# Pre-Batch11-E Stage 02 — Bangumi Trusted Read-only Boundary

- Date: 2026-11-04
- Status: **PASS — Gate 02**
- Scope: Bangumi OAuth authorization-code exchange, request-scoped private reads, outbound route enforcement, and retirement of Provider business writes.
- No live Bangumi OAuth/API, user account, or provider write was used.

## Changes

- Added a fixed-origin `BangumiReadonlyHttpClient`. It permits only `GET /v0/me`, numeric subject detail GET, username collection GET, public search `POST /v0/search/subjects`, and OAuth token-exchange `POST /oauth/access_token`. It rejects alternate origins, other method/path pairs, URL query credentials, and redirects, including when an injected client is configured to follow redirects.
- Private collection reads call `/v0/me` on every page request and compare the stable numeric account ID with the local binding before requesting the collection. Username is used only to form the collection route.
- Added session-, principal- and tenant-bound one-use OAuth state with a five-minute lifetime. Authorization code exchange is single-attempt. The configured application secret is sent only in the form body; access token is returned for volatile use and refresh token/unknown response fields are discarded.
- Added all-or-none backend OAuth configuration (`OTAKUNEKO_BANGUMI_CLIENT_ID`, `OTAKUNEKO_BANGUMI_CLIENT_SECRET`, `OTAKUNEKO_BANGUMI_REDIRECT_URI`) and redacted credential-bearing configuration/request reprs.
- Removed the retired provider-write logic from `AccountSyncService` and its Connector Port. Compatibility service calls return `unsupported/retired_operation`; the Bangumi connector write stub returns `unsupported` without transport. Tests assert no Fake Connector call and no `sync_operations` row.
- Updated the account-sync runbook. It now identifies old Batch11-D push behavior as historical and warns that Stage03 Merge is still required before the import flow is a product contract.

## Files

- Runtime: `backend/src/otakuneko_infrastructure/providers/http.py`, `backend/src/otakuneko_infrastructure/providers/bangumi/account_connector.py`, `backend/src/otakuneko_infrastructure/providers/bangumi/lookup.py`, `backend/src/otakuneko_services/account_sync.py`, `backend/src/otakuneko_backend/bangumi_oauth.py`, `backend/src/otakuneko_backend/config.py`, `backend/src/otakuneko_backend/composition.py`, `backend/src/otakuneko_infrastructure/provider_registry.py`.
- Tests: `backend/tests/backend/security/test_bangumi_readonly.py`, `backend/tests/backend/security/test_account_scope.py`, `backend/tests/backend/contracts/test_account_connectors.py`, `backend/tests/backend/integration/test_sync_conflicts.py`, `backend/tests/backend/integration/test_sync_recovery.py`.
- Operations: `docs/runbooks/account-sync.md`.

## Gate 02 evidence

| Check | Result |
|---|---|
| `uv sync --locked` in `backend/` | PASS, exit 0 |
| `uv run --locked python -c "import sys; print(sys.executable)"` | PASS, `backend/.venv/Scripts/python.exe` |
| Targeted security, contract, Provider and Sync integration tests | PASS, 34 passed, exit 0 |
| Targeted Ruff check | PASS, exit 0 |
| Targeted mypy check | PASS, 7 source files, exit 0 |
| `git diff --check` | PASS, exit 0; Git emitted only existing line-ending normalization warnings |
| Live OAuth, real account read and provider mutation | NOT RUN by design |

Final targeted test command (run from `backend/`):

```powershell
uv run --locked python -m pytest tests/backend/security/test_bangumi_readonly.py tests/backend/security/test_account_scope.py tests/backend/contracts/test_account_connectors.py tests/backend/contracts/test_providers.py tests/backend/integration/test_sync_conflicts.py tests/backend/integration/test_sync_recovery.py -q -p no:cacheprovider --basetemp=.artifacts/pytest-pre11e02-final
```

## Review and decision

The review found and removed unreachable historical Push/reconciliation code after the compatibility methods began returning `unsupported/retired_operation`. The prior integration tests that asserted remote writes and remote operation reconciliation were rewritten to assert the approved read-only behavior. No migration was added or changed in Stage02.

Gate 02 passes. Proceed to Stage 03 local Snapshot → Preview → Selection → trusted Confirmation → Commit → Receipt. Batch11-E remains not started.