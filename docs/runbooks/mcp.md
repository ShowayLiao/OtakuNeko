# OtakuNeko Business MCP

The Business MCP server exposes authenticated, read-only catalog and local
account tools over Streamable HTTP: `media_search`, `media_get_detail`,
`media_get_relations`, `media_get_broadcasts`, `media_batch_get`, `library_list`,
`library_query`, `library_stats`, `library_history`, and `progress_get`.

## Install and configure

For a source checkout, install the locked MCP dependency from `backend/`:

```powershell
uv sync --locked --extra business-mcp
```

For a built Business Backend wheel, install its `mcp` extra. The MCP process no
longer opens the business database: it reaches the running Business Backend over
the trusted internal HTTP API (`/internal/v1/*`) and forwards the caller's bearer
token. The Business Backend remains the single owner of the Provider Registry,
data-source settings, archive datasets and business data.

Required environment variables:

| Variable | Purpose |
|---|---|
| `OTAKUNEKO_MCP_ISSUER_URL` | Exact trusted OAuth issuer URL. |
| `OTAKUNEKO_MCP_RESOURCE_URL` | Resource audience ending in `/mcp`. |
| `OTAKUNEKO_MCP_INTROSPECTION_URL` | OAuth token introspection endpoint. Optional when the internal Harness service identity is used. |
| `OTAKUNEKO_MCP_INTROSPECTION_CLIENT_ID` | Resource server's introspection client ID. Optional with `OTAKUNEKO_MCP_INTERNAL_SECRET`. |
| `OTAKUNEKO_MCP_INTROSPECTION_CLIENT_SECRET` | Resource server's introspection secret. Optional with `OTAKUNEKO_MCP_INTERNAL_SECRET`. |
| `OTAKUNEKO_MCP_INTERNAL_SECRET` | Shared HMAC secret (>= 32 bytes) for short-lived internal Harness bearer tokens. Configure together with `OTAKUNEKO_MCP_INTERNAL_URL` in the Harness process. |
| `OTAKUNEKO_MCP_CATALOG` | Tool catalog: `business` (default), `bangumi` (the first-party Bangumi sidecar), or `personal`. Deploy Personal as a separate process, URL/audience, and OAuth resource. |
| `OTAKUNEKO_MCP_HOST` / `OTAKUNEKO_MCP_PORT` | Bind address; defaults to `127.0.0.1:8001`. Run the Bangumi sidecar on its own port (`start_all.ps1` uses `8002`) and resource URL. |
| `OTAKUNEKO_HTTP_HOST` / `OTAKUNEKO_HTTP_PORT` | Address of the Business Backend internal API; defaults to `127.0.0.1:18000`. `OTAKUNEKO_HTTP_TLS_CERTFILE` switches it to HTTPS. |

The MCP process does not read the business database variables. The Business
Backend must instead be configured with the same internal secret plus its own
internal URL, and it serves the internal API only then:

| Variable (Business Backend process) | Purpose |
|---|---|
| `OTAKUNEKO_MCP_INTERNAL_URL` / `OTAKUNEKO_MCP_INTERNAL_SECRET` | Enables `/internal/v1/*` and the internal Harness token verifier; the URL is the Media MCP audience that its caller tokens must carry. |
| `OTAKUNEKO_MCP_BANGUMI_URL` | Enables the Bangumi MCP as a second first-party sidecar: registers `otakuneko-bangumi` in the live catalog, admits a Bangumi MCP service identity, and requires that sidecar's caller tokens to carry this exact URL as audience. |
| `OTAKUNEKO_MCP_ISSUER_URL` / `OTAKUNEKO_MCP_INTROSPECTION_URL` / `..._CLIENT_ID` / `..._CLIENT_SECRET` | Optional: accept end-user OAuth tokens on the internal API in addition to internal Harness tokens. |

