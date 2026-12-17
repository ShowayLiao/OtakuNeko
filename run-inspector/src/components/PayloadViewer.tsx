import { useEffect, useMemo, useRef, useState } from "react";
import type { PayloadDescriptor } from "../api/contract";
import {
  InspectorApiError,
  isAbortError,
  type InspectorApi,
  type SafePayloadBody,
} from "../api/inspector";
import { copyText } from "../lib/clipboard";
import {
  PAYLOAD_STATE_LABELS,
  describePayloadState,
  isPayloadReadable,
  payloadState,
  type PayloadBlockReason,
  type PayloadState,
} from "../lib/payloads";
import "./detailV2.css";

export interface PayloadViewerProps {
  api: InspectorApi;
  sessionId: string;
  runId: string;
  slotId: string;
  /** Projected descriptor from the visible prefix, if the caller already has one. */
  descriptor?: PayloadDescriptor | null;
  /** Fetch the body on mount (tab entry) or only after an explicit click. */
  autoLoad?: boolean;
  /** Visible durable prefix; part of the fetch/reset identity. */
  visibleThrough?: number;
  /** Human label for the payload slot (e.g. "Model input"). */
  label?: string;
}

type LoadPhase = "idle" | "loading" | "loaded" | "error";

/**
 * Terminal capture-lifecycle failure reported by the payload endpoint (e.g. 410
 * Gone). It is a payload state, not a transport error: it must never render as
 * "Request failed" and must never invite a retry loop.
 */
interface CaptureFailure {
  availability: "not_recorded" | "unavailable";
  reason: PayloadBlockReason | null;
  /** Server-provided safe code, e.g. "capture_expired". */
  code: string | null;
}

interface ViewerState {
  descriptor: PayloadDescriptor | null;
  phase: LoadPhase;
  body: SafePayloadBody | null;
  hasBody: boolean | undefined;
  error: string | null;
  captureFailure: CaptureFailure | null;
}

interface ParsedBody {
  text: string;
  json: unknown;
  isJson: boolean;
}

interface JsonMatch {
  path: string;
  preview: string;
}

function initialViewerState(descriptor: PayloadDescriptor | null): ViewerState {
  return {
    descriptor,
    phase: "idle",
    body: null,
    hasBody: undefined,
    error: null,
    captureFailure: null,
  };
}

function errorCodeOf(error: unknown): string | null {
  if (typeof error !== "object" || error === null) return null;
  const code = (error as { code?: unknown }).code;
  return typeof code === "string" && code.trim().length > 0 ? code : null;
}

function errorStatusOf(error: unknown): number {
  if (error instanceof InspectorApiError) return error.status;
  if (typeof error !== "object" || error === null) return 0;
  const status = (error as { status?: unknown }).status;
  return typeof status === "number" ? status : 0;
}

function qualityOfDescriptor(descriptor: PayloadDescriptor | null): { redacted: boolean; truncated: boolean } {
  const quality = descriptor?.quality;
  if (quality && typeof quality === "object") {
    return { redacted: Boolean(quality.redacted), truncated: Boolean(quality.truncated) };
  }
  return { redacted: false, truncated: false };
}

/**
 * Maps capture lifecycle errors (410 Gone and friends) onto explicit payload
 * availability states. Only messages that actually describe a capture/slot
 * failure qualify; anything else stays a genuine request error.
 */
