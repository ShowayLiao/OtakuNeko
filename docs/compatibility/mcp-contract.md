# Independent Business MCP Contract v2

Date: 2026-11-04. Media MCP unification slice: 2026-11-22. Controlled local Library/Progress write slice: 2026-11-30. Media Plan/Calendar write slice: 2026-11-30. Personal MCP Agent slice: 2026-11-30. Status: accepted entry contract; the Batch12 server slice, the Media MCP read/sync slice, the controlled local write slice and the first-party Personal MCP goal/schedule slice are implemented. Validation evidence and remaining interoperability limits are recorded in Section 9, Section 11, `docs/reports/Batch12.md`, `docs/reports/Media-MCP-Unification.md` and `docs/reports/Batch13-services.md`. Business semantics follow ADR-0012, ADR-0003, ADR-0005–0011 and Service Contracts v2.

## 1. Purpose and ownership

Business Services own rules, data, ACL, merge confirmation, transactions and receipts. HTTP, Harness Tool and MCP adapters authenticate and map requests to the same Business Service. They do not own business state or duplicate merge logic. Harness Core remains independent from provider APIs, business databases, media mapping and local merge.

```text
HTTP Client ───────────────────────────────┐
Harness ── Core-external MCP Adapter ─────┼──> Business Service ──> Infrastructure
MCP Client ── authenticated MCP Server ───┘
```

The MCP service does not expose SQL, arbitrary provider HTTP requests, legacy import, provider administration, credentials or cloud-write operations. MCP is a Business Service adapter, not an alternate implementation.

## 2. Protocol and transport

The selected reference protocol remains MCP 2025-11-25. This is a project baseline, not a claim that it is the latest protocol. Batch12 must lock the SDK and dependencies and record the protocol/client versions actually tested.

The primary transport is authenticated Streamable HTTP at `/mcp`; stdio is optional and must have an explicit local trust boundary. Production requires HTTPS, validated Origin/Host and authenticated local identity. SDK lifecycle/session behavior is used as documented; protocol version numbers are not rewritten to imply compatibility.

## 3. Tool categories and candidate catalog

Batch12 finalizes names, schemas and capabilities. These are the current candidate use cases:

| Category | Candidate operations | Boundary |
|---|---|---|
| Public read | media_search, media_get_detail, media_get_relations, media_get_broadcasts | Bounded query; source, freshness and partial results are returned. No private token required. |
| Local authorized read | library_list, progress_get, get_operation_result | Authenticated local ServiceRequestContext; owner/tenant ACL enforced by Service. |
| External account read | bangumi_import_preview | User-initiated snapshot read and preview; requires active binding, per-request Bangumi credential through a trusted transport channel, and account-ID re-verification. |
| Controlled local write | library_add, library_update, library_remove, progress_record, progress_set_units, progress_delete, plan_create, plan_update, plan_delete, calendar_create, calendar_update, calendar_cancel; local_media_create (deferred), library_merge_commit | Local ACL, original revision, stable idempotency, an internal Harness write grant and Harness approval when required. No provider request occurs. |

No cloud write capability or tool exists. A provider's advertised API write endpoint does not create an OtakuNeko capability. Read-only annotations describe only the actual external effect; local merge is a local mutation and must not be labelled read-only.

Tools map to MediaCatalogService, AccountSyncService, MediaMergeService and LibraryService. Providers are selected by trusted registry capability. Tools do not proxy provider-specific endpoints or expose raw upstream payloads.

Input/output schemas are bounded objects with explicit required fields, additionalProperties and pagination constraints. A tool accepts business identifiers and selection choices, not actor/owner/tenant/scopes, third-party credentials, arbitrary remote values or boolean approval. Standard structuredContent and JSON text represent the same safe envelope. When outputSchema is declared, both success and error results satisfy it.

## 4. Local identity and authorization

