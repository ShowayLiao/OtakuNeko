import { afterEach, describe, expect, it, vi } from "vitest";
import { UNAUTHORIZED_EVENT } from "@/services/v2/http";
import { agentClient } from "./client";
import { parseSSEStream } from "./sse";

afterEach(() => vi.unstubAllGlobals());

function byteStream(chunks: string[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      const encoder = new TextEncoder();
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

function responseWithEvents(events: Array<{ id?: string; envelope: unknown }>) {
  const body = events
    .map(
      ({ id, envelope }) =>
        `event: run.event\n${id ? `id: ${id}\n` : ""}data: ${JSON.stringify(envelope)}\n\n`,
    )
    .join("");
  return new Response(byteStream([body]), {
    status: 200,
    headers: { "Content-Type": "text/event-stream" },
  });
}

function envelope(sequence: number | null, eventId: string) {
  return {
    schema_version: "1.0",
    event_id: eventId,
    run_id: "run-1",
    sequence,
    occurred_at: "2026-11-18T10:00:00Z",
    event_type: sequence === null ? "message.delta" : "run.progress",
    payload_type: sequence === null ? "MessageDelta" : "RunProgress",
    durability: sequence === null ? "ephemeral_delta" : "durable_fact",
    payload: sequence === null ? { text: "safe" } : { status: "running" },
  };
}

describe("Agent SSE transport", () => {
  it("parses CRLF frames split across chunks and joins multiline data", async () => {
    const stream = byteStream([
      'event: run.event\r\nid: 4\r\ndata: {"value":\r\n',
      'data: "safe"}\r\n\r\n',
    ]);

    await expect(Array.fromAsync(parseSSEStream(stream))).resolves.toEqual([
      { event: "run.event", id: "4", data: '{"value":\n"safe"}' },
    ]);
  });

  it("cancels an unfinished response body when its consumer exits early", async () => {
    const cancel = vi.fn();
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode('event: run.event\ndata: {"value":1}\n\n'),
        );
      },
      cancel,
    });

    for await (const frame of parseSSEStream(stream)) {
      expect(frame.event).toBe("run.event");
      break;
    }

    expect(cancel).toHaveBeenCalledOnce();
  });

  it("does not cancel a response body after normal EOF", async () => {
    const cancel = vi.fn();
    const encoder = new TextEncoder();
    const stream = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode('event: run.event\ndata: {"value":1}\n\n'),
        );
        controller.close();
      },
      cancel,
    });

    await Array.fromAsync(parseSSEStream(stream));

    expect(cancel).not.toHaveBeenCalled();
  });

  it("deduplicates durable frames, refills a sequence gap, and only GETs on reconnect", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        responseWithEvents([
          { id: "1", envelope: envelope(1, "evt-1") },
          { id: "1", envelope: envelope(1, "evt-1") },
          { id: "3", envelope: envelope(3, "evt-3") },
        ]),
      )
      .mockResolvedValueOnce(
        responseWithEvents([
          { id: "2", envelope: envelope(2, "evt-2") },
          { id: "3", envelope: envelope(3, "evt-3") },
        ]),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: "1.0",
            run_id: "run-1",
            status: "succeeded",
            state_version: 4,
            last_durable_sequence: 3,
            final_answer: "safe answer",
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const received: number[] = [];

    const status = await agentClient.watchRun("session-1", "run-1", {
      afterSequence: 0,
      onEvent: (event) => {
        if (event.sequence !== null) received.push(event.sequence);
      },
      reconnectDelayMs: 0,
    });

    expect(received).toEqual([1, 2, 3]);
    expect(status.status).toBe("succeeded");
    const calls = fetchMock.mock.calls as Array<[string, RequestInit]>;
    expect(calls.map(([url]) => url)).toEqual([
      "/api/v2/agent/sessions/session-1/runs/run-1/events?after=0",
      "/api/v2/agent/sessions/session-1/runs/run-1/events?after=1",
      "/api/v2/agent/sessions/session-1/runs/run-1",
    ]);
    expect(calls.every(([, init]) => init.method === "GET")).toBe(true);
    expect(calls.every(([, init]) => init.credentials === "same-origin")).toBe(
      true,
    );
    expect(calls[0][1].headers).toMatchObject({ Accept: "text/event-stream" });
    expect(calls[0][1].headers).not.toHaveProperty("Authorization");
  });

  it("cancels the gapped response body before requesting the refill", async () => {
    const order: string[] = [];
    const encoder = new TextEncoder();
    const firstBody = new ReadableStream<Uint8Array>({
      start(controller) {
        controller.enqueue(
          encoder.encode(
            [
              { id: "1", envelope: envelope(1, "evt-1") },
              { id: "3", envelope: envelope(3, "evt-3") },
            ]
              .map(
                ({ id, envelope: value }) =>
                  `event: run.event\nid: ${id}\ndata: ${JSON.stringify(value)}\n\n`,
              )
              .join(""),
          ),
        );
      },
      cancel() {
        order.push("cancel-first-body");
      },
    });
    const fetchMock = vi.fn(async (url: string) => {
      if (url.includes("events?after=0")) {
        order.push("first-get");
        return new Response(firstBody, {
          status: 200,
          headers: { "Content-Type": "text/event-stream" },
        });
      }
      if (url.includes("events?after=1")) {
        order.push("refill-get");
        return responseWithEvents([
          { id: "2", envelope: envelope(2, "evt-2") },
          { id: "3", envelope: envelope(3, "evt-3") },
        ]);
      }
      return new Response(
        JSON.stringify({
          schema_version: "1.0",
          run_id: "run-1",
          status: "succeeded",
          state_version: 4,
          last_durable_sequence: 3,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    });
    vi.stubGlobal("fetch", fetchMock);

    await agentClient.watchRun("session-1", "run-1", {
      afterSequence: 0,
      onEvent: vi.fn(),
      reconnectDelayMs: 0,
    });

    expect(order).toEqual(["first-get", "cancel-first-body", "refill-get"]);
  });

  it("reconnects with GET after a stream ends early and preserves ephemeral deltas", async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(
        responseWithEvents([
          { id: "1", envelope: envelope(1, "evt-1") },
          { envelope: envelope(null, "evt-delta") },
        ]),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: "1.0",
            run_id: "run-1",
            status: "running",
            state_version: 2,
            last_durable_sequence: 1,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        responseWithEvents([{ id: "2", envelope: envelope(2, "evt-2") }]),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: "1.0",
            run_id: "run-1",
            status: "cancelled",
            state_version: 3,
            last_durable_sequence: 2,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const received: string[] = [];

    const status = await agentClient.watchRun("session-1", "run-1", {
      onEvent: (event) => received.push(event.event_id),
      reconnectDelayMs: 0,
    });

    expect(status.status).toBe("cancelled");
    expect(received).toEqual(["evt-1", "evt-delta", "evt-2"]);
    expect(
      fetchMock.mock.calls.every(([, init]) => init.method === "GET"),
    ).toBe(true);
  });

  it("recovers a dropped event connection with GETs and never resubmits a Run", async () => {
    const fetchMock = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("event stream disconnected"))
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: "1.0",
            run_id: "run-1",
            status: "running",
            state_version: 2,
            last_durable_sequence: 1,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      )
      .mockResolvedValueOnce(
        responseWithEvents([{ id: "2", envelope: envelope(2, "evt-2") }]),
      )
      .mockResolvedValueOnce(
        new Response(
          JSON.stringify({
            schema_version: "1.0",
            run_id: "run-1",
            status: "succeeded",
            state_version: 3,
            last_durable_sequence: 2,
          }),
          { status: 200, headers: { "Content-Type": "application/json" } },
        ),
      );
    vi.stubGlobal("fetch", fetchMock);
    const controller = new AbortController();
    const received: number[] = [];

    const status = await agentClient.watchRun("session-1", "run-1", {
      afterSequence: 1,
      signal: controller.signal,
      onEvent: (event) => {
        if (event.sequence !== null) received.push(event.sequence);
      },
      reconnectDelayMs: 0,
    });

    expect(status.status).toBe("succeeded");
    expect(received).toEqual([2]);
    expect(fetchMock.mock.calls.map(([url]) => url)).toEqual([
      "/api/v2/agent/sessions/session-1/runs/run-1/events?after=1",
      "/api/v2/agent/sessions/session-1/runs/run-1",
      "/api/v2/agent/sessions/session-1/runs/run-1/events?after=1",
      "/api/v2/agent/sessions/session-1/runs/run-1",
    ]);
    expect(
      fetchMock.mock.calls.every(([, init]) => init.method === "GET"),
    ).toBe(true);
    expect(
      fetchMock.mock.calls.every(([, init]) => init.signal === controller.signal),
    ).toBe(true);
  });

  it("emits UNAUTHORIZED_EVENT when a direct SSE run stream answers 401", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: { code: "authentication_required" } }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    const listener = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, listener);
    try {
      await expect(
        agentClient.watchRun("session-1", "run-1", { onEvent: vi.fn(), reconnectDelayMs: 0 }),
      ).rejects.toMatchObject({ status: 401, code: "authentication_required" });
      expect(listener).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(UNAUTHORIZED_EVENT, listener);
    }
  });

  it("emits UNAUTHORIZED_EVENT when the application SSE stream answers 401", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(JSON.stringify({ error: { code: "authentication_required" } }), {
          status: 401,
          headers: { "Content-Type": "application/json" },
        }),
      ),
    );
    const listener = vi.fn();
    window.addEventListener(UNAUTHORIZED_EVENT, listener);
    try {
      await expect(
        agentClient.watchApplicationEvents({
          after: 0,
          onEvent: vi.fn(),
          onSnapshotRequired: vi.fn(),
          reconnectDelayMs: 0,
        }),
      ).rejects.toMatchObject({ status: 401, code: "authentication_required" });
      expect(listener).toHaveBeenCalledTimes(1);
    } finally {
      window.removeEventListener(UNAUTHORIZED_EVENT, listener);
    }
  });
});