function captureFailureFromError(error: unknown): CaptureFailure | null {
  const message = error instanceof Error ? error.message : typeof error === "string" ? error : "";
  const code = errorCodeOf(error);
  const status = errorStatusOf(error);
  const haystack = `${code ?? ""} ${message}`.toLowerCase();
  const looksLikeCaptureFailure =
    status === 410 ||
    status === 403 ||
    /capture[_ ](expired|revoked|unavailable|not[ _-]?found|failed|forbidden)/.test(haystack) ||
    (status === 404 && /(capture|payload|slot)/.test(haystack));
  if (!looksLikeCaptureFailure) return null;

  if (/expired/.test(haystack)) {
    return { availability: "unavailable", reason: "expired", code };
  }
  if (/revoked/.test(haystack)) {
    return { availability: "unavailable", reason: "revoked", code };
  }
  if (/not[ _-]?found/.test(haystack)) {
    return { availability: "not_recorded", reason: null, code };
  }
  if (/forbidden|unauthori[sz]ed|restricted/.test(haystack)) {
    return { availability: "unavailable", reason: "restricted", code };
  }
  if (/failed/.test(haystack)) {
    return { availability: "unavailable", reason: "failed", code };
  }
  if (/capture[_ ]unavailable|unavailable/.test(haystack)) {
    return { availability: "unavailable", reason: "unknown", code };
  }
  if (status === 410) {
    return { availability: "unavailable", reason: "expired", code };
  }
  if (status === 403) {
    return { availability: "unavailable", reason: "restricted", code };
  }
  if (status === 404) {
    return { availability: "not_recorded", reason: null, code };
  }
  return { availability: "unavailable", reason: "unknown", code };
}

function describeRequestError(error: unknown): string {
  if (error instanceof Error && error.message.trim().length > 0) {
    return error.message;
  }
  return "Payload request failed";
}

function previewValue(value: unknown): string {
  if (value === null) return "null";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value) ?? String(value);
  } catch {
    return String(value);
  }
}

function trimPreview(text: string, max = 180): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

function parseBody(body: SafePayloadBody | null): ParsedBody | null {
  if (!body) return null;
  const content = body.content;
  if (typeof content === "string") {
    try {
      return { text: content, json: JSON.parse(content) as unknown, isJson: true };
    } catch {
      return { text: content, json: null, isJson: false };
    }
  }
  if (typeof content === "undefined") {
    return { text: "", json: null, isJson: false };
  }
  try {
    return { text: JSON.stringify(content, null, 2), json: content, isJson: true };
  } catch {
    return { text: String(content), json: null, isJson: false };
  }
}

function valueClass(value: unknown): string {
  if (value === null) return "v2-json-null";
  if (typeof value === "string") return "v2-json-string";
  if (typeof value === "number") return "v2-json-number";
  if (typeof value === "boolean") return "v2-json-boolean";
  return "v2-json-value";
}

function formatPrimitive(value: unknown): string {
  if (value === null) return "null";
  if (typeof value === "string") return JSON.stringify(value);
  return String(value);
}

interface JsonNodeProps {
  name: string | null;
  value: unknown;
  depth: number;
}

function JsonNode({ name, value, depth }: JsonNodeProps) {
  const isContainer = typeof value === "object" && value !== null;
  const [open, setOpen] = useState(depth < 2);

  if (!isContainer) {
    return (
      <li className="v2-json-leaf">
        {name !== null ? (
          <span>
            <span className="v2-json-key">{name}</span>
            <span className="v2-json-key">: </span>
          </span>
        ) : null}
        <span className={valueClass(value)}>{formatPrimitive(value)}</span>
      </li>
    );
  }

  const entries: ReadonlyArray<readonly [string, unknown]> = Array.isArray(value)
    ? value.map((item, index) => [String(index), item] as const)
    : Object.entries(value as Record<string, unknown>);

  const summary = Array.isArray(value) ? `[${entries.length}]` : `{${entries.length}}`;

  return (
    <li className="v2-json-branch">
      <button
        type="button"
        className="v2-json-toggle"
        aria-expanded={open}
        onClick={() => setOpen((current) => !current)}
      >
        {open ? "▾" : "▸"} {name !== null ? `${name}: ` : ""}
        {summary}
      </button>
      {open ? (
        <ul className="v2-json-children">
          {entries.map(([key, child]) => (
            <JsonNode key={key} name={key} value={child} depth={depth + 1} />
          ))}
        </ul>
      ) : null}
    </li>
  );
}

