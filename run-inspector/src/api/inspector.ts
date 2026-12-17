import type {
  HealthIssue,
  PayloadDescriptor,
  PayloadDescriptorListPage,
  ReplayCursor,
  RunSummary,
  TraceEvent,
  TraceHealth,
  TraceOperation,
  TraceRelation,
} from "./contract";
import { TRACE_SCHEMA_VERSION } from "./contract";
import type { MessagePhase, RelationKind } from "./contract";

export type {
  PayloadDescriptor,
  PayloadDescriptorListPage,
  ReplayCursor,
  RunSummary,
  TraceEvent,
  TraceHealth,
  TraceOperation,
  TraceRelation,
} from "./contract";

/* ------------------------------------------------------------------ */
/* Response envelopes (trace-v1)                                       */
/* ------------------------------------------------------------------ */

export interface RunListPage {
  schema_version: string;
  runs: RunSummary[];
  next_cursor: string | null;
}

export interface SnapshotResponse {
  schema_version: string;
  run: RunSummary;
  through_sequence: number;
  resume_cursor: ReplayCursor | string | null;
  earliest_sequence: number | null;
  events: TraceEvent[];
  operations: TraceOperation[];
  relations: TraceRelation[];
  health: TraceHealth;
  next_page_token: string | null;
}

export interface EventsPage {
  schema_version: string;
  events: TraceEvent[];
  operation_upserts: TraceOperation[];
  relation_upserts: TraceRelation[];
  through_sequence: number;
  next_cursor: ReplayCursor | string | null;
  next_page_token: string | null;
}

/** Health route envelope: `{schema_version, health}` (read-only, no-store). */
export interface HealthReport {
  schema_version: string;
  health: TraceHealth;
}

export interface SafePayloadBody {
  /** The live API currently emits `utf-8`; fixtures may emit `json` or `text`. */
  encoding: string;
  content: unknown;
}

export interface PayloadResponse {
  descriptor: PayloadDescriptor;
  /** null when capture is unavailable/expired/revoked: absence is not evidence. */
  body: SafePayloadBody | null;
}

export interface TraceExportResponse {
  schema_version: string;
  generated_at: string;
  run: RunSummary;
  through_sequence: number;
  earliest_sequence: number | null;
  truncated_events: boolean;
  health: TraceHealth;
  events: TraceEvent[];
  operations: TraceOperation[];
  relations: TraceRelation[];
}

/* ------------------------------------------------------------------ */
/* Stream frames                                                       */
/* ------------------------------------------------------------------ */

export interface EventFrame {
  type: "event";
  event: TraceEvent;
  /** SSE id token issued after this event; used as Last-Event-ID on reconnect. */
  cursor: string | null;
  /** Operation projections changed by this event, when the server includes them. */
  operation_upserts?: TraceOperation[];
  /** Relation projections changed by this event, when the server includes them. */
  relation_upserts?: TraceRelation[];
}

export interface WatermarkFrame {
  type: "watermark";
  run: RunSummary | null;
  through_sequence: number;
  checked_at: string;
  terminal: boolean;
}

export interface SnapshotRequiredControl {
  type: "snapshot_required";
  reason: string;
}

export interface StreamEndControl {
  type: "stream_end";
  reason?: string;
}

export interface StreamErrorControl {
  type: "error";
  message: string;
  retryable: boolean;
}

export type StreamControl = SnapshotRequiredControl | StreamEndControl | StreamErrorControl;
export type StreamFrame = EventFrame | WatermarkFrame | StreamControl;

export interface StreamHandlers {
  onFrame(frame: StreamFrame): void;
}

export interface SubscribeOptions {
  /** Cursor token of the last contiguous applied event (or snapshot resume cursor). */
  after?: string | null;
  signal?: AbortSignal;
}

export interface EventSubscription {
  close(): void;
}

export interface FetchOptions {
  signal?: AbortSignal;
}

export interface FetchRunsParams extends FetchOptions {
  limit?: number;
  cursor?: string | null;
  /**
   * Owner-scoped server-side filters (V2-8). The server filters before it binds
   * the cursor, so repeated pages keep the same filter. Bodies/raw user input
   * are never searchable here.
   */
  state?: string | null;
  /** Free text over run ID, session ID and the authorized run summary. */
  query?: string | null;
  /** Inclusive ISO-8601 lower bound on run creation/update time. */
  since?: string | null;
  /** Exclusive ISO-8601 upper bound on run creation/update time. */
  until?: string | null;
}

