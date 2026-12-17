/**
 * UML-style vertical sequence view.
 *
 * Rendering is a pure projection of `layoutSequence(model, options)`: participants
 * become sticky header columns with dashed lifelines, every durable event gets an
 * ordered row (messages own their row), activations are thin bars/milestone markers
 * between their evidence rows, Rounds are full-width collapsible frames and only
 * evidence-backed fragments (PAR/ALT/WAIT/approval/child REF/resume) are drawn.
 *
 * Interaction: message -> relation/interaction, activation -> operation, round header
 * -> collapse/expand, participant header -> highlight its interactions, double click
 * -> cross-view locate. `followLive` pins the viewport to the newest row.
 */
import { useEffect, useMemo, useRef, useState } from "react";
import type { CSSProperties, JSX, KeyboardEvent } from "react";
import type { Selection } from "../types";
import { copyText } from "../lib/clipboard";
import { operationStateLabel } from "../lib/format";
import type { TraceState } from "../stores/traceReducer";
import {
  activationKey,
  buildSequenceModel,
  evidenceIdsForCell,
  isErrorState,
  type SequenceActivation,
  type SequenceFragment,
  type SequenceMessage,
  type SequenceModel,
} from "../sequence/sequenceModel";
import {
  fitWidthZoom,
  layoutSequence,
  type SequenceBarPlan,
  type SequenceLayout,
} from "../sequence/sequenceLayout";
import "../sequence/sequenceV2.css";

export interface SequenceViewProps {
  trace: TraceState;
  selection: Selection | null;
  onSelect: (selection: Selection) => void;
  onLocate?: (selection: Selection) => void;
  onViewportInteract?: () => void;
  /** When true, new durable rows scroll the viewport to the latest row. */
  followLive?: boolean;
}

const MIN_ZOOM = 0.4;
const MAX_ZOOM = 2;
const ZOOM_STEP = 0.15;
const DEFAULT_AVAILABLE_WIDTH = 1200;

