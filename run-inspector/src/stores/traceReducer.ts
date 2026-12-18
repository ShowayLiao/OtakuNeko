/**
 * Pure reducers for one observed run. No fetch, no timers, no ambient state.
 *
 * Invariants:
 * - Events are the durable authority. Operations and relations are projections that
 *   may be revised by later evidence; both are upserted by stable ID.
 * - `through_sequence` is the highest *contiguous applied* durable sequence. Events
 *   beyond a gap are buffered and never reorder the applied history.
 * - `confirmed_through` tracks the server-confirmed watermark. It may run ahead of
 *   `through_sequence` when events were missed; the store fills the gap.
 * - Idempotency key: event_id for events, sequence+event_id for durable facts.
 *   Applying the same frame twice must not change the trace.
 */
import type {
  ReplayCursor,
  RunSummary,
  SnapshotResponse,
  TraceEvent,
  TraceHealth,
  TraceOperation,
  TraceRelation,
  WatermarkFrame,
} from "../api/inspector";
import type { EvidenceRef } from "../api/contract";

export type TracePhase =
  | "loading"
  | "catching_up"
  | "live"
  | "stale"
  | "replay"
  | "unobservable";

export interface TraceState {
  sessionId: string;
  runId: string;
  run: RunSummary | null;
  events: TraceEvent[];
  operations: TraceOperation[];
  relations: TraceRelation[];
  health: TraceHealth | null;
  /** Highest contiguous durable sequence applied locally. */
  throughSequence: number;
  /** Highest sequence the server has confirmed (watermark or snapshot). */
  confirmedThrough: number;
  /** First sequence retained server-side; >1 means earlier history was pruned. */
  earliestSequence: number | null;
  /**
   * User-chosen replay prefix (`sequence <= playbackThrough` renders); null means
   * the views follow the live observation. Playback never mutates ingestion.
   */
  playbackThrough: number | null;
  phase: TracePhase;
  /** Durable duplicate detected for the same sequence or projection ID. */
  conflict: boolean;
  lastUpdatedAtMs: number;
  /** Timestamp used to freeze open intervals once not live. */
  frozenAtMs: number | null;
  lastEventId: string | null;
  nextCursor: string | null;
  pageToken: string | null;
  buffered: TraceEvent[];
}

export interface IngestResult {
  trace: TraceState;
  applied: number;
  buffered: number;
  conflict: boolean;
}

export function createTrace(sessionId: string, runId: string, nowMs = 0): TraceState {
  return {
    sessionId,
    runId,
    run: null,
    events: [],
    operations: [],
    relations: [],
    health: null,
    throughSequence: 0,
    confirmedThrough: 0,
    earliestSequence: null,
    playbackThrough: null,
    phase: "loading",
    conflict: false,
    lastUpdatedAtMs: nowMs,
    frozenAtMs: null,
    lastEventId: null,
    nextCursor: null,
    pageToken: null,
    buffered: [],
  };
}

/* ------------------------------------------------------------------ */
/* Projection upserts                                                  */
/* ------------------------------------------------------------------ */

function stableKey(value: unknown): string {
  return JSON.stringify(value);
}

export function upsertOperations(
  current: TraceOperation[],
  incoming: readonly TraceOperation[],
): TraceOperation[] {
  if (incoming.length === 0) return current;
  const index = new Map<string, number>();
  current.forEach((operation, position) => index.set(operation.operation_id, position));
  let result = current;
  for (const operation of incoming) {
    const position = index.get(operation.operation_id);
    if (position === undefined) {
      if (result === current) result = current.slice();
      index.set(operation.operation_id, result.length);
      result.push(operation);
      continue;
    }
    const existing = result[position]!;
    if (stableKey(existing) === stableKey(operation)) continue;
    if (result === current) result = current.slice();
    result[position] = operation;
  }
  return result;
}