function collectMatches(root: unknown, query: string): JsonMatch[] {
  const needle = query.trim().toLowerCase();
  if (needle.length === 0) return [];
  const matches: JsonMatch[] = [];

  const walk = (node: unknown, at: string): void => {
    if (Array.isArray(node)) {
      node.forEach((child, index) => walk(child, `${at}[${index}]`));
      return;
    }
    if (node !== null && typeof node === "object") {
      for (const [key, child] of Object.entries(node as Record<string, unknown>)) {
        const childPath = `${at}.${key}`;
        if (key.toLowerCase().includes(needle)) {
          matches.push({ path: childPath, preview: trimPreview(previewValue(child)) });
        }
        walk(child, childPath);
      }
      return;
    }
    const preview = previewValue(node);
    if (preview.toLowerCase().includes(needle)) {
      matches.push({ path: at, preview: trimPreview(preview) });
    }
  };

  walk(root, "$");
  return matches.slice(0, 200);
}

const MARKDOWN_HEADING = /^#{1,4}\s+/;
const MARKDOWN_BULLET = /^\s*[-*]\s+/;

function SafeMarkdown({ text }: { text: string }) {
  const lines = text.split(/\r?\n/).slice(0, 400);
  return (
    <div className="v2-markdown" data-testid="payload-markdown">
      {lines.map((line, index) => {
        const key = `${index}-${line.slice(0, 16)}`;
        if (MARKDOWN_HEADING.test(line)) {
          return <h4 key={key}>{line.replace(MARKDOWN_HEADING, "")}</h4>;
        }
        if (MARKDOWN_BULLET.test(line)) {
          return (
            <p key={key} className="v2-md-item">
              • {line.replace(MARKDOWN_BULLET, "")}
            </p>
          );
        }
        if (line.trim().length === 0) {
          return <div key={key} className="v2-md-gap" />;
        }
        return <p key={key}>{line}</p>;
      })}
    </div>
  );
}