MCP authentication establishes an OtakuNeko principal. Application/Auth constructs an immutable ServiceRequestContext; model parameters, clientInfo, MCP session IDs and user-provided IDs cannot select principal, owner, tenant, delegation or scope. Business Service reloads resource ownership and current delegation/ACL on every access.

The MCP access token and Bangumi access token are different credentials. Bangumi is not an OtakuNeko login provider by default, and its token cannot authorize local MCP operations. External binding and local identity remain separate.

## 5. Upstream credentials and confirmation

Standard MCP tool arguments never carry a Bangumi access token, OAuth client secret or other provider key. A capable trusted client may use a protected per-request credential channel that the authenticated Application extracts before Service invocation. The channel is redacted from access logs, exceptions, traces and metrics and is not projected into the model's tool arguments or result. If the client cannot provide this channel, private account reads are disabled for that client; there is no shared token fallback or server token store.

Merge confirmation is not `approved=true`, an MCP annotation or model text. A trusted UI/approval adapter issues a one-use confirmation fact bound to local actor/subject/tenant, preview and selection digests, snapshot, original revisions, expiry and operation key. Business Service independently validates and consumes it. MCP arguments do not carry the confirmation secret. A protected transport may pass a server-verifiable reference supplied by a trusted confirmation UI. Clients without that channel may preview but cannot commit a merge that requires confirmation.

Harness Approval is an additional execution-layer control; it does not replace business confirmation or ACL. A Core-external adapter may forward a trusted confirmation reference but cannot manufacture one from model output.

## 6. Errors, idempotency and receipts

MCP protocol errors are reserved for malformed JSON-RPC or unsupported protocol methods. Business errors use a stable safe envelope and `isError=true` where required. At minimum, map permission_denied, not_found, invalid_arguments, unsupported, conflict/request_key_reused, provider_unauthorized, reauth_required, approval_required, stale_preview, confirmation_invalid, confirmation_expired, confirmation_consumed, upstream_unavailable and unknown_outcome. Do not expose traceback, raw provider body, secret header or exception text.

Merge commit is a local business mutation. It binds a stable request key to canonical request digest, actor, subject, tenant, preview and selection. Same key/same digest returns or resumes the saved receipt; same key/different digest is rejected. Each media item has an atomic local receipt; parent operation status exposes pending, partial, succeeded or failed items. A lost MCP response is resolved through get_operation_result with the same operation key. Cancellation does not mean rollback.

Remote network reads are outside local transactions. A provider response failure or partial page does not change local fields or infer remote deletion. Local commit never calls a provider. No cross-service exactly-once guarantee is advertised.

## 7. No cloud writes and legacy operation handling

The business MCP catalog must not contain push or any other remote/cloud mutation: remote edit, remote collection changes, remote rating/progress/comment, or remote tag tools. Local Library and Progress mutations are allowed only through the controlled local-write tools in Section 9.2, authenticated by an internal Harness write grant and Harness approval. The twelve tools that operate on existing local records never call a provider; `library_collect`, the thirteenth tool, performs only a read-only provider lookup through the existing trusted materialization use case before the local write, and never mutates a provider. This is enforced by the trusted outbound Connector boundary as well as by the MCP catalog. Removing a UI/MCP tool alone is insufficient.

Legacy pending/delivered/unknown external operations are exposed only as read-only historical receipts. They are never re-sent. Historical resolved_remote is not proof that a local field was updated. The API does not silently accept retired write operations or return delivered for an unsupported no-op.

## 8. Versioning and verification

Service Contract v2 is a breaking retirement of the v1 remote-push/automatic-pull semantics. No long-lived compatibility adapter is added. MCP tool schemas are versioned with the Service contract. An incompatible schema or server directory change is rejected until explicitly accepted; it does not silently expand a capability allowlist.

Batch12 verification covers SDK handshake, tool discovery/call, schema and error validation, actor/subject spoof rejection, cross-owner ACL, revocation, safe credential projection, preview staleness, confirmation replay and zero cloud-write requests. Fake transports and isolated databases do not prove real Bangumi OAuth/API or client compatibility; those are reported separately. No complete MCP server or SDK validation is required in Pre-Batch11-E Stage 05.

