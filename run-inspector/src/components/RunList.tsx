import type { RunSummary } from "../api/inspector";
import { formatRelative, shortId } from "../lib/format";

export interface RunListFilterState {
  state?: string;
  query?: string;
}

// Values must stay the raw Journal RunStatus strings returned by the inspector API
// (`RunSummary.execution_state`); labels are display-only.
const STATE_OPTIONS = [
  ["", "All states"],
  ["queued", "Queued"],
  ["running", "Running"],
  ["succeeded", "Succeeded"],
  ["failed", "Failed"],
  ["cancelled", "Cancelled"],
  ["timed_out", "Timed out"],
  ["waiting_approval", "Waiting for approval"],
  ["waiting_input", "Waiting for input"],
  ["waiting_reconciliation", "Waiting for reconciliation"],
  ["waiting_child", "Waiting for child run"],
  ["waiting_pause", "Waiting for pause"],
  ["interrupted", "Interrupted"],
  ["recovering", "Recovering"],
] as const;

export interface RunListProps {
  runs: readonly RunSummary[];
  activeRunId: string | null;
  loading: boolean;
  error: string | null;
  nextCursor: string | null;
  filter: RunListFilterState;
  loadedRange: { from: string | null; to: string | null } | null;
  onFilterChange(filter: RunListFilterState): void;
  onSelect(sessionId: string, runId: string): void;
  onReload(): void;
  onLoadMore(): void;
}

export function RunList({
  runs,
  activeRunId,
  loading,
  error,
  nextCursor,
  filter,
  loadedRange,
  onFilterChange,
  onSelect,
  onReload,
  onLoadMore,
}: RunListProps): React.JSX.Element {
  const now = Date.now();
  return (
    <section className="pane run-list" aria-label="Runs">
      <header className="pane-header">
        <h2>Runs</h2>
        <button type="button" className="ghost-button" onClick={onReload} disabled={loading}>
          {loading ? "Refreshing…" : "Refresh"}
        </button>
      </header>
      <div className="run-filters">
        <label className="run-filter">
          <span className="muted small">State</span>
          <select
            value={filter.state ?? ""}
            onChange={(event) => onFilterChange({ ...filter, state: event.target.value || undefined })}
          >
            {STATE_OPTIONS.map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="run-filter run-filter-search">
          <span className="muted small">Find</span>
          <input
            type="search"
            value={filter.query ?? ""}
            placeholder="Run ID / Session ID / authorized summary"
            onChange={(event) =>
              onFilterChange({ ...filter, query: event.target.value.trim() || undefined })
            }
          />
        </label>
      </div>
      {error ? (
        <p className="error-text" role="alert">
          {error}
        </p>
      ) : null}
      {runs.length === 0 && !loading ? (
        <p className="muted">No runs reported for this scope and filter.</p>
      ) : null}
      <ul className="run-items">
        {runs.map((run) => (
          <li key={`${run.session_id}::${run.run_id}`}>
            <button
              type="button"
              className={`run-item ${run.run_id === activeRunId ? "is-active" : ""}`}
              aria-pressed={run.run_id === activeRunId}
              onClick={() => onSelect(run.session_id, run.run_id)}
            >
              <span className="run-id" title={run.run_id}>
                {shortId(run.run_id, 34)}
              </span>
              <span className={`state state-${run.execution_state}`}>{run.execution_state}</span>
              <span className="muted small">
                v{run.state_version} · seq {run.last_durable_sequence} ·{" "}
                {formatRelative(run.updated_at, now)}
              </span>
            </button>
          </li>
        ))}
      </ul>
      {nextCursor ? (
        <button
          type="button"
          className="ghost-button load-more-runs"
          onClick={onLoadMore}
          disabled={loading}
        >
          {loading ? "Loading…" : "Load more runs"}
        </button>
      ) : null}
      <p className="muted small run-list-hint" data-testid="run-list-hint">
        {runs.length} loaded
        {loadedRange?.from && loadedRange.to
          ? ` · updated ${formatRelative(loadedRange.from, now)} – ${formatRelative(loadedRange.to, now)}`
          : ""}
        {nextCursor ? " · more pages available" : ""}
        {" · filters run server-side within your authorized scope"}
      </p>
    </section>
  );
}
