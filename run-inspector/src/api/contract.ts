/**
 * Harness Run Inspector wire DTOs (trace-v1, read-only).
 *
 * Source of truth: docs/contracts/harness-run-inspector-trace-v1.md
 *
 * Notes for adapters:
 * - The wire encodes durable sequences as decimal strings. This client
 *   normalizes them to `number` at the API boundary because every consumer
 *   orders/compares them arithmetically (see api/inspector.ts). IDs stay
 *   opaque, case-sensitive strings.
 * - These values are evidence only. URL/query parameters only *locate*
 *   resources; they never grant identity, ownership or visibility. The server
 *   re-checks auth/ownership on every request.
 * - Unknown values are surfaced as their literal wire string instead of being
 *   dropped, so newer backend events keep their durable cursor slot.
 */

export const TRACE_SCHEMA_VERSION = "1.0";

/** Durable journal sequence. Normalized to a number at the client boundary. */
export type Sequence = number;

export type EvidenceRef =
  | { source: "journal_event"; run_id: string; event_id: string; sequence: Sequence }
  | { source: "journal_step"; run_id: string; step_id: string; through_sequence: Sequence }
  | { source: "journal_state"; run_id: string; state_version: number; through_sequence: Sequence }
  | { source: "host_observation"; run_id: string; observation_id: string; observed_at: string };

/* ------------------------------------------------------------------ */
/* RunSummary                                                          */
/* ------------------------------------------------------------------ */

export interface RunUsage {
  input_tokens?: number | null;
  output_tokens?: number | null;
  total_tokens?: number | null;
}

export interface RunSummary {
  run_id: string;
  session_id: string;
  run_kind: string;
  state_version: number;
  /** Raw Journal RunStatus; "unknown" when the projection cannot state it. */
  execution_state: string;
  created_at: string;
  updated_at: string;
  started_at: string | null;
  ended_at: string | null;
  last_durable_sequence: Sequence;
  safe_error_code?: string | null;
  usage?: RunUsage | null;
  evidence: EvidenceRef[];
}

/* ------------------------------------------------------------------ */
/* TraceOperation                                                      */
/* ------------------------------------------------------------------ */

export const OPERATION_KINDS = [
  "run",
  "context",
  "compaction",
  "model",
  "tool",
  "hook",
  "approval_wait",
  "user_input_wait",
  "child_wait",
  "pause_wait",
  "reconciliation_wait",
] as const;
export type OperationKind = (typeof OPERATION_KINDS)[number];

export const OPERATION_STATES = [
  "unknown",
  "intent_recorded",
  "started",
  "waiting",
  "completed",
  "failed",
  "cancelled",
  "timed_out",
  "rejected",
  "resolved",
  "interrupted",
  "unknown_outcome",
] as const;
export type OperationState = (typeof OPERATION_STATES)[number];

export const TIMING_BASES = [
  "committed_lifecycle",
  "step_lifecycle",
  "measured_boundary",
  "unknown",
] as const;
export type TimingBasis = (typeof TIMING_BASES)[number];

export interface OperationTiming {
  start_at: string | null;
  end_at: string | null;
  duration_ms: number | null;
  basis: TimingBasis;
  start_evidence: EvidenceRef | null;
  end_evidence: EvidenceRef | null;
}

export interface OperationRole {
  role: "main" | "review" | "summary" | "other";
  model_call_id?: string | null;
}

export const PAYLOAD_KINDS = [
  "model_request",
  "model_response",
  "context_fragment",
  "tool_arguments",
  "tool_result",
  "approval_detail",
  "exception_summary",
] as const;
export type PayloadKind = (typeof PAYLOAD_KINDS)[number];

export const CAPTURE_STATES = [
  "disabled",
  "not_captured",
  "available",
  "expired",
  "revoked",
  "failed",
  "unavailable",
  "restricted",
  "unknown",
] as const;
export type CaptureState = (typeof CAPTURE_STATES)[number];

export type BoundaryKind = "provider_adapter" | "executor" | "domain_port";

export interface PayloadQuality {
  redacted: boolean | null;
  truncated: boolean | null;
}

export interface PayloadDescriptor {
  slot_id: string;
  run_id: string;
  operation_id: string;
  kind: PayloadKind;
  boundary: BoundaryKind;
  capture_state: CaptureState;
  /**
   * The fixture and trace-v1 contract use `{redacted, truncated}`; the live
   * backend currently emits a single quality string, so both shapes are kept.
   */
  quality: PayloadQuality | string;
  captured_at: string | null;
  expires_at: string | null;
  safe_code?: string | null;
  byte_count?: number | null;
}

/**
 * The live projection attaches payload slots to operations as slot-id strings
 * (the descriptors are fetched from the payloads route). The fixture and older
 * contract versions embed full descriptors; views accept both.
 */
export type PayloadSlotRef = PayloadDescriptor | string;

/** Non-body payload index: authoritative descriptors for a run's captured slots. */
export interface PayloadDescriptorListPage {
  schema_version: string;
  payloads: PayloadDescriptor[];
}