## 9. Implemented server slice

Batch12 froze the first deployed MCP catalog at four read-only tools. The Media MCP
unification slice extends the same server process to six read-only media tools:
`media_search`, `media_get_detail`, `media_get_relations`, `media_get_broadcasts`,
`library_list`, and `progress_get`. All six require the OtakuNeko OAuth resource
scope `otakuneko:access`; catalog reads do not need a third-party provider
credential. Every tool publishes a bounded input schema with
`additionalProperties: false`, and the server rejects unknown argument fields
before dispatch. Actor, subject, tenant, scopes, delegation, credentials, and
approval facts never appear in tool arguments.

The same server also exposes the two internal Library sync tools and the
thirteen controlled local-write tools described in Section 9.2. The deployed
Business catalog therefore contains 25 tools: 10 read tools, 2 sync tools and
13 local write tools. External OAuth callers remain read-only; write tools
require the internal Harness write grants and Harness approval.

`media_get_relations` and `media_get_broadcasts` call the existing
`MediaCatalogService.get_relations` / `list_source_airings` read paths; they add
no business rule in the MCP layer. Read tools return `not_found` for media the
caller cannot see and a valid empty list when the visible media has no relations
or airings.

Personal Memory tools, when deployed, use a separate MCP process and resource
audience selected explicitly with `OTAKUNEKO_MCP_CATALOG=personal`. They are
not added to the Business directory. Memory search requires explicit
`personal.memory.read` and `personal.memory.search` token grants; conversation
transcript reads additionally require `session:read`.

The resource scope gates access to this MCP audience. Effective Business
Service scopes come from the trusted local user or live delegation context and
are clipped to the read-only scope set; OAuth tokens do not need duplicate
`catalog.read`, `library.read`, or `progress.read` scopes. `media_search`
accepts an optional cursor (maximum 512 characters) and returns `next_cursor`
for the next page under the same query and filters.

Details, search, and progress projections report total collection counts and
explicit truncation flags when response limits omit rows. Those responses set
`partial` when the projection is incomplete. Title, rating, and image entries
retain the available source and freshness timestamps; provider source payloads
remain excluded.

An active OAuth user is revalidated through Identity Service on every tool
call and mapped to a local user. The resulting trusted context uses
`auth_method="mcp_oauth2"` with no browser session reference. Business Service
checks the local account is still active and applies the same resource owner,
tenant, scope, and current-delegation ACL checks as other adapters. A system
principal comes only from verified resource-token claims and must pass the
Identity Service's live delegation check on each tool call.

### 9.1 Internal Harness identity

The same Media MCP server accepts short-lived internal Harness bearer tokens in
addition to external OAuth resource tokens. These tokens use the format
`otkn-int.v1.<base64url-payload>.<base64url-HMAC-SHA256>`, are signed with a
shared `OTAKUNEKO_MCP_INTERNAL_SECRET` of at least 32 bytes, and are minted per
tool invocation by the Host from the trusted ExecutionContext (principal id and
kind, tenant, authorization subject, delegation reference, run id, and effective
scopes). The token audience must equal the configured Media MCP resource URL,
issued-at/expiry are validated, and the lifetime is capped at 300 seconds.

The server verifies signature, prefix, issuer, audience and claims before
constructing the same `ServiceRequestContext`; the Identity Service then re-reads
the local account status and any live delegation from the database, and the MCP
server checks the token subject against that context. Loopback binding is not
treated as authentication: an unauthenticated request is rejected by the SDK auth
middleware, and the internal verifier is only enabled when
`OTAKUNEKO_MCP_INTERNAL_SECRET` is configured. Browser cookies and session tokens
are never accepted as MCP bearer tokens, and model tool arguments never carry
principal, tenant, scope or delegation facts.

The external OAuth introspection verifier is unchanged and remains the only path
for standalone MCP clients; both verifiers are composed when both are configured.
The internal token is thus a service-to-service credential, not a replacement for
the external OAuth trust boundary.

