/**
 * Deterministic fixture backend for RI4-RI7.
 *
 * Everything here is generated locally: no network, no real backend, no wall
 * clock ordering. The fixture implements the same read-only contract as the
 * future HTTP adapter (api/inspector.ts -> InspectorApi), so RI3/RI9 can swap
 * the transport without touching the store or any view.
 *
 * Scenarios:
 * - sess_demo/run_demo_live:   running run, snapshot at seq 9, then a live tail
 *                              of 12 durable events (approval applied, unknown
 *                              tool outcome + reconciliation, compaction, child
 *                              run, resume, terminal) streamed one by one.
 * - sess_demo/run_graph_240:   finished run with exactly 240 operations and 240
 *                              events (>1 snapshot page) for layout/perf tests.
 * - sess_demo/run_terminal:    finished run with an interrupted op and a
 *                              clock-skew health issue.
 * - sess_demo/run_hidden:      not listed and 404 on detail (indistinguishable
 *                              from nonexistent: no existence disclosure).
 */
import type {
  EvidenceRef,
  HealthIssue,
  OperationKind,
  OperationState,
  PayloadDescriptor,
  PayloadDescriptorListPage,
  RunSummary,
  TraceEvent,
  TraceHealth,
  TraceOperation,
  TraceRelation,
} from "./contract";
import { TRACE_SCHEMA_VERSION } from "./contract";
import {
  InspectorApiError,
  InspectorNotFoundError,
  type EventFrame,
  type EventsPage,
  type EventSubscription,
  type ExportFetchOptions,
  type FetchEventsParams,
  type FetchRunsParams,
  type HealthReport,
  type InspectorApi,
  type PayloadResponse,
  type RunListPage,
  type SnapshotFetchOptions,
  type SnapshotResponse,
  type StreamFrame,
  type SubscribeOptions,
  type TraceExportResponse,
  type WatermarkFrame,
} from "./inspector";

export const DEMO_SESSION_ID = "sess_demo";
export const DEMO_LIVE_RUN_ID = "run_demo_live";
export const DEMO_LARGE_RUN_ID = "run_graph_240";
export const DEMO_TERMINAL_RUN_ID = "run_terminal";
export const DEMO_HIDDEN_RUN_ID = "run_hidden";

const SCHEMA = TRACE_SCHEMA_VERSION;
const CURSOR_PREFIX = "v1";

export function encodeFixtureCursor(runId: string, sequence: number): string {
  return `${CURSOR_PREFIX}.${runId}.${sequence}`;
}

export function decodeFixtureCursor(token: string | null | undefined): { runId: string | null; sequence: number | null } {
  if (!token) return { runId: null, sequence: null };
  const lastDot = token.lastIndexOf(".");
  if (lastDot <= 0) return { runId: null, sequence: null };
  const sequence = Number(token.slice(lastDot + 1));
  const rest = token.slice(0, lastDot);
  const runId = rest.startsWith(`${CURSOR_PREFIX}.`) ? rest.slice(CURSOR_PREFIX.length + 1) : rest;
  return { runId: runId || null, sequence: Number.isFinite(sequence) ? sequence : null };
}

/* ------------------------------------------------------------------ */
/* Builders                                                            */
/* ------------------------------------------------------------------ */

interface EventSpec {
  seq: number;
  seconds: number;
  type: string;
  ids?: Record<string, string>;
  data?: Record<string, unknown>;
}

interface OperationSpec {
  id: string;
  kind: OperationKind;
  state: OperationState;
  ids?: Record<string, string>;
  role?: TraceOperation["role"];
  startSeconds?: number | null;
  endSeconds?: number | null;
  basis?: TraceOperation["timing"]["basis"];
  startSeq?: number | null;
  endSeq?: number | null;
  evidence?: EvidenceRef[];
  facts?: Record<string, string | number | boolean | null>;
  payloadSlots?: PayloadDescriptor[];
  safeCode?: string | null;
  extension?: TraceOperation["extension"];
}

export interface FixtureFrame {
  event: TraceEvent;
  operations: TraceOperation[];
  relations: TraceRelation[];
}

export interface FixtureScenario {
  sessionId: string;
  runId: string;
  run: RunSummary;
  snapshotRun: RunSummary;
  snapshotThrough: number;
  terminalThrough: number;
  earliestSequence: number;
  snapshotHealth: TraceHealth;
  finalHealth: TraceHealth;
  events: TraceEvent[];
  snapshotOperations: TraceOperation[];
  snapshotRelations: TraceRelation[];
  frames: FixtureFrame[];
  payloads: Map<string, PayloadResponse>;
  terminal: boolean;
  pageSize: number;
}

function eventRef(runId: string, event: TraceEvent): EvidenceRef {
  return { source: "journal_event", run_id: runId, event_id: event.event_id, sequence: event.sequence };
}

function makeEvent(runId: string, spec: EventSpec, baseMs: number): TraceEvent {
  return {
    event_id: `evt:${runId}:${spec.seq}`,
    run_id: runId,
    sequence: spec.seq,
    occurred_at: new Date(baseMs + spec.seconds * 1000).toISOString(),
    event_type: spec.type,
    source_schema_version: SCHEMA,
    ids: spec.ids ?? {},
    data: spec.data ?? {},
    durability: "durable_fact",
  };
}

function makeOperation(runId: string, spec: OperationSpec, baseMs: number, eventsBySeq: Map<number, TraceEvent>): TraceOperation {
  const startAt = spec.startSeconds === undefined || spec.startSeconds === null
    ? null
    : new Date(baseMs + spec.startSeconds * 1000).toISOString();
  const endAt = spec.endSeconds === undefined || spec.endSeconds === null
    ? null
    : new Date(baseMs + spec.endSeconds * 1000).toISOString();
  const startEvent = spec.startSeq === undefined || spec.startSeq === null ? null : eventsBySeq.get(spec.startSeq) ?? null;
  const endEvent = spec.endSeq === undefined || spec.endSeq === null ? null : eventsBySeq.get(spec.endSeq) ?? null;
  const durationMs =
    startAt && endAt ? Math.max(0, Date.parse(endAt) - Date.parse(startAt)) : null;
  const evidence: EvidenceRef[] = [...(spec.evidence ?? [])];
  const startEvidence = startEvent ? eventRef(runId, startEvent) : null;
  const endEvidence = endEvent ? eventRef(runId, endEvent) : null;
  if (startEvidence) evidence.push(startEvidence);
  if (endEvidence) evidence.push(endEvidence);
  return {
    operation_id: spec.id,
    run_id: runId,
    kind: spec.kind,
    role: spec.role ?? null,
    ids: spec.ids ?? {},
    execution_state: spec.state,
    evidence,
    timing: {
      start_at: startAt,
      end_at: endAt,
      duration_ms: durationMs,
      basis: spec.basis ?? "committed_lifecycle",
      start_evidence: startEvidence,
      end_evidence: endEvidence,
    },
    extension: spec.extension ?? null,
    safe_code: spec.safeCode ?? null,
    facts: spec.facts ?? {},
    payload_slots: spec.payloadSlots ?? [],
  };
}

function relation(
  runId: string,
  id: string,
  from: string,
  to: string,
  kind: TraceRelation["kind"],
  evidenceEvent: TraceEvent | null,
  extras: Partial<TraceRelation> = {},
): TraceRelation {
  return {
    relation_id: `${runId}:${id}`,
    run_id: runId,
    from_operation_id: from,
    to_operation_id: to,
    kind,
    evidence: evidenceEvent ? [eventRef(runId, evidenceEvent)] : [],
    occurred_at: evidenceEvent?.occurred_at ?? null,
    message_phase: extras.message_phase ?? null,
    boundary: extras.boundary ?? null,
  };
}

function payload(
  runId: string,
  operationId: string,
  slotId: string,
  kind: PayloadDescriptor["kind"],
  boundary: PayloadDescriptor["boundary"],
  captureState: PayloadDescriptor["capture_state"],
  capturedAt: string | null,
  bytes: number | null,
  safeCode: string | null = null,
  quality: PayloadDescriptor["quality"] = { redacted: false, truncated: false },
): PayloadDescriptor {
  return {
    slot_id: slotId,
    run_id: runId,
    operation_id: operationId,
    kind,
    boundary,
    capture_state: captureState,
    quality,
    captured_at: capturedAt,
    expires_at: null,
    safe_code: safeCode,
    byte_count: bytes,
  };
}

function runSummary(partial: Partial<RunSummary> & Pick<RunSummary, "run_id" | "created_at" | "updated_at">): RunSummary {
  return {
    session_id: DEMO_SESSION_ID,
    run_kind: "agent_turn",
    state_version: 1,
    execution_state: "running",
    started_at: null,
    ended_at: null,
    last_durable_sequence: 0,
    safe_error_code: null,
    usage: null,
    evidence: [],
    ...partial,
  };
}

function health(partial: Partial<TraceHealth> & Pick<TraceHealth, "run_id" | "through_sequence" | "checked_at">): TraceHealth {
  return {
    phase: "ok",
    coverage: "durable_only",
    checked_range: { from_sequence: 1, through_sequence: partial.through_sequence },
    issues: [],
    ...partial,
  };
}

function dedupeBy<T>(items: T[], key: (item: T) => string): T[] {
  const seen = new Set<string>();
  const result: T[] = [];
  for (const item of items) {
    const id = key(item);
    if (seen.has(id)) continue;
    seen.add(id);
    result.push(item);
  }
  return result;
}

/** Last-wins merge for projecting scenario frames on top of a snapshot. */
function mergeBy<T>(groups: readonly T[][], key: (item: T) => string): T[] {
  const merged = new Map<string, T>();
  for (const group of groups) for (const item of group) merged.set(key(item), item);
  return [...merged.values()];
}

/* ------------------------------------------------------------------ */
/* Replay prefix projection (V2-2)                                     */
/* ------------------------------------------------------------------ */

function evidenceSequences(evidence: readonly EvidenceRef[]): number[] {
  const sequences: number[] = [];
  for (const ref of evidence) {
    if (ref.source === "journal_event") sequences.push(ref.sequence);
    else if (ref.source === "journal_step" || ref.source === "journal_state") {
      sequences.push(ref.through_sequence);
    }
  }
  return sequences;
}