export function upsertRelations(
  current: TraceRelation[],
  incoming: readonly TraceRelation[],
): TraceRelation[] {
  if (incoming.length === 0) return current;
  const index = new Map<string, number>();
  current.forEach((relation, position) => index.set(relation.relation_id, position));
  let result = current;
  for (const relation of incoming) {
    const position = index.get(relation.relation_id);
    if (position === undefined) {
      if (result === current) result = current.slice();
      index.set(relation.relation_id, result.length);
      result.push(relation);
      continue;
    }
    const existing = result[position]!;
    if (stableKey(existing) === stableKey(relation)) continue;
    if (result === current) result = current.slice();
    result[position] = relation;
  }
  return result;
}

/** Projection conflicts are informational; later evidence still wins. */
export function projectionsConflict(
  currentOperations: readonly TraceOperation[],
  currentRelations: readonly TraceRelation[],
  nextOperations: readonly TraceOperation[],
  nextRelations: readonly TraceRelation[],
): boolean {
  const operations = new Map(currentOperations.map((item) => [item.operation_id, stableKey(item)]));
  for (const operation of nextOperations) {
    const previous = operations.get(operation.operation_id);
    if (previous !== undefined && previous !== stableKey(operation)) return true;
  }
  const relations = new Map(currentRelations.map((item) => [item.relation_id, stableKey(item)]));
  for (const relation of nextRelations) {
    const previous = relations.get(relation.relation_id);
    if (previous !== undefined && previous !== stableKey(relation)) return true;
  }
  return false;
}

/* ------------------------------------------------------------------ */
/* Event ingestion                                                     */
/* ------------------------------------------------------------------ */

export function compareEventOrder(left: TraceEvent, right: TraceEvent): number {
  if (left.sequence !== right.sequence) return left.sequence - right.sequence;
  return left.event_id < right.event_id ? -1 : left.event_id > right.event_id ? 1 : 0;
}

function sortedEvents(events: TraceEvent[]): TraceEvent[] {
  return events.slice().sort(compareEventOrder);
}

/**
 * Apply any mix of snapshot events and live events. Events past the contiguous
 * frontier are buffered until the missing sequences arrive.
 */
export function applyEventBatch(trace: TraceState, incoming: readonly TraceEvent[]): IngestResult {
  let conflict = trace.conflict;
  let applied = 0;

  const bySequence = new Map<number, TraceEvent>();
  for (const event of trace.events) bySequence.set(event.sequence, event);
  const bufferedBySequence = new Map<number, TraceEvent>();
  for (const event of trace.buffered) bufferedBySequence.set(event.sequence, event);
  const knownIds = new Set<string>(trace.events.map((event) => event.event_id));
  for (const event of trace.buffered) knownIds.add(event.event_id);

  const fresh: TraceEvent[] = [];
  for (const event of incoming) {
    if (event.run_id !== trace.runId) continue;
    if (knownIds.has(event.event_id)) continue;
    if (event.sequence <= trace.throughSequence) {
      conflict = true;
      continue;
    }
    const durable = bySequence.get(event.sequence);
    if (durable) {
      if (durable.event_id !== event.event_id) conflict = true;
      continue;
    }
    const pending = bufferedBySequence.get(event.sequence);
    if (pending) {
      if (pending.event_id !== event.event_id) conflict = true;
      continue;
    }
    knownIds.add(event.event_id);
    fresh.push(event);
  }

  let events = trace.events;
  let through = trace.throughSequence;
  if (fresh.length > 0) {
    for (const event of fresh) bufferedBySequence.set(event.sequence, event);
    events = events.slice();
    for (;;) {
      const next = bufferedBySequence.get(through + 1);
      if (!next) break;
      bufferedBySequence.delete(through + 1);
      events.push(next);
      through += 1;
      applied += 1;
    }
    events = sortedEvents(events);
  }

  const buffered = sortedEvents([...bufferedBySequence.values()]);
  if (fresh.length === 0) {
    if (conflict !== trace.conflict) {
      return { trace: { ...trace, conflict }, applied: 0, buffered: trace.buffered.length, conflict };
    }
    return { trace, applied: 0, buffered: trace.buffered.length, conflict };
  }

  return {
    trace: {
      ...trace,
      events,
      buffered,
      throughSequence: through,
      conflict,
    },
    applied,
    buffered: buffered.length,
    conflict,
  };
}