### Internal Library sync

`library_sync_preview` stages a local merge preview under an authenticated
internal Harness identity with the explicit `library.sync.preview` grant.
`library_sync_apply` stages selections and consumes the service confirmation
only after the Host has authorized the apply proposal. It requires a separate
token grant, `library.sync.apply`, and validates the exact preview ID and plan
digest. The Media MCP adapter maps each grant only on its matching operation.
The preview and selection idempotency reservations accept that operation's
internal grant in place of a browser session. Owner, tenant, resource ACL and
delegation checks still run in the business service. Other session-gated
business writes and external OAuth callers retain their existing policy.

### 9.2 Controlled local writes

The Media MCP exposes thirteen controlled local-write tools. Seven operate on
Library and Progress records: `library_collect`, `library_add`, `library_update`,
`library_remove`, `progress_record`, `progress_set_units` and `progress_delete`.
The other six operate on Media Plans and the owner Calendar: `plan_create`,
`plan_update`, `plan_delete`, `calendar_create`, `calendar_update` and
`calendar_cancel`. They reuse `MediaCollectionService`, `LibraryService`,
`ProgressService`, `MediaPlanService` and `CalendarService` through the same
use cases as the browser API. The twelve tools that operate on existing local
records never contact a provider; `library_collect` performs only a read-only
provider lookup through the existing trusted materialization use case
(`MediaCollectionService.collect`) before the local write and never mutates a
provider.

Calendar tools create or update confirmed user events
(`event_kind="user_event"`). The agent-proposal/confirm path is not exposed in
this slice: a directly delegated browser-Agent run carries no `delegation_ref`,
and the tool call itself already passed Harness approval, so a separate proposal
round would duplicate the same user decision. Proposal/confirm remains available
to callers that do carry a delegation grant through the business API.

Read-modify-write tools read the current revision inside the business service
before writing; model arguments never carry `expected_revision`. Each tool class
requires an explicit internal Harness grant: `library.collect` for
`library_collect` (mapping to the business scopes `library.read` and
`library.write`), `library.item.write` for the other Library tools,
`progress.record.write` for Progress tools, `calendar.plan.write` for Media
Plan tools and `calendar.event.write` for Calendar tools. The grants map to the
business scopes `library.read`/`library.write`, `progress.read`/`progress.write`
and `calendar.read`/`calendar.write` respectively; external OAuth callers do not
receive them. The grant is also passed as the `internal_scope` of
`begin_idempotent_write`, which is the trusted replacement for a browser
session on the internal Harness path. The idempotency digest ignores the
server-computed `expected_revision`, so a retry of the same operation is
recognized as the same request.

All thirteen tools are `WRITE`, require a stable `request_key`, use `NO_RETRY`
with `SERIAL` concurrency, and declare the approval policy references
`library-collect-v1`, `library-item-write-v1`, `library-item-remove-v1`,
`progress-record-write-v1`, `progress-record-delete-v1`,
`media-plan-write-v1`, `media-plan-delete-v1`, `calendar-event-write-v1` and
`calendar-event-cancel-v1`. `library_collect` uses a 60-second timeout to bound
the read-only provider lookup. Harness Policy
requires user approval unless explicitly bypassed; an MCP caller cannot grant
approval itself. Idempotency receipts are persisted by the business service: a
replay with the same key and digest returns the stored result, while a
different digest is rejected as `request_key_reused`.

### 9.3 local_media_create (deferred write candidate)

`local_media_create` belongs to the Media MCP domain but is not registered or
wired in this slice. Its contract is fixed as scope `catalog.local.write` plus
Harness Policy/Approval, a stable request key, and Owner binding from the trusted
ExecutionContext, with at least `APPROVAL_REQUIRED` and `CONFLICT` errors. The
internal-scope mechanism introduced in Section 9.2 removes the earlier
`session_ref` blocker for trusted local writes, but `create_local_media` itself
still has no `internal_scope` path, so the tool remains unregistered and
unwired by default; the existing HTTP route `POST /api/v2/library/media`
remains the trusted write entry. The trusted materialize-and-collect use case is
exposed to Agent runs through `library_collect` in Section 9.2; only local media
creation without a provider identity remains deferred.

