/**
 * Deterministic UML-style sequence layout.
 *
 * The layout is a pure function of the durable sequence model and a small set of
 * view options (zoom, available width, hidden participants, collapsed Rounds). It
 * never reads wall-clock time or renders geometry from ratios: the vertical axis is
 * an ordered *row* model in which every message owns one row and activations are
 * spans between the rows of their durable start/end evidence. A single-event
 * evidence range becomes a milestone marker instead of an invented interval.
 *
 * Rules encoded here (mirrored by sequenceLayout.test.ts):
 *   - one horizontal coordinate per participant: header, lifeline, activation bars
 *     and message endpoints all use the same `centerX`;
 *   - parallel activations of the same participant are separated into tracks only
 *     when their durable row intervals provably overlap; a bar can never leave the
 *     participant column;
 *   - Rounds are full-width containers whose frame is computed from the rows of
 *     their actual members; fragments are nested dashed frames whose depth is
 *     derived from containment;
 *   - zoom scales every coordinate (columns, row heights, bar width, paddings and
 *     font metrics) by the same factor, so the layout stays geometrically similar;
 *   - untimed facts get their own trailing rows and never borrow a position.
 */
import type {
  SequenceActivation,
  SequenceEventMarker,
  SequenceFragment,
  SequenceMessage,
  SequenceModel,
  SequenceParticipantKind,
} from "./sequenceModel";
import { isActiveState, isErrorState } from "./sequenceModel";

export interface SequenceLayoutOptions {
  /** Uniform scale factor applied to every geometric constant. Default 1. */
  zoom?: number;
  /** Width available for the diagram; columns adapt to it before zoom is applied. */
  availableWidth?: number;
  /** Participant columns excluded from the layer. */
  hiddenParticipants?: ReadonlySet<SequenceParticipantKind | string>;
  /** Rounds whose member rows are folded away (their title row stays). */
  collapsedRounds?: ReadonlySet<string>;
}

export interface SequenceLayoutMetrics {
  columnWidth: number;
  headerHeight: number;
  rowHeight: number;
  messageRowHeight: number;
  selfMessageRowHeight: number;
  roundHeaderHeight: number;
  untimedRowHeight: number;
  paddingX: number;
  paddingY: number;
  barWidth: number;
  scale: number;
}

export interface SequenceColumn {
  id: SequenceParticipantKind;
  label: string;
  index: number;
  x: number;
  width: number;
  centerX: number;
  operationCount: number;
}

export type SequenceRowKind = "message" | "activation" | "activation-end" | "marker" | "round" | "untimed";

export interface SequenceRow {
  id: string;
  kind: SequenceRowKind;
  index: number;
  sequence: number | null;
  y: number;
  height: number;
  roundId: string | null;
  activationId: string | null;
  messageId: string | null;
  markerId: string | null;
}

export interface SequenceBarPlan {
  id: string;
  operationId: string;
  activation: SequenceActivation;
  participantId: SequenceParticipantKind;
  track: number;
  trackCount: number;
  x: number;
  y: number;
  width: number;
  height: number;
  /** A single durable evidence point: render a marker, not an interval. */
  milestone: boolean;
  open: boolean;
  /** Label anchor beside the bar; text itself lives outside the bar. */
  labelX: number;
  labelY: number;
  labelWidth: number;
  labelAlign: "left" | "right";
}

export interface SequenceMessagePlan {
  id: string;
  message: SequenceMessage;
  rowId: string;
  y: number;
  height: number;
  fromX: number;
  toX: number;
  labelX: number;
  lineY: number;
  self: boolean;
  direction: "right" | "left" | "self";
}