function cursorToken(cursor: ReplayCursor | string | null | undefined): string | null {
  if (cursor == null) return null;
  return typeof cursor === "string" ? cursor : cursor.token;
}

/* ------------------------------------------------------------------ */
/* Snapshot                                                            */
/* ------------------------------------------------------------------ */

export function applySnapshot(
  previous: TraceState,
  snapshot: SnapshotResponse,
  nowMs: number,
): TraceState {
  const pageToken = snapshot.next_page_token ?? null;
  const playbackThrough =
    previous.playbackThrough === null
      ? null
      : Math.min(previous.playbackThrough, snapshot.through_sequence);
  const events = sortedEvents(snapshot.events ?? []);
  // The snapshot watermark (`through_sequence`) covers the whole authorized prefix,
  // while each page carries only a slice of events. The contiguous frontier must stay
  // on the last event we actually loaded; the watermark is confirmed separately.
  const loadedThrough =
    events.length > 0 ? events[events.length - 1]!.sequence : Math.max(0, (snapshot.earliest_sequence ?? 1) - 1);
  return {
    ...createTrace(previous.sessionId, previous.runId, nowMs),
    run: snapshot.run,
    events,
    operations: upsertOperations([], snapshot.operations ?? []),
    relations: upsertRelations([], snapshot.relations ?? []),
    health: snapshot.health ?? null,
    throughSequence: loadedThrough,
    confirmedThrough: Math.max(loadedThrough, snapshot.through_sequence),
    earliestSequence: snapshot.earliest_sequence ?? previous.earliestSequence,
    playbackThrough,
    phase: "catching_up",
    pageToken,
    nextCursor: cursorToken(snapshot.resume_cursor),
    lastEventId: cursorToken(snapshot.resume_cursor),
  };
}

export function applySnapshotPage(previous: TraceState, page: SnapshotResponse, nowMs: number): TraceState {
  const projectedConflict = projectionsConflict(
    previous.operations,
    previous.relations,
    page.operations ?? [],
    page.relations ?? [],
  );
  const ingest = applyEventBatch(previous, page.events ?? []);
  return {
    ...ingest.trace,
    run: page.run ?? ingest.trace.run,
    health: page.health ?? ingest.trace.health,
    operations: upsertOperations(ingest.trace.operations, page.operations ?? []),
    relations: upsertRelations(ingest.trace.relations, page.relations ?? []),
    // Never jump the contiguous frontier over events that live on later pages.
    throughSequence: ingest.trace.throughSequence,
    confirmedThrough: Math.max(ingest.trace.confirmedThrough, page.through_sequence),
    earliestSequence: page.earliest_sequence ?? ingest.trace.earliestSequence,
    pageToken: page.next_page_token ?? null,
    nextCursor: cursorToken(page.resume_cursor) ?? ingest.trace.nextCursor,
    lastEventId: cursorToken(page.resume_cursor) ?? ingest.trace.lastEventId,
    lastUpdatedAtMs: nowMs,
    conflict: ingest.conflict || projectedConflict,
  };
}

export function applyEventsPage(
  previous: TraceState,
  page: {
    events: TraceEvent[];
    operation_upserts?: TraceOperation[];
    relation_upserts?: TraceRelation[];
    through_sequence: number;
  },
  nowMs: number,
): TraceState {
  const ingest = applyEventBatch(previous, page.events ?? []);
  return {
    ...ingest.trace,
    operations: upsertOperations(ingest.trace.operations, page.operation_upserts ?? []),
    relations: upsertRelations(ingest.trace.relations, page.relation_upserts ?? []),
    confirmedThrough: Math.max(ingest.trace.confirmedThrough, page.through_sequence),
    lastUpdatedAtMs: nowMs,
  };
}

