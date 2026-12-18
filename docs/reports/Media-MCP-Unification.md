# Media MCP Unification Report

Date: 2026-11-22

Status: PASS for the implemented slice. One Media MCP server now exposes six
read-only media tools; the production Browser Agent Host composes and invokes
them through the existing `BusinessMCPExecutor`, and the internal Harness
identity path replaces the external OAuth introspection dependency for local
runs. `local_media_create` is contractually reserved but not registered or wired
(see "Remaining limits"). No real LLM model call, live external IdP, or real
Bangumi API request was performed.

## 1. Architecture change

Before:

```text
Browser Agent Host (build_browser_agent)
  -> compose_tools(native bundles only: bangumi.api, bangumi.reviews,
                   conversation search, clock/timezone, ask_user)
  -> AgentRuntime -> Tool Registry -> ToolExecutor -> native adapters

Business MCP server (separate process)
  -> OAuth introspection verifier ONLY
  -> four tools: media_search, media_get_detail, library_list, progress_get
  -> Business Services (same services used by HTTP)
```

The Harness business adapter (`harness_adapters/business/`, `business_read_bundles`)
existed but was never composed into the production Host, and the MCP server could
not verify an internal Harness caller without external OAuth introspection, so a
local Harness run had no supported path into the Media MCP.

After:

```text
HTTP UI ---------------- POST /api/v2/library/media (trusted write entry)
   |
Browser Agent Host (build_browser_agent)
   |  profile capability allowlist / scopes computed from configured tool grants
   v
compose_tools(native bundles + business_read_bundles(directory, token_provider))
   v
Tool Registry -> ToolPolicy -> ToolExecutor -> BusinessMCPExecutor
   |  MCPIdentityBinding from trusted ExecutionContext (principal, tenant,
   |  subject, delegation, run_id, scopes)
   |  InternalHarnessTokenProvider: short-lived HMAC token per invocation
   v
Media MCP server (/mcp, Streamable HTTP)
   |  CompositeTokenVerifier: [internal Harness HMAC verifier,
   |                            external OAuth introspection verifier (kept)]
   v
MCPIdentityMapper -> IdentityService.context_for_internal_principal
   |  re-reads local account status + live delegation from DB
   v
MCPReadTools -> MediaCatalogService / LibraryService / ProgressService
   |  catalog.read / library.read / progress.read ACL
   v
MCP tool envelope -> BusinessMCPExecutor -> ToolResult -> Harness Observation/Journal
```

The three Business Services remain separate owners; the MCP layer adds only
read-only adapters and projections. No provider-specific login or Bangumi
credential is used by any MCP tool.

## 2. Code changes

New files:

- `backend/src/otakuneko_backend/mcp/internal_identity.py`: HMAC internal
  token minting/verification (`otkn-int.v1.<payload>.<signature>`), audience and
  TTL bounds, `CompositeTokenVerifier`, `InternalHarnessTokenProvider`.
- `backend/tests/backend/contracts/test_internal_mcp_identity.py`: 9 contract
  tests for format, signature, audience, expiry, delegation, composite fallback
  and provider mapping.
- `backend/tests/backend/integration/test_mcp_internal_harness.py`: real loopback
  MCP server verifying internal tokens, owner isolation, wrong audience, unknown
  principal, unauthenticated request.
- `backend/tests/backend/integration/test_browser_agent_media_tools.py`:
  production-path end-to-end test (HTTP app -> build_browser_agent ->
  BusinessMCPExecutor -> real Media MCP app -> Business Services) plus MCP
  unavailability error path.

Modified source:

- `backend/src/otakuneko_backend/mcp/tools.py`: registers `media_get_relations`
  and `media_get_broadcasts`; six read tools total, all read-only annotations.