function operationFirstSequence(operation: TraceOperation): number {
  const sequences = [
    ...evidenceSequences(operation.timing.start_evidence ? [operation.timing.start_evidence] : []),
    ...evidenceSequences(operation.evidence),
  ];
  return sequences.length > 0 ? Math.min(...sequences) : Number.POSITIVE_INFINITY;
}

function relationFirstSequence(relation: TraceRelation): number {
  const sequences = evidenceSequences(relation.evidence);
  return sequences.length > 0 ? Math.min(...sequences) : Number.POSITIVE_INFINITY;
}

interface PrefixProjection {
  run: RunSummary;
  through: number;
  events: TraceEvent[];
  operations: TraceOperation[];
  relations: TraceRelation[];
  health: TraceHealth;
}

/**
 * Projects the fixture scenario at a durable `through` prefix. Only evidence
 * provable in the prefix enters the result; the run summary, health and
 * projections are recomputed rather than sliced by wall clock.
 */
function projectPrefix(scenario: FixtureScenario, requested: number | null): PrefixProjection {
  const through =
    requested === null
      ? scenario.terminalThrough
      : Math.min(Math.max(1, Math.trunc(requested)), scenario.terminalThrough);
  const events = scenario.events.filter((event) => event.sequence <= through);
  const lastEvent = events.at(-1) ?? null;
  const allOperations = mergeBy(
    [scenario.snapshotOperations, ...scenario.frames.map((frame) => frame.operations)],
    (operation) => operation.operation_id,
  );
  const allRelations = mergeBy(
    [scenario.snapshotRelations, ...scenario.frames.map((frame) => frame.relations)],
    (relationItem) => relationItem.relation_id,
  );
  const operations = allOperations.filter(
    (operation) => operationFirstSequence(operation) <= through,
  );
  const knownOperations = new Set(operations.map((operation) => operation.operation_id));
  const relations = allRelations.filter(
    (relation) =>
      relationFirstSequence(relation) <= through &&
      knownOperations.has(relation.from_operation_id) &&
      knownOperations.has(relation.to_operation_id),
  );
  const terminal = through >= scenario.terminalThrough;
  const run: RunSummary = {
    ...scenario.run,
    last_durable_sequence: through,
    updated_at: lastEvent?.occurred_at ?? scenario.run.updated_at,
    ended_at: terminal ? scenario.run.ended_at : null,
    execution_state: terminal ? scenario.run.execution_state : "running",
  };
  const health: TraceHealth = {
    ...scenario.snapshotHealth,
    through_sequence: through,
    checked_at: lastEvent?.occurred_at ?? scenario.snapshotHealth.checked_at,
    checked_range: {
      from_sequence: scenario.earliestSequence,
      through_sequence: through,
    },
    issues: scenario.snapshotHealth.issues.filter((issue) => {
      const from = issue.range?.from_sequence ?? 0;
      return from <= through;
    }),
  };
  return { run, through, events, operations, relations, health };
}


/* ------------------------------------------------------------------ */
/* Demo live scenario                                                  */
/* ------------------------------------------------------------------ */

