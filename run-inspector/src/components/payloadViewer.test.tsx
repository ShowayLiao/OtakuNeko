import { afterEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";

import type { PayloadDescriptor } from "../api/contract";
import {
  InspectorApiError,
  type InspectorApi,
  type PayloadResponse,
  type SafePayloadBody,
} from "../api/inspector";
import { makePayloadDescriptor } from "../test/factories";
import { PayloadViewer } from "./PayloadViewer";

afterEach(() => {
  cleanup();
  window.history.replaceState({}, "", "/");
});

const SESSION = "sess_test";
const RUN = "run_test";

function bodyFor(content: unknown): SafePayloadBody {
  return { encoding: "utf-8", content: JSON.stringify(content) };
}

function responseFor(descriptor: PayloadDescriptor, body: SafePayloadBody | null): PayloadResponse {
  return { descriptor, body };
}

function makeApi(fetchPayload: InspectorApi["fetchPayload"]): InspectorApi {
  return { fetchPayload } as unknown as InspectorApi;
}

interface ViewerOptions {
  api?: InspectorApi;
  descriptor?: PayloadDescriptor | null;
  slotId?: string;
  autoLoad?: boolean;
  visibleThrough?: number;
  label?: string;
}

function renderViewer(options: ViewerOptions = {}) {
  const descriptor =
    options.descriptor === undefined
      ? makePayloadDescriptor("slot:model:request", { quality: { redacted: true, truncated: false } })
      : options.descriptor;
  return render(
    <PayloadViewer
      api={options.api ?? makeApi(vi.fn(async (): Promise<PayloadResponse> => ({ descriptor: makePayloadDescriptor("slot:model:request"), body: null })))}
      sessionId={SESSION}
      runId={RUN}
      slotId={options.slotId ?? "slot:model:request"}
      descriptor={descriptor}
      autoLoad={options.autoLoad ?? true}
      visibleThrough={options.visibleThrough ?? 3}
      label={options.label ?? "Model input"}
    />,
  );
}

describe("PayloadViewer availability states", () => {
  it("renders an explicit empty state when the captured body is null", async () => {
    const descriptor = makePayloadDescriptor("slot:model:request", { byte_count: 0 });
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => responseFor(descriptor, null));
    renderViewer({ api: makeApi(fetchPayload), descriptor });

    expect(await screen.findByTestId("payload-empty")).toBeTruthy();
    expect(screen.getByTestId("payload-empty").textContent).toContain("Empty");
    expect(screen.queryByTestId("payload-unavailable")).toBeNull();
  });

  it("renders not-recorded descriptors without requesting a body", () => {
    const descriptor = makePayloadDescriptor("slot:model:request", {
      capture_state: "not_captured",
      quality: { redacted: false, truncated: false },
    });
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => responseFor(descriptor, null));
    renderViewer({ api: makeApi(fetchPayload), descriptor });

    expect(screen.getByTestId("payload-empty").textContent).toContain("Not recorded");
    expect(screen.getByTestId("payload-state").textContent).toBe("Not recorded");
    expect(fetchPayload).not.toHaveBeenCalled();
  });

  it("renders missing descriptors as an explicit empty state after the authoritative read", async () => {
    const fetched = makePayloadDescriptor("slot:missing", { capture_state: "not_captured" });
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => responseFor(fetched, null));
    renderViewer({ api: makeApi(fetchPayload), descriptor: null, slotId: "slot:missing" });

    expect(await screen.findByTestId("payload-empty")).toBeTruthy();
    expect(screen.getByTestId("payload-empty").textContent).toContain("Not recorded");
    expect(fetchPayload).toHaveBeenCalledTimes(1);
  });

  it("renders the server safe_code semantics for an expired capture", () => {
    const descriptor = makePayloadDescriptor("slot:model:request", {
      capture_state: "expired",
      safe_code: "capture_expired",
      quality: { redacted: false, truncated: false },
    });
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => responseFor(descriptor, null));
    renderViewer({ api: makeApi(fetchPayload), descriptor });

    expect(screen.getByTestId("payload-state").textContent).toBe("Unavailable");
    expect(screen.getByTestId("payload-unavailable").textContent).toContain("Capture expired");
    expect(screen.getByTestId("payload-safe-code").textContent).toContain("capture_expired");
    expect(fetchPayload).not.toHaveBeenCalled();
  });

  it("renders revoked captures as unavailable rather than empty", () => {
    const descriptor = makePayloadDescriptor("slot:model:request", {
      capture_state: "revoked",
      quality: { redacted: false, truncated: false },
    });
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => responseFor(descriptor, null));
    renderViewer({ api: makeApi(fetchPayload), descriptor });

    expect(screen.getByTestId("payload-unavailable").textContent).toContain("Capture revoked");
    expect(screen.queryByTestId("payload-empty")).toBeNull();
    expect(fetchPayload).not.toHaveBeenCalled();
  });

  it("shows redacted and truncated badges together with an available body", async () => {
    const descriptor = makePayloadDescriptor("slot:model:response", {
      kind: "model_response",
      byte_count: 2048,
      quality: { redacted: true, truncated: true },
    });
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> =>
      responseFor(descriptor, bodyFor({ output: "partial answer", finish_reason: "stop" })),
    );
    renderViewer({ api: makeApi(fetchPayload), descriptor });

    expect(await screen.findByTestId("payload-json-tree")).toBeTruthy();
    expect(screen.getByTestId("payload-state").textContent).toBe("Available");
    expect(screen.getByTestId("payload-badge-redacted")).toBeTruthy();
    expect(screen.getByTestId("payload-badge-truncated")).toBeTruthy();
    expect(screen.getByTestId("payload-byte-count").textContent).toBe("2048 bytes");
  });
});