- `backend/src/otakuneko_backend/mcp/catalog.py`: `project_relations` /
  `project_broadcasts` projections (bounded, count/truncation flags), new stable
  error codes (`reauth_required`, `approval_required`, `conflict`) and aliases
  for Service codes (`request_key_reused`/`revision_conflict` -> conflict,
  `provider_unauthorized` -> reauth_required, invalid inputs -> invalid_arguments).
- `backend/src/otakuneko_backend/mcp/server.py`: `_serve()` now requires OAuth
  introspection OR `OTAKUNEKO_MCP_INTERNAL_SECRET`; internal verifier is tried
  before external introspection; supports six tools; TLS/host settings unchanged.
- `backend/src/otakuneko_backend/mcp/identity.py`: `internal_user` branch that
  validates `auth_method="internal_harness"` claims, builds the context via
  Identity Service and checks token subject; OAuth user/system branches unchanged.
- `backend/src/otakuneko_services/identity.py`: `context_for_internal_principal`
  re-reads the local user (`status == "active"`) and live delegation; user
  principal still comes from server-verified identity, never tool arguments.
- `backend/src/otakuneko_services/context.py`: `check_context_access` accepts
  `auth_method="internal_harness"` for user principals without a browser session
  (both paths are server-verified; account status is re-read from the DB).
- `backend/src/harness_adapters/business/definitions.py`: two new read
  capabilities and wire schemas; `TOOL_NAME_BY_CAPABILITY` covers all six.
- `backend/src/harness_adapters/business/executor.py`: new error codes mapped to
  ToolErrorCategory (reauth/approval -> AUTHORIZATION, conflict -> VALIDATION).
- `backend/src/harness_adapters/business/identity_mapping.py`: binding now
  carries `run_id`; direct user binding requires subject==principal, delegated
  user binding is allowed and checked against the trusted context.
- `backend/src/otakuneko_backend/config.py`: optional
  `OTAKUNEKO_MCP_INTERNAL_URL` + `OTAKUNEKO_MCP_INTERNAL_SECRET` pair with the
  same endpoint rules as the MCP client and a >=32-byte secret.
- `backend/src/otakuneko_backend/browser_agent.py`: when the internal Media MCP
  pair is configured, composes `business_read_bundles` for server
  `otakuneko-media`, appends the media-tool instruction, and exposes
  `browser_agent_tool_grants(config)`; otherwise the previous six-tool profile is
  unchanged.
- `backend/src/otakuneko_backend/http_api.py`: trusted Agent identity uses the
  dynamic grants helper instead of the static capability set.

Modified tests: `test_mcp_projection.py`, `test_mcp_server.py`,
`test_mcp_client_fixture.py`, `tests/harness/contracts/test_batch12_mcp.py`,
`test_batch12_mcp_read.py`, `test_batch12_mcp_host_fixture.py` (six-tool
directory, relations/broadcasts cases, stable error codes, `run_id` binding).

Docs: `docs/compatibility/mcp-contract.md` (six read tools, new error codes,
internal Harness trust boundary, deferred write), `docs/runbooks/mcp.md`
(env vars, internal identity, tool boundaries, six-tool catalog).

Note: the worktree already contained unrelated uncommitted changes (Run Budget
Wrap-Up work and pre-existing edits in `browser_agent.py` / `agent_http_api.py`
and some harness tests). Those were not reverted or committed; this task's edits
are layered on top and only the files above are part of this change set.

## 3. Tool registry

| Tool | Business Service | Scope | MCP registered | Independently callable | Harness wired |
|---|---|---|---|---|---|
| `media_search` | `MediaCatalogService.search` | catalog.read | yes | yes (existing + extended tests) | yes (configured Host) |
| `media_get_detail` | `MediaCatalogService.get_media` | catalog.read | yes | yes | yes |
| `media_get_relations` | `MediaCatalogService.get_relations` | catalog.read | yes (new) | yes | yes |
| `media_get_broadcasts` | `MediaCatalogService.list_source_airings` | catalog.read | yes (new) | yes | yes |
| `library_list` | `LibraryService.list_items` | library.read | yes | yes | yes |
| `progress_get` | `ProgressService.get_progress` | progress.read | yes | yes | yes |
| `local_media_create` | `LibraryService.create_local_media` | catalog.local.write + Approval | no (deferred) | no | no |

