/** UI-only types shared across views (never sent to the wire). */

export type InspectorView = "events" | "graph" | "sequence" | "trace";

export const INSPECTOR_VIEWS: readonly InspectorView[] = ["events", "graph", "sequence", "trace"];

/**
 * The workspace opens on the graph unless the URL explicitly names a view.
 * Explicit deep links and saved views always win over this default.
 */
export const DEFAULT_INSPECTOR_VIEW: InspectorView = "graph";

/**
 * Stable selection targets. Every target is addressable from all four views:
 * - operation: a projected operation (model call, tool invocation, wait, ...)
 * - relation: a durable trace relation
 * - interaction: a model request/response interaction (relation-backed or derived
 *   from a model operation's own start/end evidence)
 * - event: a durable journal event
 * - payload: a captured payload slot (details only, never a body in the URL)
 * - run: the run itself
 */
export type SelectionKind =
  | "run"
  | "operation"
  | "relation"
  | "interaction"
  | "event"
  | "payload";

export interface Selection {
  kind: SelectionKind;
  id: string;
  /**
   * Run scope for targets in multi-run (global) projections. Single-run views
   * can leave it unset; the store resolves it to the active run.
   */
  runId?: string | null;
}

export function selectionKey(selection: Selection | null): string {
  if (!selection) return "";
  const scope = selection.runId ? `${selection.runId}::` : "";
  return `${scope}${selection.kind}:${selection.id}`;
}

export function sameSelection(left: Selection | null, right: Selection | null): boolean {
  if (left === null || right === null) return left === right;
  return selectionKey(left) === selectionKey(right);
}

export function isInspectorView(value: unknown): value is InspectorView {
  return typeof value === "string" && (INSPECTOR_VIEWS as readonly string[]).includes(value);
}

/** Graph density modes (V2-5). */
export type GraphDensity = "compact" | "standard" | "detailed";

export const GRAPH_DENSITIES: readonly GraphDensity[] = ["compact", "standard", "detailed"];

/** Workbench panes (V2-4). */
export type WorkbenchPane = "left" | "right";

export interface PaneLayout {
  leftWidth: number;
  rightWidth: number;
  leftCollapsed: boolean;
  rightCollapsed: boolean;
}

/** Default pane sizes from the V2 workbench spec. */
export const DEFAULT_PANE_LAYOUT: PaneLayout = {
  leftWidth: 240,
  rightWidth: 360,
  leftCollapsed: false,
  rightCollapsed: false,
};
