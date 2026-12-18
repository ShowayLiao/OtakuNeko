import { describe, expect, it, vi } from "vitest";

import {
  createHttpInspectorApi,
  InspectorApiError,
  InspectorInvalidCursorError,
  InspectorNotFoundError,
  InspectorUnauthenticatedError,
  SnapshotRequiredError,
  type StreamFrame,
} from "./inspector";
import { iso, RUN_ID, SESSION_ID } from "../test/factories";

const BASE = "http://inspector.test";
const INSPECTOR = `/api/v2/agent/sessions/${SESSION_ID}/runs/${RUN_ID}/inspector`;

type FetchCall = [string, RequestInit];

function jsonResponse(
  status: number,
  body?: unknown,
  headers: Record<string, string> = {},
): Response {
  return new Response(body === undefined ? null : JSON.stringify(body), {
    status,
    headers: { "content-type": "application/json", ...headers },
  });
}

function streamResponse(chunks: readonly string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
  return new Response(body, {
    status: 200,
    headers: { "content-type": "text/event-stream" },
  });
}

function mockFetch(
  handler: (url: string, init: RequestInit) => Response | Promise<Response>,
): { calls: FetchCall[]; impl: typeof fetch } {
  const calls: FetchCall[] = [];
  const impl = vi.fn(async (input: unknown, init?: RequestInit) => {
    const url = String(input);
    calls.push([url, init ?? {}]);
    return handler(url, init ?? {});
  });
  return { calls, impl: impl as unknown as typeof fetch };
}

function wireRun(overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    run_id: RUN_ID,
    session_id: SESSION_ID,
    run_kind: "interactive",
    state_version: 2,
    execution_state: "running",
    created_at: iso(0),
    updated_at: iso(2000),
    started_at: iso(0),
    ended_at: null,
    last_durable_sequence: 2,
    safe_error_code: null,
    usage: { model_calls: 1 },
    evidence: [],
    ...overrides,
  };
}

function wireEvent(sequence: number, overrides: Record<string, unknown> = {}): Record<string, unknown> {
  return {
    event_id: `ev_${String(sequence).padStart(3, "0")}`,
    run_id: RUN_ID,
    sequence: String(sequence),
    occurred_at: iso(sequence * 1000),
    event_type: "run.started",
    source_schema_version: "1",
    ids: {},
    data: {},
    ...overrides,
  };
}