function buildDemoScenario(): FixtureScenario {
  const runId = DEMO_LIVE_RUN_ID;
  const baseMs = Date.parse("2026-11-30T09:00:00.000Z");
  const eventsBySeq = new Map<number, TraceEvent>();
  const add = (spec: EventSpec): TraceEvent => {
    const event = makeEvent(runId, spec, baseMs);
    eventsBySeq.set(spec.seq, event);
    return event;
  };

  const ev = {
    reserved: add({ seq: 1, seconds: 0, type: "run.reserved", ids: { run_id: runId } }),
    started: add({ seq: 2, seconds: 0.1, type: "run.started", ids: { run_id: runId, step_id: "step_1" } }),
    modelStarted: add({
      seq: 3,
      seconds: 0.2,
      type: "model.started",
      ids: { run_id: runId, model_call_id: "mc_1", step_id: "step_1" },
      data: { model: "main", attempt: 1 },
    }),
    toolIntent: add({
      seq: 4,
      seconds: 1.2,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1", tool: "read_file" },
      data: { tool_name: "read_file" },
    }),
    toolCompleted: add({
      seq: 5,
      seconds: 1.5,
      type: "tool.completed",
      ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1" },
      data: { ok: true },
    }),
    modelCompleted: add({
      seq: 6,
      seconds: 2,
      type: "model.completed",
      ids: { run_id: runId, model_call_id: "mc_1", step_id: "step_1" },
      data: { finish_reason: "tool_calls" },
    }),
    approvalRequested: add({
      seq: 7,
      seconds: 2.1,
      type: "approval.requested",
      ids: { run_id: runId, review_id: "ap_1", step_id: "step_1" },
      data: { reason: "write_file" },
    }),
    reviewStarted: add({
      seq: 8,
      seconds: 3,
      type: "approval.review.started",
      ids: { run_id: runId, review_id: "ap_1", model_call_id: "mc_2", step_id: "step_1" },
    }),
    reviewResolved: add({
      seq: 9,
      seconds: 4,
      type: "approval.review.resolved",
      ids: { run_id: runId, review_id: "ap_1", model_call_id: "mc_2" },
      data: { decision: "approved" },
    }),
    reviewApplied: add({
      seq: 10,
      seconds: 5,
      type: "approval.review.applied",
      ids: { run_id: runId, review_id: "ap_1", invocation_id: "inv_1" },
    }),
    toolIntentUnknown: add({
      seq: 11,
      seconds: 5.1,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1", tool: "write_file" },
      data: { tool_name: "write_file" },
    }),
    toolUnknownOutcome: add({
      seq: 12,
      seconds: 5.2,
      type: "tool.unknown_outcome",
      ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1" },
      data: { reason: "transport_timeout" },
    }),
    toolReconciled: add({
      seq: 13,
      seconds: 6,
      type: "tool.reconciled",
      ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1" },
      data: { result: "applied" },
    }),
    compactionStarted: add({
      seq: 14,
      seconds: 6.2,
      type: "context.compaction.started",
      ids: { run_id: runId, compaction_id: "cmp_1" },
      data: { trigger: "budget" },
    }),
    compactionCompleted: add({
      seq: 15,
      seconds: 7.2,
      type: "context.compaction.completed",
      ids: { run_id: runId, compaction_id: "cmp_1" },
      data: { before_tokens: 12000, after_tokens: 3200 },
    }),
    model2Started: add({
      seq: 16,
      seconds: 7.4,
      type: "model.started",
      ids: { run_id: runId, model_call_id: "mc_3", step_id: "step_2" },
      data: { model: "main", attempt: 1 },
    }),
    model2Completed: add({
      seq: 17,
      seconds: 7.5,
      type: "model.completed",
      ids: { run_id: runId, model_call_id: "mc_3", step_id: "step_2" },
      data: { finish_reason: "stop" },
    }),
    childRequested: add({
      seq: 18,
      seconds: 8,
      type: "child.run.requested",
      ids: { run_id: runId, child_run_id: "child_1", step_id: "step_2" },
      data: { child_kind: "review" },
    }),
    childCompleted: add({
      seq: 19,
      seconds: 9.5,
      type: "child.run.completed",
      ids: { run_id: runId, child_run_id: "child_1" },
      data: { ok: true },
    }),
    resumed: add({
      seq: 20,
      seconds: 9.6,
      type: "run.resumed",
      ids: { run_id: runId, step_id: "step_3" },
      data: { reason: "child_completed", human_wait: "permission" },
    }),
    completed: add({
      seq: 21,
      seconds: 10,
      type: "run.completed",
      ids: { run_id: runId, step_id: "step_3" },
    }),
  };

  const slots = {
    modelRequest: payload(runId, "op:model:mc_1", "slot:mc_1:request", "model_request", "provider_adapter", "available", ev.modelStarted.occurred_at, 2048),
    modelResponse: payload(runId, "op:model:mc_1", "slot:mc_1:response", "model_response", "provider_adapter", "available", ev.modelCompleted.occurred_at, 512),
    toolArgs: payload(runId, "op:tool:inv_1", "slot:inv_1:args", "tool_arguments", "executor", "available", ev.toolIntent.occurred_at, 128),
    toolResult: payload(runId, "op:tool:inv_1", "slot:inv_1:result", "tool_result", "executor", "restricted", ev.toolCompleted.occurred_at, null, "capture_restricted", {
      redacted: true,
      truncated: false,
    }),
    reviewRequest: payload(runId, "op:model:mc_2", "slot:mc_2:request", "model_request", "provider_adapter", "available", ev.reviewStarted.occurred_at, 1024),
  };

  const op = (spec: OperationSpec): TraceOperation => makeOperation(runId, spec, baseMs, eventsBySeq);

  const opRunSnapshot = op({
    id: "op:run:run_demo_live",
    kind: "run",
    state: "started",
    ids: { run_id: runId },
    startSeconds: 0.1,
    startSeq: 2,
  });
  const opContextSnapshot = op({
    id: "op:context:ctx_1",
    kind: "context",
    state: "completed",
    ids: { run_id: runId, step_id: "step_1" },
    startSeconds: 0.2,
    endSeconds: 2,
    startSeq: 3,
    endSeq: 6,
    basis: "step_lifecycle",
  });
  const opModel1Snapshot = op({
    id: "op:model:mc_1",
    kind: "model",
    state: "completed",
    role: { role: "main", model_call_id: "mc_1" },
    ids: { run_id: runId, model_call_id: "mc_1", step_id: "step_1" },
    startSeconds: 0.2,
    endSeconds: 2,
    startSeq: 3,
    endSeq: 6,
    basis: "measured_boundary",
    payloadSlots: [slots.modelRequest, slots.modelResponse],
  });
  const opTool1Snapshot = op({
    id: "op:tool:inv_1",
    kind: "tool",
    state: "completed",
    ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1", tool: "read_file" },
    startSeconds: 1.2,
    endSeconds: 1.5,
    startSeq: 4,
    endSeq: 5,
    basis: "measured_boundary",
    facts: { tool: "read_file", attempt: 1 },
    payloadSlots: [slots.toolArgs, slots.toolResult],
  });
  const opModel2Snapshot = op({
    id: "op:model:mc_2",
    kind: "model",
    state: "completed",
    role: { role: "review", model_call_id: "mc_2" },
    ids: { run_id: runId, model_call_id: "mc_2", step_id: "step_1" },
    startSeconds: 3,
    endSeconds: 4,
    startSeq: 8,
    endSeq: 9,
    basis: "measured_boundary",
    payloadSlots: [slots.reviewRequest],
  });
  const opApprovalSnapshot = op({
    id: "op:approval:ap_1",
    kind: "approval_wait",
    state: "waiting",
    ids: { run_id: runId, review_id: "ap_1", step_id: "step_1" },
    startSeconds: 2.1,
    startSeq: 7,
  });

  const snapshotOperations = [
    opRunSnapshot,
    opContextSnapshot,
    opModel1Snapshot,
    opTool1Snapshot,
    opModel2Snapshot,
    opApprovalSnapshot,
  ];

  const snapshotRelations: TraceRelation[] = [
    relation(runId, "contains:run:ctx", "op:run:run_demo_live", "op:context:ctx_1", "contains", ev.modelStarted),
    relation(runId, "contains:run:mc1", "op:run:run_demo_live", "op:model:mc_1", "contains", ev.modelStarted),
    relation(runId, "context_input:ctx:mc1", "op:context:ctx_1", "op:model:mc_1", "context_input", ev.modelStarted),
    relation(runId, "caused:mc1:inv1", "op:model:mc_1", "op:tool:inv_1", "caused", ev.toolIntent),
    relation(runId, "contains:run:inv1", "op:run:run_demo_live", "op:tool:inv_1", "contains", ev.toolIntent),
    relation(runId, "requested_wait:run:ap1", "op:run:run_demo_live", "op:approval:ap_1", "requested_wait", ev.approvalRequested),
    relation(runId, "contains:run:mc2", "op:run:run_demo_live", "op:model:mc_2", "contains", ev.reviewStarted),
    relation(runId, "reviewed:mc2:mc1", "op:model:mc_2", "op:model:mc_1", "reviewed", ev.reviewResolved),
    relation(runId, "exchange:mc1:request_handoff", "op:run:run_demo_live", "op:model:mc_1", "exchange", ev.modelStarted, {
      message_phase: "request_handoff",
      boundary: "provider_adapter",
    }),
    relation(runId, "exchange:mc1:response_opened", "op:model:mc_1", "op:run:run_demo_live", "exchange", ev.modelStarted, {
      message_phase: "response_opened",
      boundary: "provider_adapter",
    }),
    relation(runId, "exchange:mc1:response_terminal", "op:model:mc_1", "op:run:run_demo_live", "exchange", ev.modelCompleted, {
      message_phase: "response_terminal",
      boundary: "provider_adapter",
    }),
  ];

  // --- streamed frames after the snapshot watermark (seq 10..21) -----
  const frames: FixtureFrame[] = [];
  const frame = (event: TraceEvent, operations: TraceOperation[], relations: TraceRelation[]): void => {
    frames.push({ event, operations, relations });
  };

  const opApprovalDone = op({
    id: "op:approval:ap_1",
    kind: "approval_wait",
    state: "completed",
    ids: { run_id: runId, review_id: "ap_1", step_id: "step_1" },
    startSeconds: 2.1,
    endSeconds: 5,
    startSeq: 7,
    endSeq: 10,
  });
  frame(ev.reviewApplied, [opApprovalDone], [
    relation(runId, "resolved_wait:ap1:run", "op:approval:ap_1", "op:run:run_demo_live", "resolved_wait", ev.reviewApplied),
  ]);

  const opTool2Intent = op({
    id: "op:tool:inv_2",
    kind: "tool",
    state: "started",
    ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1", tool: "write_file" },
    startSeconds: 5.1,
    startSeq: 11,
    basis: "measured_boundary",
    facts: { tool: "write_file", attempt: 1 },
  });
  frame(ev.toolIntentUnknown, [opTool2Intent], [
    relation(runId, "contains:run:inv2", "op:run:run_demo_live", "op:tool:inv_2", "contains", ev.toolIntentUnknown),
    relation(runId, "caused:mc1:inv2", "op:model:mc_1", "op:tool:inv_2", "caused", ev.toolIntentUnknown),
  ]);

  const opTool2Unknown = op({
    id: "op:tool:inv_2",
    kind: "tool",
    state: "unknown_outcome",
    ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1", tool: "write_file" },
    startSeconds: 5.1,
    startSeq: 11,
    basis: "measured_boundary",
    facts: { tool: "write_file", attempt: 1, effect: "unknown" },
    safeCode: "transport_timeout",
  });
  frame(ev.toolUnknownOutcome, [opTool2Unknown], []);

  const opReconciliation = op({
    id: "op:reconciliation:rec_1",
    kind: "reconciliation_wait",
    state: "resolved",
    ids: { run_id: runId, invocation_id: "inv_2" },
    startSeconds: null,
    endSeconds: 6,
    endSeq: 13,
    basis: "unknown",
    evidence: [{ source: "journal_state", run_id: runId, state_version: 4, through_sequence: 13 }],
  });
  const opTool2Reconciled = op({
    id: "op:tool:inv_2",
    kind: "tool",
    state: "resolved",
    ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1", tool: "write_file" },
    startSeconds: 5.1,
    endSeconds: 6,
    startSeq: 11,
    endSeq: 13,
    basis: "measured_boundary",
    facts: { tool: "write_file", attempt: 1, effect: "applied" },
  });
  frame(ev.toolReconciled, [opTool2Reconciled, opReconciliation], [
    relation(runId, "reconciles:rec:inv2", "op:reconciliation:rec_1", "op:tool:inv_2", "reconciles", ev.toolReconciled),
    relation(runId, "contains:run:rec", "op:run:run_demo_live", "op:reconciliation:rec_1", "contains", ev.toolReconciled),
  ]);

  const opCompaction = op({
    id: "op:compaction:cmp_1",
    kind: "compaction",
    state: "completed",
    ids: { run_id: runId, compaction_id: "cmp_1" },
    startSeconds: 6.2,
    endSeconds: 7.2,
    startSeq: 14,
    endSeq: 15,
    basis: "committed_lifecycle",
    facts: { trigger: "budget", before_tokens: 12000, after_tokens: 3200 },
  });
  frame(ev.compactionStarted, [op({ ...specCompaction(14) })], [
    relation(runId, "contains:run:cmp", "op:run:run_demo_live", "op:compaction:cmp_1", "contains", ev.compactionStarted),
  ]);
  frame(ev.compactionCompleted, [opCompaction], []);

  const opModel3Started = op({
    id: "op:model:mc_3",
    kind: "model",
    state: "started",
    role: { role: "main", model_call_id: "mc_3" },
    ids: { run_id: runId, model_call_id: "mc_3", step_id: "step_2" },
    startSeconds: 7.4,
    startSeq: 16,
    basis: "measured_boundary",
  });
  const opModel3 = op({
    id: "op:model:mc_3",
    kind: "model",
    state: "completed",
    role: { role: "main", model_call_id: "mc_3" },
    ids: { run_id: runId, model_call_id: "mc_3", step_id: "step_2" },
    startSeconds: 7.4,
    endSeconds: 7.5,
    startSeq: 16,
    endSeq: 17,
    basis: "measured_boundary",
  });
  frame(ev.model2Started, [opModel3Started], [
    relation(runId, "contains:run:mc3", "op:run:run_demo_live", "op:model:mc_3", "contains", ev.model2Started),
    relation(runId, "exchange:mc3:request_handoff", "op:run:run_demo_live", "op:model:mc_3", "exchange", ev.model2Started, {
      message_phase: "request_handoff",
      boundary: "provider_adapter",
    }),
  ]);
  frame(ev.model2Completed, [opModel3], [
    relation(runId, "exchange:mc3:response_terminal", "op:model:mc_3", "op:run:run_demo_live", "exchange", ev.model2Completed, {
      message_phase: "response_terminal",
      boundary: "provider_adapter",
    }),
  ]);

  const opChild = op({
    id: "op:child:child_1",
    kind: "child_wait",
    state: "waiting",
    ids: { run_id: runId, child_run_id: "child_1", step_id: "step_2" },
    startSeconds: 8,
    startSeq: 18,
  });
  frame(ev.childRequested, [opChild], [
    relation(runId, "child_of:child:run", "op:child:child_1", "op:run:run_demo_live", "child_of", ev.childRequested),
    relation(runId, "requested_wait:run:child", "op:run:run_demo_live", "op:child:child_1", "requested_wait", ev.childRequested),
    relation(runId, "contains:run:child", "op:run:run_demo_live", "op:child:child_1", "contains", ev.childRequested),
  ]);

  const opChildDone = op({
    id: "op:child:child_1",
    kind: "child_wait",
    state: "completed",
    ids: { run_id: runId, child_run_id: "child_1", step_id: "step_2" },
    startSeconds: 8,
    endSeconds: 9.5,
    startSeq: 18,
    endSeq: 19,
  });
  frame(ev.childCompleted, [opChildDone], [
    relation(runId, "resolved_wait:child:run", "op:child:child_1", "op:run:run_demo_live", "resolved_wait", ev.childCompleted),
  ]);

  const opUserWait = op({
    id: "op:wait:user_1",
    kind: "user_input_wait",
    state: "waiting",
    ids: { run_id: runId, step_id: "step_3" },
    startSeconds: 9.6,
    startSeq: 20,
    basis: "step_lifecycle",
  });
  frame(ev.resumed, [opUserWait], [
    relation(runId, "resumes:child:run", "op:child:child_1", "op:run:run_demo_live", "resumes", ev.resumed),
    relation(runId, "requested_wait:run:user", "op:run:run_demo_live", "op:wait:user_1", "requested_wait", ev.resumed),
    relation(runId, "contains:run:user", "op:run:run_demo_live", "op:wait:user_1", "contains", ev.resumed),
  ]);

  const opRunDone = op({
    id: "op:run:run_demo_live",
    kind: "run",
    state: "completed",
    ids: { run_id: runId },
    startSeconds: 0.1,
    endSeconds: 10,
    startSeq: 2,
    endSeq: 21,
  });
  frame(ev.completed, [opRunDone], []);

  const snapshotRun = runSummary({
    run_id: runId,
    state_version: 3,
    execution_state: "running",
    created_at: new Date(baseMs).toISOString(),
    updated_at: new Date(baseMs + 4.2 * 1000).toISOString(),
    started_at: new Date(baseMs + 0.1 * 1000).toISOString(),
    last_durable_sequence: 9,
    evidence: [eventRef(runId, ev.reviewResolved)],
  });

  const finalRun = runSummary({
    run_id: runId,
    state_version: 5,
    execution_state: "succeeded",
    created_at: new Date(baseMs).toISOString(),
    updated_at: new Date(baseMs + 10.5 * 1000).toISOString(),
    started_at: new Date(baseMs + 0.1 * 1000).toISOString(),
    ended_at: new Date(baseMs + 10 * 1000).toISOString(),
    last_durable_sequence: 21,
    usage: { input_tokens: 18240, output_tokens: 2103, total_tokens: 20343 },
    evidence: [eventRef(runId, ev.completed)],
  });

  const finalHealth = health({
    run_id: runId,
    through_sequence: 21,
    checked_at: new Date(baseMs + 11 * 1000).toISOString(),
    phase: "degraded",
    checked_range: { from_sequence: 1, through_sequence: 21 },
    issues: [
      {
        code: "missing_terminal",
        severity: "warning",
        range: { from_sequence: 20, through_sequence: 21 },
        evidence: [eventRef(runId, ev.resumed)],
      },
    ],
  });

  const payloads = new Map<string, PayloadResponse>();
  payloads.set(slots.modelRequest.slot_id, {
    descriptor: slots.modelRequest,
    body: { encoding: "json", content: { messages: 3, tools: 2, model: "main" } },
  });
  payloads.set(slots.modelResponse.slot_id, {
    descriptor: slots.modelResponse,
    body: { encoding: "json", content: { finish_reason: "tool_calls", tool_calls: 1 } },
  });
  payloads.set(slots.toolArgs.slot_id, {
    descriptor: slots.toolArgs,
    body: { encoding: "json", content: { path: "README.md", max_bytes: 4096 } },
  });
  payloads.set(slots.toolResult.slot_id, { descriptor: slots.toolResult, body: null });
  payloads.set(slots.reviewRequest.slot_id, {
    descriptor: slots.reviewRequest,
    body: { encoding: "json", content: { messages: 5, purpose: "approval_review" } },
  });

  return {
    sessionId: DEMO_SESSION_ID,
    runId,
    run: finalRun,
    snapshotRun,
    snapshotThrough: 9,
    terminalThrough: 21,
    earliestSequence: 1,
    snapshotHealth: health({
      run_id: runId,
      through_sequence: 9,
      checked_at: new Date(baseMs + 4.3 * 1000).toISOString(),
    }),
    finalHealth,
    events: [...eventsBySeq.values()].sort((a, b) => a.sequence - b.sequence),
    snapshotOperations,
    snapshotRelations,
    frames,
    payloads,
    terminal: true,
    pageSize: 200,
  };

  function specCompaction(seq: number): OperationSpec {
    return {
      id: "op:compaction:cmp_1",
      kind: "compaction",
      state: "started",
      ids: { run_id: runId, compaction_id: "cmp_1" },
      startSeconds: 6.2,
      startSeq: seq,
      basis: "committed_lifecycle",
    };
  }
}