/* ------------------------------------------------------------------ */
/* Live frames                                                         */
/* ------------------------------------------------------------------ */

export interface IngestFrameOptions {
  nowMs: number;
}

export function applyEventFrame(
  previous: TraceState,
  frame: {
    event: TraceEvent;
    cursor: string | null;
    operation_upserts?: TraceOperation[];
    relation_upserts?: TraceRelation[];
  },
  nowMs: number,
): TraceState {
  if (frame.event.run_id !== previous.runId) return previous;
  const ingest = applyEventBatch(previous, [frame.event]);
  // The resume position is only advanced by a verified snapshot page or the
  // watermark. A streamed frame may arrive ahead of a gap (then it is
  // buffered, not applied) or be a duplicate; using its cursor as the resume
  // position would silently skip the missing range on the next reconnect.
  return {
    ...ingest.trace,
    operations: upsertOperations(ingest.trace.operations, frame.operation_upserts ?? []),
    relations: upsertRelations(ingest.trace.relations, frame.relation_upserts ?? []),
    phase: ingest.trace.phase === "loading" ? "catching_up" : ingest.trace.phase,
    lastUpdatedAtMs: nowMs,
  };
}

export function applyWatermark(previous: TraceState, frame: WatermarkFrame, nowMs: number): TraceState {
  const nextRun = frame.run ?? previous.run;
  const run =
    nextRun && previous.run && nextRun.state_version < previous.run.state_version
      ? previous.run
      : nextRun;
  const confirmedThrough = Math.max(previous.confirmedThrough, frame.through_sequence);
  // Buffered events are durable history that arrived ahead of a gap: keep
  // them until a catch-up page with the same range closes the gap. Showing
  // live before the contiguous prefix reaches the confirmed watermark would
  // violate the observation-state invariant.
  const caughtUp = previous.throughSequence >= confirmedThrough && previous.buffered.length === 0;
  const phase: TracePhase = frame.terminal ? "replay" : caughtUp ? "live" : "catching_up";
  return {
    ...previous,
    run,
    confirmedThrough,
    phase,
    lastUpdatedAtMs: nowMs,
    frozenAtMs:
      phase === "replay"
        ? Date.parse(frame.checked_at) || nowMs
        : phase === "live"
          ? null
          : previous.frozenAtMs,
  };
}

export function withPhase(
  previous: TraceState,
  phase: TracePhase,
  nowMs: number,
  options: { stale?: boolean } = {},
): TraceState {
  if (previous.phase === phase) return previous;
  return {
    ...previous,
    phase,
    lastUpdatedAtMs: options.stale ? previous.lastUpdatedAtMs : nowMs,
    frozenAtMs:
      phase === "stale" && previous.frozenAtMs === null
        ? (previous.lastUpdatedAtMs || nowMs)
        : phase === "live"
          ? null
          : previous.frozenAtMs,
  };
}

export function markStale(previous: TraceState): TraceState {
  if (previous.phase === "stale") return previous;
  return {
    ...previous,
    phase: "stale",
    frozenAtMs: previous.frozenAtMs ?? previous.lastUpdatedAtMs,
  };
}

/** Journal RunStatus terminal values (`harness_core.contracts.execution`). */
const TERMINAL_RUN_STATES = new Set([
  "succeeded",
  "failed",
  "cancelled",
  "timed_out",
  "interrupted",
  // Legacy projection alias, still emitted by older fixtures.
  "completed",
]);

export function isTerminalRun(run: RunSummary | null): boolean {
  if (!run) return false;
  return TERMINAL_RUN_STATES.has(run.execution_state);
}

/* ------------------------------------------------------------------ */
/* Replay (frozen prefix) + health refresh                             */
/* ------------------------------------------------------------------ */

function evidenceSequence(ref: unknown): number | null {
  if (typeof ref !== "object" || ref === null) return null;
  const record = ref as { sequence?: unknown; through_sequence?: unknown };
  const candidate = record.sequence ?? record.through_sequence;
  return typeof candidate === "number" && Number.isFinite(candidate) ? candidate : null;
}