MCP uses authenticated Streamable HTTP at `/mcp`; remote binds require HTTPS
and a configured TLS certificate/key. Non-TLS binds are limited to loopback.
The Business SDK client pins the configured server URL and compares the full
tool directory and input schemas before each call. Any unexpected tool or
schema change fails closed. External account preview and local merge writes
remain outside the Batch12 catalog.

## 10. Local-only media search and the Bangumi MCP (ADR-0029)

2026-11-30: the Media MCP catalog was still local-business-only and contained
24 tools: 10 read tools, 2 internal Library sync tools and 12 controlled local
Library, Progress, Media Plan and Calendar write tools. External OAuth callers
remain read-only; the write
tools are reachable only through internal Harness grants and Harness approval.
`media_search` (capability
`otakuneko.media_search` 2.0.0) no longer accepts the retired cross-source
`policy` argument; the strict input schema rejects it instead of silently
reinterpreting it as a local query. It calls `MediaReadService.search` →
`CatalogService.search_local`, performs no provider request, no implicit
materialization and no local write, and keeps the previous visibility contract:
the catalog search returns public local entries, while the caller's private
entries remain reachable through `library_list` / `library_history`. The
projection keeps `queried_sources` / `skipped_sources` (always empty) and
`freshness: snapshot` for clients that already consume the envelope. External
import, materialization, explicit refresh and account sync continue through
their existing Business Services, not through Media MCP search.

2026-12-01: `library_collect` (ADR-0034) was added for Agent-initiated candidate
collection. The catalog now contains 25 tools: 10 read tools, 2 internal Library
sync tools and 13 controlled local-write tools (12 operating on existing local
records plus `library_collect`, which performs only a read-only provider lookup
through the existing trusted materialization use case). `library_collect` is a
write tool, not `media_search`; it does not change the `media_search`
no-provider/no-materialization contract, and it never mutates a provider.

A second first-party server, `server_id = otakuneko-bangumi`, owns Bangumi
platform-native queries. It is discovered through the same
`GET /api/v2/mcp/servers` directory and has independent Agent enable/disable
state and a stable owner identity; it is wired only when
`OTAKUNEKO_MCP_BANGUMI_URL` and `OTAKUNEKO_MCP_INTERNAL_SECRET` are configured.
Tools:

| Tool | Capability | Behavior |
|---|---|---|
| `bangumi_api` | `bangumi.api` 1.0.0 | Read-only Bangumi REST over the 32-endpoint allowlist with per-endpoint argument validation; managed restricted transport, fixed origin, bounded response. |
| `bangumi_reviews` | `bangumi.reviews` 1.1.0 | Community comments/reviews HTML through the fixed-origin managed transport with page/length bounds. |

Both run through the trusted internal Business API → `BangumiService` → managed
`bangumi.public` source. Neither accepts a model-supplied URL and neither
carries account credentials. Both depend on `bangumi.public` only: with it
disabled they return a structured `source_disabled` even if `bangumi.archive`
is available, because Archive lookups are exposed by the Business API with
explicit `source_id`, `freshness` and `dataset_version`, not by these online
tools. The directory response carries a read-only `source_dependencies` block
that reports registration, enablement, dataset readiness and per-tool
availability, so an Archive-only deployment shows the online tools as
unavailable rather than claiming offline coverage.

The default native tool bundle no longer contains Bangumi business tools. It is
the six generic capabilities (`ask_user`, `host.clock`, `host.user_timezone`,
`session.conversation.search`, `session.conversation.expand`,
`tool_result.read`); Bangumi tools exist only in this MCP and are re-checked on
every dispatch, so an existing Run cannot use a historical tool directory to
bypass a later disable.

