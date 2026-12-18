# Run Permission Modes Design

## Goal

Add three per-Run tool permission modes to the Harness. `manual` routes approval-required calls to the user. `auto` uses a separate reviewer for eligible calls and routes escalation or reviewer failure to the existing approval flow. `full_access` skips per-invocation user approval for the lifetime of the Run.

## Authorization boundary

All tool calls continue through Registry, schema validation, deterministic authorization, the durable invocation path, and the unified Executor. The Run mode changes only the human approval gate. It does not create capabilities, scopes, identity, delegation, or domain resource authority. Deny decisions, invalid identity, missing scope, disabled tools, and business ACL failures remain denials in every mode. A user selects the mode when creating a Run. The trusted application stores it in the Run's immutable authorization snapshot, and recovery uses that same value. A new Run starts with its own selected mode.

`full_access` bypasses the human approval gate and the automatic reviewer for all otherwise-eligible capabilities in that Run, including Native and MCP capabilities. It does not bypass deterministic policy or business-service checks. Operations whose domain contract requires a one-use trusted confirmation remain gated by that domain confirmation until the domain contract is explicitly revised.

## Mode behavior

| Mode | Approval-required capability | Reviewer result | Reviewer failure |
| --- | --- | --- | --- |
| `manual` | Existing human approval | Not called | Not applicable |
| `auto` | Automatic review when eligible | `approve` continues to execution; `escalate` opens human approval | Open human approval |
| `full_access` | Skip per-invocation approval and review | Not called | Not applicable |

Capabilities without a human approval requirement proceed after deterministic policy in all modes. Policy denials cannot be overridden by the reviewer or human approval.

## Automatic reviewer

Define a Core port with a bounded request and structured `approve | escalate` response. The request includes the trusted user task and instructions, current task objective with provenance, tool definition and normalized arguments, risk/effect, impact summary, existing authorization facts, and only relevant domain facts. Sensitive argument fields are redacted before model exposure. The reviewer receives no executor chain-of-thought, unrelated history, credentials, or unrestricted tools.

Reviewer calls consume the Run's model-call and token budget and are journaled with safe metadata. Each decision binds the original invocation, normalized argument digest, resource digest, actor/subject/delegation/tenant, policy version, reviewer identity/version, and expiry. `approve` permits only that invocation. Runtime rechecks the binding and current deterministic policy immediately before dispatch. Invalid output, timeout, unavailable reviewer, or insufficient information becomes `escalate`.

## Human interaction

Reuse the existing chat interaction surface for question, approval, and auto-escalation cards. Preserve distinct question-answer and approval command contracts, receipts, authorization checks, and state transitions. Existing `ask_user` remains a question and never grants tool permission.

## Persistence and compatibility

Add versioned permission-mode data to trusted Run admission and recovery state. Existing Runs without a mode migrate/read as `manual`. Reviewer decisions are durable execution facts and are replay-safe. They do not change the existing ApprovalDecision's authenticated-human meaning. Updating Execution or Journal contracts requires an ADR and contract fixtures before implementation.

## Initial delivery

Use scripted Fake Reviewer and synthetic Native/MCP capabilities first. Verify deterministic deny, manual approval, automatic approval, escalation and failure, full-access lifetime, revocation, binding changes, replay, and restart. Connect a configured production reviewer only after the fake path and budget/persistence contracts pass.

## Business confirmation

Bangumi local merge continues to require its existing preview-bound, one-use business confirmation. A Run permission mode does not mint or replace that confirmation. Any change to that rule requires a separate revision to ADR-0012 and the Business Service confirmation contract.
