import type { InspectorView } from "../types";
import { INSPECTOR_VIEWS } from "../types";
import type { TracePhase } from "../stores/traceReducer";
import { PhaseBadge } from "./PhaseBadge";

const VIEW_LABELS: Record<InspectorView, string> = {
  events: "Events",
  graph: "Graph",
  sequence: "Sequence",
  trace: "Trace",
};

export interface ToolbarProps {
  view: InspectorView;
  onView(view: InspectorView): void;
  phase: TracePhase;
  conflict: boolean;
  followLive: boolean;
  onFollowLive(followLive: boolean): void;
  viewportFollow: boolean;
  onViewportFollow(viewportFollow: boolean): void;
  onReload(): void;
  runId: string | null;
  throughSequence: number;
  confirmedThrough: number;
  playbackThrough: number | null;
  onToggleFullscreen(): void;
  fullscreen: boolean;
  onToggleLeft(): void;
  onToggleRight(): void;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
}

export function Toolbar({
  view,
  onView,
  phase,
  conflict,
  followLive,
  onFollowLive,
  viewportFollow,
  onViewportFollow,
  onReload,
  runId,
  throughSequence,
  confirmedThrough,
  playbackThrough,
  onToggleFullscreen,
  fullscreen,
  onToggleLeft,
  onToggleRight,
  leftCollapsed,
  rightCollapsed,
}: ToolbarProps): React.JSX.Element {
  return (
    <div className="toolbar">
      <nav className="view-tabs" aria-label="Inspector views">
        {INSPECTOR_VIEWS.map((item) => (
          <button
            key={item}
            type="button"
            className={`tab ${view === item ? "is-active" : ""}`}
            aria-pressed={view === item}
            onClick={() => onView(item)}
          >
            {VIEW_LABELS[item]}
          </button>
        ))}
      </nav>
      <div className="toolbar-status">
        <div
          className="toolbar-group"
          aria-label="Connection state"
          title={`through ${throughSequence} · watermark ${confirmedThrough}`}
        >
          <PhaseBadge phase={phase} conflict={conflict} />
          {playbackThrough !== null ? (
            <span className="frozen-badge small" title="Views show only the frozen prefix; live stream continues">
              frozen · live paused
            </span>
          ) : null}
        </div>
        <div className="toolbar-group" aria-label="Follow behavior">
          <label className="toggle" title="Data follows the live durable tail (freeze pauses it)">
            <input
              type="checkbox"
              checked={followLive}
              onChange={(event) => onFollowLive(event.target.checked)}
            />
            Follow live
          </label>
          <label className="toggle" title="Viewport follows the newest visible target; drags pause it">
            <input
              type="checkbox"
              checked={viewportFollow}
              onChange={(event) => onViewportFollow(event.target.checked)}
            />
            Follow viewport
          </label>
        </div>
        <div className="toolbar-group" aria-label="Layout and actions">
          <button type="button" className="button button-sm" onClick={onReload} disabled={!runId}>
            Reload snapshot
          </button>
          <button
            type="button"
            className={`button button-sm ${!leftCollapsed ? "is-primary" : ""}`}
            aria-pressed={!leftCollapsed}
            onClick={onToggleLeft}
            title="Toggle run list pane"
          >
            Runs
          </button>
          <button
            type="button"
            className={`button button-sm ${!rightCollapsed ? "is-primary" : ""}`}
            aria-pressed={!rightCollapsed}
            onClick={onToggleRight}
            title="Toggle details pane"
          >
            Details
          </button>
          <button
            type="button"
            className={`button button-sm ${fullscreen ? "is-primary" : ""}`}
            aria-pressed={fullscreen}
            onClick={onToggleFullscreen}
            title="Fullscreen the current view"
          >
            {fullscreen ? "Exit fullscreen" : "Fullscreen"}
          </button>
        </div>
      </div>
    </div>
  );
}
