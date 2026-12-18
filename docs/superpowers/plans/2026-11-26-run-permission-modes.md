# Run Permission Modes Implementation Plan

> **Worker guidance:** Implement in order. Every permission change starts with a failing contract or security test. Run Python checks only through `backend/.venv` using `uv run --locked`.

**Goal:** Add manual, automatic-review, and per-Run full-access modes across trusted Run admission, tool dispatch, persistence, HTTP, and chat UI.

**Architecture:** The selected mode is captured by trusted Run admission and persisted with Run state for recovery. Runtime routes approval-required invocations to the existing human approval flow, a bounded `ApprovalReviewer` port, or immediate dispatch. Deterministic policy and domain authorization remain mandatory. The reviewer is implemented first as a scripted fake and later configured by the application adapter.

**Technology:** Python 3.12, dataclass/StrEnum contracts, SQLite Journal, pytest, Ruff, mypy, TypeScript/React, Vitest and Playwright.

## File map

- `docs/superpowers/specs/2026-11-26-run-permission-modes-design.md` — accepted design boundary.
- `CONTRACTS.md` and `docs/adr/ADR-0022-run-permission-modes.md` — versioned mode, reviewer decision and execution invariants.
- `backend/src/harness_core/contracts/execution.py` — permission mode and durable Run mode.
- `backend/src/harness_core/contracts/approval_reviewer.py`, `backend/src/harness_core/ports/approval_reviewer.py` — reviewer request/evidence and port.
- `backend/src/harness_core/policy/authorization.py`, `backend/src/harness_core/runtime/engine.py` — mode routing and execution-time policy recheck.
- `backend/src/harness_core/contracts/tools.py` and `backend/src/harness_adapters/state/` — invocation-bound reviewer evidence and persisted Run mode.
- `backend/src/harness_application/sessions/service.py` and `backend/src/otakuneko_backend/agent_http_api.py` — authenticated mode admission and projections.
- `frontend/src/services/agent/client.ts`, `frontend/src/components/chat/` — mode selection and approval interaction presentation.
- `backend/tests/harness/` and `frontend/src/components/chat/` — contract, security, persistence and UI tests.
- `docs/reports/RunPermissionModes.md` — commands, exit codes, scope, and acceptance outcome.

## Ordered tasks

### 1. Freeze the contracts

- [x] Add the `PermissionMode` enum (`manual`, `auto`, `full_access`) and its value tests.
- [x] Extend Run admission and persisted RunState with the selected mode. Read older state without the field as `manual`.
- [x] Add the Reviewer request and `approve | escalate` result contracts. Bind approval facts to Invocation, canonical arguments/resource digests, actor/subject/delegation/tenant, policy/reviewer versions, and expiry.
- [x] Update `CONTRACTS.md`, ADR-0022, and fixtures before changing execution behavior.

### 2. Route calls through the existing Runtime and Executor

- [x] Verify deterministic policy denial still stops all three modes.
- [x] Route `manual` through the current Approval Engine without changing its human-authenticated decision contract.
- [x] Route eligible `auto` calls through an `ApprovalReviewer` port. `escalate`, malformed output, timeout, unavailable reviewer, and insufficient evidence enter the existing human approval flow.
- [x] Let `full_access` skip per-invocation reviewer and human approval for eligible tools during this Run. Keep Registry, schema checks, identity, scope, executor checks, and domain ACLs active.
- [x] Keep ADR-0012's one-use merge confirmation outside Run mode.
- [x] Revalidate reviewer evidence immediately before dispatch and preserve mode during Run recovery.

### 3. Add bounded Reviewer execution

- [x] Implement a scripted fake and conformance tests before any live-model adapter.
- [x] Build reviewer input from a minimal Context Engine snapshot, redact sensitive arguments, omit chain-of-thought/history/memory/tool results, and expose no tools.
- [x] Reserve and settle reviewer calls against the existing Run budget and persist approved evidence with the exact Invocation.
- [x] Add and configure the production Reviewer adapter in the browser Agent composition. The adapter uses the configured ModelGateway through a separate, bounded, tool-free review request.

### 4. Connect API and chat UI

- [x] Accept a mode choice at authenticated Run creation and persist it server-side. A resume request cannot change it.
- [x] Return the persisted mode in safe Run status projections.
- [x] Add a pre-Run selector and visible active-mode indicator.
- [x] Reuse the existing composer card area for approval and AskUser while preserving distinct command APIs.
- [x] Restore the pending card from durable Run status after refresh/recovery.

### 5. Verify and report

- [x] Test Native and MCP Manual/Auto/Full Access paths through Runtime, and HTTP next-Run defaulting to Manual.
- [x] Test deterministic denials, reviewer approve/escalate/failure/timeout, evidence expiry, policy-version invalidation, changed-argument rejection, and replay rejection.
- [x] Crash after a durable model decision, reopen SQLite Journal, and resume the Auto Run through Runtime. Verify the saved mode triggers Reviewer and dispatches the same invocation with persisted evidence.
- [x] Verify the real MediaMergeService rejects missing or forged one-use domain confirmation independently of Run approval.
- [x] Run frontend unit/type checks and the focused UI flow.
- [x] Run the Harness suite and focused locked-environment checks; record exact commands, exit codes, and results in `docs/reports/RunPermissionModes.md`. Four existing PersonalMemory reconciliation failures remain. No repository Batch was specified, so `scripts/check.py --batch ...` was not invoked.