export interface OperationExtension {
  hook?: {
    point: string;
    hook_id: string;
    version: string;
    returned_code?: string | null;
    applied_code?: string | null;
  } | null;
}

export interface TraceOperation {
  operation_id: string;
  run_id: string;
  kind: OperationKind;
  role?: OperationRole | null;
  /** Existing domain IDs only (model_call_id, invocation_id, step_id, ...). */
  ids: Record<string, string>;
  execution_state: OperationState;
  evidence: EvidenceRef[];
  /** At most one endpoint may be present; open intervals are frozen at the
   *  observation watermark by the UI. */
  timing: OperationTiming;
  extension?: OperationExtension | null;
  safe_code?: string | null;
  /**
   * Whitelisted enums / presence flags / bounded numbers, plus bounded nested
   * objects the Host projector already publishes. Model operations carry
   * `usage` (`input_tokens`, `output_tokens`, `total_tokens`,
   * `cache_read_tokens`, `cache_write_tokens`, `cache_miss_tokens`,
   * `reasoning_tokens`), `provider_usage` (flat dotted token-only counters),
   * `call_kind`, `attempt` and `first_token_latency_ms`. The server projection
   * owns the whitelist; the UI only reads documented keys defensively.
   */
  facts?: Record<string, unknown>;
  payload_slots: PayloadSlotRef[];
}

/* ------------------------------------------------------------------ */
/* TraceRelation                                                       */
/* ------------------------------------------------------------------ */

export const RELATION_KINDS = [
  "caused",
  "contains",
  "context_input",
  "model_proposed",
  "reviewed",
  "requested_wait",
  "resolved_wait",
  "reconciles",
  "resumes",
  "continues",
  "child_of",
  "exchange",
] as const;
export type RelationKind = (typeof RELATION_KINDS)[number];

export const MESSAGE_PHASES = [
  "request_handoff",
  "response_opened",
  "response_terminal",
] as const;
export type MessagePhase = (typeof MESSAGE_PHASES)[number];

export interface TraceRelation {
  relation_id: string;
  run_id: string;
  from_operation_id: string;
  to_operation_id: string;
  kind: RelationKind;
  evidence: EvidenceRef[];
  occurred_at: string | null;
  message_phase?: MessagePhase | null;
  boundary?: BoundaryKind | null;
}

/* ------------------------------------------------------------------ */
/* TraceEvent                                                          */
/* ------------------------------------------------------------------ */

export interface TraceEvent {
  event_id: string;
  run_id: string;
  sequence: Sequence;
  occurred_at: string;
  /** EventType from the Journal, or "unmapped" for forward-compatible events. */
  event_type: string;
  source_schema_version: string;
  ids: Record<string, string>;
  /** Whitelisted fields only; defaults to {}. */
  data: Record<string, unknown>;
  durability: "durable_fact";
}

/* ------------------------------------------------------------------ */
/* TraceHealth                                                         */
/* ------------------------------------------------------------------ */

export type HealthPhase = "not_checked" | "ok" | "degraded" | "incomplete";
export type HealthCoverage = "durable_only" | "durable_and_authorized_capture";
export const HEALTH_ISSUE_CODES = [
  "sequence_gap",
  "conflicting_duplicate",
  "missing_terminal",
  "incomplete_operation",
  "unresolved_relation",
  "retained_history_partial",
  "unsupported_event",
  "capture_failed",
  "capture_unavailable",
  "clock_skew",
  "observation_stale",
  "unknown_effect",
] as const;
export type HealthIssueCode = (typeof HEALTH_ISSUE_CODES)[number];

export interface HealthIssue {
  code: HealthIssueCode | string;
  severity: "info" | "warning" | "error";
  range?: { from_sequence: Sequence; through_sequence: Sequence } | null;
  evidence: EvidenceRef[];
}

export interface TraceHealth {
  run_id: string;
  through_sequence: Sequence;
  checked_at: string;
  phase: HealthPhase;
  coverage: HealthCoverage;
  checked_range: { from_sequence: Sequence; through_sequence: Sequence } | null;
  issues: HealthIssue[];
}

/* ------------------------------------------------------------------ */
/* Cursor / observation                                                */
/* ------------------------------------------------------------------ */

export interface ReplayCursor {
  token: string;
  run_id: string;
  after_sequence: Sequence;
  schema_version: string;
}

/**
 * Observation state of the selected run (derived client-side):
 * - loading: snapshot not ready yet
 * - catching_up: events after the contiguous prefix are still being read
 * - live: contiguous prefix applied up to the server-verified watermark
 * - stale: connection lost/timed out; open time bars freeze at the watermark
 * - replay: run terminal and watermark confirmed; no live tail
 * - unobservable: hidden/nonexistent (404 indistinguishable) or no access
 */
export const OBSERVATION_PHASES = [
  "idle",
  "loading",
  "catching_up",
  "live",
  "stale",
  "replay",
  "unobservable",
] as const;
export type ObservationPhase = (typeof OBSERVATION_PHASES)[number];

export interface ObservationState {
  phase: ObservationPhase;
  confirmed_through: Sequence | null;
  last_verified_at: string | null;
}
