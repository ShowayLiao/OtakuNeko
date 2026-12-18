import { afterEach, describe, expect, it, vi } from "vitest";

import { downloadJson, exportFileName } from "./download";

describe("exportFileName", () => {
  it("contains the run id and an ISO-derived timestamp", () => {
    const name = exportFileName("run_123", new Date("2026-01-02T03:04:05.678Z"));
    expect(name).toBe("run-inspector-run_123-2026-01-02T03-04-05.json");
  });

  it("sanitizes unsafe run ids so the filename stays a single path segment", () => {
    const name = exportFileName("run/../evil", new Date("2026-01-02T03:04:05Z"));
    expect(name).not.toContain("/");
    expect(name).toContain("run-inspector-");
    expect(name.endsWith(".json")).toBe(true);
  });
});

describe("downloadJson", () => {
  afterEach(() => {
    vi.restoreAllMocks();
    vi.useRealTimers();
  });

  it("downloads through a transient object URL and revokes it", () => {
    vi.useFakeTimers();
    const createObjectURL = vi.fn(() => "blob:inspector-export");
    const revokeObjectURL = vi.fn();
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: createObjectURL });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: revokeObjectURL });
    let anchorDownload = "";
    const click = vi
      .spyOn(HTMLAnchorElement.prototype, "click")
      .mockImplementation(function (this: HTMLAnchorElement) {
        anchorDownload = this.download;
      });

    downloadJson("trace.json", { schema_version: "1", events: [] });

    expect(createObjectURL).toHaveBeenCalledTimes(1);
    expect(click).toHaveBeenCalledTimes(1);
    expect(anchorDownload).toBe("trace.json");
    expect(document.querySelector("a")).toBeNull();
    vi.runAllTimers();
    expect(revokeObjectURL).toHaveBeenCalledWith("blob:inspector-export");
  });
});