export interface FetchEventsParams extends FetchOptions {
  after?: string | null;
  through?: number | null;
  limit?: number;
  pageToken?: string | null;
}

/**
 * Replay prefix options (V2-2): a snapshot/export at a durable `through`
 * sequence contains only evidence provable in that prefix. The server may
 * return less than requested (retention/permission); `through_sequence` in the
 * response is authoritative.
 */
export interface SnapshotFetchOptions extends FetchOptions {
  through?: number | null;
}

export interface ExportFetchOptions extends FetchOptions {
  through?: number | null;
}

function normalizePayloadBody(raw: unknown): SafePayloadBody | null {
  const source = asRecord(raw);
  if (!source) return null;
  return { encoding: str(source.encoding) ?? "text", content: source.content };
}

/* ------------------------------------------------------------------ */
/* Replaceable API client                                              */
/* ------------------------------------------------------------------ */

/**
 * The whole RI4-RI7 UI talks to the backend through this interface.
 * RI4-RI7 ship a deterministic fixture implementation; RI3/RI9 wire the HTTP
 * implementation (same-origin, cookie-authenticated, read-only GET/SSE) without
 * touching the store or any view.
 */
export interface InspectorApi {
  readonly mode: "fixture" | "http";
  fetchRuns(options?: FetchRunsParams): Promise<RunListPage>;
  fetchSnapshot(
    sessionId: string,
    runId: string,
    pageToken: string | null,
    options?: SnapshotFetchOptions,
  ): Promise<SnapshotResponse>;
  fetchEvents(
    sessionId: string,
    runId: string,
    params?: FetchEventsParams,
  ): Promise<EventsPage>;
  subscribeEvents(
    sessionId: string,
    runId: string,
    options: SubscribeOptions,
    handlers: StreamHandlers,
  ): EventSubscription;
  fetchPayload(
    sessionId: string,
    runId: string,
    slotId: string,
    options?: FetchOptions,
  ): Promise<PayloadResponse>;
  /** Authoritative descriptor index for a run (metadata only, no bodies). */
  fetchPayloads?(
    sessionId: string,
    runId: string,
    options?: FetchOptions,
  ): Promise<PayloadDescriptorListPage>;
  exportTrace(
    sessionId: string,
    runId: string,
    options?: ExportFetchOptions,
  ): Promise<TraceExportResponse>;
  /** Real mode revalidates the watermark/health; fixtures answer from the scenario. */
  fetchHealth(
    sessionId: string,
    runId: string,
    options?: FetchOptions,
  ): Promise<HealthReport>;
}

/* ------------------------------------------------------------------ */
/* Errors                                                              */
/* ------------------------------------------------------------------ */

export class InspectorApiError extends Error {
  readonly status: number;
  readonly code: string | null;
  constructor(message: string, status = 0, code: string | null = null) {
    super(message);
    this.name = "InspectorApiError";
    this.status = status;
    this.code = code;
  }
}

/** Hidden and nonexistent resources are indistinguishable (same 404). */
export class InspectorNotFoundError extends InspectorApiError {
  constructor(message = "run is not observable") {
    super(message, 404, "not_found");
    this.name = "InspectorNotFoundError";
  }
}

export class SnapshotRequiredError extends InspectorApiError {
  constructor(reason = "snapshot_required") {
    super(reason, 409, "snapshot_required");
    this.name = "SnapshotRequiredError";
  }
}

export class InspectorUnauthenticatedError extends InspectorApiError {
  constructor(message = "not signed in") {
    super(message, 401, "unauthenticated");
    this.name = "InspectorUnauthenticatedError";
  }
}

export class InspectorInvalidCursorError extends InspectorApiError {
  constructor(message = "invalid_cursor") {
    super(message, 400, "invalid_cursor");
    this.name = "InspectorInvalidCursorError";
  }
}

export function isAbortError(error: unknown): boolean {
  return (
    typeof error === "object" &&
    error !== null &&
    ((error as { name?: string }).name === "AbortError" ||
      (error as { code?: string }).code === "ABORT_ERR")
  );
}

/* ------------------------------------------------------------------ */
/* SSE parsing (pure, unit-testable without network)                   */
/* ------------------------------------------------------------------ */

export interface SseTextFrame {
  event: string;
  data: string;
  id: string | null;
}

/**
 * Incremental SSE frame parser. Handles CRLF, multi-line `data:`, comments
 * (heartbeats), and preserves the `id:` token to use as Last-Event-ID.
 */
