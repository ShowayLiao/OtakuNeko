# Host Approval Runbook

Writes are proposed by the model but remain blocked until the Runtime receives a versioned approval command. Host identity and permissions come from trusted configuration; request bodies cannot set a principal, tenant, role, scope, or capability allowlist.

Set `model_profile` to `fake-write` for the offline demonstration. Start the Host, create a session, and start a run. A write run returns `waiting_approval` with `run_id`, `pending_approval_ref`, and `state_version`.

Inspect current state before deciding:

```powershell
uv run --locked python -m harness_host --config .harness-host.json status <session_id>
```

Submit one decision using the exact pending approval and state version:

```powershell
uv run --locked python -m harness_host --config .harness-host.json approve <run_id> <session_id> `
  --approval-id <approval_id> --command-id <unique-command-id> `
  --expected-state-version <state_version> approve
```

Then resume with the original input and original client request ID:

```powershell
uv run --locked python -m harness_host --config .harness-host.json resume <run_id> <session_id> `
  "Write one synthetic record." --request-id <original-client-request-id>
```

Approvals bind to one immutable invocation, owner, policy version, and argument digest. A stale state version or reused command ID with different content is rejected. A refusal or expired approval does not trigger a tool call.

If a resume returns `reconciliation_required`, inspect the run and verify the effect through its authoritative service before submitting reconciliation. Do not issue another Run or invent a new idempotency key to retry an unknown result. See [reconciliation](reconciliation.md).