describe("PayloadViewer capture lifecycle errors", () => {
  it("maps a 410 expired capture to an unavailable state without a request-error retry", async () => {
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => {
      throw new InspectorApiError("payload capture expired", 410, "capture_expired");
    });
    renderViewer({ api: makeApi(fetchPayload), descriptor: null, slotId: "slot:ctx:snapshot" });

    const unavailable = await screen.findByTestId("payload-unavailable");
    expect(unavailable.textContent).toContain("Capture expired");
    expect(unavailable.getAttribute("data-state")).toBe("unavailable");
    expect(screen.getByTestId("payload-state").textContent).toBe("Unavailable");
    expect(screen.queryByTestId("payload-error")).toBeNull();
    expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
    expect(fetchPayload).toHaveBeenCalledTimes(1);
  });

  it("maps revoked captures to the revoked reason instead of a failed request", async () => {
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => {
      throw new InspectorApiError("payload capture revoked", 410, "capture_revoked");
    });
    renderViewer({ api: makeApi(fetchPayload), descriptor: null, slotId: "slot:revoked" });

    const unavailable = await screen.findByTestId("payload-unavailable");
    expect(unavailable.textContent).toContain("Capture revoked");
    expect(screen.queryByTestId("payload-error")).toBeNull();
  });

  it("maps an unavailable capture to the unknown safe state", async () => {
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => {
      throw new InspectorApiError("capture_unavailable", 410, "capture_unavailable");
    });
    renderViewer({ api: makeApi(fetchPayload), descriptor: null, slotId: "slot:unavailable" });

    const unavailable = await screen.findByTestId("payload-unavailable");
    expect(unavailable.textContent).toContain("State unknown");
  });

  it("maps a not-found capture to the explicit not-recorded state", async () => {
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => {
      throw new InspectorApiError("capture_not_found", 404, "capture_not_found");
    });
    renderViewer({ api: makeApi(fetchPayload), descriptor: null, slotId: "slot:missing" });

    const empty = await screen.findByTestId("payload-empty");
    expect(empty.textContent).toContain("Not recorded");
    expect(screen.getByTestId("payload-state").textContent).toBe("Not recorded");
    expect(screen.queryByTestId("payload-error")).toBeNull();
  });

  it("keeps genuine transport failures as request errors with a retry", async () => {
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> => {
      throw new InspectorApiError("inspector exploded", 500, "internal_error");
    });
    renderViewer({ api: makeApi(fetchPayload), descriptor: null, slotId: "slot:broken" });

    expect(await screen.findByTestId("payload-error")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Retry" })).toBeTruthy();
  });

  it("shows a body fetched for a slot without a projected descriptor", async () => {
    const slotId = "slot:ctx:snapshot";
    const fetched = makePayloadDescriptor(slotId, { kind: "context_fragment" });
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> =>
      responseFor(fetched, bodyFor({ messages: ["summary prompt"] })),
    );
    renderViewer({ api: makeApi(fetchPayload), descriptor: null, slotId });

    expect(await screen.findByTestId("payload-json-tree")).toBeTruthy();
    expect(screen.getByTestId("payload-state").textContent).toBe("Available");
    expect(screen.getByTestId("payload-json-tree").textContent).toContain("summary prompt");
  });
});