export function createSseParser(): { push(chunk: string): SseTextFrame[]; flush(): SseTextFrame[] } {
  let buffer = "";
  let eventName = "";
  let dataLines: string[] = [];
  let id: string | null = null;

  function dispatch(): SseTextFrame | null {
    if (dataLines.length === 0) {
      eventName = "";
      id = null;
      return null;
    }
    const frame: SseTextFrame = {
      event: eventName || "message",
      data: dataLines.join("\n"),
      id,
    };
    eventName = "";
    dataLines = [];
    id = null;
    return frame;
  }

  function parseLines(final: boolean): SseTextFrame[] {
    const frames: SseTextFrame[] = [];
    for (;;) {
      const newline = buffer.indexOf("\n");
      if (newline === -1) break;
      let line = buffer.slice(0, newline);
      buffer = buffer.slice(newline + 1);
      if (line.endsWith("\r")) line = line.slice(0, -1);
      if (line === "") {
        const frame = dispatch();
        if (frame) frames.push(frame);
        continue;
      }
      if (line.startsWith(":")) continue; // heartbeat / comment
      const colon = line.indexOf(":");
      const field = colon === -1 ? line : line.slice(0, colon);
      let value = colon === -1 ? "" : line.slice(colon + 1);
      if (value.startsWith(" ")) value = value.slice(1);
      if (field === "event") eventName = value;
      else if (field === "data") dataLines.push(value);
      else if (field === "id") id = value;
      // `retry`, unknown fields: ignored.
    }
    if (final) {
      // A trailing unterminated block is *not* dispatched: SSE requires the
      // blank line terminator, and a half frame must never advance a cursor.
      buffer = "";
    }
    return frames;
  }

  return {
    push(chunk: string): SseTextFrame[] {
      buffer += chunk;
      return parseLines(false);
    },
    flush(): SseTextFrame[] {
      return parseLines(true);
    },
  };
}

