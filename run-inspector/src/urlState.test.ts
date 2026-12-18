import { describe, expect, it } from "vitest";

import { DEFAULT_INSPECTOR_VIEW } from "./types";
import {
  buildInspectorHref,
  formatInspectorLocation,
  parseInspectorLocation,
  writeInspectorLocation,
} from "./urlState";

describe("parseInspectorLocation", () => {
  it("reads locator parameters and the view", () => {
    const location = parseInspectorLocation(
      "?session_id=sess_1&run_id=run_1&view=graph&operation=op_model_1",
    );
    expect(location.sessionId).toBe("sess_1");
    expect(location.runId).toBe("run_1");
    expect(location.view).toBe("graph");
    expect(location.viewExplicit).toBe(true);
    expect(location.selection).toEqual({ kind: "operation", id: "op_model_1" });
  });

  it("defaults to the graph workspace without an explicit view", () => {
    const location = parseInspectorLocation("?session_id=sess_1&run_id=run_1");
    expect(location.view).toBe(DEFAULT_INSPECTOR_VIEW);
    expect(location.viewExplicit).toBe(false);
  });

  it("falls back to the default view for unknown views", () => {
    const location = parseInspectorLocation("?view=admin");
    expect(location.view).toBe(DEFAULT_INSPECTOR_VIEW);
    expect(location.viewExplicit).toBe(false);
  });

  it("keeps an explicit non-default view from a deep link", () => {
    expect(parseInspectorLocation("?view=events").view).toBe("events");
    expect(parseInspectorLocation("?view=events").viewExplicit).toBe(true);
  });

  it("drops credential-looking parameters (they never grant authority)", () => {
    const location = parseInspectorLocation(
      "?session_id=sess_1&token=secret&access_token=secret&authorization=secret",
    );
    expect(location.sessionId).toBe("sess_1");
    expect(Object.keys(location).sort()).toEqual([
      "runId",
      "selection",
      "sessionId",
      "view",
      "viewExplicit",
    ]);
  });

  it("rejects ids that are empty, too long, or contain control characters", () => {
    expect(parseInspectorLocation("?run_id=").runId).toBeNull();
    expect(parseInspectorLocation(`?run_id=${"r".repeat(201)}`).runId).toBeNull();
    expect(parseInspectorLocation("?run_id=bad%20id").runId).toBeNull();
    expect(parseInspectorLocation("?run_id=bad%09id").runId).toBeNull();
  });

  it("ignores the run pseudo-selection kind", () => {
    const location = parseInspectorLocation("?run_id=run_1&event=ev_2");
    expect(location.selection).toEqual({ kind: "event", id: "ev_2" });
  });
});

describe("formatInspectorLocation", () => {
  it("serializes only allowlisted parameters", () => {
    const search = formatInspectorLocation({
      sessionId: "sess_1",
      runId: "run_1",
      view: "trace",
      selection: { kind: "event", id: "ev_2" },
    });
    const params = new URLSearchParams(search.slice(1));
    expect(params.get("session_id")).toBe("sess_1");
    expect(params.get("run_id")).toBe("run_1");
    expect(params.get("view")).toBe("trace");
    expect(params.get("event")).toBe("ev_2");
    expect([...params.keys()].sort()).toEqual(["event", "run_id", "session_id", "view"]);
  });

  it("round-trips through parse", () => {
    const original = {
      sessionId: "sess_1",
      runId: "run_2",
      view: "sequence" as const,
      selection: { kind: "operation" as const, id: "op_1" },
    };
    expect(parseInspectorLocation(formatInspectorLocation(original))).toEqual({
      ...original,
      viewExplicit: true,
    });
  });

  it("omits the default view and a run selection", () => {
    const search = formatInspectorLocation({
      sessionId: null,
      runId: null,
      view: DEFAULT_INSPECTOR_VIEW,
      selection: { kind: "run", id: "run_1" },
    });
    expect(search).toBe("");
  });

  it("builds hrefs and rewrites the address bar without extra parameters", () => {
    expect(
      buildInspectorHref(window.location.href, {
        sessionId: "s",
        runId: "r",
        view: DEFAULT_INSPECTOR_VIEW,
        selection: null,
      }),
    ).toMatch(/\?session_id=s&run_id=r$/);
    writeInspectorLocation({
      sessionId: "s",
      runId: "r",
      view: "graph",
      selection: null,
    });
    expect(window.location.search).toBe("?session_id=s&run_id=r");
  });
});