/* ------------------------------------------------------------------ */
/* 240-node graph scenario                                             */
/* ------------------------------------------------------------------ */

function buildLargeScenario(): FixtureScenario {
  const runId = DEMO_LARGE_RUN_ID;
  const baseMs = Date.parse("2026-11-29T08:00:00.000Z");
  const eventsBySeq = new Map<number, TraceEvent>();
  const events: TraceEvent[] = [];
  const operations: TraceOperation[] = [];
  const relations: TraceRelation[] = [];

  const addEvent = (spec: EventSpec): TraceEvent => {
    const event = makeEvent(runId, spec, baseMs);
    eventsBySeq.set(spec.seq, event);
    events.push(event);
    return event;
  };

  addEvent({ seq: 1, seconds: 0, type: "run.reserved", ids: { run_id: runId } });
  addEvent({ seq: 2, seconds: 0.1, type: "run.started", ids: { run_id: runId } });

  const pad = (value: number): string => String(value).padStart(3, "0");
  const pairs = 119;
  let seq = 3;
  for (let i = 0; i < pairs; i += 1) {
    const stepId = `step_${pad(i)}`;
    const modelCallId = `mc_${pad(i)}`;
    const invocationId = `inv_${pad(i)}`;
    const modelSeq = seq;
    const modelEvent = addEvent({
      seq: modelSeq,
      seconds: 1 + i * 2,
      type: "model.started",
      ids: { run_id: runId, model_call_id: modelCallId, step_id: stepId },
      data: { model: i % 7 === 0 ? "review" : "main", attempt: 1 },
    });
    seq += 1;
    const toolSeq = seq;
    const toolEvent = addEvent({
      seq: toolSeq,
      seconds: 1.8 + i * 2,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: invocationId, step_id: stepId, tool: i % 2 === 0 ? "read_file" : "search" },
      data: { tool_name: i % 2 === 0 ? "read_file" : "search" },
    });
    seq += 1;

    operations.push(
      makeOperation(
        runId,
        {
          id: `op:large:model:${pad(i)}`,
          kind: "model",
          state: "completed",
          role: { role: i % 7 === 0 ? "review" : "main", model_call_id: modelCallId },
          ids: { run_id: runId, model_call_id: modelCallId, step_id: stepId },
          startSeconds: 1 + i * 2,
          endSeconds: 2.5 + i * 2,
          startSeq: modelSeq,
          endSeq: toolSeq,
          basis: "measured_boundary",
        },
        baseMs,
        eventsBySeq,
      ),
      makeOperation(
        runId,
        {
          id: `op:large:tool:${pad(i)}`,
          kind: "tool",
          state: "completed",
          ids: { run_id: runId, invocation_id: invocationId, step_id: stepId, tool: i % 2 === 0 ? "read_file" : "search" },
          startSeconds: 1.8 + i * 2,
          endSeconds: 3.1 + i * 2,
          startSeq: toolSeq,
          endSeq: toolSeq,
          basis: "measured_boundary",
          facts: { tool: i % 2 === 0 ? "read_file" : "search", attempt: 1 },
        },
        baseMs,
        eventsBySeq,
      ),
    );
    relations.push(
      relation(runId, `large:contains:model:${pad(i)}`, `op:large:run`, `op:large:model:${pad(i)}`, "contains", modelEvent),
      relation(runId, `large:caused:${pad(i)}`, `op:large:model:${pad(i)}`, `op:large:tool:${pad(i)}`, "caused", toolEvent),
    );
  }

  const waitEvent = addEvent({
    seq,
    seconds: 239.5,
    type: "user_input.requested",
    ids: { run_id: runId, step_id: "step_wait" },
    data: { reason: "permission" },
  });
  const waitSeq = seq;
  seq += 1;
  const completedEvent = addEvent({ seq, seconds: 240, type: "run.completed", ids: { run_id: runId } });
  seq += 1;

  operations.push(
    makeOperation(
      runId,
      {
        id: "op:large:run",
        kind: "run",
        state: "completed",
        ids: { run_id: runId },
        startSeconds: 0.1,
        endSeconds: 240,
        startSeq: 2,
        endSeq: completedEvent.sequence,
      },
      baseMs,
      eventsBySeq,
    ),
    makeOperation(
      runId,
      {
        id: "op:large:wait",
        kind: "user_input_wait",
        state: "waiting",
        ids: { run_id: runId, step_id: "step_wait" },
        startSeconds: 239.5,
        startSeq: waitSeq,
        basis: "step_lifecycle",
      },
      baseMs,
      eventsBySeq,
    ),
  );
  relations.push(
    relation(runId, "large:contains:run:wait", "op:large:run", "op:large:wait", "requested_wait", waitEvent),
  );

  const created = new Date(baseMs).toISOString();
  const finalRun = runSummary({
    run_id: runId,
    state_version: 2,
    execution_state: "succeeded",
    created_at: created,
    updated_at: new Date(baseMs + 240_500).toISOString(),
    started_at: new Date(baseMs + 100).toISOString(),
    ended_at: new Date(baseMs + 240_000).toISOString(),
    last_durable_sequence: completedEvent.sequence,
    evidence: [eventRef(runId, completedEvent)],
  });

  return {
    sessionId: DEMO_SESSION_ID,
    runId,
    run: finalRun,
    snapshotRun: finalRun,
    snapshotThrough: completedEvent.sequence,
    terminalThrough: completedEvent.sequence,
    earliestSequence: 1,
    snapshotHealth: health({
      run_id: runId,
      through_sequence: completedEvent.sequence,
      checked_at: new Date(baseMs + 241_000).toISOString(),
      phase: "degraded",
      checked_range: { from_sequence: 1, through_sequence: completedEvent.sequence },
      issues: [
        {
          code: "missing_terminal",
          severity: "warning",
          evidence: [eventRef(runId, waitEvent)],
        },
      ],
    }),
    finalHealth: health({
      run_id: runId,
      through_sequence: completedEvent.sequence,
      checked_at: new Date(baseMs + 241_000).toISOString(),
    }),
    events,
    snapshotOperations: operations,
    snapshotRelations: relations,
    frames: [],
    payloads: new Map(),
    terminal: true,
    pageSize: 200,
  };
}

/* ------------------------------------------------------------------ */
/* Terminal replay scenario                                            */
/* ------------------------------------------------------------------ */

