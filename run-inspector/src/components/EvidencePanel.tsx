import { Fragment, useState } from "react";
import type { ReactNode } from "react";
import type {
  EvidenceRef,
  PayloadDescriptor,
  TraceEvent,
  TraceOperation,
  TraceRelation,
} from "../api/contract";
import type { InspectorApi } from "../api/inspector";
import type { TraceState } from "../stores/traceReducer";
import type { Selection } from "../types";
import {
  deriveInteractions,
  interactionSelectionId,
  relationBasis,
  relationCategory,
  type Interaction,
} from "../lib/relations";
import { toolDisplayLabel } from "../graph/graphProjection";
import {
  evidenceLabel,
  formatCacheHitRate,
  formatDurationMs,
  formatTokenCount,
  formatUtc,
  messagePhaseLabel,
  operationKindLabel,
  operationStateLabel,
  relationKindLabel,
  shortId,
  timingBasisLabel,
} from "../lib/format";
import {
  providerUsageOfOperation,
  tokenUsageOfOperation,
} from "../trace/traceModel";
import { PayloadViewer } from "./PayloadViewer";
import "./detailV2.css";

export interface EvidencePanelProps {
  /** Visible (already prefix-clipped) trace; null while nothing is loaded. */
  trace: TraceState | null;
  selection: Selection | null;
  api: InspectorApi;
  /** Highest provable durable sequence for evidence/body reads (Lead's watermark). */
  visibleThrough: number;
  onSelect: (selection: Selection) => void;
  onLocate: (selection: Selection) => void;
}

interface DetailContext {
  trace: TraceState;
  selection: Selection;
  api: InspectorApi;
  visibleThrough: number;
  onSelect: (selection: Selection) => void;
  onLocate: (selection: Selection) => void;
}

/* ------------------------------------------------------------------ */
/* Small presentational primitives                                     */
/* ------------------------------------------------------------------ */

interface KeyValueRow {
  label: string;
  value: ReactNode;
  testId?: string;
}

function KeyValues({ rows }: { rows: readonly KeyValueRow[] }) {
  return (
    <dl className="v2-kv">
      {rows.map((row) => (
        <Fragment key={`${row.label}-${row.testId ?? "value"}`}>
          <dt>{row.label}</dt>
          <dd data-testid={row.testId}>{row.value}</dd>
        </Fragment>
      ))}
    </dl>
  );
}

function DetailHeader({
  title,
  subtitle,
  selection,
  onLocate,
}: {
  title: string;
  subtitle: string;
  selection: Selection;
  onLocate: (selection: Selection) => void;
}) {
  return (
    <header className="v2-detail-head">
      <div>
        <h2>{title}</h2>
        <p className="v2-detail-sub v2-mono">{subtitle}</p>
      </div>
      <button
        type="button"
        className="link-button small"
        data-testid="detail-locate"
        onClick={() => onLocate(selection)}
      >
        Locate in views
      </button>
    </header>
  );
}

function BasicBadge({ basis }: { basis: string }) {
  const className = basis === "observed" ? "v2-badge v2-badge-observed" : "v2-badge v2-badge-derived";
  return <span className={className}>{basis}</span>;
}

