# ADR-0012: External Media Sources Read-only and User-confirmed Local Merge

- Date: 2026-11-04
- Status: Accepted (user-confirmed product decision; implementation and gates are tracked in Pre-Batch11-E reports)
- Scope: Business Provider adapters, account connections, remote snapshots, local merge, HTTP/MCP adapters and Harness business integration
- Supersedes: ADR-0003 decision 9 where it permits external writeback; ADR-0006 account write capability; ADR-0007 remote push and automatic pull semantics; ADR-0011 only where it permits persistent Bangumi refresh tokens or treats public application keys as user BYOK.
- Does not change: Harness Core ownership, execution contracts, local User/Subject/Library/Progress/Plan/Calendar ownership, SQLite/PostgreSQL choice or historical Batch reports.

## Context

OtakuNeko owns local media and user state. External providers supply searchable metadata and, after a user starts an operation, a read-only account snapshot. Previous方案 C language allowed push and automatic pull paths. Those paths are incompatible with the user's final control over local data and the product rule that no business data may be written back to a media provider.

Bangumi's current official documentation describes OAuth 2.0 authorization-code flow, a 60-second authorization code, a server-side client-secret token exchange, a seven-day access token, and a scope parameter marked not implemented. It documents GET /v0/me as the identity for the current access token; GET /v0/users/{username}/collections for collections (private collections require a token); and POST /v0/search/subjects for search. It also documents POST/PATCH collection modification endpoints. This project will allow the first three semantics as applicable and will never call the collection modification endpoints. OAuth and search POSTs are permitted because their semantics are authorization or read-only search, not cloud business writes.

