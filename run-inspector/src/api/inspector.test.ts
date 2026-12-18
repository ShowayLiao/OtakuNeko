import { describe, expect, it, vi } from "vitest";

import {
  createHttpInspectorApi,
  createSseParser,
  InspectorApiError,
  InspectorNotFoundError,
  mapSseTextFrame,
  normalizeEvent,
  normalizeSnapshot,
  SnapshotRequiredError,
} from "./inspector";

describe("createSseParser", () => {
  it("reassembles frames split across arbitrary chunks", () => {
    const parser = createSseParser();
    const frames = [
      ...parser.push('event: trace.event\nid: v1.run.1\ndata: {"a":'),
      ...parser.push('1}\n'),
      ...parser.push("\n"),
    ];
    expect(frames).toHaveLength(1);
    expect(frames[0]).toEqual({
      event: "trace.event",
      id: "v1.run.1",
      data: '{"a":1}',
    });
  });

  it("handles CRLF, multi-line data and comments", () => {
    const parser = createSseParser();
    const frames = parser.push(
      ": heartbeat\r\nevent: trace.watermark\r\ndata: line-1\r\ndata: line-2\r\n\r\n",
    );
    expect(frames).toHaveLength(1);
    expect(frames[0].event).toBe("trace.watermark");
    expect(frames[0].data).toBe("line-1\nline-2");
  });

  it("does not dispatch an unterminated trailing block", () => {
    const parser = createSseParser();
    expect(parser.push('event: trace.event\ndata: {"a":1}')).toEqual([]);
    expect(parser.flush()).toEqual([]);
  });

  it("keeps the latest id token for reconnect", () => {
    const parser = createSseParser();
    const frames = parser.push("id: cur-1\nevent: trace.event\ndata: {}\n\n");
    expect(frames[0].id).toBe("cur-1");
  });
});

describe("mapSseTextFrame", () => {
  it("maps trace.event frames and prefers the SSE id as cursor", () => {
    const frame = mapSseTextFrame({
      event: "trace.event",
      id: "cursor-9",
      data: JSON.stringify({
        event: {
          event_id: "ev_9",
          run_id: "run_1",
          sequence: 9,
          occurred_at: "2026-11-30T09:00:09Z",
          event_type: "run.started",
        },
      }),
    });
    expect(frame.type).toBe("event");
    if (frame.type !== "event") throw new Error("unreachable");
    expect(frame.event.sequence).toBe(9);
    expect(frame.cursor).toBe("cursor-9");
  });

  it("maps snapshot_required / stream.end / error controls", () => {
    expect(mapSseTextFrame({ event: "snapshot_required", data: '{"reason":"gap"}', id: null })).toEqual(
      { type: "snapshot_required", reason: "gap" },
    );
    expect(mapSseTextFrame({ event: "stream_end", data: "", id: null })).toEqual({
      type: "stream_end",
    });
    expect(mapSseTextFrame({ event: "error", data: '{"message":"boom"}', id: null })).toEqual({
      type: "error",
      message: "boom",
      retryable: true,
    });
  });

  it("maps malformed and unsupported frames to errors instead of throwing", () => {
    expect(mapSseTextFrame({ event: "trace.event", data: "{", id: null })).toMatchObject({
      type: "error",
      retryable: true,
    });
    expect(mapSseTextFrame({ event: "some.future.event", data: "{}", id: null })).toMatchObject({
      type: "error",
      retryable: false,
    });
  });

  it("maps trace.watermark frames", () => {
    const frame = mapSseTextFrame({
      event: "trace.watermark",
      id: null,
      data: JSON.stringify({ through_sequence: 7, checked_at: "2026-11-30T09:00:07Z", terminal: false }),
    });
    expect(frame.type).toBe("watermark");
    if (frame.type !== "watermark") throw new Error("unreachable");
    expect(frame.through_sequence).toBe(7);
    expect(frame.terminal).toBe(false);
  });
});

describe("normalize helpers", () => {
  it("normalizes decimal-string sequences and tolerates unknown fields", () => {
    const event = normalizeEvent({
      event_id: "ev_2",
      run_id: "run_1",
      sequence: "2",
      occurred_at: "2026-11-30T09:00:02Z",
      event_type: "some.future.event",
      source_schema_version: "1",
      ids: {},
      data: {},
      extra_field: true,
    });
    expect(event?.sequence).toBe(2);
    expect(event?.event_id).toBe("ev_2");
  });

  it("rejects events without an event_id", () => {
    expect(normalizeEvent({ sequence: 1 })).toBeNull();
  });

  it("normalizes a snapshot and its cursor variants", () => {
    const snapshot = normalizeSnapshot({
      schema_version: "1",
      run: { run_id: "run_1", session_id: "sess_1", execution_state: "running", state_version: "2" },
      through_sequence: "4",
      resume_cursor: { token: "tok", run_id: "run_1", after_sequence: "4", schema_version: "1" },
      events: [
        {
          event_id: "ev_1",
          run_id: "run_1",
          sequence: "1",
          occurred_at: "2026-11-30T09:00:01Z",
          event_type: "run.started",
        },
      ],
      health: {
        run_id: "run_1",
        through_sequence: "4",
        checked_at: "2026-11-30T09:00:04Z",
        phase: "ok",
        coverage: "durable_only",
      },
      operations: [],
      relations: [],
      next_page_token: null,
    });
    expect(snapshot?.through_sequence).toBe(4);
    expect(snapshot?.run?.state_version).toBe(2);
    expect(snapshot?.resume_cursor).toMatchObject({ token: "tok", after_sequence: 4 });
    expect(snapshot?.events).toHaveLength(1);
  });
});

describe("createHttpInspectorApi error mapping", () => {
  function respond(status: number, body: unknown = {}): Response {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "content-type": "application/json" },
    });
  }

  it("maps hidden/nonexistent runs to the same 404 error", async () => {
    const api = createHttpInspectorApi({ fetchImpl: vi.fn(async () => respond(404)) });
    await expect(api.fetchRuns()).rejects.toBeInstanceOf(InspectorNotFoundError);
  });

  it("maps 409 to snapshot_required", async () => {
    const api = createHttpInspectorApi({ fetchImpl: vi.fn(async () => respond(409)) });
    await expect(api.fetchSnapshot("sess", "run", null)).rejects.toBeInstanceOf(
      SnapshotRequiredError,
    );
  });

  it("uses the contract paths and read-only Accept header", async () => {
    const fetchImpl = vi.fn(async () => respond(200, { runs: [] }));
    const api = createHttpInspectorApi({ fetchImpl });
    await api.fetchRuns();
    const [url, init] = fetchImpl.mock.calls[0] as unknown as [string, RequestInit];
    expect(url).toBe("/api/v2/agent/inspector/runs");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("include");
    expect((init.headers as Record<string, string>).Accept).toBe("application/json");
  });

  it("throws a generic error for other status codes", async () => {
    const api = createHttpInspectorApi({ fetchImpl: vi.fn(async () => respond(500)) });
    await expect(api.fetchRuns()).rejects.toBeInstanceOf(InspectorApiError);
  });
});
