/**
 * Run header: the always-visible identity/state strip for the active run.
 *
 * It never exposes payload bodies or provider payloads; advanced identity and
 * cursor fields stay collapsed and copy-only. When a replay prefix is active the
 * header marks the run as partially covered instead of pretending it is complete.
 */
import { useState } from "react";
import { TRACE_SCHEMA_VERSION } from "../api/contract";
import type { TraceState } from "../stores/traceReducer";
import { copyText } from "../lib/clipboard";
import { formatDurationMs, formatUtc, operationKindLabel, shortId } from "../lib/format";

export interface RunHeaderProps {
  trace: TraceState;
  visibleThrough: number;
  frozen: boolean;
}

export function RunHeader({ trace, visibleThrough, frozen }: RunHeaderProps): React.JSX.Element {
  const [advancedOpen, setAdvancedOpen] = useState(false);
  const [copied, setCopied] = useState<string | null>(null);
  const run = trace.run;
  const modelCalls = trace.operations.filter((operation) => operation.kind === "model").length;
  const toolCalls = trace.operations.filter((operation) => operation.kind === "tool").length;
  const issueCount = trace.health?.issues.length ?? 0;
  const startedAt = run?.started_at ?? null;
  const endedAt = run?.ended_at ?? null;
  const durationMs =
    startedAt && endedAt
      ? Date.parse(endedAt) - Date.parse(startedAt)
      : startedAt && !endedAt
        ? Date.now() - Date.parse(startedAt)
        : null;
  const retained = trace.earliestSequence !== null && trace.earliestSequence > 1;
  const partial = frozen || retained || endedAt === null;
  const state = run?.execution_state ?? "unknown";

  const copy = (label: string, value: string): void => {
    void copyText(value).then((ok) => {
      setCopied(ok ? `${label} copied` : `${label} copy failed`);
      window.setTimeout(() => setCopied(null), 1_500);
    });
  };

  return (
    <section className="run-header" aria-label="Run header">
      <div className="run-header-main">
        <div className="run-header-identity">
          <span className={`state state-${state}`}>{state}</span>
          <span className="mono run-header-id" title={trace.runId}>
            run {trace.runId}
          </span>
          <span className="muted small">session {shortId(trace.sessionId, 24)}</span>
          {run ? (
            <span className="muted small">
              {run.run_kind} · v{run.state_version}
            </span>
          ) : null}
        </div>
        <div className="run-header-metrics">
          <span className="metric" title="Wall duration from evidenced start/end (no observation padding)">
            <span className="metric-label">Duration</span>
            <span className="mono">{durationMs === null ? "—" : formatDurationMs(durationMs)}</span>
          </span>
          <span className="metric" title="Model calls observed as operations">
            <span className="metric-label">Model</span>
            <span className="mono">{modelCalls}</span>
          </span>
          <span className="metric" title="Tool invocations observed as operations">
            <span className="metric-label">Tools</span>
            <span className="mono">{toolCalls}</span>
          </span>
          <span className="metric" title="Health issues in the checked range">
            <span className="metric-label">Anomalies</span>
            <span className="mono">{issueCount}</span>
          </span>
          <span className="metric" title="Visible durable prefix (frozen replay or live tail)">
            <span className="metric-label">Visible</span>
            <span className="mono" data-testid="run-header-visible">
              seq {trace.earliestSequence ?? 1}–{visibleThrough}
            </span>
          </span>
          {partial ? (
            <span className="coverage-badge" data-testid="run-header-partial">
              {frozen
                ? `partial coverage · frozen at seq ${visibleThrough}`
                : retained
                  ? `partial coverage · retained from seq ${trace.earliestSequence}`
                  : "partial coverage · terminal fact not observed"}
            </span>
          ) : (
            <span className="coverage-badge coverage-complete" data-testid="run-header-complete">
              complete observed range
            </span>
          )}
        </div>
      </div>
      <div className="run-header-advanced">
        <button
          type="button"
          className="link-button"
          aria-expanded={advancedOpen}
          onClick={() => setAdvancedOpen((open) => !open)}
        >
          {advancedOpen ? "Hide advanced identity" : "Advanced identity"}
        </button>
        {copied ? (
          <span className="muted small" role="status">
            {copied}
          </span>
        ) : null}
        {advancedOpen ? (
          <dl className="key-values run-header-key-values">
            <dt>Run ID</dt>
            <dd>
              <code className="mono">{trace.runId}</code>{" "}
              <button type="button" className="link-button" onClick={() => copy("Run ID", trace.runId)}>
                copy
              </button>
            </dd>
            <dt>Session ID</dt>
            <dd>
              <code className="mono">{trace.sessionId}</code>{" "}
              <button
                type="button"
                className="link-button"
                onClick={() => copy("Session ID", trace.sessionId)}
              >
                copy
              </button>
            </dd>
            <dt>Snapshot version</dt>
            <dd className="mono">{TRACE_SCHEMA_VERSION}</dd>
            <dt>Contiguous cursor</dt>
            <dd className="mono">
              seq {trace.throughSequence} · event {trace.lastEventId ?? "none"}
            </dd>
            <dt>Replay position</dt>
            <dd className="mono">
              {trace.playbackThrough === null ? "live" : `frozen at seq ${trace.playbackThrough}`}
            </dd>
            <dt>Confirmed watermark</dt>
            <dd className="mono">
              seq {trace.confirmedThrough}
              {trace.health ? ` @ ${formatUtc(trace.health.checked_at)}` : ""}
            </dd>
            <dt>Earliest retained</dt>
            <dd className="mono">{trace.earliestSequence ?? "—"}</dd>
            <dt>Usage</dt>
            <dd className="mono">
              {run?.usage
                ? `in ${run.usage.input_tokens} · out ${run.usage.output_tokens} · total ${run.usage.total_tokens}`
                : "—"}
            </dd>
            <dt>Last updated</dt>
            <dd className="mono">{formatUtc(new Date(trace.lastUpdatedAtMs).toISOString())}</dd>
            <dt>Operations</dt>
            <dd className="mono">
              {trace.operations.length} · relation kinds:{" "}
              {[...new Set(trace.relations.map((relation) => relationKindLabel(relation.kind)))]
                .sort()
                .join(", ") || "—"}
            </dd>
          </dl>
        ) : null}
      </div>
    </section>
  );
}

function relationKindLabel(kind: string): string {
  return kind
    .split("_")
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

// Keep the operation-kind labels available for the advanced list of kinds.
void operationKindLabel;