export function PayloadViewer({
  api,
  sessionId,
  runId,
  slotId,
  descriptor = null,
  autoLoad = true,
  visibleThrough = 0,
  label = "Payload",
}: PayloadViewerProps) {
  const [view, setView] = useState<ViewerState>(() => initialViewerState(descriptor));
  const [feedback, setFeedback] = useState<string | null>(null);
  const [search, setSearch] = useState("");
  const [rawMode, setRawMode] = useState(false);
  const [markdownMode, setMarkdownMode] = useState(false);
  const [expanded, setExpanded] = useState(false);
  const controllerRef = useRef<AbortController | null>(null);
  const epochRef = useRef(0);

  function requestBody(): void {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    const epoch = epochRef.current + 1;
    epochRef.current = epoch;
    setView((previous) => ({
      ...previous,
      phase: "loading",
      error: null,
      captureFailure: null,
    }));
    void api
      .fetchPayload(sessionId, runId, slotId, { signal: controller.signal })
      .then((response) => {
        if (controller.signal.aborted || epochRef.current !== epoch) return;
        setView({
          descriptor: response.descriptor,
          phase: "loaded",
          body: response.body,
          hasBody: response.body !== null,
          error: null,
          captureFailure: null,
        });
      })
      .catch((error: unknown) => {
        if (controller.signal.aborted || isAbortError(error) || epochRef.current !== epoch) return;
        const captureFailure = captureFailureFromError(error);
        if (captureFailure) {
          setView((previous) => ({
            ...previous,
            phase: "loaded",
            body: null,
            hasBody: captureFailure.availability === "not_recorded" ? false : undefined,
            error: null,
            captureFailure,
          }));
          return;
        }
        setView((previous) => ({
          ...previous,
          phase: "error",
          body: null,
          hasBody: undefined,
          error: describeRequestError(error),
          captureFailure: null,
        }));
      });
  }

  useEffect(() => {
    controllerRef.current?.abort();
    controllerRef.current = null;
    epochRef.current += 1;
    setView(initialViewerState(descriptor));
    setFeedback(null);
    setSearch("");
    setRawMode(false);
    setMarkdownMode(false);
    setExpanded(false);
    if (autoLoad && (descriptor === null || isPayloadReadable(descriptor))) {
      requestBody();
    }
    return () => {
      controllerRef.current?.abort();
      controllerRef.current = null;
    };
    // `descriptor` is intentionally excluded: the authoritative fetch response replaces the
    // projected metadata, and including it would refetch whenever the parent re-projects it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [api, sessionId, runId, slotId, visibleThrough, autoLoad]);

  const parsed = useMemo(() => parseBody(view.body), [view.body]);
  const matches = useMemo(() => {
    if (!parsed || !parsed.isJson || search.trim().length === 0) return [];
    return collectMatches(parsed.json, search);
  }, [parsed, search]);

  const descriptorNow = view.descriptor;
  const captureFailure = view.captureFailure;
  const state: PayloadState = captureFailure
    ? {
        availability: captureFailure.availability,
        reason: captureFailure.reason,
        quality: qualityOfDescriptor(descriptorNow),
      }
    : payloadState(descriptorNow, view.hasBody);
  const availability = state.availability;
  const redacted = state.quality.redacted;
  const truncated = state.quality.truncated;
  const stateLabel =
    view.phase === "loading"
      ? PAYLOAD_STATE_LABELS.loading
      : view.phase === "error"
        ? "Request failed"
        : PAYLOAD_STATE_LABELS[availability];

  const handleCopy = (): void => {
    const text = parsed?.text ?? "";
    void copyText(text).then((ok) => {
      setFeedback(ok ? "Copied payload body" : "Copy failed");
    });
  };

  const showBody = view.phase === "loaded" && view.body !== null && parsed !== null;

  return (
    <section
      className={`v2-payload${expanded ? " is-fullscreen" : ""}`}
      data-testid="payload-panel"
      aria-label={`${label} payload`}
    >
      <div className="v2-payload-head">
        <div className="v2-payload-title">
          <span className="v2-badge v2-badge-accent">{label}</span>
          <span className="v2-mono">{slotId}</span>
          <span
            className={`v2-badge${availability === "unavailable" || view.phase === "error" ? " v2-badge-error" : ""}`}
            data-testid="payload-state"
            data-state={availability}
          >
            {stateLabel}
          </span>
          {redacted ? (
            <span className="v2-badge v2-badge-derived" data-testid="payload-badge-redacted">
              Redacted
            </span>
          ) : null}
          {truncated ? (
            <span className="v2-badge v2-badge-derived" data-testid="payload-badge-truncated">
              Truncated
            </span>
          ) : null}
        </div>
        <div className="v2-link-row">
          <button
            type="button"
            className="link-button small"
            onClick={() => {
              if (
                captureFailure === null &&
                (descriptorNow === null || isPayloadReadable(descriptorNow))
              ) {
                requestBody();
              }
            }}
            disabled={
              captureFailure !== null ||
              (descriptorNow !== null && !isPayloadReadable(descriptorNow))
            }
          >
            {view.phase === "loaded" ? "Reload" : "Load payload"}
          </button>
          <button type="button" className="link-button small" onClick={() => setExpanded((current) => !current)}>
            {expanded ? "Exit fullscreen" : "Fullscreen"}
          </button>
        </div>
      </div>

      {descriptorNow !== null ? (
        <div className="v2-payload-meta">
          <span>kind: {descriptorNow.kind}</span>
          <span>boundary: {descriptorNow.boundary}</span>
          <span>captured: {descriptorNow.captured_at}</span>
          {descriptorNow.expires_at ? <span>expires: {descriptorNow.expires_at}</span> : null}
          {typeof descriptorNow.byte_count === "number" ? (
            <span data-testid="payload-byte-count">{descriptorNow.byte_count} bytes</span>
          ) : null}
        </div>
      ) : null}

      {descriptorNow?.safe_code ? (
        <p className="v2-subtle" data-testid="payload-safe-code">
          safe_code: <span className="v2-mono">{descriptorNow.safe_code}</span>
        </p>
      ) : null}

      {truncated ? (
        <p className="v2-subtle" data-testid="payload-truncated-note">
          Body was shortened to the capture size limit: long strings keep a bounded prefix and long
          lists keep their beginning and end; the top-level{" "}
          <span className="v2-mono">_capture_truncated</span> marker confirms the trim.
        </p>
      ) : null}

      {view.phase === "loading" ? (
        <p className="v2-subtle" data-testid="payload-loading">
          Loading payload body…
        </p>
      ) : null}

      {view.phase === "error" ? (
        <div className="v2-empty" data-testid="payload-error">
          Payload request failed — {view.error ?? "unknown error"}.
          <button type="button" className="link-button small" onClick={requestBody}>
            Retry
          </button>
        </div>
      ) : null}

      {captureFailure !== null ? (
        <div
          className="v2-empty"
          data-testid={captureFailure.availability === "not_recorded" ? "payload-empty" : "payload-unavailable"}
          data-state={captureFailure.availability}
          data-reason={captureFailure.reason ?? "none"}
        >
          {describePayloadState(state)}
          {captureFailure.code ? (
            <>
              {" "}
              · safe_code: <span className="v2-mono">{captureFailure.code}</span>
            </>
          ) : null}
        </div>
      ) : null}

      {captureFailure === null &&
      descriptorNow === null &&
      view.phase !== "loading" &&
      view.phase !== "error" ? (
        <div className="v2-empty" data-testid="payload-empty">
          Payload descriptor is not available in the visible prefix.
        </div>
      ) : null}

      {captureFailure === null &&
      descriptorNow !== null &&
      (availability === "empty" || availability === "not_recorded") ? (
        <div className="v2-empty" data-testid="payload-empty">
          {describePayloadState(state)}
        </div>
      ) : null}

      {captureFailure === null && descriptorNow !== null && availability === "unavailable" ? (
        <div className="v2-empty" data-testid="payload-unavailable">
          {describePayloadState(state)}
        </div>
      ) : null}

      {captureFailure === null &&
      descriptorNow !== null &&
      availability === "available" &&
      !showBody &&
      view.phase !== "loading" ? (
        <div className="v2-empty" data-testid="payload-empty">
          Payload body is not loaded yet.
        </div>
      ) : null}

      {showBody && parsed ? (
        <>
          <div className="v2-payload-toolbar">
            {parsed.isJson ? (
              <button type="button" className="link-button small" onClick={() => setRawMode((current) => !current)}>
                {rawMode ? "Pretty JSON" : "Raw text"}
              </button>
            ) : null}
            {parsed.text.trim().length > 0 ? (
              <button
                type="button"
                className="link-button small"
                aria-pressed={markdownMode}
                onClick={() => setMarkdownMode((current) => !current)}
              >
                Safe Markdown
              </button>
            ) : null}
            {search.trim().length > 0 || parsed.isJson ? (
              <input
                type="search"
                aria-label="Search payload body"
                placeholder="Search body…"
                value={search}
                onChange={(event) => setSearch(event.target.value)}
              />
            ) : null}
            <button type="button" className="link-button small" onClick={handleCopy}>
              Copy
            </button>
            {feedback ? (
              <span className="v2-subtle" data-testid="payload-feedback">
                {feedback}
              </span>
            ) : null}
          </div>

          {search.trim().length > 0 && parsed.isJson ? (
            matches.length > 0 ? (
              <ul className="v2-json-matches" data-testid="payload-matches">
                {matches.map((match) => (
                  <li key={match.path}>
                    <span className="v2-json-key">{match.path}</span> = {match.preview}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="v2-subtle" data-testid="payload-no-matches">
                No matches in payload body.
              </p>
            )
          ) : null}

          {markdownMode ? (
            <SafeMarkdown text={parsed.text} />
          ) : rawMode || !parsed.isJson ? (
            <pre className="v2-payload-body" data-testid="payload-raw-body">
              {parsed.text}
            </pre>
          ) : (
            <div className="v2-payload-body" data-testid="payload-pretty">
              <ul className="v2-json-tree" data-testid="payload-json-tree">
                <JsonNode name={null} value={parsed.json} depth={0} />
              </ul>
            </div>
          )}
        </>
      ) : null}
    </section>
  );
}
