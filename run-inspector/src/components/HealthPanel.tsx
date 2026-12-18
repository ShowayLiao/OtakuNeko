/**
 * Health drawer: the server-authorized health projection for the active run.
 * Issues are buttons that select the matching rendered projection (the App
 * scrolls it into view) and can be refreshed for a live run.
 */
import type { HealthIssue } from "../api/contract";
import { formatUtc, healthCodeLabel, evidenceLabel } from "../lib/format";
import type { TraceState } from "../stores/traceReducer";

export interface HealthPanelProps {
  trace: TraceState | null;
  open: boolean;
  onClose(): void;
  onJump(issue: HealthIssue): void;
  onRefresh(): void;
}

export function HealthPanel({
  trace,
  open,
  onClose,
  onJump,
  onRefresh,
}: HealthPanelProps): React.JSX.Element | null {
  if (!open || !trace) return null;
  const health = trace.health;
  return (
    <aside className="health-drawer" role="dialog" aria-label="Run health" data-testid="health-panel">
      <header className="pane-header">
        <h2>Run health</h2>
        <div>
          <button type="button" className="ghost-button" onClick={onRefresh}>
            Refresh health
          </button>
          <button type="button" className="link-button" onClick={onClose}>
            Close
          </button>
        </div>
      </header>
      {health ? (
        <>
          <dl className="key-values">
            <dt>phase</dt>
            <dd data-testid="health-phase">{health.phase}</dd>
            <dt>coverage</dt>
            <dd data-testid="health-coverage">{health.coverage}</dd>
            <dt>checked through</dt>
            <dd className="mono">
              {health.checked_range
                ? `seq ${health.checked_range.from_sequence}–${health.checked_range.through_sequence}`
                : "—"}
            </dd>
            <dt>checked at</dt>
            <dd className="mono">{formatUtc(health.checked_at)}</dd>
          </dl>
          {health.issues.length === 0 ? (
            <p className="muted">No issues reported for the checked range.</p>
          ) : (
            <ul className="health-issues">
              {health.issues.map((issue, index) => (
                <li key={`${issue.code}-${index}`}>
                  <button
                    type="button"
                    className={`health-issue severity-${issue.severity}`}
                    data-testid={`health-issue-${issue.code}-${index}`}
                    onClick={() => onJump(issue)}
                    title="Select this issue in the rendered views"
                  >
                    <span className="mono">{issue.code}</span> · {healthCodeLabel(issue.code)} ·{" "}
                    {issue.severity}
                    {issue.range ? (
                      <span className="muted small">
                        {" "}
                        seq {issue.range.from_sequence}–{issue.range.through_sequence}
                      </span>
                    ) : null}
                    {issue.evidence.length > 0 ? (
                      <span className="muted small block">
                        {issue.evidence.slice(0, 3).map((ref) => evidenceLabel(ref)).join(" · ")}
                      </span>
                    ) : null}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </>
      ) : (
        <p className="muted">No health projection received for this run yet.</p>
      )}
    </aside>
  );
}