The internal API verifies two credentials per call: the sidecar's own service
token (audience `otakuneko-internal-api`, principal
`otakuneko-media-mcp`/`otakuneko-bangumi-mcp`) and the forwarded caller token
(audience equal to that sidecar's public MCP URL). The Bangumi service identity
is admitted only for `/internal/v1/bangumi/*`; it can never read the local
media, library or progress routes.

Remote binds require an HTTPS resource URL and both `OTAKUNEKO_MCP_TLS_CERTFILE` and
`OTAKUNEKO_MCP_TLS_KEYFILE`. Configure exact `OTAKUNEKO_MCP_ALLOWED_HOSTS` and
`OTAKUNEKO_MCP_ALLOWED_ORIGINS` values when clients connect through a proxy or
browser origin. Loopback HTTP is intended for local development.

## Do not break the startup order

Start the Business Backend first, wait until `/readyz` reports ready, then start
the Media MCP and the Bangumi MCP, then let the Agent discover them. Neither
process waits for the other on startup (`start_all.ps1` starts the backend,
then the Media MCP on `8001`, then the Bangumi MCP on `8002`, and waits for
each sidecar's TCP port before reporting readiness):

- The Business Backend boots fully without any MCP process; `/internal/v1/*` is
  simply not callable until an MCP exists.
- The Media MCP starts without touching the database, but tool calls return an
  `upstream_unavailable` MCP tool error while the Business Backend is down. It
  never falls back to building its own services or providers.
- Media MCP liveness (`GET /healthz` on the MCP port) only proves the protocol
  process is up; business readiness is the Business Backend's `/readyz`.

Start the service with the `otakuneko-mcp` console script (provided by the
built Business Backend wheel, `backend/business/pyproject.toml`) or, from a
source checkout with the `business-mcp` extra installed, with
`python -m otakuneko_backend.mcp.server`. Each request presents a bearer token
for the MCP resource. The server verifies active status, issuer, expiration,
audience and scope. A user token's verified issuer/subject is mapped to an
active local identity on each tool call. System tokens must carry trusted actor,
tenant and delegation claims; Identity Service rechecks the delegation for every
access. Browser session tokens and provider credentials are not accepted as MCP
tool arguments.

An OAuth introspection configuration or `OTAKUNEKO_MCP_INTERNAL_SECRET` is
required; when both are present the server accepts either token type. Internal
Harness tokens are short-lived HMAC-signed service credentials minted from the
trusted execution context; loopback binding alone is not authentication. The
Harness Host enables them only when both `OTAKUNEKO_MCP_INTERNAL_URL` and
`OTAKUNEKO_MCP_INTERNAL_SECRET` are configured (set the internal URL to the same
`/mcp` resource URL in the server process too), and the external OAuth path
remains available for standalone clients.

The default `business` catalog contains the read-only Business tools. To
expose Personal Memory, run a separate instance with
`OTAKUNEKO_MCP_CATALOG=personal`, its own resource URL/audience and OAuth
introspection configuration. Personal tokens must explicitly carry
`personal.memory.read` and `personal.memory.search`; transcript excerpts also
require the separate `session:read` grant. The Personal endpoint does not add
tools to the Business directory, so the pinned Business client remains strict.

## Loopback smoke check

Create a non-secret JSON config such as:

```json
{
  "server_url": "http://127.0.0.1:8001/mcp",
  "operation": "library_list",
  "arguments": {"limit": 5}
}
```

Provide a short-lived MCP access token through the environment, then run one
read-only operation:

```powershell
$env:OTAKUNEKO_MCP_BEARER_TOKEN = '<short-lived token>'
uv run --locked --extra business-mcp python scripts/mcp_smoke.py --config .local/otakuneko-mcp.json --mode read-only
```

The smoke command accepts loopback HTTP only. It prints the operation status,
never the token or returned business data. Use a synthetic database for
acceptance checks.

## Claude Code check and optional Cursor interoperability check

For a client compatibility check without a real OAuth provider or user database,
start the isolated Batch12 fixture from `backend/`:

```powershell
uv run --locked --extra business-mcp python scripts/mcp_client_fixture.py
```

The fixture binds only `127.0.0.1:8001`, creates a temporary SQLite database
with one synthetic book, and prints its MCP URL and a random test token. Its
token verifier is synthetic; this checks authenticated client discovery and a
read call, not production OAuth introspection. The token expires after one hour
or when the fixture stops. Keep this terminal open while testing the selected client.

In PowerShell, use `claude.cmd` because the `claude.ps1` shim may be blocked by
execution policy. If `claude.cmd` is unavailable, use the native `claude.exe`
bundled with an installed Claude Code VS Code extension and pass it the same
arguments. Check the executable with `& '<path-to-claude.exe>' --version` before
adding the server. Replace `<test token>` with the value printed by the fixture:

```powershell
claude.cmd mcp add --transport http --scope local otakuneko-b12 http://127.0.0.1:8001/mcp --header "Authorization: Bearer <test token>"
claude.cmd mcp list
claude.cmd
```

In Claude Code, confirm `otakuneko-b12` is connected with `/mcp`, then ask it
to actually call `library_list` with `limit: 5`. Tool discovery alone does not
complete the interoperability check.

Optional, not required for Batch12 acceptance: install and open Cursor for a separate check. In this repository, create or merge
`.cursor/mcp.json` without replacing other configured servers:

```json
{
  "mcpServers": {
    "otakuneko-b12": {
      "url": "http://127.0.0.1:8001/mcp",
      "headers": {
        "Authorization": "Bearer <test token>"
      }
    }
  }
}
```

If running the optional Cursor check, confirm it shows the MCP server and its library_list tool, then ask its
Agent to actually call that tool with `limit: 5`. The client should return
the one synthetic book. Record the client version, connected/discovered state,
actual tool-call result, and any redacted error if performed. Do not share or commit the
test token. Afterward, remove the temporary Claude server with
`claude.cmd mcp remove otakuneko-b12`, remove only the Cursor entry added for
this check, and stop the fixture with `Ctrl+C`. Its temporary database is then
deleted.

## Registering third-party MCP servers

The Integrations catalog shows the built-in Media MCP plus any third-party servers
listed in one operator-controlled JSON registry. Point the backend at it with
`OTAKUNEKO_MCP_SERVERS_FILE` (absolute path); an unreadable or invalid file fails
startup instead of being silently ignored.

```json
{
  "servers": [
    {
      "id": "team-catalog",
      "url": "https://mcp.example.com/mcp",
      "auth": "bearer",
      "token_env": "TEAM_CATALOG_MCP_TOKEN"
    },
    {
      "id": "local-notes",
      "url": "http://127.0.0.1:9100/mcp"
    }
  ]
}
```

- `id` is the stable server identifier (`[a-z0-9][a-z0-9_-]{0,63}`) and must be
  unique; `url` is the pinned Streamable HTTP endpoint (must end in `/mcp`, no
  userinfo/query/fragment, HTTPS unless loopback) and must be unique.
- `auth` is `none` (default) or `bearer`. Bearer credentials are read from the
  process environment through `token_env`; never put the token in this file.
- At most 20 servers, file size at most 64 KiB.
- Only name, description, version, icon, tools and an optional
  `otakuneko://ui/manifest` page manifest come from the MCP server itself.
  Identity, endpoint and credentials always come from this registry.
- Registering a server only makes it visible in the console; it does not grant the
  Agent any tool. Agent calls still require a pinned capability bundle, policy and
  approval in the backend registry.

Discovery runs with a 5 second timeout and a 30 second cache. A configured server
that is offline stays visible as unavailable (with its last known display name for
diagnosis) and never shows cached tools as callable. Servers appear in the
Integrations list and at `/console/integrations/mcp/server/<id>` without any
frontend change; a server without a manifest gets the generic detail page.

## Tool boundaries

- MCP arguments select business queries only. Unknown fields are rejected.
- Business Services remain the ACL and data authority.
- Tool output is limited to allowlisted fields and safe error envelopes.
- `media_search` owns local media business only (`otakuneko.media_search` 2.0.0):
  it has no cross-source `policy` argument (the strict schema rejects it), calls
  `MediaReadService.search` -> `CatalogService.search_local`, never contacts a
  provider and never materializes or writes. It returns public local entries;
  the caller's private entries are read through `library_list` / `library_history`.
- `media_get_relations` / `media_get_broadcasts` reuse
  `MediaCatalogService.get_relations` / `list_source_airings`; an empty list is a
  valid response, and invisible media returns `not_found`.
- The separate first-party Bangumi MCP (`otakuneko-bangumi`) exposes
  `bangumi_api` (`bangumi.api`) and `bangumi_reviews` (`bangumi.reviews`). Both
  are read-only and run through the trusted internal Business API ->
  `BangumiService` -> managed `bangumi.public` source. They take no
  model-supplied URL and no account credential. When `bangumi.public` is
  disabled they return `source_disabled` even if `bangumi.archive` is available;
  Archive lookups stay on the Business API (`/api/v2/bangumi/search`,
  `/api/v2/bangumi/subjects/{id}`) with explicit `source_id` and `freshness`, and
  the directory's `source_dependencies` block reports that per tool.
- The Bangumi MCP is wired the same way (`OTAKUNEKO_MCP_CATALOG=bangumi`,
  `OTAKUNEKO_MCP_BANGUMI_URL`) and appears as `otakuneko-bangumi` in
  `GET /api/v2/mcp/servers`, with its `source_dependencies` block. Disabling the
  server removes its tools from new Runs and rejects later calls from an existing
  Run with `tool_server_disabled`; it does not affect the frontend Bangumi search
  or account sync. Configuring the URL without running the process leaves the
  descriptor visible but its tools undiscovered.
- This slice does not provide external account preview or any write operation.
  `local_media_create` is contractually reserved for Media MCP but deferred
  until a trusted write-confirmation path exists; `POST /api/v2/library/media`
  remains the write entry.
- Configure the Harness adapter with an exact server URL and pinned capability
  schemas. It fails closed on an extra tool or schema drift.

## First-party TMDB read-only sidecar (Batch15)

The `otakuneko-tmdb` sidecar exposes five read-only TMDB tools
(`tmdb_search`, `tmdb_discover`, `tmdb_get_work`, `tmdb_get_season`,
`tmdb_get_episode`; capabilities `tmdb.search`/`tmdb.discover`/`tmdb.work`/
`tmdb.season`/`tmdb.episode`, scope `catalog.read`, no approval, 10 s timeout).
It reuses the backend `TmdbService` through the trusted internal API and never
holds the TMDB credential, never opens the database and never calls TMDB itself.

Run it on its own port and resource URL:

```powershell
$env:OTAKUNEKO_MCP_CATALOG = 'tmdb'
$env:OTAKUNEKO_MCP_TMDB_PORT = '8003'
$env:OTAKUNEKO_MCP_TMDB_URL = 'http://127.0.0.1:8003/mcp'
$env:OTAKUNEKO_MCP_HOST = '127.0.0.1'
uv run --locked python -m otakuneko_backend.mcp.server
```

Backend-side configuration (Business Backend process):

| Variable | Purpose |
|---|---|
| `OTAKUNEKO_TMDB_READ_ALLOWED` | Deployment-level TMDB read access. Required for any TMDB use; default `false`. |
| `OTAKUNEKO_TMDB_AGENT_ALLOWED` | Agent use of TMDB; default `false` and rejected at startup unless `OTAKUNEKO_TMDB_READ_ALLOWED=true`. |
| `OTAKUNEKO_MCP_TMDB_URL` | The sidecar's public `/mcp` URL; also the caller-token audience. Requires `OTAKUNEKO_MCP_INTERNAL_SECRET` and must be HTTPS or loopback HTTP without userinfo. |
| `OTAKUNEKO_PROVIDER_PROXY` | Optional trusted deployment egress proxy for provider clients (Bangumi/TMDB) only; takes precedence over ambient `HTTPS_PROXY` etc. Cloud compose maps only this explicit variable into backend (never to sidecars) and config/access logs never include its value. Leave empty for direct egress. |
| `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` | Local `local_single_user` only: optional fallback after the encrypted `tmdb.api` credential. **Ignored in Cloud `server_multi_user`** (non-empty value triggers a name-only startup warning); Cloud uses per-account BYOK saved in the `otakuneko-tmdb` tool page. Never passed to the sidecar. |

The per-owner Agent switch is `agent_mcp_services["otakuneko-tmdb"]` (default
`false`, missing key fails closed). All of the following must hold: read access,
Agent use, a usable credential (Cloud: the calling account's own encrypted TMDB
BYOK credential; local: enabled `tmdb.api` with its stored token or local fallback),
a configured URL/secret and the per-owner switch. Otherwise the server is invisible,
no capability is granted and no external request is made.

Startup order: start the Business Backend first and wait for `/readyz`, then the
Media MCP, the Bangumi MCP and the TMDB MCP; the Agent discovers them afterwards.
`start_all.ps1` sets `OTAKUNEKO_MCP_TMDB_URL`/`OTAKUNEKO_MCP_TMDB_PORT=8003`/
`OTAKUNEKO_MCP_CATALOG=tmdb`, opens the `OtakuNeko TMDB MCP` window, waits for the
port and passes `OTAKUNEKO_TMDB_AGENT_ALLOWED` through; `compose.local.yml` does
not start this sidecar.

Troubleshooting:

| Symptom | Check |
|---|---|
| `otakuneko-tmdb` missing from the catalog | Both deployment licenses off/missing, `OTAKUNEKO_MCP_TMDB_URL` unset, or the per-owner switch off. The directory shows `tmdb_mcp_configured` and `agent_enabled=false` when only the URL is configured. |
| Tools discovered but every call returns `tool_server_disabled` | Per-owner `agent_mcp_services["otakuneko-tmdb"]` is off; the switch is re-checked on every dispatch and needs no restart. |
| Calls fail with `authentication_required` / `permission_denied` / `source_needs_configuration` | Cloud: calling account has not saved its personal TMDB credential in the tool (deployment `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` is ignored here). Local: missing encrypted `tmdb.api` token or optional local fallback. Also check sidecar/internal secret mismatch, wrong service audience, or a token used on a non-`/internal/v1/tmdb` route. |
| Calls fail with `upstream_unavailable` / `source_disabled` / rate limited | `tmdb.api` not enabled/available, TMDB offline, or HTTP 429 (the `retry_after_seconds` is surfaced but not retried automatically). |
| Sidecar starts but no TMDB request is made | Expected when any license layer is off; verify the deployment license before assuming a bug. |

TMDB responses are untrusted external data; tool descriptions declare them
read-only and non-authoritative. The sidecar returns `Cache-Control: no-store`
responses and stores nothing. A real TMDB smoke test (enable license, configure
token, run `search → work → season` through the Agent) is **NOT RUN** by default:
it requires the deployer to confirm the TMDB terms cover Agent/automated use and
is recorded as NOT RUN in `docs/reports/TMDB-Agent-Access.md`.