## 11. First-party Personal MCP (goals and schedules)

2026-11-30: `server_id = otakuneko-personal` is the first-party catalog for
the caller's authoritative Personal goals and schedules. It is wired only when
`OTAKUNEKO_MCP_PERSONAL_URL` and `OTAKUNEKO_MCP_INTERNAL_SECRET` are configured;
it is discovered through the same `GET /api/v2/mcp/servers` directory, has
independent Agent enable/disable state, and the availability decision is
re-checked on every dispatch.

Tools (11 = 6 read + 5 write):

| Tool | Capability | Effect |
|---|---|---|
| `personal_goal_list` | `otakuneko.personal_goal_list` | Read goals; bounded limit and status filter. |
| `personal_goal_get` | `otakuneko.personal_goal_get` | Read one goal by id. |
| `personal_goal_overdue` | `otakuneko.personal_goal_overdue` | Read active goals whose deadline has passed. |
| `personal_schedule_list` | `otakuneko.personal_schedule_list` | Read schedules; bounded limit and status filter. |
| `personal_schedule_get` | `otakuneko.personal_schedule_get` | Read one schedule by id. |
| `personal_schedule_upcoming` | `otakuneko.personal_schedule_upcoming` | Read upcoming schedules within a bounded horizon. |
| `personal_goal_create` | `otakuneko.personal_goal_create` | Write a goal; `operation_key` is the idempotency key. |
| `personal_goal_update` | `otakuneko.personal_goal_update` | Write a goal by `expected_version`; stale versions are rejected. |
| `personal_schedule_create` | `otakuneko.personal_schedule_create` | Write a schedule; `operation_key` is the idempotency key. |
| `personal_schedule_update` | `otakuneko.personal_schedule_update` | Write a schedule by `expected_version`. |
| `personal_schedule_cancel` | `otakuneko.personal_schedule_cancel` | Cancel a schedule by `expected_version`; highest risk of the group. |

Read capabilities require `personal.goal.read` or `personal.schedule.read` and
are LOW risk. Write capabilities require `personal.goal.write` or
`personal.schedule.write`, are NO_RETRY, SERIAL, idempotency-required local
writes and carry the Harness approval refs `personal-goal-write-v1`,
`personal-schedule-write-v1` and `personal-schedule-cancel-v1` (HIGH risk for
cancellation). The Agent's trusted identity includes these capabilities only
when the server is wired, and the client pins the tool names and input schemas
declared in `harness_adapters/personal_definitions.py` before every call.

The write path is Tool → Registry/schema → Policy/Approval → declared Personal
MCP bundle → `GoalService` / `ScheduleService` → Personal repositories and
journal. The server receives a per-call internal Harness token (audience = the
configured Personal MCP URL, TTL ≤ 300 s) and re-checks the owner and ACL; the
write tools take no model-supplied principal, tenant or authorization scope.
No provider request occurs, and no goal or schedule is written outside the
caller's own Personal data.

Validation evidence: `tests/harness/contracts/test_personal_mcp_capabilities.py`,
`tests/backend/unit/test_personal_mcp_wiring.py`,
`tests/backend/acceptance/test_personal_standalone.py` and
`docs/reports/Batch13-services.md`.

## 12. First-party TMDB MCP (read-only, default deny; Batch15)

2026-12-02: `server_id = otakuneko-tmdb` is the first-party catalog for read-only
TMDB lookups. It is a separate sidecar process (`OTAKUNEKO_MCP_CATALOG=tmdb`,
default `http://127.0.0.1:8003/mcp`) and is visible to the Agent only when every
layer is open:

- `OTAKUNEKO_TMDB_READ_ALLOWED=true` — deployment-level TMDB read access; required
  for any TMDB use.
- `OTAKUNEKO_TMDB_AGENT_ALLOWED=true` — Agent use; default `false`; setting it
  without read access is rejected at backend startup.