function asRecord(value: unknown): Record<string, unknown> | null {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

function asArray(value: unknown): unknown[] {
  return Array.isArray(value) ? value : [];
}

function str(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function num(value: unknown): number | null {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && /^\d+$/.test(value)) return Number(value);
  return null;
}

function int(value: unknown, fallback = 0): number {
  return num(value) ?? fallback;
}

function record(value: unknown): Record<string, unknown> {
  return asRecord(value) ?? {};
}

function normalizeRoleName(value: string | null): NonNullable<TraceOperation["role"]>["role"] {
  return value === "main" || value === "review" || value === "summary" ? value : "other";
}

/**
 * The live projection sends `role` as a plain string and payload slots as
 * slot-id strings; fixtures send structured variants. Evidence sequences may
 * also arrive as decimal strings, so they are normalized here as well.
 */
function normalizeEvidence(raw: unknown): TraceOperation["evidence"] {
  return asArray(raw).map((item) => {
    const source = record(item);
    const sourceKind = str(source.source) ?? "journal_event";
    const normalized: Record<string, unknown> = { ...source, source: sourceKind };
    for (const key of ["sequence", "through_sequence", "state_version"]) {
      const value = num(source[key]);
      if (value !== null) normalized[key] = value;
    }
    return normalized as unknown as TraceOperation["evidence"][number];
  });
}

function normalizeRange(raw: unknown): { from_sequence: number; through_sequence: number } | null {
  const source = asRecord(raw);
  if (!source) return null;
  const from = num(source.from_sequence) ?? num(source.earliest_sequence);
  const through = num(source.through_sequence);
  if (from === null || through === null) return null;
  return { from_sequence: from, through_sequence: through };
}

function normalizeHealth(raw: unknown, fallbackRunId = ""): TraceHealth | null {
  const source = asRecord(raw);
  if (!source) return null;
  return {
    run_id: str(source.run_id) ?? fallbackRunId,
    through_sequence: int(source.through_sequence),
    checked_at: str(source.checked_at) ?? "",
    phase: (str(source.phase) ?? "not_checked") as TraceHealth["phase"],
    coverage: (str(source.coverage) ?? "durable_only") as TraceHealth["coverage"],
    checked_range: normalizeRange(source.checked_range),
    issues: asArray(source.issues)
      .map((item): HealthIssue | null => {
        const issue = asRecord(item);
        const code = issue ? str(issue.code) : null;
        if (!issue || !code) return null;
        const severity = str(issue.severity);
        return {
          code,
          severity:
            severity === "error" || severity === "warning" || severity === "info" ? severity : "info",
          range: normalizeRange(issue.range),
          evidence: normalizeEvidence(issue.evidence),
        };
      })
      .filter((issue): issue is HealthIssue => issue !== null),
  };
}

function normalizeQuality(raw: unknown): PayloadDescriptor["quality"] {
  if (typeof raw === "string") return raw;
  const source = asRecord(raw);
  if (!source) return { redacted: null, truncated: null };
  return {
    redacted: typeof source.redacted === "boolean" ? source.redacted : null,
    truncated: typeof source.truncated === "boolean" ? source.truncated : null,
  };
}

export function normalizePayloadDescriptor(raw: unknown): PayloadDescriptor | null {
  const source = asRecord(raw);
  if (!source) return null;
  const slotId = str(source.slot_id);
  if (!slotId) return null;
  return {
    slot_id: slotId,
    run_id: str(source.run_id) ?? "",
    operation_id: str(source.operation_id) ?? "",
    kind: (str(source.kind) ?? "unknown") as PayloadDescriptor["kind"],
    boundary: (str(source.boundary) ?? "provider_adapter") as PayloadDescriptor["boundary"],
    capture_state: (str(source.capture_state) ?? "unknown") as PayloadDescriptor["capture_state"],
    quality: normalizeQuality(source.quality),
    captured_at: str(source.captured_at),
    expires_at: str(source.expires_at),
    safe_code: str(source.safe_code),
    byte_count: num(source.byte_count),
  };
}

function strMap(value: unknown): Record<string, string> {
  const source = asRecord(value);
  const result: Record<string, string> = {};
  if (!source) return result;
  for (const [key, item] of Object.entries(source)) {
    if (typeof item === "string") result[key] = item;
  }
  return result;
}

/**
 * Converts the wire form (decimal-string sequences, optional envelopes) into
 * the client DTO form. Unknown/extra fields are preserved where safe.
 */
export function normalizeEvent(raw: unknown): TraceEvent | null {
  const source = asRecord(raw);
  if (!source) return null;
  const eventId = str(source.event_id);
  const runId = str(source.run_id);
  const sequence = num(source.sequence);
  const occurredAt = str(source.occurred_at);
  const eventType = str(source.event_type);
  if (!eventId || !runId || sequence === null || !occurredAt || !eventType) return null;
  return {
    event_id: eventId,
    run_id: runId,
    sequence,
    occurred_at: occurredAt,
    event_type: eventType,
    source_schema_version: str(source.source_schema_version) ?? TRACE_SCHEMA_VERSION,
    ids: strMap(source.ids),
    data: record(source.data),
    durability: "durable_fact",
  };
}

export function normalizeOperation(raw: unknown): TraceOperation | null {
  const source = asRecord(raw);
  if (!source) return null;
  const operationId = str(source.operation_id);
  if (!operationId) return null;
  const timing = record(source.timing);
  const roleSource = asRecord(source.role);
  const roleName =
    typeof source.role === "string"
      ? source.role
      : roleSource
        ? str(roleSource.role)
        : null;
  return {
    operation_id: operationId,
    run_id: str(source.run_id) ?? "",
    kind: (str(source.kind) ?? "model") as TraceOperation["kind"],
    role: roleName
      ? {
          role: normalizeRoleName(roleName),
          model_call_id: roleSource ? str(roleSource.model_call_id) : null,
        }
      : null,
    ids: strMap(source.ids),
    execution_state: (str(source.execution_state) ?? "unknown") as TraceOperation["execution_state"],    evidence: normalizeEvidence(source.evidence),
    timing: {
      start_at: str(timing.start_at),
      end_at: str(timing.end_at),
      duration_ms: num(timing.duration_ms),
      basis: (str(timing.basis) ?? "unknown") as TraceOperation["timing"]["basis"],
      start_evidence: normalizeEvidence(timing.start_evidence ? [timing.start_evidence] : [])[0] ?? null,
      end_evidence: normalizeEvidence(timing.end_evidence ? [timing.end_evidence] : [])[0] ?? null,
    },
    extension: (source.extension ?? null) as TraceOperation["extension"],
    safe_code: str(source.safe_code),
    facts: (asRecord(source.facts) ?? {}) as TraceOperation["facts"],
    payload_slots: asArray(source.payload_slots)
      .map((item) => (typeof item === "string" ? item : normalizePayloadDescriptor(item)))
      .filter((item): item is PayloadDescriptor | string => item !== null),
  };
}

export function normalizeRelation(raw: unknown): TraceRelation | null {
  const source = asRecord(raw);
  if (!source) return null;
  const relationId = str(source.relation_id);
  if (!relationId) return null;
  return {
    relation_id: relationId,
    run_id: str(source.run_id) ?? "",
    from_operation_id: str(source.from_operation_id) ?? "",
    to_operation_id: str(source.to_operation_id) ?? "",
    kind: (str(source.kind) ?? "contains") as RelationKind,
    evidence: asArray(source.evidence) as TraceRelation["evidence"],
    occurred_at: str(source.occurred_at),
    message_phase: (str(source.message_phase) as MessagePhase | null) ?? null,
    boundary: (str(source.boundary) as TraceRelation["boundary"]) ?? null,
  };
}

export function normalizeRunSummary(raw: unknown): RunSummary | null {
  const source = asRecord(raw);
  if (!source) return null;
  const runId = str(source.run_id);
  const sessionId = str(source.session_id);
  if (!runId || !sessionId) return null;
  return {
    run_id: runId,
    session_id: sessionId,
    run_kind: str(source.run_kind) ?? "unknown",
    state_version: int(source.state_version),
    execution_state: str(source.execution_state) ?? "unknown",
    created_at: str(source.created_at) ?? "",
    updated_at: str(source.updated_at) ?? "",
    started_at: str(source.started_at),
    ended_at: str(source.ended_at),
    last_durable_sequence: int(source.last_durable_sequence),
    safe_error_code: str(source.safe_error_code),
    usage: (asRecord(source.usage) ?? null) as RunSummary["usage"],
    evidence: asArray(source.evidence) as RunSummary["evidence"],
  };
}

function normalizeCursor(raw: unknown): ReplayCursor | string | null {
  if (typeof raw === "string") return raw;
  const source = asRecord(raw);
  if (!source) return null;
  const token = str(source.token);
  if (!token) return null;
  return {
    token,
    run_id: str(source.run_id) ?? "",
    after_sequence: num(source.after_sequence) ?? 0,
    schema_version: str(source.schema_version) ?? TRACE_SCHEMA_VERSION,
  };
}

export function normalizeSnapshot(raw: unknown): SnapshotResponse | null {
  const source = asRecord(raw);
  if (!source) return null;
  const run = normalizeRunSummary(source.run);
  if (!run) return null;
  const health = normalizeHealth(source.health, run.run_id);
  if (!health) return null;
  return {
    schema_version: str(source.schema_version) ?? TRACE_SCHEMA_VERSION,
    run,
    through_sequence: int(source.through_sequence),
    resume_cursor: normalizeCursor(source.resume_cursor),
    earliest_sequence: num(source.earliest_sequence),
    events: asArray(source.events)
      .map(normalizeEvent)
      .filter((event): event is TraceEvent => event !== null)
      .sort((a, b) => a.sequence - b.sequence),
    operations: asArray(source.operations)
      .map(normalizeOperation)
      .filter((op): op is TraceOperation => op !== null),
    relations: asArray(source.relations)
      .map(normalizeRelation)
      .filter((rel): rel is TraceRelation => rel !== null),
    health,
    next_page_token: str(source.next_page_token),
  };
}

/** Health route payload (`{schema_version, health}`); exported for tests. */
export function normalizeHealthReport(raw: unknown): HealthReport | null {
  const source = asRecord(raw);
  if (!source) return null;
  const health = normalizeHealth(source.health);
  if (!health) return null;
  return {
    schema_version: str(source.schema_version) ?? TRACE_SCHEMA_VERSION,
    health,
  };
}

export function normalizeEventsPage(raw: unknown): EventsPage | null {
  const source = asRecord(raw);
  if (!source) return null;
  return {
    schema_version: str(source.schema_version) ?? TRACE_SCHEMA_VERSION,
    events: asArray(source.events)
      .map(normalizeEvent)
      .filter((event): event is TraceEvent => event !== null)
      .sort((a, b) => a.sequence - b.sequence),
    operation_upserts: asArray(source.operation_upserts)
      .map(normalizeOperation)
      .filter((op): op is TraceOperation => op !== null),
    relation_upserts: asArray(source.relation_upserts)
      .map(normalizeRelation)
      .filter((rel): rel is TraceRelation => rel !== null),
    through_sequence: int(source.through_sequence),
    next_cursor: normalizeCursor(source.next_cursor),
    next_page_token: str(source.next_page_token),
  };
}

function normalizeWatermark(raw: unknown): WatermarkFrame | null {
  const source = asRecord(raw);
  if (!source) return null;
  return {
    type: "watermark",
    run: normalizeRunSummary(source.run),
    through_sequence: int(source.through_sequence),
    checked_at: str(source.checked_at) ?? new Date().toISOString(),
    terminal: source.terminal === true,
  };
}

/** Maps one parsed SSE text frame to a stream frame. Malformed JSON becomes a
 *  retryable error control frame rather than silently advancing a cursor. */
export function mapSseTextFrame(frame: SseTextFrame): StreamFrame {
  if (frame.event === "snapshot_required" || frame.event === "snapshot.required") {
    let reason = "snapshot_required";
    try {
      const parsed = JSON.parse(frame.data) as unknown;
      const source = asRecord(parsed);
      reason = (source && (str(source.reason) ?? str(source.code))) ?? reason;
    } catch {
      // keep default reason
    }
    return { type: "snapshot_required", reason };
  }
  if (frame.event === "stream.end" || frame.event === "stream_end" || frame.event === "trace.end") {
    return { type: "stream_end" };
  }
  if (frame.event === "error" || frame.event === "trace.error") {
    let message = frame.data || "stream error";
    try {
      const parsed = JSON.parse(frame.data) as unknown;
      const source = asRecord(parsed);
      message = (source && str(source.message)) ?? message;
    } catch {
      // keep raw
    }
    return { type: "error", message, retryable: true };
  }

  let parsed: unknown;
  try {
    parsed = JSON.parse(frame.data);
  } catch {
    return { type: "error", message: `malformed ${frame.event} frame`, retryable: true };
  }

  if (frame.event === "trace.watermark") {
    const watermark = normalizeWatermark(parsed);
    return watermark ?? { type: "error", message: "malformed watermark frame", retryable: true };
  }

  if (frame.event === "trace.event") {
    const source = asRecord(parsed);
    const rawEvent = source && asRecord(source.event) ? source.event : parsed;
    const event = normalizeEvent(rawEvent);
    if (!event) return { type: "error", message: "malformed trace.event frame", retryable: true };
    const cursor =
      frame.id ?? (source ? (str(source.next_cursor) ?? str(source.cursor)) : null) ?? null;
    const operationUpserts = source
      ? asArray(source.operation_upserts)
          .map(normalizeOperation)
          .filter((op): op is TraceOperation => op !== null)
      : [];
    const relationUpserts = source
      ? asArray(source.relation_upserts)
          .map(normalizeRelation)
          .filter((rel): rel is TraceRelation => rel !== null)
      : [];
    return {
      type: "event",
      event,
      cursor,
      operation_upserts: operationUpserts,
      relation_upserts: relationUpserts,
    };
  }

  return { type: "error", message: `unsupported stream event ${frame.event}`, retryable: false };
}

/* ------------------------------------------------------------------ */
/* HTTP client (read-only GET/SSE, same-origin)                        */
/* ------------------------------------------------------------------ */

export interface HttpInspectorApiOptions {
  /** Same-origin by default; may be "" to keep relative URLs. */
  baseUrl?: string;
  fetchImpl?: typeof fetch;
}

/** Snapshot page size requested by default (the backend clamps it). */
const SNAPSHOT_PAGE_SIZE = 200;

function runsPath(baseUrl: string): string {
  return `${baseUrl}/api/v2/agent/inspector/runs`;
}

/** Appends only present query parameters, preserving the raw path form. */
function withQuery(path: string, params: Record<string, string | null | undefined>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== null && value !== undefined && value !== "") search.set(key, value);
  }
  const query = search.toString();
  return query ? `${path}?${query}` : path;
}

