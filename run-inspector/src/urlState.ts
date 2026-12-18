import {
  DEFAULT_INSPECTOR_VIEW,
  isInspectorView,
  type InspectorView,
  type Selection,
  type SelectionKind,
} from "./types";

/**
 * URL location parsing. The URL only *locates* a session/run for the inspector;
 * it never carries credentials, tokens, payload bodies or authority. The server
 * re-checks identity, ownership and capture permission on every request, and the
 * client never treats these parameters as an authorization decision.
 */
export interface InspectorLocation {
  sessionId: string | null;
  runId: string | null;
  view: InspectorView;
  /**
   * True when the URL named the view explicitly. An explicit deep link wins
   * over the workspace default (V2-4); optional so older callers stay valid.
   */
  viewExplicit?: boolean;
  selection: Selection | null;
}

const MAX_ID_LENGTH = 200;
const SELECTION_PARAM_BY_KIND: Record<Exclude<SelectionKind, "run">, string> = {
  operation: "operation",
  relation: "relation",
  interaction: "interaction",
  event: "event",
  payload: "payload",
};

function cleanId(value: string | null): string | null {
  if (!value) return null;
  const trimmed = value.trim();
  if (trimmed.length === 0 || trimmed.length > MAX_ID_LENGTH) return null;
  // Opaque IDs: allow printable ASCII except whitespace/control characters.
  if (!/^[!-~]+$/.test(trimmed)) return null;
  return trimmed;
}

function readSelection(params: URLSearchParams): Selection | null {
  for (const [kind, param] of Object.entries(SELECTION_PARAM_BY_KIND)) {
    const id = cleanId(params.get(param));
    if (id) return { kind: kind as Exclude<SelectionKind, "run">, id };
  }
  return null;
}

export function parseInspectorLocation(search: string): InspectorLocation {
  const params = new URLSearchParams(search.startsWith("?") ? search.slice(1) : search);
  const viewParam = params.get("view");
  const viewExplicit = isInspectorView(viewParam);
  return {
    sessionId: cleanId(params.get("session_id")),
    runId: cleanId(params.get("run_id")),
    view: viewExplicit ? (viewParam as InspectorView) : DEFAULT_INSPECTOR_VIEW,
    viewExplicit,
    selection: readSelection(params),
  };
}

/**
 * Builds the query string with an explicit allowlist of locator parameters.
 * Unknown parameters (for example a pasted `token`/`access_token`) are dropped,
 * especially when the client rewrites the address bar via history.
 */
export function formatInspectorLocation(location: InspectorLocation): string {
  const params = new URLSearchParams();
  if (location.sessionId) params.set("session_id", location.sessionId);
  if (location.runId) params.set("run_id", location.runId);
  if (location.view !== DEFAULT_INSPECTOR_VIEW) params.set("view", location.view);
  if (location.selection && location.selection.kind !== "run") {
    const param = SELECTION_PARAM_BY_KIND[location.selection.kind];
    if (param) params.set(param, location.selection.id);
  }
  const query = params.toString();
  return query ? `?${query}` : "";
}

export function buildInspectorHref(href: string, location: InspectorLocation): string {
  const url = new URL(href);
  url.search = formatInspectorLocation(location);
  return url.toString();
}

/** history.replaceState with the allowlisted locator query. */
export function writeInspectorLocation(location: InspectorLocation, href?: string): void {
  if (typeof window === "undefined") return;
  const current = href ?? window.location.href;
  window.history.replaceState(null, "", buildInspectorHref(current, location));
}
