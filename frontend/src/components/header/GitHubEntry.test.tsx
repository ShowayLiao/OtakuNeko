import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

vi.mock("next/navigation", () => ({
  usePathname: () => "/",
}));

vi.mock("@/features/MobileNavigation", () => ({
  useMobileNavigation: () => ({ openDrawer: vi.fn() }),
}));

vi.mock("./User", () => ({
  default: () => <div data-testid="mock-user">user</div>,
}));

vi.mock("antd", () => ({
  Modal: ({
    open,
    title,
    children,
  }: {
    open?: boolean;
    title?: ReactNode;
    children?: ReactNode;
  }) =>
    open ? (
      <div role="dialog" aria-label={typeof title === "string" ? title : undefined}>
        {title}
        {children}
      </div>
    ) : null,
}));

import {
  GITHUB_STAR_TOOLTIP,
  GitHubStarLink,
  OTAKUNEKO_GITHUB_URL,
} from "./GitHubStarLink";
import { AboutModal } from "./AboutModal";
import { Header } from "./Header";

function mockReducedMotion(matches: boolean) {
  vi.stubGlobal(
    "matchMedia",
    vi.fn((query: string) => ({
      matches: query.includes("prefers-reduced-motion") ? matches : false,
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  );
}

describe("GitHubStarLink & AboutModal", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("renders GitHub link with tooltip, safe new-tab attrs, and 12-Catch mascot animation", () => {
    mockReducedMotion(false);
    render(<Header />);

    const link = screen.getByTestId("header-github-link");
    expect(link.getAttribute("href")).toBe(OTAKUNEKO_GITHUB_URL);
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toBe("noopener noreferrer");
    expect(link.getAttribute("title")).toBe(GITHUB_STAR_TOOLTIP);

    const mascot = screen.getByTestId("header-github-mascot");
    expect(mascot.getAttribute("data-neko-action")).toBe("12");
    expect(mascot.getAttribute("data-neko-play")).toBe("loop");
  });

  it("switches GitHub link mascot to static SVG when prefers-reduced-motion is enabled", () => {
    mockReducedMotion(true);
    render(<GitHubStarLink />);

    const mascot = screen.getByTestId("header-github-mascot");
    expect(mascot.getAttribute("data-neko-action")).toBe("12");
    expect(mascot.getAttribute("data-neko-play")).toBe("still");
    expect(mascot.querySelector("style")).toBeNull();
  });

  it("renders AboutModal with 04-Star mascot and safe GitHub repo link", () => {
    mockReducedMotion(false);
    const { rerender } = render(<AboutModal open onClose={vi.fn()} />);

    expect(screen.getByRole("dialog", { name: "关于 NekoMeow" })).toBeTruthy();
    const mascot = screen.getByTestId("about-modal-mascot");
    expect(mascot.getAttribute("data-neko-action")).toBe("04");
    expect(mascot.getAttribute("data-neko-play")).toBe("loop");

    const repoLink = screen.getByTestId("about-github-link");
    expect(repoLink.getAttribute("href")).toBe(OTAKUNEKO_GITHUB_URL);
    expect(repoLink.getAttribute("target")).toBe("_blank");
    expect(repoLink.getAttribute("rel")).toBe("noopener noreferrer");

    mockReducedMotion(true);
    rerender(<AboutModal open onClose={vi.fn()} />);
    expect(screen.getByTestId("about-modal-mascot").getAttribute("data-neko-play")).toBe("still");
  });
});
