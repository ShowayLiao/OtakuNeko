/**
 * Test-only factories for trace-v1 contract objects.
 *
 * Every test builds its input here so the suite never depends on the fixture
 * scenario (which is covered by its own smoke tests) and never touches network
 * or timers.
 */
import type {
  PayloadDescriptor,
  ReplayCursor,
  RunSummary,
  TraceEvent,
  TraceHealth,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import type { SnapshotResponse } from "../api/inspector";

export const SESSION_ID = "sess_test";
export const RUN_ID = "run_test";
export const BASE_MS = Date.parse("2026-11-30T09:00:00.000Z");

export function iso(offsetMs = 0): string {
  return new Date(BASE_MS + offsetMs).toISOString();
}

export function makeRun(overrides: Partial<RunSummary> = {}): RunSummary {
  return {
    run_id: RUN_ID,
    session_id: SESSION_ID,
    run_kind: "agent_turn",
    state_version: 1,
    execution_state: "running",
    created_at: iso(0),
    updated_at: iso(1000),
    started_at: iso(0),
    ended_at: null,
    last_durable_sequence: 1,
    evidence: [],
    ...overrides,
  };
}

export function makeEvent(sequence: number, overrides: Partial<TraceEvent> = {}): TraceEvent {
  return {
    event_id: `ev_${String(sequence).padStart(3, "0")}`,
    run_id: RUN_ID,
    sequence,
    occurred_at: iso(sequence * 1000),
    event_type: "run.started",
    source_schema_version: "1",
    ids: {},
    data: {},
    durability: "durable_fact",
    ...overrides,
  };
}

export function makeOperation(
  operationId: string,
  overrides: Partial<TraceOperation> = {},
): TraceOperation {
  return {
    operation_id: operationId,
    run_id: RUN_ID,
    kind: "model",
    ids: {},
    execution_state: "started",
    evidence: [{ source: "journal_event", run_id: RUN_ID, event_id: "ev_001", sequence: 1 }],
    timing: {
      start_at: iso(0),
      end_at: null,
      duration_ms: null,
      basis: "committed_lifecycle",
      start_evidence: { source: "journal_event", run_id: RUN_ID, event_id: "ev_001", sequence: 1 },
      end_evidence: null,
    },
    facts: {},
    payload_slots: [],
    ...overrides,
  };
}

export function makeRelation(
  relationId: string,
  fromOperationId: string,
  toOperationId: string,
  overrides: Partial<TraceRelation> = {},
): TraceRelation {
  return {
    relation_id: relationId,
    run_id: RUN_ID,
    from_operation_id: fromOperationId,
    to_operation_id: toOperationId,
    kind: "caused",
    evidence: [],
    occurred_at: null,
    ...overrides,
  };
}

export function makeHealth(overrides: Partial<TraceHealth> = {}): TraceHealth {
  return {
    run_id: RUN_ID,
    through_sequence: 1,
    checked_at: iso(1000),
    phase: "ok",
    coverage: "durable_only",
    checked_range: { from_sequence: 1, through_sequence: 1 },
    issues: [],
    ...overrides,
  };
}

export function makePayloadDescriptor(
  slotId: string,
  overrides: Partial<PayloadDescriptor> = {},
): PayloadDescriptor {
  return {
    slot_id: slotId,
    run_id: RUN_ID,
    operation_id: "op_model_1",
    kind: "model_request",
    boundary: "provider_adapter",
    capture_state: "available",
    quality: { redacted: true, truncated: false },
    captured_at: iso(500),
    expires_at: null,
    ...overrides,
  };
}

export function makeCursor(afterSequence: number): ReplayCursor {
  return {
    token: `v1.${RUN_ID}.${afterSequence}`,
    run_id: RUN_ID,
    after_sequence: afterSequence,
    schema_version: "1",
  };
}

export function makeSnapshot(overrides: Partial<SnapshotResponse> = {}): SnapshotResponse {
  const through = overrides.through_sequence ?? 1;
  return {
    schema_version: "1",
    run: makeRun({ last_durable_sequence: through, state_version: through }),
    through_sequence: through,
    resume_cursor: makeCursor(through),
    earliest_sequence: 1,
    events: Array.from({ length: Math.max(1, through) }, (_, index) => makeEvent(index + 1)),
    operations: [makeOperation("op_run")],
    relations: [],
    health: makeHealth({ through_sequence: through, checked_at: iso(1000) }),
    next_page_token: null,
    ...overrides,
  };
}
