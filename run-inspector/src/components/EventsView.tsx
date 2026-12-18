import { useMemo, useState } from "react";
import type { InspectorApi } from "../api/inspector";
import type { TraceEvent } from "../api/contract";
import type { TraceState } from "../stores/traceReducer";
import type { Selection } from "../types";
import { copyText } from "../lib/clipboard";
import { downloadJson, exportFileName } from "../lib/download";
import { formatUtc, healthCodeLabel } from "../lib/format";
import "./detailV2.css";

/** Hard cap on mounted journal rows per page; keeps 10k-event runs bounded. */
export const EVENT_PAGE_SIZE = 200;

export interface EventRound {
  id: string;
  label: string;
  fromSequence: number;
  throughSequence: number;
}

export interface EventsViewProps {
  trace: TraceState;
  selection: Selection | null;
  api: InspectorApi;
  /** Highest provable durable sequence: filter, copy and export stop here. */
  visibleThrough: number;
  followLive: boolean;
  onFollowLiveChange: (followLive: boolean) => void;
  onSelect: (selection: Selection) => void;
  onLocate: (selection: Selection) => void;
  /** Optional round grouping supplied by the graph/sequence layer. */
  rounds?: readonly EventRound[];
}

interface AnomalyRange {
  code: string;
  label: string;
  fromSequence: number;
  throughSequence: number;
}

interface OperationIndex {
  byEvidence: Map<string, string[]>;
  byKey: Map<string, string[]>;
}

const RELATED_ID_KEYS = ["invocation_id", "model_call_id"] as const;
const CELL_LIMIT = 150;

function compareBySequence(left: TraceEvent, right: TraceEvent): number {
  if (left.sequence !== right.sequence) return left.sequence - right.sequence;
  if (left.event_id === right.event_id) return 0;
  return left.event_id < right.event_id ? -1 : 1;
}

function trimCell(text: string, max = CELL_LIMIT): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function parseSequenceBound(raw: string): number | null {
  const trimmed = raw.trim();
  if (trimmed === "") return null;
  const value = Number(trimmed);
  return Number.isFinite(value) ? Math.trunc(value) : null;
}

function pushIndex(map: Map<string, string[]>, key: string, operationId: string): void {
  const list = map.get(key);
  if (!list) {
    map.set(key, [operationId]);
  } else if (!list.includes(operationId)) {
    list.push(operationId);
  }
}

function scalarValues(value: unknown, depth = 0): string[] {
  if (depth > 4) return [];
  if (value === null || typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return [String(value)];
  }
  if (Array.isArray(value)) {
    return value.flatMap((item) => scalarValues(item, depth + 1));
  }
  if (typeof value === "object") {
    return Object.values(value as Record<string, unknown>).flatMap((item) => scalarValues(item, depth + 1));
  }
  return [];
}

function eventSearchText(event: TraceEvent): string {
  return [
    event.event_id,
    event.event_type,
    ...Object.values(event.ids),
    ...scalarValues(event.data),
  ]
    .join(" ")
    .toLowerCase();
}

function idsText(event: TraceEvent): string {
  return trimCell(
    Object.entries(event.ids)
      .map(([key, value]) => `${key}=${value}`)
      .join(" "),
  );
}

function dataSummary(event: TraceEvent): string {
  try {
    return trimCell(JSON.stringify(event.data));
  } catch {
    return "{…}";
  }
}

interface EventRowProps {
  event: TraceEvent;
  selected: boolean;
  relatedOperationIds: readonly string[];
  onSelect: (selection: Selection) => void;
  onLocate: (selection: Selection) => void;
}

function EventRow({ event, selected, relatedOperationIds, onSelect, onLocate }: EventRowProps) {
  return (
    <tr
      data-testid="event-row"
      data-selected={selected ? "true" : "false"}
      className={selected ? "is-selected" : undefined}
      onClick={() => onSelect({ kind: "event", id: event.event_id })}
    >
      <td className="v2-mono">{event.sequence}</td>
      <td className="v2-mono small">{formatUtc(event.occurred_at)}</td>
      <td className="v2-mono small">{event.event_type}</td>
      <td className="v2-mono small">{relatedOperationIds.length > 0 ? relatedOperationIds.join(", ") : "—"}</td>
      <td className="v2-mono small v2-cell-clip" title={idsText(event)}>
        {idsText(event)}
      </td>
      <td className="v2-mono small v2-cell-clip" title={JSON.stringify(event.data)}>
        {dataSummary(event)}
      </td>
      <td>
        <button
          type="button"
          className="link-button small"
          aria-label={`Locate event ${event.event_id}`}
          onClick={(clickEvent) => {
            clickEvent.stopPropagation();
            onLocate({ kind: "event", id: event.event_id });
          }}
        >
          Locate
        </button>
      </td>
    </tr>
  );
}

