import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { NekoMascot, NekoWordmark } from "./index";
import { EmptyState } from "@/components/ui/EmptyState";

describe("NekoMeow brand components", () => {
  it("scopes clipPath ids uniquely when rendering duplicate actions", () => {
    const { container } = render(
      <div>
        <NekoMascot action="think" play="loop" size={48} testId="cat-a" />
        <NekoMascot action="think" play="loop" size={48} testId="cat-b" />
      </div>,
    );

    const clipPaths = Array.from(container.querySelectorAll("clipPath"));
    expect(clipPaths).toHaveLength(2);
    const idA = clipPaths[0]?.getAttribute("id");
    const idB = clipPaths[1]?.getAttribute("id");
    expect(idA).toBeTruthy();
    expect(idB).toBeTruthy();
    expect(idA).not.toBe(idB);

    const clipped = Array.from(container.querySelectorAll("g[clip-path]"));
    expect(clipped[0]?.getAttribute("clip-path")).toBe(`url(#${idA})`);
    expect(clipped[1]?.getAttribute("clip-path")).toBe(`url(#${idB})`);
  });

  it("switches between static and animated SVGs according to play mode", () => {
    const { container, rerender } = render(
      <NekoMascot action="approval" size={36} />,
    );
    // 16-Approval 默认建议为 still，渲染无 <style> 关键帧的静态版本。
    expect(container.querySelector("style")).toBeNull();
    expect(
      container.querySelector("[data-neko-action='16']")?.getAttribute("data-neko-play"),
    ).toBe("still");

    rerender(<NekoMascot action="done" play="once" size={36} paused />);
    expect(container.querySelector("style")).not.toBeNull();
    const wrapper = container.querySelector("[data-neko-action='25']") as HTMLElement;
    expect(wrapper.style.getPropertyValue("--nm-repeat")).toBe("1");
    expect(wrapper.style.getPropertyValue("--nm-state")).toBe("paused");
  });

  it("renders static and motion wordmarks bound to theme CSS variables", () => {
    const { container, rerender } = render(<NekoWordmark height={24} play="still" />);
    expect(container.querySelector("style")).toBeNull();
    expect(container.innerHTML).toContain("var(--nm-ink");
    expect(container.innerHTML).toContain("var(--nm-word");
    expect(container.innerHTML).toContain("var(--nm-star");

    rerender(<NekoWordmark height={24} play="loop" />);
    expect(container.querySelector("style")).not.toBeNull();

    rerender(<NekoWordmark height={16} variant="orbit" play="loop" />);
    const orbit = container.querySelector("[data-neko-wordmark]");
    expect(orbit?.getAttribute("data-neko-wordmark-variant")).toBe("orbit");
    expect(container.innerHTML).toContain("nmr-orbit-progress");

    rerender(<NekoWordmark height={16} variant="orbit" play="still" />);
    const stillOrbit = container.querySelector("[data-neko-wordmark]");
    expect(stillOrbit?.getAttribute("data-neko-wordmark-variant")).toBe("static");
    expect(container.querySelector("style")).toBeNull();

    rerender(<NekoWordmark height={26} variant="chase" play="loop" />);
    const chase = container.querySelector("[data-neko-wordmark]");
    expect(chase?.getAttribute("data-neko-wordmark-variant")).toBe("chase");
    expect(container.innerHTML).toContain("nmr-chase-soft-flight");

    rerender(<NekoWordmark height={28} variant="wave" play="once" />);
    const wave = container.querySelector("[data-neko-wordmark]") as HTMLElement;
    expect(wave.getAttribute("data-neko-wordmark-variant")).toBe("wave");
    expect(wave.style.getPropertyValue("--nm-repeat")).toBe("1");
    expect(container.innerHTML).toContain("nmr-wave-letter0");
    expect(container.innerHTML).toContain("var(--nm-repeat,infinite)");

    rerender(<NekoWordmark height={28} variant="wave" play="still" />);
    expect(
      container.querySelector("[data-neko-wordmark]")?.getAttribute("data-neko-wordmark-variant"),
    ).toBe("static");
    expect(container.querySelector("style")).toBeNull();
  });

  it("renders EmptyState banner variant with a 36px decorative mascot", () => {
    const { container } = render(
      <EmptyState variant="banner" mascot="noMatch" testId="empty-banner">
        没有找到匹配的作品
      </EmptyState>,
    );
    expect(container.querySelector("[data-testid='empty-banner']")?.textContent).toContain(
      "没有找到匹配的作品",
    );
    expect(container.querySelector("[data-neko-action='18']")).not.toBeNull();
    expect(container.querySelector("svg")?.getAttribute("aria-hidden")).toBe("true");
  });
});
