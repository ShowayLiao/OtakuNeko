import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  createFollowScrollWriter,
  resolveFollowAfterScroll,
} from "./followScroll";

let pending: Map<number, FrameRequestCallback>;
let nextFrameId: number;

function flushAnimationFrame(time = 0) {
  const callbacks = [...pending.values()];
  pending.clear();
  for (const callback of callbacks) callback(time);
}

beforeEach(() => {
  pending = new Map();
  nextFrameId = 1;
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    const id = nextFrameId++;
    pending.set(id, callback);
    return id;
  });
  vi.stubGlobal("cancelAnimationFrame", (id: number) => {
    pending.delete(id);
  });
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("createFollowScrollWriter", () => {
  it("coalesces several schedules inside one frame into a single write", () => {
    const write = vi.fn();
    const writer = createFollowScrollWriter(write);

    writer.schedule();
    writer.schedule();
    writer.schedule();

    expect(write).not.toHaveBeenCalled();
    expect(pending.size).toBe(1);

    flushAnimationFrame();

    expect(write).toHaveBeenCalledTimes(1);

    writer.schedule();
    flushAnimationFrame();

    expect(write).toHaveBeenCalledTimes(2);
  });

  it("re-checks the follow condition inside the frame", () => {
    const write = vi.fn();
    let allowed = true;
    const writer = createFollowScrollWriter(write, () => allowed);

    writer.schedule();
    // The user scrolls up before the scheduled frame runs.
    allowed = false;
    flushAnimationFrame();

    expect(write).not.toHaveBeenCalled();
  });

  it("cancel drops the pending write without blocking later frames", () => {
    const write = vi.fn();
    const writer = createFollowScrollWriter(write);

    writer.schedule();
    writer.cancel();
    flushAnimationFrame();
    expect(write).not.toHaveBeenCalled();

    writer.schedule();
    flushAnimationFrame();
    expect(write).toHaveBeenCalledTimes(1);
  });

  it("dispose drops pending and future writes", () => {
    const write = vi.fn();
    const writer = createFollowScrollWriter(write);

    writer.schedule();
    writer.dispose();
    flushAnimationFrame();
    writer.schedule();
    flushAnimationFrame();

    expect(write).not.toHaveBeenCalled();
    expect(pending.size).toBe(0);
  });
});

describe("resolveFollowAfterScroll", () => {
  it("stops following after a deliberate 40px drag up even inside the near-bottom band", () => {
    // 1000px viewport, content ends 40px below the current top: previously this
    // re-enabled following and the next delta yanked the reader back down.
    expect(resolveFollowAfterScroll(4000, 3960, 40)).toBe(false);
  });

  it("keeps following for sub-threshold jitter and content growth", () => {
    expect(resolveFollowAfterScroll(4000, 3999, 30)).toBe(true);
    expect(resolveFollowAfterScroll(4000, 4000, 30)).toBe(true);
  });

  it("re-enables following when the reader returns to the bottom band", () => {
    expect(resolveFollowAfterScroll(3960, 4000, 40)).toBe(true);
  });

  it("leaves the flag unchanged when reading far away and not moving up", () => {
    expect(resolveFollowAfterScroll(2000, 2000, 900)).toBeNull();
    expect(resolveFollowAfterScroll(2000, 2050, 850)).toBeNull();
  });
});