function MissingDetail({
  kindLabel,
  selection,
  onLocate,
}: {
  kindLabel: string;
  selection: Selection;
  onLocate: (selection: Selection) => void;
}) {
  return (
    <div className="v2-detail" data-testid="detail-missing">
      <DetailHeader
        title={`${kindLabel} detail`}
        subtitle={selection.id}
        selection={selection}
        onLocate={onLocate}
      />
      <div className="v2-detail-body">
        <p className="v2-empty" data-testid="detail-empty">
          {kindLabel} {selection.id} is not available in the visible prefix.
        </p>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Evidence references                                                 */
/* ------------------------------------------------------------------ */

function resolveEvidenceEvent(ref: EvidenceRef, trace: TraceState): TraceEvent | null {
  if (ref.source === "journal_event") {
    return trace.events.find((event) => event.event_id === ref.event_id) ?? null;
  }
  const through = ref.source === "journal_step" || ref.source === "journal_state" ? ref.through_sequence : null;
  if (through === null) return null;
  let best: TraceEvent | null = null;
  for (const event of trace.events) {
    if (event.sequence <= through && (best === null || event.sequence >= best.sequence)) {
      best = event;
    }
  }
  return best;
}

function dedupeEvidenceRefs(refs: readonly EvidenceRef[]): EvidenceRef[] {
  const seen = new Set<string>();
  const unique: EvidenceRef[] = [];
  for (const ref of refs) {
    const key = evidenceLabel(ref);
    if (seen.has(key)) continue;
    seen.add(key);
    unique.push(ref);
  }
  return unique;
}

function EvidenceList({
  refs,
  trace,
  onLocate,
}: {
  refs: readonly EvidenceRef[];
  trace: TraceState;
  onLocate: (selection: Selection) => void;
}) {
  if (refs.length === 0) {
    return (
      <p className="v2-empty" data-testid="evidence-empty">
        No durable evidence references are recorded for this item.
      </p>
    );
  }
  return (
    <ul className="v2-evidence-list" data-testid="evidence-list">
      {refs.map((ref) => {
        const event = resolveEvidenceEvent(ref, trace);
        return (
          <li className="v2-evidence-item" key={evidenceLabel(ref)}>
            <span className="v2-mono small">{evidenceLabel(ref)}</span>
            <span className="v2-subtle">{event ? formatUtc(event.occurred_at) : "time not visible in prefix"}</span>
            {event ? (
              <button
                type="button"
                className="link-button small"
                aria-label={`Locate evidence ${evidenceLabel(ref)}`}
                onClick={() => onLocate({ kind: "event", id: event.event_id })}
              >
                Locate
              </button>
            ) : null}
          </li>
        );
      })}
    </ul>
  );
}

/* ------------------------------------------------------------------ */
/* Payload slots                                                       */
/* ------------------------------------------------------------------ */

const INPUT_PAYLOAD_KINDS: ReadonlySet<string> = new Set([
  "model_request",
  "context_fragment",
  "tool_arguments",
  "approval_detail",
]);
const OUTPUT_PAYLOAD_KINDS: ReadonlySet<string> = new Set(["model_response", "tool_result"]);
const ERROR_PAYLOAD_KINDS: ReadonlySet<string> = new Set(["exception_summary"]);

const PAYLOAD_KIND_LABELS: Record<string, string> = {
  model_request: "Model input",
  model_response: "Model output",
  context_fragment: "Context fragment",
  tool_arguments: "Tool arguments",
  tool_result: "Tool result",
  approval_detail: "Approval detail",
  exception_summary: "Exception summary",
};

interface ResolvedSlot {
  slotId: string;
  descriptor: PayloadDescriptor | null;
}

function resolveSlots(operation: TraceOperation): ResolvedSlot[] {
  return operation.payload_slots.map((ref) =>
    typeof ref === "string" ? { slotId: ref, descriptor: null } : { slotId: ref.slot_id, descriptor: ref },
  );
}

function slotsWithKinds(slots: readonly ResolvedSlot[], kinds: ReadonlySet<string>): ResolvedSlot[] {
  return slots.filter((slot) => slot.descriptor !== null && kinds.has(slot.descriptor.kind));
}

function unclassifiedSlots(slots: readonly ResolvedSlot[]): ResolvedSlot[] {
  return slots.filter((slot) => slot.descriptor === null);
}

function groupByBoundary(slots: readonly ResolvedSlot[]): Array<{ key: string; slots: ResolvedSlot[] }> {
  const groups = new Map<string, ResolvedSlot[]>();
  for (const slot of slots) {
    const key = slot.descriptor?.boundary ?? "unknown";
    const list = groups.get(key);
    if (list) {
      list.push(slot);
    } else {
      groups.set(key, [slot]);
    }
  }
  return Array.from(groups.entries()).map(([key, list]) => ({ key, slots: list }));
}

function SlotCard({
  slot,
  trace,
  api,
  visibleThrough,
}: {
  slot: ResolvedSlot;
  trace: TraceState;
  api: InspectorApi;
  visibleThrough: number;
}) {
  const label = slot.descriptor ? (PAYLOAD_KIND_LABELS[slot.descriptor.kind] ?? slot.descriptor.kind) : "Payload slot";
  return (
    <PayloadViewer
      api={api}
      sessionId={trace.sessionId}
      runId={trace.runId}
      slotId={slot.slotId}
      descriptor={slot.descriptor}
      visibleThrough={visibleThrough}
      label={label}
    />
  );
}

function SlotGroups({
  slots,
  trace,
  api,
  visibleThrough,
}: {
  slots: readonly ResolvedSlot[];
  trace: TraceState;
  api: InspectorApi;
  visibleThrough: number;
}) {
  return (
    <>
      {groupByBoundary(slots).map((group) => (
        <section className="v2-section" key={group.key}>
          <h3>
            Source: <span className="v2-mono">{group.key}</span>
          </h3>
          <div className="v2-tabpanel">
            {group.slots.map((slot) => (
              <SlotCard key={slot.slotId} slot={slot} trace={trace} api={api} visibleThrough={visibleThrough} />
            ))}
          </div>
        </section>
      ))}
    </>
  );
}

/* ------------------------------------------------------------------ */
/* Operation detail                                                    */
/* ------------------------------------------------------------------ */

type OperationTab = "overview" | "input" | "output" | "error" | "evidence";

const OPERATION_TABS: ReadonlyArray<{ id: OperationTab; label: string }> = [
  { id: "overview", label: "Overview" },
  { id: "input", label: "Input" },
  { id: "output", label: "Output" },
  { id: "error", label: "Error" },
  { id: "evidence", label: "Evidence" },
];

function collectOperationEvidence(operation: TraceOperation): EvidenceRef[] {
  const refs: EvidenceRef[] = [...operation.evidence];
  if (operation.timing.start_evidence) refs.push(operation.timing.start_evidence);
  if (operation.timing.end_evidence) refs.push(operation.timing.end_evidence);
  return dedupeEvidenceRefs(refs);
}

function findPreviousAttempt(operation: TraceOperation, trace: TraceState): TraceOperation | null {
  const attempt = typeof operation.facts?.attempt === "number" ? operation.facts.attempt : null;
  if (attempt === null || attempt <= 1) return null;
  const tool = typeof operation.facts?.tool === "string" ? operation.facts.tool : null;
  const stepId = operation.ids.step_id;
  return (
    trace.operations.find(
      (candidate) =>
        candidate.kind === "tool" &&
        candidate.operation_id !== operation.operation_id &&
        typeof candidate.facts?.attempt === "number" &&
        candidate.facts.attempt === attempt - 1 &&
        (tool === null || candidate.facts?.tool === tool) &&
        (stepId === undefined || candidate.ids.step_id === stepId),
    ) ?? null
  );
}

/**
 * Structured token-usage detail for one model call.
 *
 * Only facts the Host projected are shown; unknown counters render `—` while a
 * reported zero renders `0`, and a derived cache hit rate never claims 100%
 * unless the ratio really is 1. Non-model operations never get this section.
 */
function ModelUsageSection({ operation }: { operation: TraceOperation }) {
  if (operation.kind !== "model") return null;
  const usage = tokenUsageOfOperation(operation);
  const providerRows = providerUsageOfOperation(operation);
  const facts = operation.facts ?? {};
  const firstTokenLatency =
    typeof facts.first_token_latency_ms === "number" && Number.isFinite(facts.first_token_latency_ms)
      ? facts.first_token_latency_ms
      : null;
  if (usage === null && providerRows.length === 0) return null;

  const rows: KeyValueRow[] = [
    { label: "Total tokens", value: formatTokenCount(usage?.totalTokens ?? null), testId: "usage-total" },
    {
      label: "Cache hit rate",
      value: formatCacheHitRate(usage?.cacheHitRate ?? null),
      testId: "usage-cache-hit-rate",
    },
    {
      label: "Input tokens",
      value: formatTokenCount(usage?.inputTokens ?? null),
      testId: "usage-input",
    },
    {
      label: "Uncached input",
      value: formatTokenCount(usage?.uncachedInputTokens ?? null),
      testId: "usage-uncached-input",
    },
    {
      label: "Cache read",
      value: formatTokenCount(usage?.cacheReadTokens ?? null),
      testId: "usage-cache-read",
    },
    {
      label: "Cache write",
      value: formatTokenCount(usage?.cacheWriteTokens ?? null),
      testId: "usage-cache-write",
    },
    {
      label: "Output tokens",
      value: formatTokenCount(usage?.outputTokens ?? null),
      testId: "usage-output",
    },
    {
      label: "Reasoning tokens",
      value: formatTokenCount(usage?.reasoningTokens ?? null),
      testId: "usage-reasoning",
    },
    {
      label: "First token latency",
      value: firstTokenLatency === null ? "—" : formatDurationMs(firstTokenLatency),
      testId: "usage-first-token-latency",
    },
  ];

  return (
    <section className="v2-section" data-testid="model-usage">
      <h3>Usage</h3>
      <KeyValues rows={rows} />
      {providerRows.length > 0 ? (
        <>
          <p className="v2-subtle">Raw provider usage</p>
          <KeyValues
            rows={providerRows.map(([key, value]) => ({
              label: key,
              value: formatTokenCount(value),
              testId: `usage-provider-${key}`,
            }))}
          />
        </>
      ) : null}
    </section>
  );
}

function OperationOverview({
  operation,
  trace,
  onSelect,
  onLocate,
}: {
  operation: TraceOperation;
  trace: TraceState;
  onSelect: (selection: Selection) => void;
  onLocate: (selection: Selection) => void;
}) {
  const timing = operation.timing;
  const rows: KeyValueRow[] = [
    { label: "Kind", value: operationKindLabel(operation.kind) },
    { label: "State", value: operationStateLabel(operation.execution_state) },
  ];
  if (operation.kind === "tool") {
    const toolLabel = toolDisplayLabel(operation);
    if (toolLabel) {
      rows.push({ label: "Tool", value: <span className="v2-mono">{toolLabel}</span>, testId: "detail-tool-name" });
    }
  }
  if (operation.role) {
    rows.push({
      label: "Role",
      value: `${operation.role.role}${operation.role.model_call_id ? ` · ${operation.role.model_call_id}` : ""}`,
    });
  }
  rows.push({ label: "Operation id", value: <span className="v2-mono">{operation.operation_id}</span> });
  const idLabels: ReadonlyArray<readonly [string, string]> = [
    ["model_call_id", "Call id"],
    ["invocation_id", "Invocation id"],
    ["attempt_id", "Attempt id"],
    ["step_id", "Step id"],
    ["context_snapshot_ref", "Context snapshot ref"],
    ["context_snapshot_hash", "Context snapshot hash"],
  ];
  const knownIdKeys = new Set(idLabels.map(([key]) => key));
  if (operation.kind === "tool") {
    knownIdKeys.add("capability_id");
    knownIdKeys.add("action_id");
  }
  for (const [key, label] of idLabels) {
    const value = operation.ids[key];
    if (value) rows.push({ label, value: <span className="v2-mono">{value}</span> });
  }
  // Unknown identifiers are rendered as bounded safe text so context-related ids
  // stay visible without dumping an arbitrary ids map into the detail panel.
  let extraIdCount = 0;
  for (const [key, value] of Object.entries(operation.ids)) {
    if (knownIdKeys.has(key) || extraIdCount >= 6) continue;
    extraIdCount += 1;
    rows.push({ label: key, value: <span className="v2-mono">{value}</span> });
  }
  rows.push({ label: "Start", value: timing.start_at ? formatUtc(timing.start_at) : "not recorded" });
  rows.push({ label: "End", value: timing.end_at ? formatUtc(timing.end_at) : "not recorded" });
  rows.push({
    label: "Duration",
    value: timing.duration_ms === null ? "unknown" : formatDurationMs(timing.duration_ms),
    testId: "timing-duration",
  });
  rows.push({ label: "Timing basis", value: timingBasisLabel(timing.basis), testId: "timing-basis" });
  if (operation.safe_code) {
    rows.push({
      label: "Safe error code",
      value: <span className="v2-mono">{operation.safe_code}</span>,
      testId: "detail-safe-code",
    });
  }
  const attempt = typeof operation.facts?.attempt === "number" ? operation.facts.attempt : null;
  const previousAttempt = attempt !== null && attempt > 1 ? findPreviousAttempt(operation, trace) : null;
  const evidence = collectOperationEvidence(operation);

  return (
    <div className="v2-tabpanel">
      <section className="v2-section">
        <h3>Operation</h3>
        <KeyValues rows={rows} />
      </section>

      <ModelUsageSection operation={operation} />

      {previousAttempt !== null ? (
        <section className="v2-section" data-testid="operation-retry">
          <h3>Retry</h3>
          <p className="v2-subtle">
            This tool invocation is attempt {attempt ?? "?"}; the previous attempt is recorded as a separate operation.
          </p>
          <button
            type="button"
            className="link-button small"
            onClick={() => onSelect({ kind: "operation", id: previousAttempt.operation_id })}
          >
            Inspect previous attempt {shortId(previousAttempt.operation_id)}
          </button>
        </section>
      ) : null}

      <section className="v2-section">
        <h3>Evidence</h3>
        <EvidenceList refs={evidence} trace={trace} onLocate={onLocate} />
      </section>
    </div>
  );
}

const CONTEXT_FACT_PATTERN = /(token|budget|trunc|compact|source|strategy|basis|window)/i;

function contextFactRows(operation: TraceOperation): KeyValueRow[] {
  if (!operation.facts) return [];
  return Object.entries(operation.facts)
    .filter(([key]) => CONTEXT_FACT_PATTERN.test(key))
    .map(([key, value]) => ({ label: key, value: value === null ? "null" : String(value) }));
}

const CONTEXT_SNAPSHOT_ID_LABELS: ReadonlyArray<readonly [string, string]> = [
  ["context_snapshot_ref", "Context snapshot ref"],
  ["context_snapshot_hash", "Context snapshot hash"],
];

function contextIdRows(operation: TraceOperation): KeyValueRow[] {
  const rows: KeyValueRow[] = [];
  for (const [key, label] of CONTEXT_SNAPSHOT_ID_LABELS) {
    const value = operation.ids[key];
    if (value) rows.push({ label, value: <span className="v2-mono">{value}</span> });
  }
  return rows;
}

/** Facts rendered in dedicated structured sections instead of generic lists. */
const STRUCTURED_FACT_KEYS: ReadonlySet<string> = new Set(["usage", "provider_usage"]);

function allFactRows(operation: TraceOperation): KeyValueRow[] {
  if (!operation.facts) return [];
  return Object.entries(operation.facts)
    .filter(([key]) => !STRUCTURED_FACT_KEYS.has(key))
    .map(([key, value]) => ({
      label: key,
      value: value === null ? "null" : String(value),
    }));
}

function OperationInputTab({
  operation,
  trace,
  api,
  visibleThrough,
}: {
  operation: TraceOperation;
  trace: TraceState;
  api: InspectorApi;
  visibleThrough: number;
}) {
  const slots = resolveSlots(operation);
  const inputSlots = slotsWithKinds(slots, INPUT_PAYLOAD_KINDS);
  const unknownSlots = unclassifiedSlots(slots);
  const contextOperation = operation.kind === "context" || operation.kind === "compaction";
  const contextRows = contextOperation ? contextFactRows(operation) : [];
  const contextIdentityRows = contextOperation
    ? [...contextIdRows(operation), ...allFactRows(operation)]
    : [];

  return (
    <div className="v2-tabpanel">
      {contextOperation ? (
        <section className="v2-section" data-testid="context-facts">
          <h3>Context</h3>
          {contextIdentityRows.length > 0 ? <KeyValues rows={contextIdentityRows} /> : null}
          {contextRows.length > 0 ? null : (
            <p className="v2-subtle" data-testid="context-facts-empty">
              Journal did not record token/budget/truncation statistics for this operation (not
              recorded).
            </p>
          )}
        </section>
      ) : null}

      {inputSlots.length > 0 ? (
        <SlotGroups slots={inputSlots} trace={trace} api={api} visibleThrough={visibleThrough} />
      ) : null}

      {unknownSlots.length > 0 ? (
        <section className="v2-section" data-testid="payload-slots-without-descriptor">
          <h3>Payload slots without descriptor</h3>
          <p className="v2-subtle">
            The visible prefix does not project a payload descriptor for these slots; the body is
            requested on demand and may be expired or unavailable.
          </p>
          <div className="v2-tabpanel">
            {unknownSlots.map((slot) => (
              <SlotCard key={slot.slotId} slot={slot} trace={trace} api={api} visibleThrough={visibleThrough} />
            ))}
          </div>
        </section>
      ) : null}

      {inputSlots.length === 0 && unknownSlots.length === 0 ? (
        <p className="v2-empty" data-testid="detail-empty">
          No captured input for this operation. Debug capture may be disabled for the Run, or the
          capture already expired. Captures are kept locally for up to 24 hours and survive
          backend restarts; the oldest ones may be dropped once the local byte budget is exhausted.
        </p>
      ) : null}
    </div>
  );
}

function OperationOutputTab({
  operation,
  trace,
  api,
  visibleThrough,
}: {
  operation: TraceOperation;
  trace: TraceState;
  api: InspectorApi;
  visibleThrough: number;
}) {
  const slots = resolveSlots(operation);
  const outputSlots = slotsWithKinds(slots, OUTPUT_PAYLOAD_KINDS);
  const toolOperation = operation.kind === "tool";

  return (
    <div className="v2-tabpanel">
      {outputSlots.length > 0 ? (
        <SlotGroups slots={outputSlots} trace={trace} api={api} visibleThrough={visibleThrough} />
      ) : (
        <p className="v2-empty" data-testid="detail-empty">
          {toolOperation ? "No captured tool result for this operation." : "No captured output for this operation."}
        </p>
      )}
      {toolOperation && operation.execution_state === "failed" ? (
        <p className="v2-subtle">
          Tool failure recorded
          {operation.safe_code ? (
            <>
              {" "}
              with safe code <span className="v2-mono">{operation.safe_code}</span>
            </>
          ) : null}
          ; no result body was captured.
        </p>
      ) : null}
    </div>
  );
}

const ERROR_FACT_PATTERN = /(error|fail|exception|reason|code|attempt|tool|path|message)/i;

function OperationErrorTab({
  operation,
  trace,
  api,
  visibleThrough,
}: {
  operation: TraceOperation;
  trace: TraceState;
  api: InspectorApi;
  visibleThrough: number;
}) {
  const slots = slotsWithKinds(resolveSlots(operation), ERROR_PAYLOAD_KINDS);
  const factRows: KeyValueRow[] = operation.facts
    ? Object.entries(operation.facts)
        .filter(([key]) => ERROR_FACT_PATTERN.test(key))
        .map(([key, value]) => ({ label: key, value: value === null ? "null" : String(value) }))
    : [];
  const hasFacts = operation.safe_code !== undefined || factRows.length > 0 || slots.length > 0;

  return (
    <div className="v2-tabpanel">
      <section className="v2-section" data-testid="error-facts">
        <h3>Error facts</h3>
        {operation.safe_code ? (
          <p className="v2-subtle">
            safe_code: <span className="v2-mono" data-testid="error-safe-code">{operation.safe_code}</span>
          </p>
        ) : (
          <p className="v2-subtle">No safe error code recorded for this operation.</p>
        )}
        {factRows.length > 0 ? <KeyValues rows={factRows} /> : null}
      </section>

      {slots.length > 0 ? <SlotGroups slots={slots} trace={trace} api={api} visibleThrough={visibleThrough} /> : null}

      {!hasFacts ? (
        <p className="v2-empty" data-testid="detail-empty">
          {operation.execution_state === "failed"
            ? "Operation failed without recorded error facts."
            : "No error facts recorded for this operation."}
        </p>
      ) : null}
    </div>
  );
}

function OperationDetail({
  operation,
  trace,
  selection,
  api,
  visibleThrough,
  onSelect,
  onLocate,
}: DetailContext & { operation: TraceOperation }) {
  const [tab, setTab] = useState<OperationTab>("overview");
  const toolLabel = operation.kind === "tool" ? toolDisplayLabel(operation) : null;
  return (
    <div className="v2-detail" data-testid="operation-detail">
      <DetailHeader
        title={`${operationKindLabel(operation.kind)} operation${toolLabel ? ` — ${toolLabel}` : ""}`}
        subtitle={operation.operation_id}
        selection={selection}
        onLocate={onLocate}
      />
      <div className="v2-tabs" role="tablist" aria-label="Operation detail tabs">
        {OPERATION_TABS.map((entry) => (
          <button
            key={entry.id}
            type="button"
            role="tab"
            className="v2-tab"
            aria-selected={tab === entry.id}
            onClick={() => setTab(entry.id)}
          >
            {entry.label}
          </button>
        ))}
      </div>
      <div className="v2-detail-body" role="tabpanel" aria-label={tab}>
        {tab === "overview" ? (
          <OperationOverview operation={operation} trace={trace} onSelect={onSelect} onLocate={onLocate} />
        ) : null}
        {tab === "input" ? (
          <OperationInputTab operation={operation} trace={trace} api={api} visibleThrough={visibleThrough} />
        ) : null}
        {tab === "output" ? (
          <OperationOutputTab operation={operation} trace={trace} api={api} visibleThrough={visibleThrough} />
        ) : null}
        {tab === "error" ? (
          <OperationErrorTab operation={operation} trace={trace} api={api} visibleThrough={visibleThrough} />
        ) : null}
        {tab === "evidence" ? (
          <div className="v2-tabpanel">
            <EvidenceList refs={collectOperationEvidence(operation)} trace={trace} onLocate={onLocate} />
          </div>
        ) : null}
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Relation / interaction detail                                       */
/* ------------------------------------------------------------------ */

function operationEndpoint(
  id: string,
  operation: TraceOperation | null,
  onSelect: (selection: Selection) => void,
): ReactNode {
  return (
    <span className="v2-link-row">
      <button type="button" className="link-button v2-mono" onClick={() => onSelect({ kind: "operation", id })}>
        {shortId(id)}
      </button>
      <span className="v2-subtle">
        {operation ? operationKindLabel(operation.kind) : "not in visible prefix"}
      </span>
    </span>
  );
}

function relationDirection(relation: TraceRelation): string {
  if (relation.message_phase === "request_handoff") return "request (from → to)";
  if (relation.message_phase === "response_opened" || relation.message_phase === "response_terminal") {
    return "return (to → from)";
  }
  return "structural link (no request/return direction)";
}

function RelationDetail({
  relation,
  trace,
  selection,
  onSelect,
  onLocate,
}: DetailContext & { relation: TraceRelation }) {
  const fromOperation = trace.operations.find((operation) => operation.operation_id === relation.from_operation_id) ?? null;
  const toOperation = trace.operations.find((operation) => operation.operation_id === relation.to_operation_id) ?? null;
  const category = relationCategory(relation.kind);
  const basis = relationBasis(relation);
  const rows: KeyValueRow[] = [
    { label: "Relation id", value: <span className="v2-mono">{relation.relation_id}</span> },
    { label: "Kind", value: relationKindLabel(relation.kind) },
    { label: "Category", value: `${category.label} · ${category.category}`, testId: "relation-category" },
    { label: "Basis", value: <BasicBadge basis={basis} />, testId: "relation-basis" },
    {
      label: "Message phase",
      value: relation.message_phase ? messagePhaseLabel(relation.message_phase) : "not a message relation",
      testId: "relation-message-phase",
    },
    { label: "Direction", value: relationDirection(relation) },
    { label: "From", value: operationEndpoint(relation.from_operation_id, fromOperation, onSelect) },
    { label: "To", value: operationEndpoint(relation.to_operation_id, toOperation, onSelect) },
    { label: "Occurred at", value: formatUtc(relation.occurred_at) },
  ];
  if (relation.boundary) {
    rows.push({ label: "Boundary", value: relation.boundary });
  }

  return (
    <div className="v2-detail" data-testid="relation-detail">
      <DetailHeader title="Relation" subtitle={relation.relation_id} selection={selection} onLocate={onLocate} />
      <div className="v2-detail-body">
        <section className="v2-section">
          <h3>Endpoints</h3>
          <KeyValues rows={rows} />
        </section>
        <section className="v2-section">
          <h3>Evidence</h3>
          <EvidenceList refs={relation.evidence} trace={trace} onLocate={onLocate} />
        </section>
      </div>
    </div>
  );
}

function sequenceTime(trace: TraceState, sequence: number | null): string {
  if (sequence === null) return "";
  const event = trace.events.find((candidate) => candidate.sequence === sequence);
  return event ? ` · ${formatUtc(event.occurred_at)}` : "";
}

function relationPhaseValue(
  relation: TraceRelation | null,
  sequence: number | null,
  trace: TraceState,
): ReactNode {
  if (relation === null) {
    return (
      <span className="v2-subtle">
        {sequence === null ? "not observed in visible prefix" : `derived · seq ${sequence}${sequenceTime(trace, sequence)}`}
      </span>
    );
  }
  return (
    <span>
      <span className="v2-mono">{relation.relation_id}</span> · seq {sequence ?? "—"}
      {sequenceTime(trace, sequence)}
    </span>
  );
}

function InteractionDetail({
  interaction,
  trace,
  selection,
  onSelect,
  onLocate,
}: DetailContext & { interaction: Interaction }) {
  const modelOperation =
    trace.operations.find((operation) => operation.operation_id === interaction.modelOperationId) ?? null;
  const refs = dedupeEvidenceRefs([
    ...(interaction.requestHandoff?.evidence ?? []),
    ...(interaction.responseOpened?.evidence ?? []),
    ...(interaction.responseTerminal?.evidence ?? []),
  ]);
  const direction =
    interaction.requestHandoff && interaction.responseTerminal
      ? "request handoff observed → return terminal observed"
      : interaction.basis === "observed"
        ? "request/return partially observed"
        : "request/return derived from model lifecycle";

  const rows: KeyValueRow[] = [
    {
      label: "Model operation",
      value: modelOperation ? (
        <button
          type="button"
          className="link-button v2-mono"
          onClick={() => onSelect({ kind: "operation", id: interaction.modelOperationId })}
        >
          {interaction.modelOperationId}
        </button>
      ) : (
        <span className="v2-mono">{interaction.modelOperationId}</span>
      ),
    },
    { label: "Model call id", value: <span className="v2-mono">{interaction.modelCallId}</span> },
    { label: "Basis", value: <BasicBadge basis={interaction.basis} />, testId: "interaction-basis" },
    {
      label: "Request handoff",
      value: relationPhaseValue(interaction.requestHandoff, interaction.requestSequence, trace),
      testId: "interaction-request",
    },
    {
      label: "Response opened",
      value: relationPhaseValue(interaction.responseOpened, null, trace),
      testId: "interaction-response-opened",
    },
    {
      label: "Response terminal",
      value: relationPhaseValue(interaction.responseTerminal, interaction.terminalSequence, trace),
      testId: "interaction-response-terminal",
    },
    { label: "Direction", value: direction, testId: "interaction-direction" },
  ];

  return (
    <div className="v2-detail" data-testid="interaction-detail">
      <DetailHeader title="Model interaction" subtitle={interaction.id} selection={selection} onLocate={onLocate} />
      <div className="v2-detail-body">
        <section className="v2-section">
          <h3>Interaction</h3>
          <KeyValues rows={rows} />
        </section>
        <section className="v2-section">
          <h3>Evidence</h3>
          <EvidenceList refs={refs} trace={trace} onLocate={onLocate} />
        </section>
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Run / event / payload detail                                        */
/* ------------------------------------------------------------------ */

function RunDetail({ trace, selection, onLocate }: DetailContext) {
  const run = trace.run;
  return (
    <div className="v2-detail" data-testid="run-detail">
      <DetailHeader title="Run" subtitle={selection.id} selection={selection} onLocate={onLocate} />
      <div className="v2-detail-body">
        {run ? (
          <section className="v2-section">
            <h3>Overview</h3>
            <KeyValues
              rows={[
                { label: "Run id", value: <span className="v2-mono">{run.run_id}</span> },
                { label: "Kind", value: run.run_kind },
                { label: "State", value: operationStateLabel(run.execution_state), testId: "run-state" },
                { label: "Created", value: formatUtc(run.created_at) },
                { label: "Started", value: formatUtc(run.started_at) },
                { label: "Ended", value: formatUtc(run.ended_at) },
                { label: "Last durable sequence", value: String(run.last_durable_sequence) },
                { label: "Visible through", value: String(trace.throughSequence), testId: "run-visible-through" },
                ...(run.safe_error_code
                  ? [{ label: "Safe error code", value: <span className="v2-mono">{run.safe_error_code}</span> }]
                  : []),
              ]}
            />
          </section>
        ) : (
          <p className="v2-empty" data-testid="detail-empty">
            Run summary is not projected in the visible prefix.
          </p>
        )}
      </div>
    </div>
  );
}

function EventDetail({
  event,
  trace,
  selection,
  onSelect,
  onLocate,
}: DetailContext & { event: TraceEvent }) {
  const relatedOperations = trace.operations.filter((operation) =>
    operation.evidence.some((ref) => ref.source === "journal_event" && ref.event_id === event.event_id),
  );
  const relatedRelations = trace.relations.filter((relation) =>
    relation.evidence.some((ref) => ref.source === "journal_event" && ref.event_id === event.event_id),
  );
  const rows: KeyValueRow[] = [
    { label: "Sequence", value: String(event.sequence), testId: "event-sequence" },
    { label: "Occurred at", value: formatUtc(event.occurred_at) },
    { label: "Event type", value: <span className="v2-mono">{event.event_type}</span>, testId: "event-type" },
    { label: "Durability", value: event.durability },
    { label: "Event id", value: <span className="v2-mono">{event.event_id}</span> },
    ...Object.entries(event.ids).map(([key, value]) => ({
      label: key,
      value: <span className="v2-mono">{value}</span>,
    })),
  ];

  return (
    <div className="v2-detail" data-testid="event-detail">
      <DetailHeader title={`Event #${event.sequence}`} subtitle={event.event_id} selection={selection} onLocate={onLocate} />
      <div className="v2-detail-body">
        <section className="v2-section">
          <h3>Overview</h3>
          <KeyValues rows={rows} />
        </section>
        <section className="v2-section">
          <h3>Safe event data</h3>
          <pre className="v2-payload-body" data-testid="event-safe-json">
            {JSON.stringify(event.data, null, 2)}
          </pre>
        </section>
        {relatedOperations.length > 0 ? (
          <section className="v2-section">
            <h3>Operations</h3>
            <div className="v2-link-row">
              {relatedOperations.map((operation) => (
                <button
                  key={operation.operation_id}
                  type="button"
                  className="link-button v2-mono"
                  onClick={() => onSelect({ kind: "operation", id: operation.operation_id })}
                >
                  {shortId(operation.operation_id)}
                </button>
              ))}
            </div>
          </section>
        ) : null}
        {relatedRelations.length > 0 ? (
          <section className="v2-section">
            <h3>Relations</h3>
            <div className="v2-link-row">
              {relatedRelations.map((relation) => (
                <button
                  key={relation.relation_id}
                  type="button"
                  className="link-button v2-mono"
                  onClick={() => onSelect({ kind: "relation", id: relation.relation_id })}
                >
                  {shortId(relation.relation_id)}
                </button>
              ))}
            </div>
          </section>
        ) : null}
        <section className="v2-section">
          <h3>Evidence</h3>
          <EvidenceList
            refs={[
              {
                source: "journal_event",
                run_id: event.run_id,
                event_id: event.event_id,
                sequence: event.sequence,
              },
            ]}
            trace={trace}
            onLocate={onLocate}
          />
        </section>
      </div>
    </div>
  );
}

function PayloadDetail({ selection, trace, api, visibleThrough, onSelect, onLocate }: DetailContext) {
  const owner =
    trace.operations.find((operation) =>
      operation.payload_slots.some(
        (ref) => (typeof ref === "string" ? ref : ref.slot_id) === selection.id,
      ),
    ) ?? null;
  const projected =
    owner?.payload_slots.find(
      (ref): ref is PayloadDescriptor => typeof ref !== "string" && ref.slot_id === selection.id,
    ) ?? null;

  return (
    <div className="v2-detail" data-testid="payload-detail">
      <DetailHeader title="Payload" subtitle={selection.id} selection={selection} onLocate={onLocate} />
      <div className="v2-detail-body">
        {owner ? (
          <p className="v2-subtle">
            Operation{" "}
            <button
              type="button"
              className="link-button v2-mono"
              onClick={() => onSelect({ kind: "operation", id: owner.operation_id })}
            >
              {owner.operation_id}
            </button>{" "}
            · {operationKindLabel(owner.kind)}
          </p>
        ) : (
          <p className="v2-subtle">The owning operation is not visible in the prefix.</p>
        )}
        <PayloadViewer
          api={api}
          sessionId={trace.sessionId}
          runId={trace.runId}
          slotId={selection.id}
          descriptor={projected}
          visibleThrough={visibleThrough}
          autoLoad
          label="Payload"
        />
      </div>
    </div>
  );
}

/* ------------------------------------------------------------------ */
/* Entry point                                                         */
/* ------------------------------------------------------------------ */

export function EvidencePanel({
  trace,
  selection,
  api,
  visibleThrough,
  onSelect,
  onLocate,
}: EvidencePanelProps) {
  if (trace === null) {
    return (
      <section className="pane evidence-panel v2-detail" aria-label="Detail">
        <header className="v2-detail-head">
          <div>
            <h2>Detail</h2>
          </div>
        </header>
        <div className="v2-detail-body">
          <p className="v2-empty" data-testid="detail-empty">
            No run trace is loaded yet.
          </p>
        </div>
      </section>
    );
  }
  if (selection === null) {
    return (
      <section className="pane evidence-panel v2-detail" aria-label="Detail">
        <header className="v2-detail-head">
          <div>
            <h2>Detail</h2>
          </div>
        </header>
        <div className="v2-detail-body">
          <p className="v2-empty" data-testid="detail-empty">
            Select a run, operation, relation, interaction, event or payload to inspect its durable evidence.
          </p>
        </div>
      </section>
    );
  }

  const context: DetailContext = { trace, selection, api, visibleThrough, onSelect, onLocate };

  switch (selection.kind) {
    case "run":
      return <RunDetail {...context} />;
    case "operation": {
      const operation = trace.operations.find((candidate) => candidate.operation_id === selection.id) ?? null;
      if (operation === null) {
        return <MissingDetail kindLabel="Operation" selection={selection} onLocate={onLocate} />;
      }
      return <OperationDetail key={operation.operation_id} {...context} operation={operation} />;
    }
    case "relation": {
      const relation = trace.relations.find((candidate) => candidate.relation_id === selection.id) ?? null;
      if (relation === null) {
        return <MissingDetail kindLabel="Relation" selection={selection} onLocate={onLocate} />;
      }
      return <RelationDetail {...context} relation={relation} />;
    }
    case "interaction": {
      const interactions = deriveInteractions(trace.operations, trace.relations);
      const interaction =
        interactions.find((candidate) => interactionSelectionId(candidate.modelOperationId) === selection.id) ?? null;
      if (interaction === null) {
        return <MissingDetail kindLabel="Interaction" selection={selection} onLocate={onLocate} />;
      }
      return <InteractionDetail {...context} interaction={interaction} />;
    }
    case "event": {
      const event = trace.events.find((candidate) => candidate.event_id === selection.id) ?? null;
      if (event === null) {
        return <MissingDetail kindLabel="Event" selection={selection} onLocate={onLocate} />;
      }
      return <EventDetail {...context} event={event} />;
    }
    case "payload":
      return <PayloadDetail {...context} />;
    default: {
      const exhaustive: never = selection.kind;
      return <MissingDetail kindLabel={String(exhaustive)} selection={selection} onLocate={onLocate} />;
    }
  }
}