Not added to Media MCP: account sync (`bangumi_import_preview`), merge/sync
(`library_merge_commit`, `get_operation_result`), maintenance (`resolve_candidate`,
`refresh_media`, external reference maintenance), calendar/watch plans, and
`confirm_local_media`. Non-media Host tools (`bangumi.api`, conversation search,
clock, timezone, ask_user) stay as they were; no duplicate media tool was added.

Completion layers:

| Layer | Status |
|---|---|
| Business Service implemented | yes (pre-existing, reused unchanged) |
| MCP Tool registered | yes, 6 read tools |
| MCP Tool independently callable | yes, real loopback server + real services tests |
| Harness wired | yes, `build_browser_agent` composes `business_read_bundles` when configured |
| Real Agent call verified | code path verified with ScriptedModel; **no real LLM model call performed** |

## 4. Authentication and authorization

- External clients: unchanged OAuth resource token + RFC 7662 introspection.
- Internal Harness: the Host mints an `otkn-int.v1.*` HMAC-SHA256 token per tool
  invocation from the trusted `ExecutionContext` (principal id/kind, tenant,
  authorization subject, delegation ref, run id, effective scopes). Audience must
  equal the MCP resource URL; `iat`/`exp` are validated; lifetime is capped at
  300 s (provider uses 60 s).
- The server verifies prefix/signature/issuer/audience/expiry/claims, maps to the
  same Business Service context, and Identity Service re-reads the local account
  status and live delegation from the database on every call. The MCP server also
  checks the token subject against the constructed context.
- Loopback/process location is not authentication; requests without a valid
  bearer token are rejected by the SDK auth middleware. Cookies are never
  accepted as MCP tokens. Model arguments never carry identity/scope/approval.
- Scopes are enforced in both layers: capability `permission_requirements` in the
  Harness executor and `catalog.read` / `library.read` / `progress.read` inside
  Business Services. Owner isolation is covered by cross-owner tests
  (`library_empty`, `not_found` for invisible media). The external OAuth verifier
  is preserved and composed when both auth modes are configured.

## 5. Test results

All Python commands were run from `backend/` with the uv environment
(`uv run --locked python ...`; `sys.executable` =
`backend/.venv/Scripts/python.exe`).

- `uv run --locked python -m ruff check src tests` -> exit 0,
  `All checks passed!`
- `uv run --locked python -m mypy src` -> exit 0,
  `Success: no issues found in 216 source files`
- Targeted regression run (exit 0, `81 passed, 2 warnings in 64.34s`):

  ```powershell
  uv run --locked python -m pytest `
    tests/backend/contracts/test_internal_mcp_identity.py `
    tests/backend/contracts/test_mcp_projection.py `
    tests/backend/integration/test_mcp_server.py `
    tests/backend/integration/test_mcp_client_fixture.py `
    tests/backend/integration/test_mcp_internal_harness.py `
    tests/backend/integration/test_browser_agent_media_tools.py `
    tests/backend/integration/test_browser_agent_tools.py `
    tests/backend/integration/test_http_media.py `
    tests/harness/contracts/test_batch12_mcp.py `
    tests/harness/contracts/test_native_tool_bundles.py `
    tests/harness/contracts/test_tool_composition.py `
    tests/harness/integration/test_batch12_mcp_read.py `
    tests/harness/integration/test_batch12_mcp_host_fixture.py `
    --basetemp=.artifacts/media-mcp-final -q
  ```

  Earlier focused runs that make up the evidence: internal token/projection
  contracts `14 passed`; MCP server + client fixture `4 passed`; harness Batch12
  contracts/integration/tool composition `43 passed`; internal Harness identity
  `2 passed`; production-path E2E `2 passed`.

