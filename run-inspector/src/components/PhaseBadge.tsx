import type { TracePhase } from "../stores/traceReducer";

export const PHASE_LABELS: Record<TracePhase, string> = {
  loading: "Loading snapshot",
  catching_up: "Catching up",
  live: "Live",
  stale: "Stale (no durable frames)",
  replay: "Replay (terminal watermark)",
  unobservable: "Not observable",
};

export function phaseLabel(phase: TracePhase): string {
  return PHASE_LABELS[phase];
}

export function PhaseBadge({
  phase,
  conflict = false,
}: {
  phase: TracePhase;
  conflict?: boolean;
}): React.JSX.Element {
  return (
    <span className={`phase-badge phase-${phase}`} data-testid="phase-badge" data-phase={phase}>
      {PHASE_LABELS[phase]}
      {conflict ? <span className="phase-conflict" title="durable sequence or projection conflict"> · conflict</span> : null}
    </span>
  );
}