function compareIds(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function selectionForOperation(operationId: string): Selection {
  return { kind: "operation", id: operationId };
}

function matchesQuery(values: readonly (string | null | undefined)[], query: string): boolean {
  if (query.length === 0) return true;
  const needle = query.toLowerCase();
  return values.some((value) => value !== null && value !== undefined && value.toLowerCase().includes(needle));
}

export function SequenceView({
  trace,
  selection,
  onSelect,
  onLocate,
  onViewportInteract,
  followLive = false,
}: SequenceViewProps): JSX.Element {
  const model = useMemo(() => buildSequenceModel(trace), [trace]);
  const [query, setQuery] = useState("");
  const [hiddenParticipants, setHiddenParticipants] = useState<ReadonlySet<string>>(
    () => new Set<string>(),
  );
  const [highlightedParticipant, setHighlightedParticipant] = useState<string | null>(null);
  const [roundOverrides, setRoundOverrides] = useState<Record<string, boolean>>({});
  const [zoom, setZoom] = useState<number | null>(null);
  const [availableWidth, setAvailableWidth] = useState(0);
  const [focusedOpId, setFocusedOpId] = useState<string | null>(null);
  const [copyStatus, setCopyStatus] = useState<string | null>(null);
  const [anomalyIndex, setAnomalyIndex] = useState(0);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const programmaticScrollRef = useRef(false);
  const activationRefs = useRef(new Map<string, HTMLDivElement>());
  const untimedRefs = useRef(new Map<string, HTMLButtonElement>());
  const messageRefs = useRef(new Map<string, HTMLButtonElement>());
  const markerRefs = useRef(new Map<string, HTMLButtonElement>());
  const roundRefs = useRef(new Map<string, HTMLButtonElement>());

  const collapsedRounds = useMemo(() => {
    const collapsed = new Set<string>();
    for (const round of model.rounds) {
      const override = roundOverrides[round.roundId];
      if (override ?? round.collapsedByDefault) collapsed.add(round.roundId);
    }
    return collapsed;
  }, [model.rounds, roundOverrides]);

  const effectiveZoom =
    zoom ?? fitWidthZoom(model, availableWidth, { hiddenParticipants });

  const layout = useMemo(
    () =>
      layoutSequence(model, {
        zoom: effectiveZoom,
        availableWidth: availableWidth > 0 ? availableWidth : DEFAULT_AVAILABLE_WIDTH,
        hiddenParticipants,
        collapsedRounds,
      }),
    [model, effectiveZoom, availableWidth, hiddenParticipants, collapsedRounds],
  );

  const barByActivationId = useMemo(
    () => new Map(layout.bars.map((bar) => [bar.operationId, bar])),
    [layout.bars],
  );
  const messagePlans = layout.messages;
  const optionActivations = useMemo(
    () =>
      model.activations.filter(
        (activation) =>
          activation.timed && barByActivationId.has(activation.operationId),
      ),
    [model.activations, barByActivationId],
  );

  const matchState = useMemo(() => {
    const trimmed = query.trim();
    if (trimmed.length === 0) {
      return { active: false, operations: new Set<string>(), messages: new Set<string>() };
    }
    const operations = new Set(
      model.activations
        .filter((activation) =>
          matchesQuery(
            [
              activation.operationId,
              activation.name,
              activation.state,
              activation.roundId,
              activation.invocationId,
              activation.attempt !== null ? `attempt ${activation.attempt}` : null,
            ],
            trimmed,
          ),
        )
        .map((activation) => activation.operationId),
    );
    const messages = new Set(
      model.messages
        .filter((message) =>
          matchesQuery(
            [message.id, message.label, message.relationId, message.interactionId],
            trimmed,
          ),
        )
        .map((message) => message.id),
    );
    return { active: true, operations, messages };
  }, [model.activations, model.messages, query]);

  const selectedOperationId =
    selection !== null && selection.kind === "operation" ? selection.id : null;
  const selectedRelationId =
    selection !== null && selection.kind === "relation" ? selection.id : null;
  const selectedInteractionId =
    selection !== null && selection.kind === "interaction" ? selection.id : null;
  const selectedEventId =
    selection !== null && selection.kind === "event" ? selection.id : null;

  const isOperationSelected = (operationId: string): boolean =>
    selectedOperationId === operationId;
  const isMessageSelected = (message: SequenceMessage): boolean =>
    (message.relationId !== null && message.relationId === selectedRelationId) ||
    (message.interactionId !== null &&
      selectedInteractionId !== null &&
      (message.interactionId === selectedInteractionId ||
        message.interactionId.replace(/^interaction:/, "") === selectedInteractionId));
  const isEventSelected = (eventId: string): boolean => selectedEventId === eventId;

  const involvedWithParticipant = (participantId: string | null): boolean =>
    participantId !== null && highlightedParticipant === participantId;

  useEffect(() => {
    if (focusedOpId !== null && optionActivations.some((item) => item.operationId === focusedOpId)) {
      return;
    }
    setFocusedOpId(optionActivations[0]?.operationId ?? null);
  }, [optionActivations, focusedOpId]);

  // Measure the viewport so widths can adapt; jsdom has no layout engine, so the
  // fallback width keeps the pure layout testable without DOM measurement.
  useEffect(() => {
    const element = scrollRef.current;
    if (!element) return;
    const measure = (): void => {
      const width = element.clientWidth;
      if (width > 0) setAvailableWidth(width);
    };
    measure();
    if (typeof window === "undefined") return;
    if (typeof ResizeObserver === "function") {
      const observer = new ResizeObserver(() => measure());
      observer.observe(element);
      return () => observer.disconnect();
    }
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, []);

  const scrollContainerToBottom = (): void => {
    const element = scrollRef.current;
    if (!element) return;
    programmaticScrollRef.current = true;
    element.scrollTop = element.scrollHeight;
    window.setTimeout(() => {
      programmaticScrollRef.current = false;
    }, 60);
  };

  // P4: follow-live pins the viewport to the newest durable row.
  const lastMaxSequenceRef = useRef(model.maxSequence);
  useEffect(() => {
    const changed = lastMaxSequenceRef.current !== model.maxSequence;
    lastMaxSequenceRef.current = model.maxSequence;
    if (followLive && changed) scrollContainerToBottom();
  }, [followLive, model.maxSequence, layout.canvasHeight]);

  // Bring externally selected facts into view (health jumps, toolbar jumps, ...).
  useEffect(() => {
    if (!selection) return;
    let element: HTMLElement | null | undefined;
    if (selection.kind === "operation") {
      element =
        activationRefs.current.get(selection.id) ?? untimedRefs.current.get(selection.id);
    } else if (selection.kind === "relation") {
      const message = model.messages.find((item) => item.relationId === selection.id);
      element = message ? messageRefs.current.get(message.id) : undefined;
    } else if (selection.kind === "interaction") {
      const message = model.messages.find(
        (item) =>
          item.interactionId === selection.id ||
          item.interactionId?.replace(/^interaction:/, "") === selection.id,
      );
      element = message ? messageRefs.current.get(message.id) : undefined;
    } else if (selection.kind === "event") {
      element = markerRefs.current.get(selection.id);
    }
    element?.scrollIntoView?.({ block: "center", inline: "nearest" });
  }, [selection, model.messages, layout]);

  const selectActivation = (activation: SequenceActivation): void => {
    setFocusedOpId(activation.operationId);
    onSelect(selectionForOperation(activation.operationId));
  };

  const selectMessage = (message: SequenceMessage): void => {
    if (message.relationId) {
      onSelect({ kind: "relation", id: message.relationId });
      return;
    }
    if (message.interactionId) {
      onSelect({ kind: "interaction", id: message.interactionId });
    }
  };

  const locate = (target: Selection): void => {
    if (onLocate) onLocate(target);
    else onSelect(target);
  };

  const locateActivation = (activation: SequenceActivation): void => {
    locate(selectionForOperation(activation.operationId));
  };

  const activate = (event: KeyboardEvent<HTMLDivElement>): void => {
    if (optionActivations.length === 0) return;
    const index = Math.max(
      0,
      optionActivations.findIndex((activation) => activation.operationId === focusedOpId),
    );
    const current = optionActivations[index]!;
    const participantOrder = layout.columns.map((column) => column.id);
    switch (event.key) {
      case "ArrowRight": {
        event.preventDefault();
        setFocusedOpId(optionActivations[(index + 1) % optionActivations.length]!.operationId);
        break;
      }
      case "ArrowLeft": {
        event.preventDefault();
        setFocusedOpId(
          optionActivations[(index - 1 + optionActivations.length) % optionActivations.length]!
            .operationId,
        );
        break;
      }
      case "ArrowDown":
      case "ArrowUp": {
        event.preventDefault();
        const currentParticipant = participantOrder.indexOf(current.participantId);
        const step = event.key === "ArrowDown" ? 1 : -1;
        for (let offset = 1; offset <= participantOrder.length; offset += 1) {
          const nextIndex =
            (currentParticipant + step * offset + participantOrder.length) %
            participantOrder.length;
          const participantId = participantOrder[nextIndex]!;
          const candidate = optionActivations.find(
            (activation) => activation.participantId === participantId,
          );
          if (candidate) {
            setFocusedOpId(candidate.operationId);
            break;
          }
        }
        break;
      }
      case "Home": {
        event.preventDefault();
        setFocusedOpId(optionActivations[0]!.operationId);
        break;
      }
      case "End": {
        event.preventDefault();
        setFocusedOpId(optionActivations[optionActivations.length - 1]!.operationId);
        break;
      }
      case "Enter":
      case " ": {
        event.preventDefault();
        selectActivation(current);
        break;
      }
      default:
        break;
    }
  };

  const toggleRound = (roundId: string): void => {
    const round = layout.rounds.find((item) => item.roundId === roundId);
    setRoundOverrides((previous) => ({
      ...previous,
      [roundId]: !(previous[roundId] ?? round?.collapsed ?? false),
    }));
  };

  const scrollToRound = (roundId: string): void => {
    roundRefs.current.get(roundId)?.scrollIntoView?.({ block: "start", inline: "nearest" });
  };

  const jumpRound = (direction: 1 | -1): void => {
    if (layout.rounds.length === 0) return;
    let current = layout.rounds.findIndex((round) =>
      selectedOperationId !== null ? round.operationIds.includes(selectedOperationId) : false,
    );
    if (current < 0) current = 0;
    const next = clamp(current + direction, 0, layout.rounds.length - 1);
    const round = layout.rounds[next]!;
    setRoundOverrides((previous) => ({ ...previous, [round.roundId]: false }));
    scrollToRound(round.roundId);
    const first = round.operationIds[0];
    if (first) locate(selectionForOperation(first));
  };

  const anomalies = useMemo(() => {
    const entries: { sequence: number; selection: Selection; label: string }[] = [];
    for (const activation of model.activations) {
      if (isErrorState(activation.state)) {
        entries.push({
          sequence: activation.startSequence ?? 0,
          selection: selectionForOperation(activation.operationId),
          label: `${activation.name} ${operationStateLabel(activation.state)}`,
        });
      }
    }
    for (const message of model.messages) {
      if (message.kind === "exception") {
        entries.push({
          sequence: message.sequence ?? 0,
          selection: message.relationId
            ? { kind: "relation", id: message.relationId }
            : message.interactionId
              ? { kind: "interaction", id: message.interactionId }
              : selectionForOperation(message.fromOperationId ?? ""),
          label: message.label,
        });
      }
    }
    for (const marker of model.markers) {
      entries.push({
        sequence: marker.sequence,
        selection: { kind: "event", id: marker.eventId },
        label: marker.label,
      });
    }
    return entries
      .filter((entry) => entry.selection.id.length > 0)
      .sort((left, right) => left.sequence - right.sequence);
  }, [model.activations, model.messages, model.markers]);

  const jumpAnomaly = (direction: 1 | -1): void => {
    if (anomalies.length === 0) return;
    const next = (anomalyIndex + direction + anomalies.length) % anomalies.length;
    setAnomalyIndex(next);
    const entry = anomalies[next]!;
    locate(entry.selection);
    if (entry.selection.kind === "operation") {
      const bar = barByActivationId.get(entry.selection.id);
      if (bar) activationRefs.current.get(bar.operationId)?.scrollIntoView?.({ block: "center" });
    }
  };

  const applyZoom = (next: number): void => {
    setZoom(clamp(Number(next.toFixed(2)), MIN_ZOOM, MAX_ZOOM));
    onViewportInteract?.();
  };

  const fitWidth = (): void => {
    setZoom(fitWidthZoom(model, availableWidth > 0 ? availableWidth : scrollRef.current?.clientWidth ?? 0, { hiddenParticipants }));
    onViewportInteract?.();
  };

  const toggleParticipant = (participantId: string): void => {
    setHiddenParticipants((previous) => {
      const next = new Set(previous);
      if (next.has(participantId)) next.delete(participantId);
      else next.add(participantId);
      return next;
    });
  };

  const toggleHighlightParticipant = (participantId: string): void => {
    setHighlightedParticipant((previous) => (previous === participantId ? null : participantId));
  };

  const copyCellEvidence = async (activation: SequenceActivation): Promise<void> => {
    const ids = evidenceIdsForCell(activation, null);
    const ok = await copyText(ids.join("\n"));
    setCopyStatus(ok ? `Copied ${ids.length} evidence IDs` : "Copy unavailable");
  };

  const copyAllEvidence = async (): Promise<void> => {
    const ids = [...new Set(model.activations.flatMap((activation) => activation.evidenceIds))].sort(
      compareIds,
    );
    const ok = await copyText(ids.join("\n"));
    setCopyStatus(ok ? `Copied ${ids.length} evidence IDs` : "Copy unavailable");
  };

  const copyStatusVisible = copyStatus !== null;

  const collapsedRoundCount = [...collapsedRounds].length;
  const matchCount = matchState.operations.size + matchState.messages.size;
  const canvasStyle = { width: `${layout.canvasWidth}px` };
  const scaleStyle = {
    "--seq-scale": String(layout.scale),
  } as CSSProperties;

  return (
    <section className="sequence-view" data-testid="sequence-view" style={scaleStyle}>
      <header className="sequence-toolbar">
        <div className="sequence-toolbar-main">
          <h3>Sequence</h3>
          <span className="badge badge-muted" data-testid="sequence-stats">
            {model.stats.activationCount} activations · {model.stats.messageCount} messages ·{" "}
            {model.stats.roundCount} rounds · {model.stats.participantCount} participants
          </span>
          <span className="sequence-coverage" title="Partial loads only show durable facts up to this watermark">
            durable ≤ {trace.throughSequence}
            {trace.confirmedThrough !== null ? ` · confirmed ${trace.confirmedThrough}` : ""} ·{" "}
            {trace.phase}
          </span>
        </div>

        <div className="sequence-toolbar-controls">
          <input
            type="search"
            className="input input-sm sequence-search"
            placeholder="Search activations, messages, rounds"
            aria-label="Search sequence"
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
          {matchState.active ? (
            <span className="sequence-match-count" role="status">
              {matchCount} match{matchCount === 1 ? "" : "es"}
            </span>
          ) : null}
          <div className="sequence-control-group" aria-label="Round navigation">
            <button
              type="button"
              className="button button-sm"
              aria-label="Previous round"
              onClick={() => jumpRound(-1)}
            >
              ‹ Round
            </button>
            <button
              type="button"
              className="button button-sm"
              aria-label="Next round"
              onClick={() => jumpRound(1)}
            >
              Round ›            </button>
          </div>
          <div className="sequence-control-group" aria-label="Anomaly navigation">
            <button
              type="button"
              className="button button-sm"
              onClick={() => jumpAnomaly(-1)}
              disabled={anomalies.length === 0}
            >
              ‹ Anomaly
            </button>
            <button
              type="button"
              className="button button-sm"
              onClick={() => jumpAnomaly(1)}
              disabled={anomalies.length === 0}
            >
              Anomaly ›            </button>
          </div>
          <div className="sequence-control-group" aria-label="Zoom">
            <button
              type="button"
              className="button button-sm"
              aria-label="Zoom out"
              onClick={() => applyZoom(effectiveZoom - ZOOM_STEP)}
            >
              −            </button>
            <button
              type="button"
              className="button button-sm"
              aria-label="Reset zoom"
              onClick={() => applyZoom(1)}
            >
              {Math.round(effectiveZoom * 100)}%
            </button>
            <button
              type="button"
              className="button button-sm"
              aria-label="Zoom in"
              onClick={() => applyZoom(effectiveZoom + ZOOM_STEP)}
            >
              +
            </button>
            <button type="button" className="button button-sm" onClick={fitWidth}>
              Fit width
            </button>
          </div>
          <span className={`sequence-follow ${followLive ? "is-on" : ""}`} title="Follow live rows">
            {followLive ? "● follow live" : "○ follow live off"}
          </span>
          <details className="sequence-more">
            <summary className="button button-sm">More</summary>
            <div className="sequence-more-menu">
              <button
                type="button"
                className="button button-sm"
                onClick={() =>
                  setRoundOverrides(
                    Object.fromEntries(model.rounds.map((round) => [round.roundId, false])),
                  )
                }
              >
                Expand rounds
              </button>
              <button
                type="button"
                className="button button-sm"
                onClick={() =>
                  setRoundOverrides(
                    Object.fromEntries(model.rounds.map((round) => [round.roundId, true])),
                  )
                }
              >
                Collapse rounds
              </button>
              <button type="button" className="button button-sm" onClick={() => void copyAllEvidence()}>
                Copy all evidence
              </button>
            </div>
          </details>
        </div>

        <div
          className="sequence-participant-filter"
          role="group"
          aria-label="Participant filter"
          data-testid="sequence-participant-filter"
        >
          {model.participants.map((participant) => {
            const hidden = hiddenParticipants.has(participant.id);
            return (
              <button
                key={participant.id}
                type="button"
                className={`chip ${hidden ? "chip-off" : "chip-on"}`}
                aria-pressed={!hidden}
                onClick={() => toggleParticipant(participant.id)}
              >
                {participant.label} · {participant.operationIds.length}
              </button>
            );
          })}
        </div>

        {copyStatusVisible ? (
          <p className="sequence-copy-status" role="status">
            {copyStatus}
          </p>
        ) : null}
      </header>

      <div
        className="sequence-scroll"
        ref={scrollRef}
        onScroll={() => {
          if (!programmaticScrollRef.current) onViewportInteract?.();
        }}
        onWheel={() => onViewportInteract?.()}
      >
        <div className="sequence-stage" style={canvasStyle}>
          <div
            className="sequence-header"
            style={{ height: `${layout.metrics.headerHeight}px` }}
            role="row"
          >
            {layout.columns.map((column) => (
              <button
                key={column.id}
                type="button"
                className={`sequence-participant-header ${
                  highlightedParticipant === column.id ? "is-highlighted" : ""
                }`}
                data-testid="sequence-participant-header"
                data-participant-id={column.id}
                data-center-x={column.centerX}
                aria-pressed={highlightedParticipant === column.id}
                style={{ left: `${column.x}px`, width: `${column.width}px` }}
                onClick={() => toggleHighlightParticipant(column.id)}
              >
                <span className="sequence-participant-name">{column.label}</span>
                <span className="sequence-participant-count">
                  {column.operationCount} op{column.operationCount === 1 ? "" : "s"}
                </span>
              </button>
            ))}
          </div>

          <div
            className="sequence-canvas"
            style={{ width: `${layout.canvasWidth}px`, height: `${layout.canvasHeight}px` }}
            role="listbox"
            aria-label="Sequence diagram"
            aria-activedescendant={focusedOpId !== null ? activationKey(focusedOpId) : undefined}
            tabIndex={0}
            onKeyDown={activate}
          >
            {layout.columns.map((column) => (
              <div
                key={`lifeline:${column.id}`}
                className="sequence-lifeline"
                data-testid="sequence-lifeline"
                data-center-x={column.centerX}
                style={{ left: `${column.centerX}px`, height: `${layout.canvasHeight}px` }}
              />
            ))}

            {layout.rounds.map((round) => (
              <div key={`round-frame:${round.roundId}`}>
                <div
                  className={`sequence-round-frame ${round.error ? "is-error" : ""} ${
                    round.active ? "is-active" : ""
                  }`}
                  style={{
                    top: `${round.frameTop}px`,
                    height: `${Math.max(0, round.frameBottom - round.frameTop)}px`,
                  }}
                  aria-hidden="true"
                />
                <button
                  type="button"
                  ref={(element) => {
                    if (element) roundRefs.current.set(round.roundId, element);
                    else roundRefs.current.delete(round.roundId);
                  }}
                  className={`sequence-round-marker ${round.error ? "is-error" : ""} ${
                    round.active ? "is-active" : ""
                  }`}
                  data-testid="sequence-round-marker"
                  data-round-id={round.roundId}
                  style={{ top: `${round.y}px`, height: `${round.height}px` }}
                  aria-expanded={!round.collapsed}
                  title={round.title}
                  onClick={() => toggleRound(round.roundId)}
                >
                  <span className="sequence-round-caret" aria-hidden="true">
                    {round.collapsed ? "▸" : "▾"}
                  </span>
                  <span className="sequence-round-label" data-testid="sequence-round-label">
                    {round.label}
                  </span>
                  <span
                    className={`sequence-round-status tone-${round.tone}`}
                    data-testid="sequence-round-status"
                  >
                    {round.status}
                  </span>
                </button>
              </div>
            ))}

            {layout.fragments.map((fragment) => (
              <div
                key={fragment.id}
                className={`sequence-fragment seq-fragment--${fragment.fragment.kind}`}
                data-testid="sequence-fragment"
                data-kind={fragment.fragment.kind}
                data-depth={fragment.depth}
                style={{
                  left: `${fragment.x}px`,
                  top: `${fragment.y}px`,
                  width: `${fragment.width}px`,
                  height: `${fragment.height}px`,
                }}
                title={fragment.fragment.proof}
              >
                <span className="sequence-fragment-label">{fragment.fragment.label}</span>
              </div>
            ))}

            {optionActivations.map((activation) => {
              const bar = barByActivationId.get(activation.operationId);
              if (!bar) return null;
              return renderBar(activation, bar, {
                layout,
                selected: isOperationSelected(activation.operationId) || focusedOpId === activation.operationId,
                highlighted: involvedWithParticipant(activation.participantId),
                dimmed:
                  (matchState.active && !matchState.operations.has(activation.operationId)) ||
                  (highlightedParticipant !== null && !involvedWithParticipant(activation.participantId)),
                matched: matchState.operations.has(activation.operationId),
                registerRef: (element) => {
                  if (element) activationRefs.current.set(activation.operationId, element);
                  else activationRefs.current.delete(activation.operationId);
                },
                onSelect: () => selectActivation(activation),
                onLocate: () => locateActivation(activation),
                onCopy: () => void copyCellEvidence(activation),
              });
            })}

            {layout.untimed.map((plan) => {
              const activation = plan.activation;
              return (
                <button
                  key={plan.id}
                  type="button"
                  ref={(element) => {
                    if (element) untimedRefs.current.set(activation.operationId, element);
                    else untimedRefs.current.delete(activation.operationId);
                  }}
                  className={`sequence-untimed ${isOperationSelected(activation.operationId) ? "is-selected" : ""} ${
                    matchState.active && !matchState.operations.has(activation.operationId) ? "is-dimmed" : ""
                  }`}
                  data-testid="sequence-untimed"
                  data-operation-id={activation.operationId}
                  style={{
                    left: `${plan.x}px`,
                    top: `${plan.y}px`,
                    width: `${plan.width}px`,
                    height: `${plan.height}px`,
                  }}
                  title={activation.text}
                  onClick={() => selectActivation(activation)}
                  onDoubleClick={() => locateActivation(activation)}
                >
                  {plan.label}
                </button>
              );
            })}

            {messagePlans.map((plan) => {
              const message = plan.message;
              const selected = isMessageSelected(message);
              // The layout engine places the row (and its line) on the shared canvas
              // coordinate system; the message element itself is positioned at
              // plan.y, so SVG/arrow offsets must be row-local.
              const localLineY = plan.lineY - plan.y;
              return (
                <button
                  key={plan.id}
                  type="button"
                  ref={(element) => {
                    if (element) messageRefs.current.set(message.id, element);
                    else messageRefs.current.delete(message.id);
                  }}
                  className={`sequence-message seq-message--${message.style} seq-message--${message.kind} ${
                    selected ? "is-selected" : ""
                  } ${matchState.active && !matchState.messages.has(message.id) ? "is-dimmed" : ""}`}
                  data-testid="sequence-message"
                  data-message-id={message.id}
                  data-message-kind={message.kind}
                  data-message-basis={message.basis}
                  data-from-x={plan.fromX}
                  data-to-x={plan.toX}
                  style={{
                    top: `${plan.y}px`,
                    height: `${plan.height}px`,
                    width: `${layout.canvasWidth}px`,
                  }}
                  title={message.text}
                  aria-label={`message ${message.id}`}
                  onClick={() => selectMessage(message)}
                  onDoubleClick={() => {
                    if (message.relationId) locate({ kind: "relation", id: message.relationId });
                    else if (message.interactionId)
                      locate({ kind: "interaction", id: message.interactionId });
                  }}
                >
                  <svg
                    className="sequence-message-svg"
                    width={layout.canvasWidth}
                    height={plan.height}
                    aria-hidden="true"
                  >
                    {plan.self ? (
                      <path
                        className="sequence-message-path"
                        d={`M ${plan.fromX + 4} ${localLineY - 2} C ${plan.fromX + 46} ${localLineY - 2}, ${
                          plan.fromX + 46
                        } ${localLineY - 18}, ${plan.fromX + 10} ${localLineY - 16}`}
                      />
                    ) : (
                      <line
                        className="sequence-message-path"
                        x1={plan.fromX}
                        x2={plan.toX}
                        y1={localLineY}
                        y2={localLineY}
                      />
                    )}
                    <polygon
                      className="sequence-message-head"
                      points={
                        plan.self
                          ? `${plan.fromX + 4},${localLineY - 14} ${plan.fromX + 12},${localLineY - 18} ${plan.fromX + 12},${localLineY - 10}`
                          : plan.direction === "right"
                            ? `${plan.toX},${localLineY} ${plan.toX - 8},${localLineY - 4.5} ${plan.toX - 8},${localLineY + 4.5}`
                            : `${plan.toX},${localLineY} ${plan.toX + 8},${localLineY - 4.5} ${plan.toX + 8},${localLineY + 4.5}`
                      }
                    />
                  </svg>
                  <span
                    className="sequence-message-label"
                    style={{ left: `${plan.labelX}px`, top: "2px" }}
                  >
                    {message.label}
                  </span>
                  <span
                    className="sequence-message-arrow"
                    aria-hidden="true"
                    style={{
                      left: `${plan.self ? plan.fromX + 12 : plan.direction === "right" ? plan.toX - 6 : plan.toX + 6}px`,
                      top: `${localLineY - 12}px`,
                    }}
                  >
                    {plan.self ? "↻" : plan.direction === "right" ? "→" : "←"}
                  </span>
                  {message.basis === "derived" ? (
                    <span
                      className="sequence-message-basis"
                      title={`derived relation · rule: ${message.derivedRule ?? "model_call_id"}`}
                    >
                      derived
                    </span>
                  ) : null}
                  {message.kind === "exception" ? (
                    <span className="sequence-message-exception" aria-hidden="true">
                      !
                    </span>
                  ) : null}
                </button>
              );
            })}

            {layout.markers.map((plan) => (
              <button
                key={plan.id}
                type="button"
                ref={(element) => {
                  if (element) markerRefs.current.set(plan.marker.eventId, element);
                  else markerRefs.current.delete(plan.marker.eventId);
                }}
                className={`sequence-marker ${isEventSelected(plan.marker.eventId) ? "is-selected" : ""}`}
                data-testid="sequence-marker"
                aria-label={`event marker ${plan.marker.eventId}`}
                style={{
                  left: `${plan.x}px`,
                  top: `${plan.y}px`,
                  width: `${plan.width}px`,
                  height: `${plan.height}px`,
                }}
                onClick={() => onSelect({ kind: "event", id: plan.marker.eventId })}
              >
                {plan.marker.label}
              </button>
            ))}
          </div>
        </div>
      </div>

      <div className="sequence-footer">
        <p className="sequence-legend">
          Solid arrow = request / data passed in · dashed arrow = return / exception (red) · thin
          bars are durable activation ranges, diamonds are single-event milestones (never invented
          intervals) · frames only appear with their own evidence (provable overlap, open wait,
          branch fact or child-run ref). Vertical position is durable event order, not duration.
        </p>
        <details>
          <summary>
            Text alternative ({model.textRows.length} rows, {collapsedRoundCount} collapsed rounds)
          </summary>
          <ul className="sequence-text-rows" data-testid="sequence-text-rows">
            {model.textRows.map((row, index) => (
              <li key={`${index}:${row}`}>
                <code>{row}</code>
              </li>
            ))}
          </ul>
        </details>
      </div>
    </section>
  );
}

interface RenderBarHandlers {
  layout: SequenceLayout;
  selected: boolean;
  highlighted: boolean;
  dimmed: boolean;
  matched: boolean;
  registerRef: (element: HTMLDivElement | null) => void;
  onSelect: () => void;
  onLocate: () => void;
  onCopy: () => void;
}

function renderBar(
  activation: SequenceActivation,
  bar: SequenceBarPlan,
  handlers: RenderBarHandlers,
): JSX.Element {
  const labelText = activation.attempt !== null ? `${activation.name} · attempt ${activation.attempt}` : activation.name;
  return (
    <div
      key={bar.id}
      id={activationKey(activation.operationId)}
      ref={handlers.registerRef}
      role="option"
      aria-selected={handlers.selected}
      aria-label={`${activation.name} ${operationStateLabel(activation.state)} ${activation.participantId}`}
      tabIndex={-1}
      className={`sequence-activation state-${activation.state} ${
        bar.milestone ? "is-milestone" : ""
      } ${activation.open ? "is-open" : ""} on-track-${bar.track + 1} ${
        handlers.selected ? "is-selected" : ""
      } ${handlers.highlighted ? "is-highlighted" : ""} ${
        handlers.dimmed ? "is-dimmed" : ""
      } ${handlers.matched ? "is-match" : ""}`}
      data-testid="sequence-activation"
      data-operation-id={activation.operationId}
      data-participant-id={activation.participantId}
      data-track={bar.track}
      data-track-count={bar.trackCount}
      style={{
        left: `${bar.x}px`,
        top: `${bar.y}px`,
        width: `${bar.width}px`,
        height: `${bar.height}px`,
      }}
      title={activation.text}
      onClick={handlers.onSelect}
      onDoubleClick={handlers.onLocate}
    >
      <span className="sequence-activation-label" style={labelStyle(bar)}>
        {labelText}
      </span>
      <button
        type="button"
        className="sequence-copy"
        aria-label={`Copy evidence IDs for ${activation.operationId}`}
        title="Copy evidence IDs"
        style={copyStyle(bar)}
        onClick={(event) => {
          event.stopPropagation();
          handlers.onCopy();
        }}
      >
        ⧉      </button>
    </div>
  );
}

function labelStyle(bar: SequenceBarPlan): CSSProperties {
  return {
    left: `${bar.labelX - bar.x}px`,
    top: `${bar.labelY - bar.y}px`,
    width: `${bar.labelWidth}px`,
    textAlign: bar.labelAlign,
  };
}

function copyStyle(bar: SequenceBarPlan): CSSProperties {
  return {
    left: `${bar.labelAlign === "left" ? bar.labelX - bar.x + bar.labelWidth - 14 : bar.labelX - bar.x + 2}px`,
    top: `${bar.labelY - bar.y - 1}px`,
  };
}

export { buildSequenceModel };

export type { SequenceFragment, SequenceMessage, SequenceModel };
