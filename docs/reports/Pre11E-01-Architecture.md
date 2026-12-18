# Pre-Batch11-E Stage 01 — Architecture and Contract Freeze

- Date: 2026-11-04
- Status: **PASS — Gate 01 only**
- Scope: authoritative business architecture documents and E admission plan; no runtime behavior is claimed.

## Frozen decision

[ADR-0012](../adr/ADR-0012-external-media-readonly-and-local-merge.md) is the current authority for external media operations. Providers may expose public metadata reads, account verification and user-initiated private reads. They may not mutate provider business data. User-selected differences are applied only to local Library/Progress through `Snapshot → Preview → Selection → trusted Confirmation → Commit → Receipt`.

The trusted application exchanges Bangumi authorization codes with its configured application secret. It returns the access token once for volatile client memory and discards the refresh token. Private reads use a protected request-scoped credential and verify `/v0/me` stable account ID against the current binding on every call. Application keys for permitted public reads remain separate trusted deployment configuration and are not user identity. No PKCE or OAuth scope support is assumed where the official documentation does not establish it.

## Documents revised

- Added ADR-0012 and linked it from the migration entry point, backend migration plan, schema, Provider matrix, Service Contracts, MCP Contract and Batch11 plan.
- Added supersession notes to ADR-0003, ADR-0006, ADR-0007 and ADR-0011. Their historical decisions and the Batch11-D report were not rewritten.
- Froze Service Contract v2 and MCP Contract v2 around read-only account access, immutable snapshots, local merge, exact trusted confirmation and local receipts. Retired push, automatic pull and remote operation-query semantics.
- Updated ownership and migration text so HTTP/MCP/Harness Tools call the same business use cases. Updated Batch11-E/12/13/14 admission language; Batch12 remains the MCP server batch and Batch13 keeps local writes/Memory.
- Updated Schema design to preserve migrations 0001–0003 and historical sync facts, and specify a new 0004 SQLite/PostgreSQL Merge migration. This is a design specification, not an implemented migration.
- Updated the Provider matrix with the official Bangumi OAuth/read endpoint review. No user account, token, private collection or API request was used.

## Gate 01 checklist

| Criterion | Result | Evidence |
|---|---|---|
| ADR matches the user-approved product rules and explicitly supersedes prior writeback language | PASS | ADR-0012; supersession notes in ADR-0003/0006/0007/0011 |
| Current Service/MCP contracts do not expose cloud business writes | PASS | Service Contracts v2 §7 and §10; MCP Contract v2 §§3, 7 |
| Local merge objects, revision binding and transaction boundary are specified | PASS | ADR-0012 §5; Service Contracts v2 §7; Schema §13 |
| Credential ownership and app-key distinction are specified | PASS | ADR-0012 §§2–4; Service Contracts v2 §7.1; ADR-0011 supersession note |
| Batch11-E/12/13/14 responsibilities no longer conflict | PASS | Backend migration §7; main plan Pre-E Gates and Batch11-E/12/13 sections |
| Historical reports and applied migrations remain immutable | PASS | Batch11-D report untouched; Schema §§6, 13; plan ledger labels D as historical |

## Verification

- `git diff --check` — exit 0, PASS. Git emitted only line-ending normalization warnings for already modified worktree files.
- Relative Markdown link targets across the Stage 01 authority documents — exit 0, PASS.
- Read-only/retirement/Batch11-E admission anchor scan — PASS; remaining push/writeback references are explicitly historical or describe the prohibition.
- Runtime tests — NOT RUN; Stage 01 changed architecture documentation only.

Official Bangumi references reviewed on 2026-11-04: [OAuth guide](https://raw.githubusercontent.com/bangumi/api/master/docs-raw/How-to-Auth.md) and [v0 OpenAPI](https://raw.githubusercontent.com/bangumi/api/master/open-api/v0.yaml). This review is not a live API or account smoke test.

## Review and next stage

The document review found no remaining active contract that authorizes Provider business writes or scheduled private collection polling. The v1 write paths are explicitly retired; Stage 02 must still prove the runtime transport and legacy internal methods cannot emit a provider mutation.

Gate 01 passes. Proceed to Stage 02. No Batch11-E work has started.