describe("PayloadViewer async safety", () => {
  it("ignores a stale response after the selection identity changes", async () => {
    interface Deferred {
      promise: Promise<PayloadResponse>;
      resolve: (value: PayloadResponse) => void;
    }
    function deferred(): Deferred {
      let resolve!: (value: PayloadResponse) => void;
      const promise = new Promise<PayloadResponse>((resolvePromise) => {
        resolve = resolvePromise;
      });
      return { promise, resolve };
    }

    const first = deferred();
    const second = deferred();
    const fetchPayload = vi.fn(
      async (_sessionId: string, _runId: string, slotId: string): Promise<PayloadResponse> =>
        slotId === "slot:first" ? first.promise : second.promise,
    );
    const api = makeApi(fetchPayload);

    const { rerender } = renderViewer({
      api,
      descriptor: makePayloadDescriptor("slot:first"),
      slotId: "slot:first",
    });

    rerender(
      <PayloadViewer
        api={api}
        sessionId={SESSION}
        runId={RUN}
        slotId="slot:second"
        descriptor={makePayloadDescriptor("slot:second")}
        visibleThrough={3}
      />,
    );

    await act(async () => {
      first.resolve(responseFor(makePayloadDescriptor("slot:first"), bodyFor({ value: "STALE" })));
      await first.promise;
    });
    expect(screen.queryByText(/"STALE"/)).toBeNull();

    await act(async () => {
      second.resolve(responseFor(makePayloadDescriptor("slot:second"), bodyFor({ value: "FRESH" })));
      await second.promise;
    });
    expect(await screen.findByText(/"FRESH"/)).toBeTruthy();
    expect(screen.queryByText(/"STALE"/)).toBeNull();
  });
});

describe("PayloadViewer body inspection", () => {
  it("renders a parsed JSON tree with search and copy", async () => {
    const descriptor = makePayloadDescriptor("slot:model:request", {
      quality: { redacted: false, truncated: false },
    });
    const content = {
      model: "main",
      messages: [{ role: "user", text: "needle" }],
      usage: { prompt_tokens: 12 },
    };
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> =>
      responseFor(descriptor, bodyFor(content)),
    );
    renderViewer({ api: makeApi(fetchPayload), descriptor });

    expect(await screen.findByTestId("payload-json-tree")).toBeTruthy();
    expect(screen.getByTestId("payload-json-tree").textContent).toContain("main");

    fireEvent.change(screen.getByLabelText("Search payload body"), { target: { value: "needle" } });
    const matches = screen.getByTestId("payload-matches");
    expect(matches.textContent).toContain("$.messages[0].text");
    expect(matches.textContent).toContain("needle");

    fireEvent.change(screen.getByLabelText("Search payload body"), { target: { value: "absent-value" } });
    expect(screen.getByTestId("payload-no-matches")).toBeTruthy();

    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { configurable: true, value: { writeText } });
    const copyButton = screen.getByRole("button", { name: "Copy" });
    fireEvent.click(copyButton);
    expect(await screen.findByTestId("payload-feedback")).toBeTruthy();
    expect(screen.getByTestId("payload-feedback").textContent).toBe("Copied payload body");
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText).toHaveBeenCalledWith(JSON.stringify(content));
  });

  it("renders untrusted text as safe markdown without injecting HTML or remote resources", async () => {
    const descriptor = makePayloadDescriptor("slot:model:response", {
      quality: { redacted: false, truncated: false },
    });
    const text = "# Notes\n<img src=\"https://example.test/x.png\" onerror=\"alert(1)\">\n- first item";
    const fetchPayload = vi.fn(async (): Promise<PayloadResponse> =>
      responseFor(descriptor, { encoding: "utf-8", content: text }),
    );
    const { container } = renderViewer({ api: makeApi(fetchPayload), descriptor });

    fireEvent.click(await screen.findByRole("button", { name: "Safe Markdown" }));
    const markdown = screen.getByTestId("payload-markdown");
    expect(markdown.querySelector("h4")?.textContent).toBe("Notes");
    expect(markdown.textContent).toContain("first item");
    expect(container.querySelector("img")).toBeNull();
    expect(container.querySelector("a")).toBeNull();
    expect(markdown.textContent).toContain('<img src="https://example.test/x.png" onerror="alert(1)">');
  });
});
