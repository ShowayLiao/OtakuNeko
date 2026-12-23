import { render } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { PinnedSection } from "./PinnedSection";

function section(pinPulse: number) {
  return (
    <PinnedSection
      items={[]}
      pinningIds={new Set()}
      pinPulse={pinPulse}
      collapsed={false}
      onToggleCollapsed={vi.fn()}
      onUnpin={vi.fn()}
    />
  );
}

describe("PinnedSection mascot", () => {
  it("replays 28-Pin once only when a confirmed pin increments the pulse", () => {
    const { container, rerender } = render(section(0));
    const first = container.querySelector("[data-neko-action='28']");
    expect(first).not.toBeNull();
    expect(first?.getAttribute("data-neko-play")).toBe("once");

    rerender(section(0));
    expect(container.querySelector("[data-neko-action='28']")).toBe(first);

    rerender(section(1));
    const replayed = container.querySelector("[data-neko-action='28']");
    expect(replayed).not.toBe(first);
    expect(replayed?.getAttribute("data-neko-play")).toBe("once");
  });
});