function buildTerminalScenario(): FixtureScenario {
  const runId = DEMO_TERMINAL_RUN_ID;
  const baseMs = Date.parse("2026-11-28T06:30:00.000Z");
  const eventsBySeq = new Map<number, TraceEvent>();
  const add = (spec: EventSpec): TraceEvent => {
    const event = makeEvent(runId, spec, baseMs);
    eventsBySeq.set(spec.seq, event);
    return event;
  };

  add({ seq: 1, seconds: 0, type: "run.reserved", ids: { run_id: runId } });
  add({ seq: 2, seconds: 0.2, type: "run.started", ids: { run_id: runId, step_id: "step_1" } });
  const modelStarted = add({
    seq: 3,
    seconds: 0.3,
    type: "model.started",
    ids: { run_id: runId, model_call_id: "mc_1", step_id: "step_1" },
  });
  add({
    seq: 4,
    seconds: 2.2,
    type: "model.completed",
    ids: { run_id: runId, model_call_id: "mc_1", step_id: "step_1" },
    data: { finish_reason: "stop" },
  });
  const toolIntent = add({
    seq: 5,
    seconds: 2.4,
    type: "tool.intent",
    ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1", tool: "write_file" },
    data: { tool_name: "write_file" },
  });
  const interrupted = add({
    seq: 6,
    seconds: 3,
    type: "run.interrupted",
    ids: { run_id: runId, reason: "worker_restarted" },
  });

  const op = (spec: OperationSpec): TraceOperation => makeOperation(runId, spec, baseMs, eventsBySeq);
  const operations = [
    op({
      id: "op:terminal:run",
      kind: "run",
      state: "interrupted",
      ids: { run_id: runId },
      startSeconds: 0.2,
      startSeq: 2,
    }),
    op({
      id: "op:terminal:model",
      kind: "model",
      state: "completed",
      role: { role: "main", model_call_id: "mc_1" },
      ids: { run_id: runId, model_call_id: "mc_1", step_id: "step_1" },
      startSeconds: 0.3,
      endSeconds: 2.2,
      startSeq: 3,
      endSeq: 4,
      basis: "measured_boundary",
    }),
    op({
      id: "op:terminal:tool",
      kind: "tool",
      state: "interrupted",
      ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1", tool: "write_file" },
      startSeconds: 2.4,
      startSeq: 5,
      basis: "measured_boundary",
      facts: { tool: "write_file", attempt: 1 },
      safeCode: "worker_restarted",
    }),
  ];

  const relations = [
    relation(runId, "contains:run:model", "op:terminal:run", "op:terminal:model", "contains", modelStarted),
    relation(runId, "contains:run:tool", "op:terminal:run", "op:terminal:tool", "contains", toolIntent),
    relation(runId, "caused:model:tool", "op:terminal:model", "op:terminal:tool", "caused", toolIntent),
  ];

  const run = runSummary({
    run_id: runId,
    state_version: 2,
    execution_state: "interrupted",
    created_at: new Date(baseMs).toISOString(),
    updated_at: new Date(baseMs + 3_000).toISOString(),
    started_at: new Date(baseMs + 200).toISOString(),
    ended_at: new Date(baseMs + 3_000).toISOString(),
    last_durable_sequence: 6,
    evidence: [eventRef(runId, interrupted)],
  });

  const issues: HealthIssue[] = [
    {
      code: "incomplete_operation",
      severity: "warning",
      range: { from_sequence: 5, through_sequence: 6 },
      evidence: [eventRef(runId, toolIntent), eventRef(runId, interrupted)],
    },
    {
      code: "clock_skew",
      severity: "info",
      evidence: [eventRef(runId, modelStarted)],
    },
  ];

  return {
    sessionId: DEMO_SESSION_ID,
    runId,
    run,
    snapshotRun: run,
    snapshotThrough: 6,
    terminalThrough: 6,
    earliestSequence: 1,
    snapshotHealth: health({
      run_id: runId,
      through_sequence: 6,
      checked_at: new Date(baseMs + 4_000).toISOString(),
      phase: "incomplete",
      issues,
    }),
    finalHealth: health({
      run_id: runId,
      through_sequence: 6,
      checked_at: new Date(baseMs + 4_000).toISOString(),
      phase: "incomplete",
      issues,
    }),
    events: [...eventsBySeq.values()].sort((a, b) => a.sequence - b.sequence),
    snapshotOperations: operations,
    snapshotRelations: relations,
    frames: [],
    payloads: new Map(),
    terminal: true,
    pageSize: 200,
  };
}

/* ------------------------------------------------------------------ */
/* V2-0 acceptance samples                                             */
/* ------------------------------------------------------------------ */

/**
 * V2-0 deterministic acceptance sample: an 80s terminal run with a 46.1s tool
 * (57.625% of the logical axis), a short tool, a failed tool plus retry, an
 * approval wait, a compaction, a child-run wait, an untimed context operation
 * and a mix of payload capture states. Multi-page snapshot (pageSize 5).
 */
export const ACCEPTANCE_RUN_ID = "run_acceptance";
export const ACCEPTANCE_CHILD_RUN_ID = "run_acceptance_child";
const ACCEPTANCE_BASE_MS = Date.parse("2026-11-30T10:00:00.000Z");