export interface SequenceMarkerPlan {
  id: string;
  marker: SequenceEventMarker;
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface SequenceRoundPlan {
  roundId: string;
  index: number;
  label: string;
  title: string;
  status: string;
  tone: "ok" | "error" | "active";
  y: number;
  height: number;
  frameTop: number;
  frameBottom: number;
  collapsed: boolean;
  memberCount: number;
  operationIds: string[];
  active: boolean;
  error: boolean;
}

export interface SequenceFragmentPlan {
  id: string;
  fragment: SequenceFragment;
  x: number;
  y: number;
  width: number;
  height: number;
  depth: number;
}

export interface SequenceUntimedPlan {
  id: string;
  activation: SequenceActivation;
  rowId: string;
  x: number;
  y: number;
  width: number;
  height: number;
  label: string;
}

export interface SequenceLayout {
  scale: number;
  columns: SequenceColumn[];
  rows: SequenceRow[];
  bars: SequenceBarPlan[];
  messages: SequenceMessagePlan[];
  markers: SequenceMarkerPlan[];
  rounds: SequenceRoundPlan[];
  fragments: SequenceFragmentPlan[];
  untimed: SequenceUntimedPlan[];
  metrics: SequenceLayoutMetrics;
  canvasWidth: number;
  canvasHeight: number;
  contentTop: number;
  contentBottom: number;
  stats: {
    rowCount: number;
    barCount: number;
    messageCount: number;
    roundCount: number;
    fragmentCount: number;
    columnCount: number;
  };
}

const BASE = {
  minColumnWidth: 156,
  maxColumnWidth: 236,
  paddingX: 28,
  paddingY: 18,
  headerHeight: 72,
  rowHeight: 26,
  messageRowHeight: 32,
  selfMessageRowHeight: 50,
  roundHeaderHeight: 34,
  untimedRowHeight: 28,
  barWidth: 12,
  barMinWidth: 8,
  columnEdgeInset: 8,
  milestoneSize: 12,
} as const;

const MIN_ZOOM = 0.4;
const MAX_FIT_ZOOM = 1;

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

function scaled(value: number, factor: number): number {
  return Math.round(value * factor * 100) / 100;
}

function compareIds(left: string, right: string): number {
  return left < right ? -1 : left > right ? 1 : 0;
}

function visibleParticipantIds(
  model: SequenceModel,
  options: SequenceLayoutOptions,
): SequenceParticipantKind[] {
  const hidden = options.hiddenParticipants;
  return model.participants
    .filter((participant) => !hidden?.has(participant.id))
    .map((participant) => participant.id);
}

/** Uniform zoom that fits every participant column into `availableWidth`. */
export function fitWidthZoom(
  model: SequenceModel,
  availableWidth: number,
  options: Pick<SequenceLayoutOptions, "hiddenParticipants" | "availableWidth"> = {},
): number {
  const participantCount = Math.max(
    1,
    visibleParticipantIds(model, { hiddenParticipants: options.hiddenParticipants }).length,
  );
  const width = availableWidth > 0 ? availableWidth : (options.availableWidth ?? 1200);
  if (width <= 0) return MAX_FIT_ZOOM;
  const minContent = participantCount * BASE.minColumnWidth + BASE.paddingX * 2;
  return clamp(width / minContent, MIN_ZOOM, MAX_FIT_ZOOM);
}

interface RowSeed {
  id: string;
  kind: SequenceRowKind;
  sequence: number | null;
  order: number;
  height: number;
  roundId: string | null;
  activationId: string | null;
  messageId: string | null;
  markerId: string | null;
  sortId: string;
}

function compareSeeds(left: RowSeed, right: RowSeed): number {
  const leftSequence = left.sequence ?? Number.POSITIVE_INFINITY;
  const rightSequence = right.sequence ?? Number.POSITIVE_INFINITY;
  if (leftSequence !== rightSequence) return leftSequence - rightSequence;
  if (left.order !== right.order) return left.order - right.order;
  return compareIds(left.sortId, right.sortId);
}

function isMilestoneActivation(activation: SequenceActivation): boolean {
  return (
    activation.startBasis === "intent" ||
    (activation.startSequence !== null && activation.endSequence === activation.startSequence)
  );
}

/**
 * Build the ordered row model and the geometry derived from it.
 *
 * The result is deterministic: identical `model` + `options` always produce the
 * exact same object graph (no randomness, no time, no DOM measurement).
 */
export function layoutSequence(
  model: SequenceModel,
  options: SequenceLayoutOptions = {},
): SequenceLayout {
  const scale = clamp(options.zoom ?? 1, MIN_ZOOM, 4);
  const collapsedRounds = options.collapsedRounds ?? new Set<string>();

  const participantIds = visibleParticipantIds(model, options);
  const participantSet = new Set<string>(participantIds);
  const participantIndex = new Map<SequenceParticipantKind, number>();
  participantIds.forEach((id, index) => participantIndex.set(id, index));

  const availableWidth =
    options.availableWidth && options.availableWidth > 0 ? options.availableWidth : 1200;
  const columnBase = clamp(
    (availableWidth - BASE.paddingX * 2) / Math.max(1, participantIds.length),
    BASE.minColumnWidth,
    BASE.maxColumnWidth,
  );
  const columnWidth = columnBase * scale;
  const paddingX = BASE.paddingX * scale;
  const contentWidth = columnWidth * participantIds.length;
  const canvasWidth = Math.max(availableWidth, contentWidth + paddingX * 2);
  const offsetX = (canvasWidth - contentWidth) / 2;

  const columns: SequenceColumn[] = participantIds.map((id, index) => {
    const participant = model.participants.find((item) => item.id === id)!;
    const x = offsetX + index * columnWidth;
    return {
      id,
      label: participant.label,
      index,
      x,
      width: columnWidth,
      centerX: x + columnWidth / 2,
      operationCount: participant.operationIds.length,
    };
  });
  const columnById = new Map(columns.map((column) => [column.id, column]));

  const hiddenRound = (roundId: string | null): boolean =>
    roundId !== null && collapsedRounds.has(roundId);

  const visibleActivations = model.activations.filter(
    (activation) =>
      participantSet.has(activation.participantId) &&
      !hiddenRound(activation.roundId),
  );
  const visibleActivationIds = new Set(visibleActivations.map((item) => item.operationId));
  const visibleMessages = model.messages.filter(
    (message) =>
      participantSet.has(message.fromParticipant) &&
      participantSet.has(message.toParticipant) &&
      !hiddenRound(message.roundId),
  );

  const rowHeight = scaled(BASE.rowHeight, scale);
  const messageRowHeight = scaled(BASE.messageRowHeight, scale);
  const selfMessageRowHeight = scaled(BASE.selfMessageRowHeight, scale);
  const roundHeaderHeight = scaled(BASE.roundHeaderHeight, scale);
  const untimedRowHeight = scaled(BASE.untimedRowHeight, scale);
  const headerHeight = scaled(BASE.headerHeight, scale);
  const paddingY = BASE.paddingY * scale;

  const seeds: RowSeed[] = [];
  for (const round of model.rounds) {
    seeds.push({
      id: `row:round:${round.roundId}`,
      kind: "round",
      sequence: round.startSequence,
      order: -3,
      height: roundHeaderHeight,
      roundId: round.roundId,
      activationId: null,
      messageId: null,
      markerId: null,
      sortId: round.roundId,
    });
  }
  for (const activation of visibleActivations) {
    const milestone = isMilestoneActivation(activation);
    seeds.push({
      id: `row:start:${activation.id}`,
      kind: "activation",
      sequence: activation.startSequence,
      order: 0,
      height: rowHeight,
      roundId: activation.roundId,
      activationId: activation.id,
      messageId: null,
      markerId: null,
      sortId: activation.id,
    });
    if (
      !milestone &&
      activation.endSequence !== null &&
      activation.endSequence !== activation.startSequence
    ) {
      seeds.push({
        id: `row:end:${activation.id}`,
        kind: "activation-end",
        sequence: activation.endSequence,
        order: 2,
        height: rowHeight,
        roundId: activation.roundId,
        activationId: activation.id,
        messageId: null,
        markerId: null,
        sortId: activation.id,
      });
    }
    if (!activation.timed) {
      seeds.push({
        id: `row:untimed:${activation.id}`,
        kind: "untimed",
        sequence: null,
        order: 3,
        height: untimedRowHeight,
        roundId: null,
        activationId: activation.id,
        messageId: null,
        markerId: null,
        sortId: activation.id,
      });
    }
  }
  for (const message of visibleMessages) {
    seeds.push({
      id: `row:message:${message.id}`,
      kind: "message",
      sequence: message.sequence,
      order: -2,
      height:
        message.fromParticipant === message.toParticipant
          ? selfMessageRowHeight
          : messageRowHeight,
      roundId: message.roundId,
      activationId: null,
      messageId: message.id,
      markerId: null,
      sortId: message.id,
    });
  }
  for (const marker of model.markers) {
    seeds.push({
      id: `row:marker:${marker.id}`,
      kind: "marker",
      sequence: marker.sequence,
      order: 1,
      height: rowHeight,
      roundId: null,
      activationId: null,
      messageId: null,
      markerId: marker.id,
      sortId: marker.id,
    });
  }

  seeds.sort(compareSeeds);

  const rows: SequenceRow[] = [];
  const rowById = new Map<string, SequenceRow>();
  const rowIndexByActivationStart = new Map<string, number>();
  const rowIndexByActivationEnd = new Map<string, number>();
  const rowIndexByMessage = new Map<string, number>();
  const rowIndexByMarker = new Map<string, number>();
  let cursorY = paddingY;
  for (const seed of seeds) {
    const row: SequenceRow = {
      id: seed.id,
      kind: seed.kind,
      index: rows.length,
      sequence: seed.sequence,
      y: cursorY,
      height: seed.height,
      roundId: seed.roundId,
      activationId: seed.activationId,
      messageId: seed.messageId,
      markerId: seed.markerId,
    };
    rows.push(row);
    rowById.set(row.id, row);
    if (seed.kind === "activation" && seed.activationId) {
      rowIndexByActivationStart.set(seed.activationId, row.index);
    } else if (seed.kind === "activation-end" && seed.activationId) {
      rowIndexByActivationEnd.set(seed.activationId, row.index);
    } else if (seed.kind === "message" && seed.messageId) {
      rowIndexByMessage.set(seed.messageId, row.index);
    } else if (seed.kind === "marker" && seed.markerId) {
      rowIndexByMarker.set(seed.markerId, row.index);
    }
    cursorY += row.height;
  }
  const contentTop = paddingY;
  const contentBottom = rows.length > 0 ? rows[rows.length - 1]!.y + rows[rows.length - 1]!.height : paddingY;
  const canvasHeight = contentBottom + paddingY;
  const lastSequenceRow = [...rows].reverse().find((row) => row.sequence !== null);
  const openEndY = lastSequenceRow ? lastSequenceRow.y + lastSequenceRow.height : contentBottom;

  // ---- Activation bars, tracks and milestone markers ----------------------
  interface PendingBar {
    activation: SequenceActivation;
    startIndex: number;
    endIndex: number;
    milestone: boolean;
  }
  const pendingByParticipant = new Map<SequenceParticipantKind, PendingBar[]>();
  for (const activation of visibleActivations) {
    const startIndex = rowIndexByActivationStart.get(activation.id);
    if (startIndex === undefined) continue;
    const milestone = isMilestoneActivation(activation);
    const endIndex = milestone
      ? startIndex
      : rowIndexByActivationEnd.get(activation.id) ?? rows.length - 1;
    const list = pendingByParticipant.get(activation.participantId) ?? [];
    list.push({ activation, startIndex, endIndex, milestone });
    pendingByParticipant.set(activation.participantId, list);
  }

  const barWidth = scaled(BASE.barWidth, scale);
  const barMinWidth = scaled(BASE.barMinWidth, scale);
  const milestoneSize = scaled(BASE.milestoneSize, scale);
  const edgeInset = scaled(BASE.columnEdgeInset, scale);
  const bars: SequenceBarPlan[] = [];
  for (const [participantId, pending] of [...pendingByParticipant.entries()].sort((left, right) =>
    compareIds(left[0], right[0]),
  )) {
    const column = columnById.get(participantId);
    if (!column) continue;
    const ordered = pending
      .slice()
      .sort(
        (left, right) =>
          left.startIndex - right.startIndex ||
          left.endIndex - right.endIndex ||
          compareIds(left.activation.id, right.activation.id),
      );
    const trackEnds: number[] = [];
    const trackByActivation = new Map<string, number>();
    for (const item of ordered) {
      let track = 0;
      while (track < trackEnds.length && trackEnds[track]! >= item.startIndex) track += 1;
      if (track === trackEnds.length) trackEnds.push(item.endIndex);
      else trackEnds[track] = item.endIndex;
      trackByActivation.set(item.activation.id, track);
    }
    const trackCount = Math.max(1, trackEnds.length);
    const subWidth = column.width / trackCount;
    for (const item of ordered) {
      const track = trackByActivation.get(item.activation.id) ?? 0;
      const trackCenter = column.x + subWidth * (track + 0.5);
      if (item.milestone) {
        const x = clamp(
          trackCenter - milestoneSize / 2,
          column.x + edgeInset,
          column.x + column.width - edgeInset - milestoneSize,
        );
        const startRow = rows[item.startIndex]!;
        bars.push({
          id: `bar:${item.activation.id}`,
          operationId: item.activation.operationId,
          activation: item.activation,
          participantId,
          track,
          trackCount,
          x,
          y: startRow.y + startRow.height / 2 - milestoneSize / 2,
          width: milestoneSize,
          height: milestoneSize,
          milestone: true,
          open: item.activation.open,
          labelX: x + milestoneSize + 4,
          labelY: startRow.y + Math.max(2, (startRow.height - rowHeight) / 2),
          labelWidth: Math.max(24, column.x + column.width - (x + milestoneSize + 6)),
          labelAlign: "left",
        });
        continue;
      }
      const availableBarWidth = Math.max(barMinWidth, subWidth - edgeInset * 2);
      const width = Math.min(barWidth, availableBarWidth);
      const x = clamp(
        trackCenter - width / 2,
        column.x + edgeInset,
        Math.max(column.x + edgeInset, column.x + column.width - edgeInset - width),
      );
      const startRow = rows[item.startIndex]!;
      const startCenter = startRow.y + startRow.height / 2;
      const endY = item.activation.open
        ? openEndY
        : (() => {
            const endRow = rows[item.endIndex]!;
            return endRow.y + endRow.height / 2;
          })();
      const height = Math.max(scaled(6, scale), endY - startCenter);
      const labelOnRight = trackCenter < column.centerX || trackCount === 1;
      const labelX = labelOnRight ? x + width + 4 : column.x + edgeInset;
      const labelWidth = labelOnRight
        ? Math.max(24, column.x + column.width - edgeInset - (x + width + 4))
        : Math.max(24, x - edgeInset - column.x);
      bars.push({
        id: `bar:${item.activation.id}`,
        operationId: item.activation.operationId,
        activation: item.activation,
        participantId,
        track,
        trackCount,
        x,
        y: startCenter,
        width,
        height,
        milestone: false,
        open: item.activation.open,
        labelX,
        labelY: startRow.y + Math.max(2, (startRow.height - rowHeight) / 2),
        labelWidth,
        labelAlign: labelOnRight ? "left" : "right",
      });
    }
  }

  // ---- Messages -----------------------------------------------------------
  const messages: SequenceMessagePlan[] = [];
  for (const message of visibleMessages) {
    const rowIndex = rowIndexByMessage.get(message.id);
    const fromColumn = columnById.get(message.fromParticipant);
    const toColumn = columnById.get(message.toParticipant);
    if (rowIndex === undefined || !fromColumn || !toColumn) continue;
    const row = rows[rowIndex]!;
    const self = message.fromParticipant === message.toParticipant;
    const lineY = row.y + row.height - scaled(10, scale);
    const labelX = self
      ? fromColumn.centerX + scaled(34, scale)
      : (fromColumn.centerX + toColumn.centerX) / 2;
    messages.push({
      id: message.id,
      message,
      rowId: row.id,
      y: row.y,
      height: row.height,
      fromX: fromColumn.centerX,
      toX: toColumn.centerX,
      labelX,
      lineY,
      self,
      direction: self
        ? "self"
        : toColumn.centerX > fromColumn.centerX
          ? "right"
          : "left",
    });
  }

  // ---- Event markers ------------------------------------------------------
  const markerWidth = scaled(132, scale);
  const markers: SequenceMarkerPlan[] = model.markers
    .map((marker) => {
      const rowIndex = rowIndexByMarker.get(marker.id);
      if (rowIndex === undefined) return null;
      const row = rows[rowIndex]!;
      return {
        id: marker.id,
        marker,
        x: Math.max(paddingX, canvasWidth - paddingX - markerWidth),
        y: row.y + scaled(3, scale),
        width: markerWidth,
        height: Math.max(scaled(16, scale), row.height - scaled(6, scale)),
      };
    })
    .filter((plan): plan is SequenceMarkerPlan => plan !== null);

  // ---- Rounds -------------------------------------------------------------
  const rounds: SequenceRoundPlan[] = model.rounds.map((round) => {
    const headerRow = rowById.get(`row:round:${round.roundId}`)!;
    const members = model.activations.filter((item) => item.roundId === round.roundId);
    const collapsed = collapsedRounds.has(round.roundId);
    const memberRows = rows.filter(
      (row) =>
        row.roundId === round.roundId &&
        row.kind !== "round",
    );
    const frameBottom = collapsed
      ? headerRow.y + headerRow.height
      : memberRows.length > 0
        ? memberRows[memberRows.length - 1]!.y + memberRows[memberRows.length - 1]!.height
        : headerRow.y + headerRow.height;
    const errorCount = members.filter((member) => isErrorState(member.state)).length;
    const active = round.active || members.some((member) => isActiveState(member.state));
    const status = errorCount > 0
      ? `${errorCount} failed`
      : active
        ? "Running · current operation"
        : round.open
          ? "Open · waiting"
          : `Completed · ${members.length} operation${members.length === 1 ? "" : "s"}`;
    return {
      roundId: round.roundId,
      index: round.index,
      label: `R${String(round.index).padStart(2, "0")}`,
      title: round.label,
      status,
      tone: errorCount > 0 ? "error" : active ? "active" : "ok",
      y: headerRow.y,
      height: headerRow.height,
      frameTop: headerRow.y,
      frameBottom,
      collapsed,
      memberCount: members.length,
      operationIds: members.map((member) => member.operationId),
      active,
      error: errorCount > 0,
    } satisfies SequenceRoundPlan;
  });

  // ---- Fragments ----------------------------------------------------------
  const fragmentKinds = new Set(["par", "alt", "wait", "approval", "resume", "ref"]);
  interface PendingFragment {
    fragment: SequenceFragment;
    fromSequence: number;
    toSequence: number;
    top: number;
    bottom: number;
  }
  const pendingFragments: PendingFragment[] = [];
  for (const fragment of model.fragments) {
    if (!fragmentKinds.has(fragment.kind)) continue;
    if (hiddenRound(fragment.roundId)) continue;
    if (
      fragment.operationIds.length > 0 &&
      !fragment.operationIds.some((operationId) => visibleActivationIds.has(operationId))
    ) {
      continue;
    }
    const sequenceRows = rows.filter((row) => row.sequence !== null);
    const topRow = sequenceRows.find((row) => (row.sequence ?? 0) >= fragment.fromSequence);
    const bottomCandidates = sequenceRows.filter(
      (row) => (row.sequence ?? 0) <= fragment.toSequence,
    );
    const bottomRow = bottomCandidates[bottomCandidates.length - 1];
    if (!topRow || !bottomRow) continue;
    pendingFragments.push({
      fragment,
      fromSequence: topRow.sequence ?? fragment.fromSequence,
      toSequence: bottomRow.sequence ?? fragment.toSequence,
      top: topRow.y,
      bottom: bottomRow.y + bottomRow.height,
    });
  }
  pendingFragments.sort(
    (left, right) =>
      left.fromSequence - right.fromSequence ||
      right.toSequence - left.toSequence ||
      compareIds(left.fragment.id, right.fragment.id),
  );
  const fragments: SequenceFragmentPlan[] = [];
  const activeFrames: PendingFragment[] = [];
  for (const pending of pendingFragments) {
    const depth = activeFrames.filter(
      (frame) =>
        frame.fromSequence <= pending.fromSequence && frame.toSequence >= pending.toSequence,
    ).length;
    activeFrames.push(pending);
    const inset = scaled(6, scale) + depth * scaled(14, scale);
    fragments.push({
      id: pending.fragment.id,
      fragment: pending.fragment,
      x: inset,
      y: pending.top,
      width: Math.max(scaled(140, scale), canvasWidth - inset * 2),
      height: Math.max(scaled(22, scale), pending.bottom - pending.top),
      depth,
    });
  }

  // ---- Untimed activations -------------------------------------------------
  const untimed: SequenceUntimedPlan[] = [];
  for (const activation of visibleActivations) {
    if (activation.timed) continue;
    const rowIndex = rows.findIndex(
      (row) => row.kind === "untimed" && row.activationId === activation.id,
    );
    const column = columnById.get(activation.participantId);
    if (rowIndex < 0 || !column) continue;
    const row = rows[rowIndex]!;
    untimed.push({
      id: `untimed:${activation.id}`,
      activation,
      rowId: row.id,
      x: column.x + scaled(4, scale),
      y: row.y + scaled(2, scale),
      width: column.width - scaled(8, scale),
      height: Math.max(scaled(14, scale), row.height - scaled(4, scale)),
      label: `untimed · ${activation.name} (${activation.operationId})`,
    });
  }

  return {
    scale,
    columns,
    rows,
    bars,
    messages,
    markers,
    rounds,
    fragments,
    untimed,
    metrics: {
      columnWidth,
      headerHeight,
      rowHeight,
      messageRowHeight,
      selfMessageRowHeight,
      roundHeaderHeight,
      untimedRowHeight,
      paddingX,
      paddingY,
      barWidth,
      scale,
    },
    canvasWidth,
    canvasHeight,
    contentTop,
    contentBottom,
    stats: {
      rowCount: rows.length,
      barCount: bars.length,
      messageCount: messages.length,
      roundCount: rounds.length,
      fragmentCount: fragments.length,
      columnCount: columns.length,
    },
  };
}