describe("createHttpInspectorApi error mapping", () => {
  it("maps 401 to the unauthenticated error", async () => {
    const { impl } = mockFetch(() =>
      jsonResponse(401, { error: { code: "unauthenticated" } }),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    await expect(api.fetchRuns()).rejects.toBeInstanceOf(InspectorUnauthenticatedError);
  });

  it("maps hidden/nonexistent runs to the same 404 error", async () => {
    const { impl } = mockFetch(() => jsonResponse(404, { error: { code: "not_found" } }));
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    await expect(api.fetchSnapshot(SESSION_ID, RUN_ID, null)).rejects.toBeInstanceOf(
      InspectorNotFoundError,
    );
  });

  it("maps 409 to snapshot_required", async () => {
    const { impl } = mockFetch(() => jsonResponse(409, { error: { code: "snapshot_required" } }));
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    await expect(api.fetchEvents(SESSION_ID, RUN_ID, { after: "stale" })).rejects.toBeInstanceOf(
      SnapshotRequiredError,
    );
  });

  it("maps a 400 invalid_cursor to the invalid cursor error", async () => {
    const { impl } = mockFetch(() => jsonResponse(400, { error: { code: "invalid_cursor" } }));
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const failure = api.fetchEvents(SESSION_ID, RUN_ID, { after: "bogus" });
    await expect(failure).rejects.toBeInstanceOf(InspectorInvalidCursorError);
    await failure.catch((error: unknown) => {
      expect((error as InspectorApiError).status).toBe(400);
      expect((error as InspectorApiError).code).toBe("invalid_cursor");
    });
  });

  it("keeps a generic error with its status for other failures", async () => {
    const { impl } = mockFetch(() => jsonResponse(503, { error: { code: "unavailable" } }));
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const failure = api.fetchRuns();
    await expect(failure).rejects.toBeInstanceOf(InspectorApiError);
    await failure.catch((error: unknown) => {
      expect((error as InspectorApiError).status).toBe(503);
      expect((error as InspectorApiError).code).toBe("unavailable");
    });
  });
});

describe("createHttpInspectorApi envelopes", () => {
  it("requests the runs page with limit/cursor and parses the items envelope", async () => {
    const { calls, impl } = mockFetch(() =>
      jsonResponse(200, {
        schema_version: "1",
        items: [wireRun()],
        next_cursor: "cur-2",
      }),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const page = await api.fetchRuns({ limit: 25, cursor: "cur-1" });
    expect(calls[0]?.[0]).toBe(`${BASE}/api/v2/agent/inspector/runs?limit=25&cursor=cur-1`);
    expect(page.schema_version).toBe("1");
    expect(page.runs).toHaveLength(1);
    expect(page.runs[0]?.run_id).toBe(RUN_ID);
    expect(page.next_cursor).toBe("cur-2");
  });

  it("requests a snapshot page and normalizes cursor and earliest sequence", async () => {
    const { calls, impl } = mockFetch(() =>
      jsonResponse(200, {
        schema_version: "1",
        run: wireRun(),
        through_sequence: "4",
        resume_cursor: {
          token: `v1.${RUN_ID}.4`,
          run_id: RUN_ID,
          after_sequence: "4",
          schema_version: "1",
        },
        earliest_sequence: "2",
        events: [wireEvent(2), wireEvent(4)],
        operations: [],
        relations: [],
        health: {
          run_id: RUN_ID,
          through_sequence: "4",
          checked_at: iso(4000),
          phase: "ok",
          coverage: "durable_only",
        },
        next_page_token: "page-2",
      }),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const snapshot = await api.fetchSnapshot(SESSION_ID, RUN_ID, null);
    expect(calls[0]?.[0]).toBe(`${BASE}${INSPECTOR}/snapshot?page_size=200`);
    expect(snapshot.through_sequence).toBe(4);
    expect(snapshot.earliest_sequence).toBe(2);
    expect(snapshot.resume_cursor).toMatchObject({ token: `v1.${RUN_ID}.4`, after_sequence: 4 });
    expect(snapshot.events.map((event) => event.sequence)).toEqual([2, 4]);
    expect(snapshot.next_page_token).toBe("page-2");
  });

  it("keeps the events page envelope with string throughputs and page tokens", async () => {
    const { calls, impl } = mockFetch(() =>
      jsonResponse(200, {
        schema_version: "1",
        events: [wireEvent(2)],
        operation_upserts: [{ operation_id: "op_model_1", kind: "model", role: "main" }],
        relation_upserts: [],
        through_sequence: "2",
        next_cursor: {
          token: `v1.${RUN_ID}.2`,
          run_id: RUN_ID,
          after_sequence: "2",
          schema_version: "1",
        },
        next_page_token: "events-page-2",
      }),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const page = await api.fetchEvents(SESSION_ID, RUN_ID, {
      after: "cur-1",
      through: 2,
      limit: 10,
      pageToken: "events-page-1",
    });
    expect(calls[0]?.[0]).toBe(
      `${BASE}${INSPECTOR}/events?after=cur-1&through=2&limit=10&page_token=events-page-1`,
    );
    expect(page.events[0]?.sequence).toBe(2);
    expect(page.operation_upserts[0]?.role).toMatchObject({ role: "main" });
    expect(page.next_cursor).toMatchObject({ token: `v1.${RUN_ID}.2` });
    expect(page.next_page_token).toBe("events-page-2");
  });

  it("fetches health and normalizes the retained-range vocabulary", async () => {
    const { calls, impl } = mockFetch(() =>
      jsonResponse(200, {
        schema_version: "1",
        health: {
          run_id: RUN_ID,
          through_sequence: "6",
          checked_at: iso(6000),
          phase: "degraded",
          coverage: "durable_only",
          checked_range: { earliest_sequence: "2", through_sequence: "6" },
          issues: [
            {
              code: "retained_history_partial",
              severity: "info",
              evidence: [
                { source: "journal_event", run_id: RUN_ID, event_id: "ev_002", sequence: "2" },
              ],
              range: { earliest_sequence: "2", through_sequence: "6" },
            },
          ],
        },
      }),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const report = await api.fetchHealth(SESSION_ID, RUN_ID);
    expect(calls[0]?.[0]).toBe(`${BASE}${INSPECTOR}/health`);
    expect(report.health.phase).toBe("degraded");
    expect(report.health.coverage).toBe("durable_only");
    expect(report.health.checked_range).toEqual({ from_sequence: 2, through_sequence: 6 });
    expect(report.health.issues[0]?.code).toBe("retained_history_partial");
    expect(report.health.issues[0]?.range).toEqual({ from_sequence: 2, through_sequence: 6 });
    expect(report.health.issues[0]?.evidence[0]).toMatchObject({
      source: "journal_event",
      sequence: 2,
    });
  });

  it("fetches the safe export projection without adding a write request", async () => {
    const { calls, impl } = mockFetch(() =>
      jsonResponse(200, {
        schema_version: "1",
        generated_at: iso(7000),
        run: wireRun({ execution_state: "completed", last_durable_sequence: 6 }),
        through_sequence: "6",
        earliest_sequence: "2",
        truncated_events: true,
        health: {
          run_id: RUN_ID,
          through_sequence: "6",
          checked_at: iso(6000),
          phase: "degraded",
          coverage: "durable_only",
          checked_range: { earliest_sequence: "2", through_sequence: "6" },
          issues: [],
        },
        events: [wireEvent(2)],
        operations: [],
        relations: [],
      }),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const exported = await api.exportTrace(SESSION_ID, RUN_ID);
    expect(calls[0]?.[0]).toBe(`${BASE}${INSPECTOR}/export`);
    expect(calls[0]?.[1].method).toBe("GET");
    expect(exported.truncated_events).toBe(true);
    expect(exported.through_sequence).toBe(6);
    expect(exported.earliest_sequence).toBe(2);
    expect(exported.events).toHaveLength(1);
  });
});

describe("createHttpInspectorApi stream", () => {
  it("subscribes to the stream route, resumes from the cursor and preserves frame order", async () => {
    const { calls, impl } = mockFetch(() =>
      streamResponse([
        `id: cur-2\nevent: trace.event\ndata: ${JSON.stringify({
          schema_version: "1",
          event: wireEvent(2),
          operation_upserts: [],
          relation_upserts: [],
          through_sequence: "2",
        })}\n\n`,
        `event: trace.watermark\ndata: ${JSON.stringify({
          schema_version: "1",
          run: wireRun(),
          through_sequence: "2",
          checked_at: iso(2000),
        })}\n\n`,
        `event: stream.end\ndata: ${JSON.stringify({ through_sequence: "2" })}\n\n`,
      ]),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const frames: StreamFrame[] = [];
    await new Promise<void>((resolve) => {
      api.subscribeEvents(
        SESSION_ID,
        RUN_ID,
        { after: "cur-1" },
        {
          onFrame(frame) {
            frames.push(frame);
            if (frame.type === "stream_end") resolve();
          },
        },
      );
    });

    expect(calls[0]?.[0]).toBe(`${BASE}${INSPECTOR}/stream?after=cur-1`);
    const headers = calls[0]?.[1].headers as Record<string, string>;
    expect(headers.Accept).toBe("text/event-stream");
    expect(headers["Last-Event-ID"]).toBe("cur-1");
    expect(frames.map((frame) => frame.type)).toEqual(["event", "watermark", "stream_end"]);

    const eventFrame = frames[0];
    if (eventFrame?.type !== "event") throw new Error("expected an event frame");
    expect(eventFrame.event.sequence).toBe(2);
    expect(eventFrame.cursor).toBe("cur-2");

    const watermark = frames[1];
    if (watermark?.type !== "watermark") throw new Error("expected a watermark frame");
    expect(watermark.through_sequence).toBe(2);
    expect(watermark.run?.run_id).toBe(RUN_ID);
    expect(watermark.terminal).toBe(false);
  });

  it("emits a terminal frame when the server closes the stream without stream.end", async () => {
    const { impl } = mockFetch(() =>
      streamResponse([
        `event: trace.watermark\ndata: ${JSON.stringify({
          schema_version: "1",
          run: wireRun(),
          through_sequence: "2",
          checked_at: iso(2000),
        })}\n\n`,
      ]),
    );
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const frames: StreamFrame[] = [];
    await new Promise<void>((resolve) => {
      api.subscribeEvents(
        SESSION_ID,
        RUN_ID,
        {},
        {
          onFrame(frame) {
            frames.push(frame);
            if (frame.type === "stream_end") resolve();
          },
        },
      );
    });
    // A clean EOF without the control frame must not leave the store waiting
    // forever for a frame that will never arrive.
    expect(frames.map((frame) => frame.type)).toEqual(["watermark", "stream_end"]);
  });

  it("asks for a fresh snapshot when the stream answers 409", async () => {
    const { impl } = mockFetch(() => jsonResponse(409, { error: { code: "snapshot_required" } }));
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const frames: StreamFrame[] = [];
    await new Promise<void>((resolve) => {
      api.subscribeEvents(SESSION_ID, RUN_ID, {}, {
        onFrame(frame) {
          frames.push(frame);
          resolve();
        },
      });
    });
    expect(frames).toEqual([{ type: "snapshot_required", reason: "http_409" }]);
  });

  it("does not retry an unobservable stream as a transport error", async () => {
    const { impl } = mockFetch(() => jsonResponse(404, { error: { code: "not_found" } }));
    const api = createHttpInspectorApi({ baseUrl: BASE, fetchImpl: impl });
    const frames: StreamFrame[] = [];
    await new Promise<void>((resolve) => {
      api.subscribeEvents(SESSION_ID, RUN_ID, {}, {
        onFrame(frame) {
          frames.push(frame);
          resolve();
        },
      });
    });
    expect(frames).toHaveLength(1);
    expect(frames[0]).toMatchObject({ type: "error", retryable: false });
  });
});