function buildAcceptanceScenario(): FixtureScenario {
  const runId = ACCEPTANCE_RUN_ID;
  const baseMs = ACCEPTANCE_BASE_MS;
  const eventsBySeq = new Map<number, TraceEvent>();
  const add = (spec: EventSpec): TraceEvent => {
    const event = makeEvent(runId, spec, baseMs);
    eventsBySeq.set(spec.seq, event);
    return event;
  };

  const ev = {
    started: add({ seq: 1, seconds: 0, type: "run.started", ids: { run_id: runId, step_id: "step_1" } }),
    modelStarted: add({
      seq: 2,
      seconds: 0.1,
      type: "model.started",
      ids: { run_id: runId, model_call_id: "mc_main", step_id: "step_1" },
      data: { model: "main", attempt: 1 },
    }),
    shortIntent: add({
      seq: 3,
      seconds: 0.3,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1", model_call_id: "mc_main", tool: "read_file" },
      data: { tool_name: "read_file" },
    }),
    shortCompleted: add({
      seq: 4,
      seconds: 0.6,
      type: "tool.completed",
      ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1" },
      data: { ok: true, latency_ms: 200 },
    }),
    modelCompleted: add({
      seq: 5,
      seconds: 1.5,
      type: "model.completed",
      ids: { run_id: runId, model_call_id: "mc_main", step_id: "step_1" },
      data: { finish_reason: "tool_calls", latency_ms: 1200 },
    }),
    slowIntent: add({
      seq: 6,
      seconds: 2,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1", model_call_id: "mc_main", tool: "bash" },
      data: { tool_name: "bash" },
    }),
    slowCompleted: add({
      seq: 7,
      seconds: 48.1,
      type: "tool.completed",
      ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1" },
      data: { ok: true, latency_ms: 46100 },
    }),
    model2Started: add({
      seq: 8,
      seconds: 50,
      type: "model.started",
      ids: { run_id: runId, model_call_id: "mc_second", step_id: "step_2" },
      data: { model: "main", attempt: 1 },
    }),
    failIntent: add({
      seq: 9,
      seconds: 51,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_3", step_id: "step_2", model_call_id: "mc_second", tool: "write_file" },
      data: { tool_name: "write_file", attempt: 1 },
    }),
    toolFailed: add({
      seq: 10,
      seconds: 52,
      type: "tool.failed",
      ids: { run_id: runId, invocation_id: "inv_3", step_id: "step_2" },
      data: { latency_ms: 800, error_category: "permission_denied" },
    }),
    retryIntent: add({
      seq: 11,
      seconds: 53,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_4", step_id: "step_2", model_call_id: "mc_second", tool: "write_file" },
      data: { tool_name: "write_file", attempt: 2 },
    }),
    retryCompleted: add({
      seq: 12,
      seconds: 54,
      type: "tool.completed",
      ids: { run_id: runId, invocation_id: "inv_4", step_id: "step_2" },
      data: { ok: true, latency_ms: 900 },
    }),
    model2Completed: add({
      seq: 13,
      seconds: 55,
      type: "model.completed",
      ids: { run_id: runId, model_call_id: "mc_second", step_id: "step_2" },
      data: { finish_reason: "stop", latency_ms: 3000 },
    }),
    approvalRequested: add({
      seq: 14,
      seconds: 56,
      type: "approval.requested",
      ids: { run_id: runId, review_id: "ap_1", invocation_id: "inv_5", step_id: "step_2" },
      data: { reason: "write_file" },
    }),
    approvalResolved: add({
      seq: 15,
      seconds: 58,
      type: "approval.resolved",
      ids: { run_id: runId, review_id: "ap_1" },
      data: { decision: "approved" },
    }),
    compaction: add({
      seq: 16,
      seconds: 60,
      type: "context.compaction.completed",
      ids: { run_id: runId, compaction_id: "cmp_1" },
      data: { strategy: "summarize", before_tokens: 12000, after_tokens: 3000, duration_ms: 450 },
    }),
    childRequested: add({
      seq: 17,
      seconds: 65,
      type: "child.run.requested",
      ids: { run_id: runId, child_run_id: ACCEPTANCE_CHILD_RUN_ID, step_id: "step_2" },
      data: { child_kind: "review" },
    }),
    childCompleted: add({
      seq: 18,
      seconds: 70,
      type: "child.run.completed",
      ids: { run_id: runId, child_run_id: ACCEPTANCE_CHILD_RUN_ID },
      data: { ok: true },
    }),
    completed: add({
      seq: 19,
      seconds: 80,
      type: "run.completed",
      ids: { run_id: runId, step_id: "step_2" },
    }),
  };

  const slots = {
    modelRequest: payload(runId, "op:model:mc_main", "slot:mc_main:request", "model_request", "provider_adapter", "available", ev.modelStarted.occurred_at, 2048),
    modelResponse: payload(runId, "op:model:mc_main", "slot:mc_main:response", "model_response", "provider_adapter", "available", ev.modelCompleted.occurred_at, 512, null, { redacted: true, truncated: true }),
    slowResult: payload(runId, "op:tool:inv_2", "slot:inv_2:result", "tool_result", "executor", "available", ev.slowCompleted.occurred_at, 4096),
    expiredRequest: payload(runId, "op:model:mc_second", "slot:mc_second:request", "model_request", "provider_adapter", "expired", ev.model2Started.occurred_at, null, "capture_expired"),
    failArgs: payload(runId, "op:tool:inv_3", "slot:inv_3:args", "tool_arguments", "executor", "available", ev.failIntent.occurred_at, 128),
  };

  const operations: TraceOperation[] = [
    makeOperation(runId, {
      id: `op:run:${runId}`,
      kind: "run",
      state: "completed",
      ids: { run_id: runId },
      startSeconds: 0,
      endSeconds: 80,
      startSeq: 1,
      endSeq: 19,
      basis: "committed_lifecycle",
    }, baseMs, eventsBySeq),
    // Untimed context sample: no start/end evidence at all.
    makeOperation(runId, {
      id: "op:context:ctx_main",
      kind: "context",
      state: "completed",
      role: { role: "other", model_call_id: "mc_main" },
      ids: { run_id: runId, context_snapshot_id: "ctx_main" },
      evidence: [eventRef(runId, ev.modelStarted)],
      basis: "unknown",
      facts: {
        context_snapshot_ref: "ctx_main",
        context_snapshot_hash: "hash-ctx-main",
        input_tokens: 12800,
        budget_tokens: 32000,
      },
      payloadSlots: [],
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:model:mc_main",
      kind: "model",
      state: "completed",
      role: { role: "main", model_call_id: "mc_main" },
      ids: { run_id: runId, model_call_id: "mc_main", step_id: "step_1" },
      startSeconds: 0.1,
      endSeconds: 1.5,
      startSeq: 2,
      endSeq: 5,
      basis: "measured_boundary",
      facts: { finish_reason: "tool_calls" },
      payloadSlots: [slots.modelRequest, slots.modelResponse],
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:tool:inv_1",
      kind: "tool",
      state: "completed",
      ids: { run_id: runId, invocation_id: "inv_1", step_id: "step_1", model_call_id: "mc_main", tool: "read_file" },
      startSeconds: 0.3,
      endSeconds: 0.6,
      startSeq: 3,
      endSeq: 4,
      basis: "measured_boundary",
      facts: { tool: "read_file", attempt: 1 },
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:tool:inv_2",
      kind: "tool",
      state: "completed",
      ids: { run_id: runId, invocation_id: "inv_2", step_id: "step_1", model_call_id: "mc_main", tool: "bash" },
      startSeconds: 2,
      endSeconds: 48.1,
      startSeq: 6,
      endSeq: 7,
      basis: "measured_boundary",
      facts: { tool: "bash", attempt: 1 },
      payloadSlots: [slots.slowResult],
    }, baseMs, eventsBySeq),
    // Second model call carries its own context snapshot so each Round shows
    // the Context -> Model trunk from real evidence (mirrors production runs).
    makeOperation(runId, {
      id: "op:context:ctx_second",
      kind: "context",
      state: "completed",
      role: { role: "other", model_call_id: "mc_second" },
      ids: { run_id: runId, context_snapshot_id: "ctx_second" },
      evidence: [eventRef(runId, ev.model2Started)],
      basis: "unknown",
      facts: {
        context_snapshot_ref: "ctx_second",
        context_snapshot_hash: "hash-ctx-second",
        input_tokens: 8000,
        budget_tokens: 32000,
      },
      payloadSlots: [],
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:model:mc_second",
      kind: "model",
      state: "completed",
      role: { role: "main", model_call_id: "mc_second" },
      ids: { run_id: runId, model_call_id: "mc_second", step_id: "step_2" },
      startSeconds: 50,
      endSeconds: 55,
      startSeq: 8,
      endSeq: 13,
      basis: "measured_boundary",
      facts: { finish_reason: "stop" },
      payloadSlots: [slots.expiredRequest],
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:tool:inv_3",
      kind: "tool",
      state: "failed",
      ids: { run_id: runId, invocation_id: "inv_3", step_id: "step_2", model_call_id: "mc_second", tool: "write_file" },
      startSeconds: 51,
      endSeconds: 52,
      startSeq: 9,
      endSeq: 10,
      basis: "measured_boundary",
      facts: { tool: "write_file", attempt: 1 },
      safeCode: "permission_denied",
      payloadSlots: [slots.failArgs],
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:tool:inv_4",
      kind: "tool",
      state: "completed",
      ids: { run_id: runId, invocation_id: "inv_4", step_id: "step_2", model_call_id: "mc_second", tool: "write_file" },
      startSeconds: 53,
      endSeconds: 54,
      startSeq: 11,
      endSeq: 12,
      basis: "measured_boundary",
      facts: { tool: "write_file", attempt: 2 },
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:approval:ap_1",
      kind: "approval_wait",
      state: "resolved",
      ids: { run_id: runId, review_id: "ap_1", invocation_id: "inv_5" },
      startSeconds: 56,
      endSeconds: 58,
      startSeq: 14,
      endSeq: 15,
      basis: "measured_boundary",
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:compaction:cmp_1",
      kind: "compaction",
      state: "completed",
      ids: { run_id: runId, compaction_id: "cmp_1" },
      startSeconds: 60,
      endSeconds: 60,
      startSeq: 16,
      endSeq: 16,
      basis: "measured_boundary",
      facts: { strategy: "summarize", before_tokens: 12000, after_tokens: 3000 },
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:child:child_1",
      kind: "child_wait",
      state: "resolved",
      ids: { run_id: runId, child_run_id: ACCEPTANCE_CHILD_RUN_ID },
      startSeconds: 65,
      endSeconds: 70,
      startSeq: 17,
      endSeq: 18,
      basis: "measured_boundary",
    }, baseMs, eventsBySeq),
  ];

  const rootId = `op:run:${runId}`;
  const relations: TraceRelation[] = [
    relation(runId, "contains:run:ctx", rootId, "op:context:ctx_main", "contains", ev.modelStarted),
    relation(runId, "context_input:model:ctx", "op:model:mc_main", "op:context:ctx_main", "context_input", ev.modelStarted),
    relation(runId, "contains:run:mc_main", rootId, "op:model:mc_main", "contains", ev.modelStarted),
    relation(runId, "contains:run:inv_1", rootId, "op:tool:inv_1", "contains", ev.shortIntent),
    relation(runId, "model_proposed:mc_main:inv_1", "op:model:mc_main", "op:tool:inv_1", "model_proposed", ev.shortIntent),
    relation(runId, "caused:mc_main:inv_1", "op:model:mc_main", "op:tool:inv_1", "caused", ev.shortIntent),
    relation(runId, "contains:run:inv_2", rootId, "op:tool:inv_2", "contains", ev.slowIntent),
    relation(runId, "model_proposed:mc_main:inv_2", "op:model:mc_main", "op:tool:inv_2", "model_proposed", ev.slowIntent),
    relation(runId, "contains:run:mc_second", rootId, "op:model:mc_second", "contains", ev.model2Started),
    relation(runId, "contains:run:ctx_second", rootId, "op:context:ctx_second", "contains", ev.model2Started),
    relation(runId, "context_input:mc_second:ctx_second", "op:model:mc_second", "op:context:ctx_second", "context_input", ev.model2Started),
    relation(runId, "contains:run:inv_3", rootId, "op:tool:inv_3", "contains", ev.failIntent),
    relation(runId, "model_proposed:mc_second:inv_3", "op:model:mc_second", "op:tool:inv_3", "model_proposed", ev.failIntent),
    relation(runId, "contains:run:inv_4", rootId, "op:tool:inv_4", "contains", ev.retryIntent),
    relation(runId, "model_proposed:mc_second:inv_4", "op:model:mc_second", "op:tool:inv_4", "model_proposed", ev.retryIntent),
    relation(runId, "contains:run:ap_1", rootId, "op:approval:ap_1", "contains", ev.approvalRequested),
    relation(runId, "requested_wait:mc_second:ap_1", "op:model:mc_second", "op:approval:ap_1", "requested_wait", ev.approvalRequested),
    relation(runId, "resolved_wait:ap_1:mc_second", "op:approval:ap_1", "op:model:mc_second", "resolved_wait", ev.approvalResolved),
    relation(runId, "contains:run:cmp_1", rootId, "op:compaction:cmp_1", "contains", ev.compaction),
    relation(runId, "contains:run:child_1", rootId, "op:child:child_1", "contains", ev.childRequested),
    relation(runId, "requested_wait:run:child_1", rootId, "op:child:child_1", "requested_wait", ev.childRequested),
    relation(runId, "resolved_wait:child_1:run", "op:child:child_1", rootId, "resolved_wait", ev.childCompleted),
    relation(runId, "child_of:child_1:run", "op:child:child_1", rootId, "child_of", ev.childRequested),
  ];

  const run = runSummary({
    run_id: runId,
    state_version: 12,
    execution_state: "succeeded",
    created_at: new Date(baseMs).toISOString(),
    updated_at: new Date(baseMs + 80_000).toISOString(),
    started_at: new Date(baseMs).toISOString(),
    ended_at: new Date(baseMs + 80_000).toISOString(),
    last_durable_sequence: 19,
    usage: { input_tokens: 12000, output_tokens: 3400, total_tokens: 15400 },
    evidence: [eventRef(runId, ev.started), eventRef(runId, ev.completed)],
  });

  return {
    sessionId: DEMO_SESSION_ID,
    runId,
    run,
    snapshotRun: run,
    snapshotThrough: 19,
    terminalThrough: 19,
    earliestSequence: 1,
    snapshotHealth: health({
      run_id: runId,
      through_sequence: 19,
      checked_at: new Date(baseMs + 80_000).toISOString(),
      phase: "ok",
      coverage: "durable_only",
      issues: [],
    }),
    finalHealth: health({
      run_id: runId,
      through_sequence: 19,
      checked_at: new Date(baseMs + 80_000).toISOString(),
      phase: "ok",
      coverage: "durable_only",
      issues: [],
    }),
    events: [...eventsBySeq.values()].sort((a, b) => a.sequence - b.sequence),
    snapshotOperations: operations,
    snapshotRelations: relations,
    frames: [],
    payloads: new Map<string, PayloadResponse>([
      [
        slots.modelRequest.slot_id,
        {
          descriptor: slots.modelRequest,
          body: {
            encoding: "utf-8",
            content: JSON.stringify({ model: "acceptance-model", messages: [{ role: "user", content: "run the acceptance task" }] }),
          },
        },
      ],
      [
        slots.modelResponse.slot_id,
        {
          descriptor: slots.modelResponse,
          body: {
            encoding: "utf-8",
            content: JSON.stringify({ finish_reason: "tool_calls", tool_calls: [{ name: "read_file" }] }),
          },
        },
      ],
      [
        slots.slowResult.slot_id,
        {
          descriptor: slots.slowResult,
          body: {
            encoding: "utf-8",
            content: "bash completed after 46.1s",
          },
        },
      ],
      [
        slots.failArgs.slot_id,
        {
          descriptor: slots.failArgs,
          body: {
            encoding: "utf-8",
            content: JSON.stringify({ path: "notes.md", content: "draft" }),
          },
        },
      ],
    ]),
    terminal: true,
    pageSize: 5,
  };
}

