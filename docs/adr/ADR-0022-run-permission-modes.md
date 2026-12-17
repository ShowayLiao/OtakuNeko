# ADR-0022: Per-Run Permission Modes and Automatic Review

- **Status:** Proposed
- **Date:** 2026-11-27
- **Contract:** `CONTRACTS.md §1.8`
- **Design:** `docs/superpowers/specs/2026-11-26-run-permission-modes-design.md`
- **Implementation plan:** `docs/superpowers/plans/2026-11-26-run-permission-modes.md`

## Context

The Harness has a deny-by-default deterministic ToolPolicy and an authenticated human Approval flow. Users need a Run-scoped choice between human review, automatic review with escalation, and no per-invocation review. This choice must not become an identity, scope, capability, or domain-resource grant.

## Decision

1. A user selects `manual`, `auto`, or `full_access` when an authenticated Run is admitted. Runtime persists the selection in RunState. Missing values on legacy requests and state restore as `manual`. Resume cannot change the mode and a new Run starts independently.
2. Deterministic Policy remains mandatory in all modes. `manual` routes approval-required invocations to the existing Approval Engine. `auto` calls a separate `ApprovalReviewer` port for eligible invocations. Only `approve` permits dispatch of the exact bound Invocation. `escalate`, malformed output, insufficient evidence, timeout, or reviewer failure routes to human approval. `full_access` bypasses per-invocation human approval and review for otherwise eligible tools within the selected Run.
3. The unified Executor continues to validate current identity, delegation, policy, schema, capability availability, and idempotency before dispatch. Application/domain services remain responsible for resource ACLs.
4. A reviewer decision is a separate durable fact from `ApprovalDecision`. It binds actor/subject/delegation/tenant, Run/Invocation, canonical normalized argument and resource digests, capability/version, policy version, reviewer/version, and expiry. Runtime rechecks the binding and current policy before dispatch.
5. The reviewer receives a bounded, privacy-filtered request derived from trusted task context and the proposed invocation. It has no tools and does not receive chain-of-thought, credentials, unrelated conversation history, or raw provider payload. Reviewer calls consume the Run's existing model-call and token budgets.
6. Human approval UI may share presentation and refresh/recovery affordances with AskUser. Their commands, receipts, and authorization effects remain separate.
7. ADR-0012's one-use field-level confirmation for Bangumi local merge remains required. A Run permission mode cannot mint or replace a domain confirmation.
8. Trusted Hosts may register typed `approval.policy` extensions (ADR-0030, Lifecycle Extension Contract v1). Matching policies run after deterministic authorization and before approval routing. `deny` terminates the invocation in every mode; `require_human_approval` demands an authenticated human decision even under `auto` or `full_access`; abstention preserves the mode's behavior. Policies are constraining only: they cannot grant capabilities, scopes, or delegation, and cannot replace domain confirmations. Policy failure or malformed output is a denial, never an approval. A Host with no registered policy observes the pre-P3 behavior.

## Consequences

- Run admission, RunState serialization, Journal recovery, execution routing, reviewer budgeting, API projection, and the chat UI require coordinated changes.
- Existing Runs and clients retain manual behavior through a default of `manual`.
- `full_access` grants broad autonomy for one Run while preserving deterministic and domain authorization boundaries.
- No live model is needed to test routing. Scripted Reviewer and synthetic Native/MCP tools provide repeatable offline acceptance.

## Acceptance evidence

The ADR can be marked Accepted after contract fixtures and implementation prove mode persistence across restart, no inheritance between Runs, deterministic denials in all modes, reviewer binding and fallback, shared Executor use, and preserved domain confirmation. The report must list actual commands and results.
