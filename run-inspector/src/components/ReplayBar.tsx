/**
 * Replay control bar: freezes the rendered prefix without touching ingestion.
 *
 * The frozen prefix is `sequence <= playbackThrough`; the live SSE tail keeps
 * flowing underneath, and the live connection state is shown separately so the
 * two states can never be confused.
 */
import type { TraceState } from "../stores/traceReducer";
import { formatUtc } from "../lib/format";

export interface ReplayBarProps {
  trace: TraceState;
  onFreeze(): void;
  onExit(): void;
  onSeek(through: number): void;
  onStep(direction: 1 | -1): void;
  onJump(edge: "first" | "last"): void;
  exiting: boolean;
}

export function ReplayBar({
  trace,
  onFreeze,
  onExit,
  onSeek,
  onStep,
  onJump,
  exiting,
}: ReplayBarProps): React.JSX.Element {
  const playback = trace.playbackThrough;
  const retained = trace.earliestSequence !== null && trace.earliestSequence > 1;
  const checkedStart = trace.health?.checked_range?.from_sequence ?? null;
  const retentionHint = retained
    ? `retained history starts at seq ${trace.earliestSequence}${
        checkedStart !== null ? ` · health checked from seq ${checkedStart}` : ""
      }`
    : checkedStart !== null && checkedStart > 1
      ? `health checked from seq ${checkedStart}`
      : null;

  const events = trace.events;
  let lastIndex = 0;
  for (let index = events.length - 1; index >= 0; index -= 1) {
    if (playback === null || events[index]!.sequence <= playback) {
      lastIndex = index;
      break;
    }
  }
  const position = playback === null ? "following" : `seq ${playback} / ${trace.throughSequence}`;

  return (
    <div className="replay-bar" data-testid="replay-bar">
      <div className="replay-controls">
        {playback === null ? (
          <button type="button" className="ghost-button" onClick={onFreeze}>
            Freeze prefix
          </button>
        ) : (
          <>
            <button type="button" className="ghost-button" onClick={() => onJump("first")} title="First durable event">
              ⏮ First
            </button>
            <button type="button" className="ghost-button" onClick={() => onStep(-1)} title="Previous durable event">
              ◀ Prev
            </button>
            <button type="button" className="ghost-button" onClick={() => onStep(1)} title="Next durable event">
              Next ▶
            </button>
            <button type="button" className="ghost-button" onClick={() => onJump("last")} title="Last observed durable event">
              Last ⏭
            </button>
            <input
              className="replay-slider"
              type="range"
              aria-label="Playback position"
              min={0}
              max={Math.max(0, events.length - 1)}
              value={lastIndex}
              disabled={events.length === 0}
              onChange={(event) => {
                const index = Number(event.currentTarget.value);
                const target = events[index];
                if (target) onSeek(target.sequence);
              }}
            />
            <button type="button" className="link-button" onClick={onExit} disabled={exiting}>
              {exiting ? "Revalidating…" : "Resume live"}
            </button>
          </>
        )}
      </div>
      <div className="replay-status">
        <span className="mono small" data-testid="replay-position">
          {position}
        </span>
        <span className="muted small" data-testid="confirmed-watermark">
          last confirmed watermark {trace.confirmedThrough}
          {trace.health ? ` @ ${formatUtc(trace.health.checked_at)}` : ""}
        </span>
        <span className="replay-live small" data-testid="live-status">
          live: {trace.phase}
          {playback !== null ? " · paused" : ""}
        </span>
      </div>
      {retentionHint ? (
        <p className="muted small" data-testid="replay-retained-hint">
          {retentionHint}
        </p>
      ) : null}
    </div>
  );
}