function buildAcceptanceChildScenario(): FixtureScenario {
  const runId = ACCEPTANCE_CHILD_RUN_ID;
  const baseMs = ACCEPTANCE_BASE_MS + 65_000;
  const eventsBySeq = new Map<number, TraceEvent>();
  const add = (spec: EventSpec): TraceEvent => {
    const event = makeEvent(runId, spec, baseMs);
    eventsBySeq.set(spec.seq, event);
    return event;
  };
  const started = add({ seq: 1, seconds: 0, type: "run.started", ids: { run_id: runId, parent_run_id: ACCEPTANCE_RUN_ID } });
  const modelStarted = add({
    seq: 2,
    seconds: 0.2,
    type: "model.started",
    ids: { run_id: runId, model_call_id: "mc_child", step_id: "step_1" },
    data: { model: "review", attempt: 1 },
  });
  add({
    seq: 3,
    seconds: 3,
    type: "model.completed",
    ids: { run_id: runId, model_call_id: "mc_child", step_id: "step_1" },
    data: { finish_reason: "stop" },
  });
  const completed = add({ seq: 4, seconds: 4, type: "run.completed", ids: { run_id: runId } });

  const operations: TraceOperation[] = [
    makeOperation(runId, {
      id: `op:run:${runId}`,
      kind: "run",
      state: "completed",
      ids: { run_id: runId, parent_run_id: ACCEPTANCE_RUN_ID },
      startSeconds: 0,
      endSeconds: 4,
      startSeq: 1,
      endSeq: 4,
    }, baseMs, eventsBySeq),
    makeOperation(runId, {
      id: "op:model:mc_child",
      kind: "model",
      state: "completed",
      role: { role: "review", model_call_id: "mc_child" },
      ids: { run_id: runId, model_call_id: "mc_child", step_id: "step_1" },
      startSeconds: 0.2,
      endSeconds: 3,
      startSeq: 2,
      endSeq: 3,
      basis: "measured_boundary",
    }, baseMs, eventsBySeq),
  ];

  const run = runSummary({
    run_id: runId,
    run_kind: "child_review",
    state_version: 4,
    execution_state: "succeeded",
    created_at: new Date(baseMs).toISOString(),
    updated_at: new Date(baseMs + 4_000).toISOString(),
    started_at: new Date(baseMs).toISOString(),
    ended_at: new Date(baseMs + 4_000).toISOString(),
    last_durable_sequence: 4,
    evidence: [eventRef(runId, started), eventRef(runId, completed)],
  });

  return {
    sessionId: DEMO_SESSION_ID,
    runId,
    run,
    snapshotRun: run,
    snapshotThrough: 4,
    terminalThrough: 4,
    earliestSequence: 1,
    snapshotHealth: health({ run_id: runId, through_sequence: 4, checked_at: new Date(baseMs + 4_000).toISOString(), phase: "ok", issues: [] }),
    finalHealth: health({ run_id: runId, through_sequence: 4, checked_at: new Date(baseMs + 4_000).toISOString(), phase: "ok", issues: [] }),
    events: [...eventsBySeq.values()].sort((a, b) => a.sequence - b.sequence),
    snapshotOperations: operations,
    snapshotRelations: [
      relation(runId, "contains:run:mc_child", `op:run:${runId}`, "op:model:mc_child", "contains", modelStarted),
    ],
    frames: [],
    payloads: new Map(),
    terminal: true,
    pageSize: 200,
  };
}

/* ------------------------------------------------------------------ */
/* Scenario registry + API implementation                              */
/* ------------------------------------------------------------------ */

/**
 * Sequence QA sample: two same-batch tool invocations whose durable start/end
 * intervals genuinely overlap (inv_a 1s→10s, inv_b 3s→6s). The Sequence view may
 * only place them on separate sub-track columns because the overlap is proven by
 * evidence; this run exists so the visual acceptance can verify that behavior.
 */
export const PARALLEL_RUN_ID = "run_parallel_tools";
const PARALLEL_BASE_MS = Date.parse("2026-11-30T12:00:00.000Z");

function buildParallelScenario(): FixtureScenario {
  const runId = PARALLEL_RUN_ID;
  const baseMs = PARALLEL_BASE_MS;
  const eventsBySeq = new Map<number, TraceEvent>();
  const add = (spec: EventSpec): TraceEvent => {
    const event = makeEvent(runId, spec, baseMs);
    eventsBySeq.set(spec.seq, event);
    return event;
  };

  const ev = {
    started: add({ seq: 1, seconds: 0, type: "run.started", ids: { run_id: runId, step_id: "step_1" } }),
    modelStarted: add({
      seq: 2,
      seconds: 0.5,
      type: "model.started",
      ids: { run_id: runId, model_call_id: "mc_par", step_id: "step_1" },
      data: { model: "main", attempt: 1 },
    }),
    intentA: add({
      seq: 3,
      seconds: 1,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_a", step_id: "step_1", model_call_id: "mc_par", tool: "media.search" },
      data: { tool_name: "media.search" },
    }),
    intentB: add({
      seq: 4,
      seconds: 3,
      type: "tool.intent",
      ids: { run_id: runId, invocation_id: "inv_b", step_id: "step_1", model_call_id: "mc_par", tool: "media.get_detail" },
      data: { tool_name: "media.get_detail" },
    }),
    completedB: add({
      seq: 5,
      seconds: 6,
      type: "tool.completed",
      ids: { run_id: runId, invocation_id: "inv_b", step_id: "step_1" },
      data: { ok: true, latency_ms: 3000 },
    }),
    completedA: add({
      seq: 6,
      seconds: 10,
      type: "tool.completed",
      ids: { run_id: runId, invocation_id: "inv_a", step_id: "step_1" },
      data: { ok: true, latency_ms: 9000 },
    }),
    modelCompleted: add({
      seq: 7,
      seconds: 12,
      type: "model.completed",
      ids: { run_id: runId, model_call_id: "mc_par", step_id: "step_1" },
      data: { finish_reason: "tool_calls", latency_ms: 11500 },
    }),
    completed: add({
      seq: 8,
      seconds: 12.5,
      type: "run.completed",
      ids: { run_id: runId },
    }),
  };

  const op = (spec: OperationSpec): TraceOperation => makeOperation(runId, spec, baseMs, eventsBySeq);
  const operations = [
    op({ id: "op:parallel:run", kind: "run", state: "completed", ids: { run_id: runId }, startSeconds: 0, endSeconds: 12.5, startSeq: 1, endSeq: 8, basis: "committed_lifecycle" }),
    op({
      id: "op:parallel:model",
      kind: "model",
      state: "completed",
      role: { role: "main", model_call_id: "mc_par" },
      ids: { run_id: runId, model_call_id: "mc_par", step_id: "step_1" },
      startSeconds: 0.5,
      endSeconds: 12,
      startSeq: 2,
      endSeq: 7,
      basis: "measured_boundary",
    }),
    op({
      id: "op:parallel:inv_a",
      kind: "tool",
      state: "completed",
      ids: { run_id: runId, invocation_id: "inv_a", step_id: "step_1", tool: "media.search" },
      startSeconds: 1,
      endSeconds: 10,
      startSeq: 3,
      endSeq: 6,
      basis: "measured_boundary",
      facts: { tool: "media.search", latency_ms: 9000 },
    }),
    op({
      id: "op:parallel:inv_b",
      kind: "tool",
      state: "completed",
      ids: { run_id: runId, invocation_id: "inv_b", step_id: "step_1", tool: "media.get_detail" },
      startSeconds: 3,
      endSeconds: 6,
      startSeq: 4,
      endSeq: 5,
      basis: "measured_boundary",
      facts: { tool: "media.get_detail", latency_ms: 3000 },
    }),
  ];

  const relations = [
    relation(runId, "contains:run:model", "op:parallel:run", "op:parallel:model", "contains", ev.modelStarted),
    relation(runId, "contains:run:inv_a", "op:parallel:run", "op:parallel:inv_a", "contains", ev.intentA),
    relation(runId, "contains:run:inv_b", "op:parallel:run", "op:parallel:inv_b", "contains", ev.intentB),
    relation(runId, "model_proposed:mc_par:inv_a", "op:parallel:model", "op:parallel:inv_a", "model_proposed", ev.intentA),
    relation(runId, "model_proposed:mc_par:inv_b", "op:parallel:model", "op:parallel:inv_b", "model_proposed", ev.intentB),
  ];

  const run = runSummary({
    run_id: runId,
    state_version: 1,
    execution_state: "succeeded",
    created_at: new Date(baseMs).toISOString(),
    updated_at: new Date(baseMs + 12_500).toISOString(),
    started_at: new Date(baseMs).toISOString(),
    ended_at: new Date(baseMs + 12_500).toISOString(),
    last_durable_sequence: 8,
    evidence: [eventRef(runId, ev.started), eventRef(runId, ev.completed)],
  });

  const emptyHealth = health({
    run_id: runId,
    through_sequence: 8,
    checked_at: new Date(baseMs + 13_000).toISOString(),
    phase: "ok",
  });

  return {
    sessionId: DEMO_SESSION_ID,
    runId,
    run,
    snapshotRun: run,
    snapshotThrough: 8,
    terminalThrough: 8,
    earliestSequence: 1,
    snapshotHealth: emptyHealth,
    finalHealth: emptyHealth,
    events: [...eventsBySeq.values()].sort((a, b) => a.sequence - b.sequence),
    snapshotOperations: operations,
    snapshotRelations: relations,
    frames: [],
    payloads: new Map(),
    terminal: true,
    pageSize: 200,
  };
}

const scenarioCache = new Map<string, FixtureScenario>();

function scenarioKey(sessionId: string, runId: string): string {
  return `${sessionId}/${runId}`;
}

function loadScenario(sessionId: string, runId: string): FixtureScenario {
  const key = scenarioKey(sessionId, runId);
  const cached = scenarioCache.get(key);
  if (cached) return cached;
  let scenario: FixtureScenario | null = null;
  if (sessionId === DEMO_SESSION_ID) {
    if (runId === DEMO_LIVE_RUN_ID) scenario = buildDemoScenario();
    else if (runId === DEMO_LARGE_RUN_ID) scenario = buildLargeScenario();
    else if (runId === DEMO_TERMINAL_RUN_ID) scenario = buildTerminalScenario();
    else if (runId === ACCEPTANCE_RUN_ID) scenario = buildAcceptanceScenario();
    else if (runId === ACCEPTANCE_CHILD_RUN_ID) scenario = buildAcceptanceChildScenario();
    else if (runId === PARALLEL_RUN_ID) scenario = buildParallelScenario();
  }
  if (!scenario) throw new InspectorNotFoundError();
  scenarioCache.set(key, scenario);
  return scenario;
}