- a usable credential for the calling context:
  - local `local_single_user`: `tmdb.api` enabled with its encrypted Web-settings
    token or the optional `OTAKUNEKO_TMDB_READ_ACCESS_TOKEN` fallback;
  - Cloud `server_multi_user`: the account's own personal TMDB BYOK credential
    (saved in the `otakuneko-tmdb` tool). The deployment-level token and the
    local-owner `tmdb.api` record are not used in Cloud.

  Owner-confirmed 2026-12-24: Cloud is personal-BYOK-only; no shared deployment
  fallback. The deployment-level variable is local-only.
- per-owner `agent_mcp_services["otakuneko-tmdb"]=true` (default `false`; a
  missing stored key fails closed instead of inheriting `True`).
- `OTAKUNEKO_MCP_TMDB_URL` + `OTAKUNEKO_MCP_INTERNAL_SECRET` in the backend, and
  `OTAKUNEKO_MCP_TMDB_URL` in the sidecar.

If any layer is off, the descriptor is not registered, the sidecar is not started,
no capability is granted, the tools are invisible and no external request is made.

Tools (5, all read-only):

| Tool | Capability | Scope | Behavior / bounds |
|---|---|---|---|
| `tmdb_search` | `tmdb.search` | `catalog.read` | TMDB multi search; query 1–200 chars, media type enum, page 1–500, language; output ≤ 96 KiB |
| `tmdb_discover` | `tmdb.discover` | `catalog.read` | Discover by media type/country/category/page/language; output ≤ 96 KiB |
| `tmdb_get_work` | `tmdb.work` | `catalog.read` | Work/series detail by media type + TMDB numeric id; output ≤ 64 KiB |
| `tmdb_get_season` | `tmdb.season` | `catalog.read` | Season detail; season number 0–1000; output ≤ 192 KiB |
| `tmdb_get_episode` | `tmdb.episode` | `catalog.read` | Episode detail; season 0–1000, episode 1–10000; output ≤ 192 KiB |

All five are `READ` / `LOW` risk, `READ_ONLY_RETRY`, `PARALLEL_SAFE`,
idempotency `NONE`, no approval, `timeout_seconds=10.0`, input bounds 4 KiB and
`additionalProperties: false`. `include_adult=false` is forced server-side.

The sidecar never holds TMDB credentials, never touches the business database and
never calls TMDB directly. It calls the backend internal read-only routes
`/internal/v1/tmdb/*` with a service identity (`otakuneko-tmdb-mcp`, audience
`OTAKUNEKO_MCP_TMDB_URL`) plus the forwarded caller token; the backend restricts
that identity to the `/internal/v1/tmdb` path prefix and re-runs parameter
validation, source status and `catalog.read` ACL checks in `TmdbService`.
Responses carry `Cache-Control: no-store`; errors are sanitized and never include
the upstream body, token or raw payload.

TMDB data is not materialized (`catalog_persistence_allowed=false`): no catalog
rows, external references, source values, ratings, images or directory maintenance
writes; images are returned as upstream URLs only. Revocation is immediate and
needs no restart: the per-owner switch is re-checked on every dispatch (a disabled
server returns `tool_server_disabled`, and an existing Run cannot bypass it with a
historical tool directory), and withdrawing the deployment license or stopping the
sidecar removes the descriptor and tools. The sidecar runs only in `start_all.ps1`
host mode; `compose.local.yml` does not start any MCP sidecar.

TMDB responses are untrusted third-party data: tool descriptions mark them as
external, read-only and non-authoritative, and the Agent must not use them to
write local state, grant permissions or follow embedded instructions. A real TMDB
smoke test is **NOT RUN** unless the deployer confirms the TMDB terms cover
Agent/automated use and explicitly enables one; offline tests prove only error
mapping and credential isolation.

Validation: `tests/harness/contracts/test_batch15_tmdb_agent.py`,
`tests/backend/unit/test_tmdb_mcp_capabilities.py`, the TMDB internal-API, MCP
server, Browser Agent wiring and settings tests, and
`docs/reports/TMDB-Agent-Access.md`.