/** A projection is part of the frozen prefix when its earliest evidence is. */
function projectionVisible(evidence: readonly unknown[], through: number): boolean {
  const sequences = evidence
    .map(evidenceSequence)
    .filter((sequence): sequence is number => sequence !== null);
  if (sequences.length === 0) return true;
  return Math.min(...sequences) <= through;
}

const TERMINAL_OPERATION_STATES: ReadonlySet<string> = new Set([
  "completed",
  "failed",
  "cancelled",
  "timed_out",
  "rejected",
  "resolved",
  "interrupted",
  "unknown_outcome",
]);

function evidenceBeyond(evidence: EvidenceRef | null, through: number): boolean {
  if (!evidence) return false;
  const sequence = evidenceSequence(evidence);
  return sequence !== null && sequence > through;
}

/** Hide payload bodies that were only captured after the frozen prefix. */
function slotVisible(slot: unknown, throughAtMs: number | null): boolean {
  if (typeof slot === "string" || slot === null || typeof slot !== "object") return true;
  const descriptor = slot as { captured_at?: unknown };
  if (typeof descriptor.captured_at !== "string") return true;
  if (throughAtMs === null) return false;
  const capturedAt = Date.parse(descriptor.captured_at);
  return !Number.isFinite(capturedAt) || capturedAt <= throughAtMs;
}

/**
 * Recompute one operation for a frozen prefix: completion evidence beyond the
 * prefix must not leak an end time, duration or terminal state into the view.
 */
function clipOperation(
  operation: TraceOperation,
  through: number,
  throughAtMs: number | null,
): TraceOperation {
  let next = operation;
  if (evidenceBeyond(operation.timing.end_evidence, through)) {
    const execution_state = TERMINAL_OPERATION_STATES.has(operation.execution_state)
      ? "started"
      : operation.execution_state;
    next = {
      ...next,
      execution_state,
      timing: { ...operation.timing, end_at: null, duration_ms: null, end_evidence: null },
    };
  }
  const slots = operation.payload_slots.filter((slot) => slotVisible(slot, throughAtMs));
  if (slots.length !== operation.payload_slots.length) {
    next = { ...next, payload_slots: slots };
  }
  return next;
}

function issueStartSequence(issue: TraceHealth["issues"][number]): number | null {
  const candidates: number[] = [];
  for (const ref of issue.evidence) {
    const sequence = evidenceSequence(ref);
    if (sequence !== null) candidates.push(sequence);
  }
  const range = issue.range as { from_sequence?: unknown } | undefined;
  if (typeof range?.from_sequence === "number" && Number.isFinite(range.from_sequence)) {
    candidates.push(range.from_sequence);
  }
  return candidates.length === 0 ? null : Math.min(...candidates);
}

/** Frozen health: only issues provable inside the prefix, never a future watermark. */
function clipHealth(health: TraceHealth, through: number): TraceHealth {
  return {
    ...health,
    through_sequence: Math.min(health.through_sequence, through),
    issues: health.issues.filter((issue) => {
      const start = issueStartSequence(issue);
      return start === null || start <= through;
    }),
  };
}

export function setPlaybackThrough(previous: TraceState, through: number | null): TraceState {
  const clamped =
    through === null ? null : Math.max(1, Math.min(Math.trunc(through), previous.throughSequence));
  if (previous.playbackThrough === clamped) return previous;
  return { ...previous, playbackThrough: clamped };
}

/**
 * Derived view for the four panes while replay is active. Ingestion state is
 * untouched: live frames keep arriving into the underlying trace. Everything the
 * prefix cannot prove (future events, relations, terminal end times, payload
 * bodies, health issues, confirmed watermark) is withheld.
 */