function inspectorBase(baseUrl: string, sessionId: string, runId: string): string {
  return `${baseUrl}/api/v2/agent/sessions/${encodeURIComponent(sessionId)}/runs/${encodeURIComponent(
    runId,
  )}/inspector`;
}

interface ErrorEnvelope {
  code: string | null;
  message: string | null;
}

async function readErrorEnvelope(response: Response): Promise<ErrorEnvelope> {
  try {
    const body = (await response.json()) as unknown;
    const error = asRecord(asRecord(body)?.error);
    return { code: error ? str(error.code) : null, message: error ? str(error.message) : null };
  } catch {
    return { code: null, message: null };
  }
}

/** Maps the trace-v1 error envelope to typed client errors. */
async function toApiError(response: Response, url: string): Promise<InspectorApiError> {
  const envelope = await readErrorEnvelope(response);
  const detail = envelope.message ?? envelope.code ?? `HTTP ${response.status}`;
  if (response.status === 401) return new InspectorUnauthenticatedError(detail);
  if (response.status === 404) return new InspectorNotFoundError();
  if (response.status === 409) return new SnapshotRequiredError(envelope.code ?? "snapshot_required");
  if (response.status === 400 && envelope.code === "invalid_cursor") {
    return new InspectorInvalidCursorError(detail);
  }
  return new InspectorApiError(`${detail}: ${url}`, response.status, envelope.code);
}