Covered by these tests:

- MCP server tool directory equals the six read tools; schemas and read-only
  annotations; unknown-argument rejection; unauthenticated 401.
- `media_get_relations` / `media_get_broadcasts` call the real Business Service
  (empty list is a valid result; invisible media -> `not_found`).
- Internal token accept/reject matrix (signature, audience, expiry, lifetime,
  principal kind, delegation, composite fallback); OAuth verifier path preserved.
- Cross-owner isolation on library/progress/detail and internal identity
  (wrong audience 401, unknown principal -> authentication_required).
- Production path: 12 tools visible (6 native + 6 media); real search/library/
  progress/detail results; internal secret, internal token prefix, and media
  title absent from model context and event stream; MCP server down ->
  `upstream_unavailable` tool error without Runtime crash.
- Legacy Batch12 behavior: old four tools still present and working; tool
  composition, catalog pinning and schema drift fail-closed tests stay green.

NOT RUN: full `scripts/check.py --batch ...` gate, PostgreSQL-backed MCP server,
live external OAuth IdP introspection, real Bangumi OAuth/API, live Claude
Code/Cursor client re-check, and any real LLM model invocation.

## 6. Remaining limits

- `local_media_create` is not executable by any Agent in this slice. The
  business write path (`begin_idempotent_write`) requires a browser-session-backed
  `ServiceRequestContext` for user principals, while the internal Harness MCP
  context has no browser session; the existing contract also freezes the MCP
  catalog at read-only tools. Registering it needs a new trusted write-confirmation
  contract (or an explicit session-backed write bridge) plus Harness Approval
  wiring, so it stays deferred rather than exposing a bypass.
- Knowledge gap between "code path proven" and "real Agent proven": the E2E test
  uses `ScriptedModel`; model-side tool selection quality is not validated here.
- External MCP client compatibility is still the Batch12 evidence; no new live
  client check was run after the directory expanded from four to six tools. Old
  clients pinned to the four-tool catalog fail closed by design and must accept
  the new pinned directory.
- `media_search` keeps public-only search semantics; local private media is
  reached through `library_list` (unchanged business behavior).
- No new provider plugin framework was added. MCP tools call the existing
  Business Services; provider routing stays in the Backend as required.
- Deployment note: the MCP server process reads the same `OTAKUNEKO_MCP_INTERNAL_URL`
  / `OTAKUNEKO_MCP_INTERNAL_SECRET` pair for config validation; set the internal
  URL to the deployed `/mcp` resource URL. When neither that pair nor the three
  introspection variables is configured, the server refuses to start.

## 7. Next-phase interfaces

Frontend "Plugins and MCP" page can read:

- Server metadata: server id `otakuneko-media`, provider id
  `business.mcp.otakuneko-media`, MCP endpoint (configured resource URL),
  auth mode (`external_oauth` / `internal_harness`).
- Tool list and stable descriptions/schemas from
  `harness_adapters/business/definitions.py` and the MCP `tools/list` result
  (six read tools; `local_media_create` shown as planned/disabled).
- Provider status is already carried by `media_search` results
  (`providers[].status/error_code`); map `reauth_required` to a "reconnect
  Bangumi" action and `upstream_unavailable` to a retry hint.
- Credential Vault / Bangumi OAuth hooks: business layer resolves the current
  user's provider connection, so no MCP tool changes are needed. The next phase
  adds the provider-connection service + Bangumi OAuth connect page and returns
  `reauth_required` until connected; internal MCP credentials remain short-lived
  service tokens and are never reused as provider tokens.
- To enable `local_media_create` later: add a trusted one-use write confirmation
  (or session-backed bridge) bound to actor/tenant/arguments digest/request key,
  register the tool with effect class WRITE, `approval_policy_ref`,
  `IdempotencyRequirement.REQUIRED`, and scope `catalog.local.write`, then extend
  the profile allowlist and the pinned `business_read_capabilities` set.