/** Test/demo helper: the fixture scenario object for a run (read-only). */
export function getFixtureScenario(sessionId: string, runId: string): FixtureScenario {
  return loadScenario(sessionId, runId);
}

function demoRunList(): RunSummary[] {
  return [
    loadScenario(DEMO_SESSION_ID, DEMO_LIVE_RUN_ID).snapshotRun,
    loadScenario(DEMO_SESSION_ID, DEMO_TERMINAL_RUN_ID).run,
    loadScenario(DEMO_SESSION_ID, DEMO_LARGE_RUN_ID).run,
    loadScenario(DEMO_SESSION_ID, ACCEPTANCE_RUN_ID).run,
    loadScenario(DEMO_SESSION_ID, ACCEPTANCE_CHILD_RUN_ID).run,
  ].sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
}

function sliceSnapshotPage(
  scenario: FixtureScenario,
  pageIndex: number,
  requestedThrough: number | null = null,
): SnapshotResponse {
  const prefix = projectPrefix(scenario, requestedThrough);
  const start = pageIndex * scenario.pageSize;
  const end = start + scenario.pageSize;
  const events = prefix.events.slice(start, end);
  const hasMore = prefix.events.length > end;
  const firstPage = pageIndex === 0;
  return {
    schema_version: SCHEMA,
    run: prefix.run,
    through_sequence: prefix.through,
    resume_cursor: encodeFixtureCursor(scenario.runId, prefix.through),
    earliest_sequence: scenario.earliestSequence,
    events,
    operations: firstPage ? prefix.operations : [],
    relations: firstPage ? prefix.relations : [],
    health: prefix.health,
    next_page_token: hasMore ? `page:${scenario.runId}:${pageIndex + 1}` : null,
  };
}

function pageIndexOf(scenario: FixtureScenario, token: string | null): number {
  if (!token) return 0;
  const match = /^page:(.+):(\d+)$/.exec(token);
  if (!match || match[1] !== scenario.runId) throw new InspectorApiError("invalid_page_token", 400, "invalid_page_token");
  return Number(match[2]);
}

export interface FixtureInspectorApiOptions {
  /** Delay between streamed durable frames (0 for tests). */
  streamDelayMs?: number;
}

export function createFixtureInspectorApi(options: FixtureInspectorApiOptions = {}): InspectorApi {
  const streamDelayMs = options.streamDelayMs ?? 320;

  return {
    mode: "fixture",

    async fetchRuns(fetchOptions: FetchRunsParams = {}): Promise<RunListPage> {
      let runs = demoRunList();
      if (fetchOptions.state) {
        runs = runs.filter((run) => run.execution_state === fetchOptions.state);
      }
      const query = fetchOptions.query?.trim().toLowerCase() ?? "";
      if (query) {
        runs = runs.filter(
          (run) =>
            run.run_id.toLowerCase().includes(query) ||
            run.session_id.toLowerCase().includes(query),
        );
      }
      if (fetchOptions.since) {
        const since = Date.parse(fetchOptions.since);
        if (!Number.isFinite(since)) throw new InspectorApiError("invalid_filter", 400, "invalid_filter");
        runs = runs.filter((run) => Date.parse(run.created_at) >= since);
      }
      if (fetchOptions.until) {
        const until = Date.parse(fetchOptions.until);
        if (!Number.isFinite(until)) throw new InspectorApiError("invalid_filter", 400, "invalid_filter");
        runs = runs.filter((run) => Date.parse(run.created_at) < until);
      }
      return { schema_version: SCHEMA, runs, next_cursor: null };
    },

    async fetchSnapshot(
      sessionId,
      runId,
      pageToken,
      fetchOptions: SnapshotFetchOptions = {},
    ): Promise<SnapshotResponse> {
      const scenario = loadScenario(sessionId, runId);
      const requested = fetchOptions.through ?? null;
      if (requested !== null && (!Number.isInteger(requested) || requested < 1)) {
        throw new InspectorApiError("invalid_through", 400, "invalid_through");
      }
      return sliceSnapshotPage(scenario, pageIndexOf(scenario, pageToken), requested);
    },

    async fetchEvents(sessionId, runId, params: FetchEventsParams = {}): Promise<EventsPage> {
      const scenario = loadScenario(sessionId, runId);
      const after = decodeFixtureCursor(params.after).sequence ?? 0;
      const limit = params.limit ?? 200;
      const through = params.through ?? scenario.terminalThrough;
      const selected = scenario.frames
        .filter((frame) => frame.event.sequence > after && frame.event.sequence <= through)
        .slice(0, limit);
      const last = selected.at(-1) ?? null;
      return {
        schema_version: SCHEMA,
        events: selected.map((frame) => frame.event),
        operation_upserts: dedupeBy(
          selected.flatMap((frame) => frame.operations),
          (operation) => operation.operation_id,
        ),
        relation_upserts: dedupeBy(
          selected.flatMap((frame) => frame.relations),
          (relationItem) => relationItem.relation_id,
        ),
        through_sequence: Math.min(through, scenario.terminalThrough),
        next_cursor: last ? encodeFixtureCursor(scenario.runId, last.event.sequence) : params.after ?? null,
        next_page_token: null,
      };
    },

    subscribeEvents(
      sessionId,
      runId,
      subscribeOptions: SubscribeOptions,
      handlers: { onFrame(frame: StreamFrame): void },
    ): EventSubscription {
      let scenario: FixtureScenario;
      try {
        scenario = loadScenario(sessionId, runId);
      } catch {
        queueMicrotask(() => {
          handlers.onFrame({ type: "error", message: "run is not observable", retryable: false });
        });
        return { close() {} };
      }

      const afterSeq = decodeFixtureCursor(subscribeOptions.after).sequence ?? 0;
      const pending = scenario.frames.filter((frame) => frame.event.sequence > afterSeq);
      let closed = false;
      const timers: ReturnType<typeof setTimeout>[] = [];

      const finish = (): void => {
        if (closed) return;
        const watermark: WatermarkFrame = {
          type: "watermark",
          run: scenario.run,
          through_sequence: scenario.terminalThrough,
          checked_at: scenario.finalHealth.checked_at,
          terminal: scenario.terminal,
        };
        handlers.onFrame(watermark);
        handlers.onFrame({ type: "stream_end" });
        closed = true;
      };

      if (pending.length === 0) {
        timers.push(setTimeout(finish, 0));
      } else {
        pending.forEach((frame, index) => {
          timers.push(
            setTimeout(() => {
              if (closed) return;
              if (subscribeOptions.signal?.aborted) {
                closed = true;
                return;
              }
              const eventFrame: EventFrame = {
                type: "event",
                event: frame.event,
                cursor: encodeFixtureCursor(scenario.runId, frame.event.sequence),
                operation_upserts: frame.operations,
                relation_upserts: frame.relations,
              };
              handlers.onFrame(eventFrame);
              if (index === pending.length - 1) {
                timers.push(setTimeout(finish, streamDelayMs));
              }
            }, streamDelayMs * index),
          );
        });
      }

      const onAbort = (): void => {
        closed = true;
        for (const timer of timers) clearTimeout(timer);
      };
      subscribeOptions.signal?.addEventListener("abort", onAbort, { once: true });

      return {
        close() {
          closed = true;
          for (const timer of timers) clearTimeout(timer);
          subscribeOptions.signal?.removeEventListener("abort", onAbort);
        },
      };
    },

    async fetchPayload(sessionId, runId, slotId): Promise<PayloadResponse> {
      const scenario = loadScenario(sessionId, runId);
      const found = scenario.payloads.get(slotId);
      if (found) return found;
      // Known operations without a captured slot answer with an explicit
      // unavailable descriptor, never a fake body.
      for (const operation of scenario.snapshotOperations) {
        const descriptor = operation.payload_slots.find((slot) =>
          typeof slot === "string" ? slot === slotId : slot.slot_id === slotId,
        );
        if (descriptor && typeof descriptor !== "string") return { descriptor, body: null };
        if (typeof descriptor === "string") {
          return {
            descriptor: {
              slot_id: descriptor,
              run_id: scenario.runId,
              operation_id: operation.operation_id,
              kind: "exception_summary",
              boundary: "provider_adapter",
              capture_state: "unavailable",
              quality: { redacted: true, truncated: false },
              captured_at: null,
              expires_at: null,
              safe_code: "capture_unavailable",
              byte_count: null,
            },
            body: null,
          };
        }
      }
      throw new InspectorNotFoundError(`payload slot ${slotId} is not observable`);
    },

    async fetchPayloads(sessionId, runId): Promise<PayloadDescriptorListPage> {
      const scenario = loadScenario(sessionId, runId);
      const byId = new Map<string, PayloadDescriptor>();
      for (const payload of scenario.payloads.values()) {
        byId.set(payload.descriptor.slot_id, payload.descriptor);
      }
      for (const operation of scenario.snapshotOperations) {
        for (const slot of operation.payload_slots) {
          if (typeof slot !== "string") byId.set(slot.slot_id, slot);
        }
      }
      return { schema_version: SCHEMA, payloads: [...byId.values()] };
    },

    async fetchHealth(sessionId, runId): Promise<HealthReport> {
      const scenario = loadScenario(sessionId, runId);
      return {
        schema_version: SCHEMA,
        health: scenario.terminal ? scenario.finalHealth : scenario.snapshotHealth,
      };
    },

    async exportTrace(
      sessionId,
      runId,
      fetchOptions: ExportFetchOptions = {},
    ): Promise<TraceExportResponse> {
      const scenario = loadScenario(sessionId, runId);
      const prefix = projectPrefix(scenario, fetchOptions.through ?? null);
      return {
        schema_version: SCHEMA,
        generated_at: prefix.health.checked_at,
        run: prefix.run,
        through_sequence: prefix.through,
        earliest_sequence: scenario.earliestSequence,
        truncated_events: false,
        health: prefix.health,
        events: prefix.events,
        operations: prefix.operations,
        relations: prefix.relations,
      };
    },
  };
}

/** Convenience for tests that only need the raw fixture data. */
export function useFixtureScenario(sessionId: string, runId: string): {
  operations: TraceOperation[];
  relations: TraceRelation[];
  events: TraceEvent[];
} {
  const scenario = loadScenario(sessionId, runId);
  return {
    operations: scenario.snapshotOperations,
    relations: scenario.snapshotRelations,
    events: scenario.events,
  };
}
