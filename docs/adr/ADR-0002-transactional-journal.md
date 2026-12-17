# ADR-0002: Transactional SQLite Journal

- **Status:** Accepted
- **Date:** 2026-10-29
- **Related baseline:** [ARCHITECTURE.md](../../ARCHITECTURE.md), [CONTRACTS.md](../../CONTRACTS.md), [ADR-0001](ADR-0001.md)
- **Implementation:** Batch04 in [the Batch01–Batch16 plan](../superpowers/plans/2026-10-28-harness-rebuild-batch01-16.md)

## Context

Batch01–Batch03 established the Journal and Session contracts with process-local implementations. Batch04 needs durable state, event and invocation facts, scoped request deduplication, and transcript repair after process restart. The application Transcript has a different owner and trust boundary from the Runtime Journal, so a shared database transaction would couple those boundaries and imply guarantees SQLite cannot provide across both stores.

## Decision

1. Implement `SQLiteRunJournal` as a file-backed adapter outside `harness_core`. Its versioned schema stores Run state and budget snapshots, durable events, Steps, invocation intents/results, terminal results, cancel receipts, request admission keys, Run owners, and Session active slots. Checkpoints and approvals remain outside this migration until their consumers arrive.
2. Commit RunState CAS, durable event append, Step snapshots, invocation facts, and terminal result facts in one `BEGIN IMMEDIATE` transaction. Any failed write rolls back the entire commit. Enforce unique IDs and per-Run durable sequences in the schema and shared Journal validation.
3. Require and verify `foreign_keys=ON`, `journal_mode=WAL`, and `synchronous=FULL`. Reject unknown schema versions and unsupported durability settings at open. This is a local single-Worker persistence implementation; it does not claim multi-Worker fencing or exactly-once execution.
4. Persist create-request deduplication by `(tenant_id, principal_id, session_id, client_request_id)`, along with Run ownership and the Session active slot. A matching terminal request replays stored facts. A nonterminal Run remains busy after restart; this ADR does not authorize automatic recovery.
5. Keep application Session ownership and raw Transcript entries in a separate application-owned SQLite store. Stable Run-scoped entry IDs make appends idempotent. Persist a successful `FinalAnswer` with the terminal Journal commit so the application service can repair a missing assistant Transcript entry. These writes do not share a transaction.
6. Keep usage unknown as null, and store only the safe usage summary projection. Before persistence, recursively remove ToolResult.output fields whose key names match the reserved sensitive-field list (case-insensitive); the active Run may still use the original normalized ToolResult, while reads after restart return the projection. This is a key-name guard, not a semantic secret scanner for arbitrary string values.
7. Require every terminal `JournalCommit` to carry a `RunResult` matching its Run ID and terminal status. If a create request fails before its first RunState commit, release its active slot but preserve the dedup record; a retry with the same key must atomically reacquire the slot and must be rejected while another Run is active.

## Consequences

- Journal and Transcript survive process restart independently and can be tested without network services or production data.
- A crash between Journal and Transcript writes can leave the Transcript temporarily incomplete; terminal result replay or history retrieval repairs the assistant entry idempotently.
- A nonterminal Run blocks new work for its Session until Batch05 defines and proves recovery or reconciliation behavior.
- A request with no committed RunState retains its dedup record after a failed start. The same key can reacquire the slot only when no different active Run owns the Session, avoiding both a stale slot and overlapping admissions.
- SQLite WAL and synchronous FULL add local disk I/O and lock contention. Deployment remains single-Worker and local-file based.