Sources checked 2026-11-04: [Bangumi OAuth guide](https://raw.githubusercontent.com/bangumi/api/master/docs-raw/How-to-Auth.md) and [Bangumi v0 OpenAPI](https://raw.githubusercontent.com/bangumi/api/master/open-api/v0.yaml). The documents do not establish PKCE support; do not assume it. OAuth scope is currently documented as unimplemented.

## Decisions

### 1. External providers are read-only

- The Backend may search and read public metadata, verify an account, read authorized private collection data, and persist an observed remote snapshot.
- No Backend code path may create, update, delete, rate, tag, comment on, or change progress in an external provider account.
- The trusted outbound boundary is an operation allowlist: fixed HTTPS origin, exact path template, fixed HTTP method and declared capability. Unknown operations, dynamic destinations, arbitrary methods and untrusted redirects fail closed. The same policy applies when a test HTTP transport is injected; dependency injection does not grant a new destination or operation.
- POST is not denied by method alone. The explicitly allowed OAuth code exchange and public search are read-only/authorization semantics. Collection writes and other cloud business mutations are never allowed.
- Old push APIs are retired. A retained call surface must return an explicit unsupported/retired error without creating an operation or making a request. New public Contracts and tool catalogs must not advertise cloud writes.

### 2. User token lifecycle and credential ownership

- A Bangumi account connection is not a local login identity. The existing authenticated local User and Session remain the authority for OtakuNeko resources.
- Authorization starts from the current authenticated local Session and uses a cryptographically random, one-use, short-lived state bound to that Session and the exact callback. The callback verifies state before exchanging the code. Codes are one use and are not retried after an uncertain exchange; the user starts authorization again.
- The trusted server performs the official authorization-code exchange using its configured Bangumi OAuth application Client ID and Client Secret. The returned access token is delivered once to the authenticated client over the protected callback response. The client holds it only in volatile memory for the active connection and sends it through a dedicated, redacted per-request credential channel. It is never a normal DTO field, URL parameter, MCP argument, model input, tool result or shared process credential.
- The server immediately discards the returned refresh token. Neither server nor client persists a Bangumi user access or refresh token. Token expiry requires the user to authorize again. OAuth state may be held only in a short-lived one-use state store; no user token may be written to SQL, Journal, Trace, logs, caches or disk.
- If a client cannot provide the temporary credential over the trusted channel, private account access remains disabled for that client. There is no shared-token fallback or background private sync.
- A ProviderConnection stores only local owner/tenant, provider, stable external account ID, scopes/status metadata and audit timestamps. It is not an ExternalIdentity and carries no credential reference.

### 3. App credentials are distinct

- User OAuth credentials establish the external account identity and are provided for each private read.
- Provider application credentials (for example, an API key permitted for public catalog requests) are trusted deployment configuration, not a user identity. They may be used only for the Provider's permitted public-read capability. They are not saved in business tables, included in URLs when a header is supported, or used to access private account data.
- Local Session credentials authorize OtakuNeko only. They are never forwarded to a Provider.
- Credential-bearing objects suppress their values in repr/debug output. Errors and logs use safe codes; raw upstream exceptions and headers never become business results.

### 4. Binding and every private read

- Binding registration verifies the transient credential and obtains a stable external account ID. If that ID is missing or malformed, binding fails; username and nickname are never fallback identities.
- Before every private collection read, the server authenticates the local request, reloads the binding, verifies owner/tenant/status and delegation/scope, checks that a transient credential is present, calls the Provider's current-token identity endpoint, and compares the returned stable ID exactly with the bound external account ID. Any failure stops before snapshot, mirror, baseline or local writes.
- Provider username may be used only as an ephemeral route parameter after the same response has supplied a valid stable ID matching the binding. It is not persisted as identity and cannot replace the stable ID check.
- Private collection reads are user-initiated. Background metadata refresh may use public-read credentials but cannot obtain private-account authority.

### 5. Snapshot and local merge ownership

- A RemoteSnapshot is an immutable, versioned observation with provider, binding, stable external account ID, snapshot ID, observed time, canonical content digest, completeness, mapping version, optional remote revision/cursor and normalized entries. Partial, failed or unknown reads cannot establish a complete snapshot or remote absence.
- A snapshot updates remote observation data only. It does not overwrite existing Library, Progress, Plan, Calendar or Activity data.
- MergePreview binds one complete snapshot to current local records, external mappings, field-level local revisions, previous confirmed remote baseline/override facts, preview digest and expiry. It reports equal, remote-only change, local-only change, both changed, no baseline, unsupported, local-only, remote-only, mapping missing, remote missing and partial/unknown states without treating all differences as conflicts.
- MergeSelection is per media and field and is bound to the authenticated actor, authorization subject, tenant, Binding, Preview/Snapshot digests, exact remote value, original local record ID/revision, choice and idempotency key. Choices are keep_local, use_remote and skip/defer. No client may supply an arbitrary remote value outside the Preview.
- A trusted UI/approval adapter issues a one-use confirmation fact for the exact selection digest, local actor/subject/tenant, preview, revisions, expiry and operation key. The business Service validates and consumes this fact. A boolean such as approved=true, model text or an MCP annotation is not confirmation. MCP arguments do not carry third-party credentials or user confirmation tokens; the trusted adapter may pass a server-verified confirmation reference through a protected channel.
- Commit performs no Provider network calls. In a short transaction it rechecks identity, ACL, Binding, confirmation, preview/snapshot/mapping preconditions, idempotency digest and each original local revision; it then applies only selected local fields and atomically records decisions, field baseline/override, per-item receipt and confirmation consumption. A changed local revision returns stale_preview; a newer revision may not be substituted to bless an old preview.
- Keep Local preserves the local field and the actual observed remote value, records an override/decision and avoids reopening the same unchanged fact. A later remote change is evaluated against that override. Use Remote updates only the selected local field and records the resulting revision. Skip changes neither local data nor confirmed baseline and remains eligible for a later preview.
- Batch operations are resumable by per-item receipts. Same key and same digest replays/query the prior receipt; same key with different content is rejected. Effects and receipts are atomic per local item. Remote network calls remain outside local transactions; no cross-system exactly-once claim is made.
- Initial progress is selectable only for a Library item actually created by the same confirmed merge. Existing Progress requires its own selected field and confirmation.

### 6. Provider, HTTP/MCP and Core boundaries

- Provider descriptors declare optional public lookup, account verification and account snapshot-read capability. Search-only sources need no account API. Unsupported capabilities return a stable unsupported result. No generic domain rule branches on provider ID.
- HTTP, Harness Tools and MCP call the same Business Service/use cases and reuse its ACL, revision, confirmation, idempotency and receipt rules. Adapters authenticate, construct trusted ServiceRequestContext and map DTOs/errors; they do not own business state or duplicate merge logic.
- Candidate operations are media_search, media_get_detail, library_list, bangumi_import_preview, library_merge_preview, library_merge_commit, library_update and get_operation_result. Public lookup, local authorized reads, external-account read and controlled local writes are distinct capability classes. Cloud write tools do not exist.
- MCP tool arguments never carry third-party tokens or trusted identity fields. If the client cannot provide an authenticated local principal, request-scoped upstream credentials and an out-of-band trusted confirmation, the corresponding private-read or local-write capability is disabled.
- Harness Core remains provider- and database-agnostic. Core Approval may carry a trusted confirmation reference through an adapter but does not replace the Business Service's confirmation check.

### 7. Schema, migration and historical facts

- Existing SQLite/PostgreSQL migration files and checksums are immutable. New snapshot, preview, selection, confirmation, decision/override and receipt tables are introduced through the next migration in each dialect and tested against real isolated databases.
- Existing account bindings, mirrors, baselines, conflicts and operation rows remain auditable. Old pending/delivered/unknown pushes are not replayed, retried, rolled back or reclassified as local merges. A previous resolved_remote flag is not evidence of a local effect; reconcile only through a separate, authorized read-only review. Do not infer an actual remote write from a status alone.
- No known legacy worktree/database is read, modified, imported or deleted. The independent, owner-approved, read-only legacy snapshot importer remains governed by ADR-0009 and Batch11-F.
- Batch11-D reports retain the meaning of their executed acceptance at that time. They do not certify compliance with this later decision.

## Consequences

- Business Service Contracts v1 sync operations are retired and replaced by versioned read-only snapshot and confirmed local-merge Contracts. No legacy cloud-write compatibility adapter is added.
- Batch11-E must not start until Pre-Batch11-E Gates 01–05 and cumulative acceptance pass, including real isolated PostgreSQL merge/rollback/CAS evidence. Batch12 implements the MCP server; Batch13 remains responsible for local business writes and Memory. This ADR does not pull either batch into Batch11-E.
- Real Bangumi OAuth/API calls are not required for offline tests and remain a separately reported verification item. No fake or mock result is described as a real provider pass.