export function createHttpInspectorApi(options: HttpInspectorApiOptions = {}): InspectorApi {
  const baseUrl = options.baseUrl ?? "";
  const fetchImpl: typeof fetch = options.fetchImpl ?? globalThis.fetch.bind(globalThis);

  async function getJson(url: string, init: RequestInit = {}): Promise<unknown> {
    const response = await fetchImpl(url, {
      ...init,
      method: "GET",
      credentials: "include",
      headers: { Accept: "application/json", ...(init.headers ?? {}) },
      cache: "no-store",
    });
    if (!response.ok) throw await toApiError(response, url);
    if (typeof response.json !== "function") {
      throw new InspectorApiError("response is not JSON", response.status);
    }
    return response.json();
  }

  return {
    mode: "http",

    async fetchRuns(fetchOptions = {}) {
      const url = withQuery(runsPath(baseUrl), {
        limit: fetchOptions.limit ? String(fetchOptions.limit) : null,
        cursor: fetchOptions.cursor,
        state: fetchOptions.state,
        q: fetchOptions.query,
        since: fetchOptions.since,
        until: fetchOptions.until,
      });
      const payload = await getJson(url, { signal: fetchOptions.signal });
      const source = asRecord(payload);
      const runs = asArray(source?.items ?? source?.runs)
        .map(normalizeRunSummary)
        .filter((run): run is RunSummary => run !== null);
      return {
        schema_version: str(source?.schema_version) ?? TRACE_SCHEMA_VERSION,
        runs,
        next_cursor: str(source?.next_cursor),
      };
    },

    async fetchSnapshot(sessionId, runId, pageToken, fetchOptions = {}) {
      const url = withQuery(`${inspectorBase(baseUrl, sessionId, runId)}/snapshot`, {
        page_size: String(SNAPSHOT_PAGE_SIZE),
        page_token: pageToken,
        through:
          fetchOptions.through !== null && fetchOptions.through !== undefined
            ? String(fetchOptions.through)
            : null,
      });
      const payload = await getJson(url, { signal: fetchOptions.signal });
      const snapshot = normalizeSnapshot(payload);
      if (!snapshot) throw new InspectorApiError("invalid snapshot payload");
      return snapshot;
    },

    async fetchEvents(sessionId, runId, params = {}) {
      const url = withQuery(`${inspectorBase(baseUrl, sessionId, runId)}/events`, {
        after: params.after,
        through: params.through !== null && params.through !== undefined ? String(params.through) : null,
        limit: params.limit ? String(params.limit) : null,
        page_token: params.pageToken,
      });
      const payload = await getJson(url, { signal: params.signal });
      const page = normalizeEventsPage(payload);
      if (!page) throw new InspectorApiError("invalid events payload");
      return page;
    },

    subscribeEvents(sessionId, runId, subscribeOptions, handlers) {
      const controller = new AbortController();
      const onAbort = () => controller.abort();
      subscribeOptions.signal?.addEventListener("abort", onAbort, { once: true });
      const url = withQuery(`${inspectorBase(baseUrl, sessionId, runId)}/stream`, {
        after: subscribeOptions.after,
      });
      const parser = createSseParser();
      let closed = false;

      void (async () => {
        try {
          const headers: Record<string, string> = { Accept: "text/event-stream" };
          if (subscribeOptions.after) headers["Last-Event-ID"] = subscribeOptions.after;
          const response = await fetchImpl(url, {
            method: "GET",
            headers,
            credentials: "include",
            cache: "no-store",
            signal: controller.signal,
          });
          if (response.status === 409) {
            handlers.onFrame({ type: "snapshot_required", reason: "http_409" });
            return;
          }
          if (response.status === 404) {
            handlers.onFrame({ type: "error", message: "run is not observable", retryable: false });
            return;
          }
          if (response.status === 401) {
            handlers.onFrame({ type: "error", message: "not signed in", retryable: false });
            return;
          }
          if (!response.ok || !response.body) {
            handlers.onFrame({
              type: "error",
              message: `stream HTTP ${response.status}`,
              retryable: response.status >= 500,
            });
            return;
          }
          const reader = response.body.getReader();
          const decoder = new TextDecoder();
          let ended = false;
          const emit = (frame: SseTextFrame): void => {
            const mapped = mapSseTextFrame(frame);
            if (mapped.type === "stream_end") ended = true;
            handlers.onFrame(mapped);
          };
          for (;;) {
            const { done, value } = await reader.read();
            if (done) break;
            const frames = parser.push(decoder.decode(value, { stream: true }));
            for (const frame of frames) {
              if (closed) return;
              emit(frame);
            }
          }
          const tail = parser.flush();
          for (const frame of tail) {
            if (closed) return;
            emit(frame);
          }
          // A clean EOF without stream.end means the server closed the
          // response: emit an explicit terminal frame so the store can
          // reconnect instead of silently observing nothing.
          if (!ended && !closed && !controller.signal.aborted) {
            handlers.onFrame({ type: "stream_end" });
          }
        } catch (error) {
          if (isAbortError(error) || closed) return;
          handlers.onFrame({
            type: "error",
            message: error instanceof Error ? error.message : String(error),
            retryable: true,
          });
        }
      })();

      return {
        close() {
          if (closed) return;
          closed = true;
          subscribeOptions.signal?.removeEventListener("abort", onAbort);
          controller.abort();
        },
      };
    },

    async fetchPayload(sessionId, runId, slotId, fetchOptions = {}) {
      const url = `${inspectorBase(baseUrl, sessionId, runId)}/payloads/${encodeURIComponent(slotId)}`;
      const payload = await getJson(url, { signal: fetchOptions.signal });
      const source = asRecord(payload);
      const descriptor = normalizePayloadDescriptor(source?.descriptor);
      if (!source || !descriptor) throw new InspectorApiError("invalid payload response");
      return {
        descriptor,
        body: normalizePayloadBody(source.body),
      };
    },

    async fetchPayloads(sessionId, runId, fetchOptions = {}) {
      const url = `${inspectorBase(baseUrl, sessionId, runId)}/payloads`;
      const payload = await getJson(url, { signal: fetchOptions.signal });
      const source = asRecord(payload);
      if (!source) throw new InspectorApiError("invalid payloads response");
      return {
        schema_version: str(source.schema_version) ?? TRACE_SCHEMA_VERSION,
        payloads: asArray(source.payloads)
          .map(normalizePayloadDescriptor)
          .filter((item): item is PayloadDescriptor => item !== null),
      };
    },

    async fetchHealth(sessionId, runId, fetchOptions = {}) {
      const url = `${inspectorBase(baseUrl, sessionId, runId)}/health`;
      const payload = await getJson(url, { signal: fetchOptions.signal });
      const report = normalizeHealthReport(payload);
      if (!report) throw new InspectorApiError("invalid health payload");
      return report;
    },

    async exportTrace(sessionId, runId, fetchOptions = {}) {
      const url = withQuery(`${inspectorBase(baseUrl, sessionId, runId)}/export`, {
        through:
          fetchOptions.through !== null && fetchOptions.through !== undefined
            ? String(fetchOptions.through)
            : null,
      });
      const payload = await getJson(url, { signal: fetchOptions.signal });
      const source = asRecord(payload);
      const run = normalizeRunSummary(source?.run);
      const health = normalizeHealth(source?.health, run?.run_id);
      if (!source || !run || !health) throw new InspectorApiError("invalid export payload");
      return {
        schema_version: str(source.schema_version) ?? TRACE_SCHEMA_VERSION,
        generated_at: str(source.generated_at) ?? new Date().toISOString(),
        run,
        through_sequence: int(source.through_sequence),
        earliest_sequence: num(source.earliest_sequence),
        truncated_events: source.truncated_events === true,
        health,
        events: asArray(source.events).map(normalizeEvent).filter((e): e is TraceEvent => e !== null),
        operations: asArray(source.operations).map(normalizeOperation).filter((o): o is TraceOperation => o !== null),
        relations: asArray(source.relations).map(normalizeRelation).filter((r): r is TraceRelation => r !== null),
      };
    },
  };
}
