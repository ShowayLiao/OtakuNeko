import { fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({ push: vi.fn(), prefetch: vi.fn(), pathname: "/" }));

vi.mock("next/navigation", () => ({
  usePathname: () => mocks.pathname,
  useRouter: () => ({ push: mocks.push, prefetch: mocks.prefetch }),
}));
vi.mock("@lobehub/ui", () => ({
  ActionIcon: ({ active, icon, size, style, ...rest }: Record<string, unknown>) => {
    void active;
    void icon;
    void size;
    void style;
    return <button type="button" {...rest} />;
  },
  Flexbox: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  SideNav: ({ topActions, bottomActions }: { topActions?: ReactNode; bottomActions?: ReactNode }) => (
    <nav>{topActions}{bottomActions}</nav>
  ),
}));
vi.mock("@/features/Theme/ThemeModeSwitcher", () => ({ ThemeModeSwitcher: () => null }));

import { DesktopSidebar } from "./index";

describe("DesktopSidebar route prefetch", () => {
  beforeEach(() => {
    vi.clearAllMocks();
    mocks.pathname = "/";
  });

  it("prefetches inactive destinations on hover or focus at most once per route and still pushes on click", () => {
    render(<DesktopSidebar />);
    expect(mocks.prefetch).not.toHaveBeenCalled();

    const collections = screen.getByRole("button", { name: "收藏" });
    fireEvent.mouseEnter(collections);
    fireEvent.mouseEnter(collections);
    fireEvent.focus(collections);
    expect(mocks.prefetch).toHaveBeenCalledTimes(1);
    expect(mocks.prefetch).toHaveBeenCalledWith("/collections");

    const timetable = screen.getByRole("button", { name: "周计划" });
    fireEvent.focus(timetable);
    fireEvent.mouseEnter(timetable);
    expect(mocks.prefetch).toHaveBeenCalledTimes(2);
    expect(mocks.prefetch).toHaveBeenLastCalledWith("/Timetable");

    const chat = screen.getByRole("button", { name: "对话" });
    fireEvent.mouseEnter(chat);
    fireEvent.focus(chat);
    expect(mocks.prefetch).toHaveBeenCalledTimes(2);

    fireEvent.click(collections);
    expect(mocks.push).toHaveBeenCalledWith("/collections");
  });
});