export function EventsView({
  trace,
  selection,
  api,
  visibleThrough,
  followLive,
  onFollowLiveChange,
  onSelect,
  onLocate,
  rounds,
}: EventsViewProps) {
  const [search, setSearch] = useState("");
  const [typeFilter, setTypeFilter] = useState("");
  const [operationFilter, setOperationFilter] = useState("");
  const [stepFilter, setStepFilter] = useState("");
  const [roundFilter, setRoundFilter] = useState("");
  const [anomalyOnly, setAnomalyOnly] = useState(false);
  const [fromSequence, setFromSequence] = useState("");
  const [throughSequence, setThroughSequence] = useState("");
  const [page, setPage] = useState(0);
  const [notice, setNotice] = useState<string | null>(null);
  const [exporting, setExporting] = useState(false);

  const visibleThroughSequence = visibleThrough > 0 ? visibleThrough : trace.throughSequence;

  const operationIndex = useMemo<OperationIndex>(() => {
    const byEvidence = new Map<string, string[]>();
    const byKey = new Map<string, string[]>();
    for (const operation of trace.operations) {
      for (const ref of operation.evidence) {
        if (ref.source === "journal_event") {
          pushIndex(byEvidence, ref.event_id, operation.operation_id);
        }
      }
      for (const key of RELATED_ID_KEYS) {
        const value = operation.ids[key];
        if (value) pushIndex(byKey, `${key}:${value}`, operation.operation_id);
      }
    }
    return { byEvidence, byKey };
  }, [trace.operations]);

  const relatedOperationIds = (event: TraceEvent): string[] => {
    const ids = new Set<string>(operationIndex.byEvidence.get(event.event_id) ?? []);
    for (const key of RELATED_ID_KEYS) {
      const value = event.ids[key];
      if (!value) continue;
      for (const operationId of operationIndex.byKey.get(`${key}:${value}`) ?? []) {
        ids.add(operationId);
      }
    }
    return Array.from(ids).sort();
  };

  const orderedEvents = useMemo(
    () =>
      trace.events
        .filter((event) => event.sequence <= visibleThroughSequence)
        .slice()
        .sort(compareBySequence),
    [trace.events, visibleThroughSequence],
  );

  const eventTypes = useMemo(
    () => Array.from(new Set(orderedEvents.map((event) => event.event_type))).sort(),
    [orderedEvents],
  );

  const operationIds = useMemo(
    () => trace.operations.map((operation) => operation.operation_id).sort(),
    [trace.operations],
  );

  const stepIds = useMemo(() => {
    const ids = new Set<string>();
    for (const event of orderedEvents) {
      const value = event.ids.step_id;
      if (value) ids.add(value);
    }
    for (const operation of trace.operations) {
      const value = operation.ids.step_id;
      if (value) ids.add(value);
    }
    return Array.from(ids).sort();
  }, [orderedEvents, trace.operations]);

  const anomalyRanges = useMemo<AnomalyRange[]>(() => {
    const ranges: AnomalyRange[] = [];
    for (const issue of trace.health?.issues ?? []) {
      if (!issue.range) continue;
      ranges.push({
        code: issue.code,
        label: healthCodeLabel(issue.code),
        fromSequence: issue.range.from_sequence,
        throughSequence: issue.range.through_sequence,
      });
    }
    return ranges;
  }, [trace.health]);

  const retentionIssues = useMemo(
    () => (trace.health?.issues ?? []).filter((issue) => issue.code === "retained_history_partial"),
    [trace.health],
  );

  const earliestSequence = trace.earliestSequence;
  const retentionGap =
    retentionIssues.length > 0 || (earliestSequence !== null && earliestSequence > 1);

  const filtered = useMemo(() => {
    const needle = search.trim().toLowerCase();
    const from = parseSequenceBound(fromSequence);
    const through = parseSequenceBound(throughSequence);
    const activeRound = roundFilter !== "" ? (rounds?.find((round) => round.id === roundFilter) ?? null) : null;

    return orderedEvents.filter((event) => {
      if (typeFilter !== "" && event.event_type !== typeFilter) return false;
      if (stepFilter !== "" && event.ids.step_id !== stepFilter) return false;
      if (operationFilter !== "" && !relatedOperationIds(event).includes(operationFilter)) return false;
      if (activeRound !== null && (event.sequence < activeRound.fromSequence || event.sequence > activeRound.throughSequence)) {
        return false;
      }
      if (
        anomalyOnly &&
        !anomalyRanges.some(
          (range) => event.sequence >= range.fromSequence && event.sequence <= range.throughSequence,
        )
      ) {
        return false;
      }
      if (from !== null && event.sequence < from) return false;
      if (through !== null && event.sequence > through) return false;
      if (needle !== "") {
        const matchesFields = eventSearchText(event).includes(needle);
        const matchesOperation =
          !matchesFields && relatedOperationIds(event).some((id) => id.toLowerCase().includes(needle));
        if (!matchesFields && !matchesOperation) return false;
      }
      return true;
    });
    // `relatedOperationIds` reads the memoized operation index; the index is in the deps below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [
    orderedEvents,
    search,
    typeFilter,
    operationFilter,
    stepFilter,
    roundFilter,
    rounds,
    anomalyOnly,
    anomalyRanges,
    fromSequence,
    throughSequence,
    operationIndex,
  ]);

  const pageCount = Math.max(1, Math.ceil(filtered.length / EVENT_PAGE_SIZE));
  const safePage = Math.min(page, pageCount - 1);
  const pageStart = safePage * EVENT_PAGE_SIZE;
  const pageRows = filtered.slice(pageStart, pageStart + EVENT_PAGE_SIZE);
  const pageEnd = pageStart + pageRows.length;

  const resetPage = (): void => {
    setPage(0);
  };

  const handleCopy = (): void => {
    const safeRows = pageRows.map((event) => ({
      event_id: event.event_id,
      sequence: event.sequence,
      occurred_at: event.occurred_at,
      event_type: event.event_type,
      durability: event.durability,
      ids: event.ids,
      data: event.data,
    }));
    void copyText(JSON.stringify(safeRows, null, 2)).then((ok) => {
      setNotice(ok ? `Copied ${safeRows.length} safe event rows` : "Copy failed");
    });
  };

  const handleExport = (): void => {
    if (exporting) return;
    setExporting(true);
    setNotice(null);
    api
      .exportTrace(trace.sessionId, trace.runId, { through: visibleThroughSequence })
      .then((data) => {
        downloadJson(exportFileName(data.run.run_id || trace.runId), data);
        setNotice(`Exported ${data.events.length} events through sequence ${data.through_sequence}.`);
      })
      .catch((error: unknown) => {
        setNotice(error instanceof Error ? `Export failed: ${error.message}` : "Export failed");
      })
      .finally(() => {
        setExporting(false);
      });
  };

  return (
    <section className="v2-events-view" aria-label="Journal events">
      <div className="v2-events-toolbar">
        <input
          type="search"
          aria-label="Search events"
          placeholder="Search event name, field value or id…"
          value={search}
          onChange={(event) => {
            setSearch(event.target.value);
            resetPage();
          }}
        />
        <label>
          Type
          <select
            aria-label="Event type"
            value={typeFilter}
            onChange={(event) => {
              setTypeFilter(event.target.value);
              resetPage();
            }}
          >
            <option value="">All types</option>
            {eventTypes.map((eventType) => (
              <option key={eventType} value={eventType}>
                {eventType}
              </option>
            ))}
          </select>
        </label>
        <label>
          Operation
          <select
            aria-label="Operation"
            value={operationFilter}
            onChange={(event) => {
              setOperationFilter(event.target.value);
              resetPage();
            }}
          >
            <option value="">All operations</option>
            {operationIds.map((operationId) => (
              <option key={operationId} value={operationId}>
                {operationId}
              </option>
            ))}
          </select>
        </label>
        <label>
          Step
          <select
            aria-label="Step"
            value={stepFilter}
            onChange={(event) => {
              setStepFilter(event.target.value);
              resetPage();
            }}
          >
            <option value="">All steps</option>
            {stepIds.map((stepId) => (
              <option key={stepId} value={stepId}>
                {stepId}
              </option>
            ))}
          </select>
        </label>
        {rounds && rounds.length > 0 ? (
          <label>
            Round
            <select
              aria-label="Round"
              value={roundFilter}
              onChange={(event) => {
                setRoundFilter(event.target.value);
                resetPage();
              }}
            >
              <option value="">All rounds</option>
              {rounds.map((round) => (
                <option key={round.id} value={round.id}>
                  {round.label}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <label>
          From
          <input
            type="number"
            aria-label="From sequence"
            value={fromSequence}
            onChange={(event) => {
              setFromSequence(event.target.value);
              resetPage();
            }}
          />
        </label>
        <label>
          Through
          <input
            type="number"
            aria-label="Through sequence"
            value={throughSequence}
            onChange={(event) => {
              setThroughSequence(event.target.value);
              resetPage();
            }}
          />
        </label>
        <label>
          <input
            type="checkbox"
            aria-label="Anomalies only"
            checked={anomalyOnly}
            onChange={(event) => {
              setAnomalyOnly(event.target.checked);
              resetPage();
            }}
          />
          Anomalies only
        </label>
        <label>
          <input
            type="checkbox"
            aria-label="Follow live"
            checked={followLive}
            onChange={(event) => onFollowLiveChange(event.target.checked)}
          />
          Follow live
        </label>
        <button type="button" className="link-button small" onClick={handleCopy}>
          Copy safe JSON
        </button>
        <button type="button" className="link-button small" onClick={handleExport} disabled={exporting}>
          {exporting ? "Exporting…" : "Export visible prefix"}
        </button>
      </div>

      {retentionGap ? (
        <div className="v2-events-banner" data-testid="events-retention-banner" role="status">
          <strong>Retention gap.</strong>{" "}
          {earliestSequence !== null && earliestSequence > 1
            ? `Durable history before sequence ${earliestSequence} is not available in this prefix.`
            : "Trace health reports partial retained history for this run."}
          {retentionIssues.length > 0 ? ` ${retentionIssues.map((issue) => healthCodeLabel(issue.code)).join("; ")}.` : ""}
        </div>
      ) : null}

      {trace.health && trace.health.phase !== "ok" && trace.health.phase !== "not_checked" ? (
        <div className="v2-events-banner" data-testid="events-health-banner" role="status">
          <strong>Trace health: {trace.health.phase}.</strong>{" "}
          {(trace.health.issues ?? []).map((issue) => healthCodeLabel(issue.code)).join("; ") || "No issue details projected."}
        </div>
      ) : null}

      {notice ? (
        <p className="v2-events-feedback" data-testid="events-feedback">
          {notice}
        </p>
      ) : null}

      <table className="v2-events-table">
        <thead>
          <tr>
            <th>Seq</th>
            <th>Time (UTC)</th>
            <th>Event type</th>
            <th>Operation</th>
            <th>IDs</th>
            <th>Data</th>
            <th />
          </tr>
        </thead>
        <tbody>
          {pageRows.map((event) => (
            <EventRow
              key={event.event_id}
              event={event}
              selected={selection?.kind === "event" && selection.id === event.event_id}
              relatedOperationIds={relatedOperationIds(event)}
              onSelect={onSelect}
              onLocate={onLocate}
            />
          ))}
        </tbody>
      </table>

      {filtered.length === 0 ? (
        <p className="v2-empty" data-testid="events-empty">
          No journal events match the current filters in the visible prefix.
        </p>
      ) : null}

      <div className="v2-events-pager">
        <button
          type="button"
          className="link-button small"
          disabled={safePage <= 0}
          onClick={() => setPage((current) => Math.max(0, current - 1))}
        >
          Previous
        </button>
        <span data-testid="events-page-status">
          Rows {filtered.length === 0 ? 0 : pageStart + 1}–{pageEnd} of {filtered.length}
        </span>
        <button
          type="button"
          className="link-button small"
          disabled={safePage >= pageCount - 1}
          onClick={() => setPage((current) => Math.min(pageCount - 1, current + 1))}
        >
          Next
        </button>
        <span className="v2-subtle">page {safePage + 1} / {pageCount}</span>
      </div>
    </section>
  );
}