export function projectPlaybackTrace(trace: TraceState): TraceState {
  const through = trace.playbackThrough;
  if (through === null) return trace;
  const prefixEvent = trace.events.find((event) => event.sequence === through) ?? null;
  const throughAtMs = prefixEvent ? Date.parse(prefixEvent.occurred_at) : null;
  return {
    ...trace,
    confirmedThrough: Math.min(trace.confirmedThrough, through),
    events: trace.events.filter((event) => event.sequence <= through),
    operations: trace.operations
      .filter((operation) => projectionVisible(operation.evidence, through))
      .map((operation) => clipOperation(operation, through, throughAtMs)),
    relations: trace.relations.filter((relation) => projectionVisible(relation.evidence, through)),
    health: trace.health ? clipHealth(trace.health, through) : null,
  };
}

/** Whether a selection target is provable inside the currently rendered prefix. */
export function prefixContainsSelection(
  trace: TraceState,
  selection: { kind: string; id: string },
): boolean {
  const through = trace.playbackThrough;
  if (through === null) return true;
  const prefixEvent = trace.events.find((event) => event.sequence === through) ?? null;
  const throughAtMs = prefixEvent ? Date.parse(prefixEvent.occurred_at) : null;
  switch (selection.kind) {
    case "run":
      return true;
    case "event":
      return trace.events.some((event) => event.event_id === selection.id && event.sequence <= through);
    case "operation": {
      const operation = trace.operations.find((candidate) => candidate.operation_id === selection.id);
      return operation ? projectionVisible(operation.evidence, through) : false;
    }
    case "relation": {
      const relation = trace.relations.find((candidate) => candidate.relation_id === selection.id);
      return relation ? projectionVisible(relation.evidence, through) : false;
    }
    case "payload": {
      for (const operation of trace.operations) {
        for (const slot of operation.payload_slots) {
          const slotId = typeof slot === "string" ? slot : slot.slot_id;
          if (slotId !== selection.id) continue;
          return projectionVisible(operation.evidence, through) && slotVisible(slot, throughAtMs);
        }
      }
      return false;
    }
    case "interaction": {
      const modelOperationId = selection.id.startsWith("interaction:")
        ? selection.id.slice("interaction:".length)
        : null;
      if (modelOperationId === null) return false;
      const operation = trace.operations.find(
        (candidate) => candidate.operation_id === modelOperationId,
      );
      return operation ? projectionVisible(operation.evidence, through) : false;
    }
    default:
      return false;
  }
}

/** Next durable event strictly after/before the current playback position. */
export function adjacentPlaybackSequence(trace: TraceState, direction: 1 | -1): number | null {
  const current = trace.playbackThrough ?? trace.throughSequence;
  const sequences = trace.events.map((event) => event.sequence);
  if (direction === 1) return sequences.find((sequence) => sequence > current) ?? null;
  for (let index = sequences.length - 1; index >= 0; index -= 1) {
    const sequence = sequences[index]!;
    if (sequence < current) return sequence;
  }
  return null;
}

export function edgePlaybackSequence(trace: TraceState, edge: "first" | "last"): number | null {
  if (trace.events.length === 0) return null;
  return edge === "first"
    ? trace.events[0]!.sequence
    : trace.events[trace.events.length - 1]!.sequence;
}

export function applyHealthUpdate(previous: TraceState, health: TraceHealth, nowMs: number): TraceState {
  return {
    ...previous,
    health,
    confirmedThrough: Math.max(previous.confirmedThrough, health.through_sequence),
    lastUpdatedAtMs: nowMs,
  };
}

/** Terminal observation: freeze at the checked watermark time (replay phase). */
export function markReplay(previous: TraceState, checkedAtMs: number | null, nowMs: number): TraceState {
  const frozenAtMs =
    previous.frozenAtMs ??
    (checkedAtMs !== null && Number.isFinite(checkedAtMs) ? checkedAtMs : nowMs);
  if (previous.phase === "replay" && previous.frozenAtMs === frozenAtMs) return previous;
  return { ...previous, phase: "replay", frozenAtMs, lastUpdatedAtMs: nowMs };
}
