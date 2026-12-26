import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";

import { createNavReturnContext } from "@/lib/navigation/restrictedTargets";

import { RestrictedNavButton } from "./RestrictedNavButton";

describe("RestrictedNavButton", () => {
  it("已提交、非流式且校验通过时，点击触发导航并附带返回定位", () => {
    const onNavigate = vi.fn();
    const returnContext = createNavReturnContext({
      sessionId: "sess-42",
      scrollTop: 320,
      fromPath: "/",
    });

    render(
      <RestrictedNavButton
        intent={{
          type: "Navigate",
          target: "timeline",
          params: { date: "2026-12-26" },
        }}
        committed
        returnContext={returnContext}
        onNavigate={onNavigate}
      />,
    );

    const button = screen.getByTestId(
      "restricted-nav-button",
    ) as HTMLButtonElement;
    expect(button.tagName).toBe("BUTTON");
    expect(button.disabled).toBe(false);
    expect(button.textContent).toContain("查看 2026-12-26 时间条");

    fireEvent.click(button);
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(onNavigate).toHaveBeenCalledWith(
      {
        kind: "route",
        target: "timeline",
        date: "2026-12-26",
        href: "/Timetable?date=2026-12-26",
        label: "查看 2026-12-26 时间条",
      },
      returnContext,
    );
  });

  it("未提交（流式半块/默认态）、流式中或历史只读态均禁止交互", () => {
    const onNavigate = vi.fn();
    const intent = { target: "settings", params: { section: "models" } };

    const uncommitted = render(
      <RestrictedNavButton intent={intent} onNavigate={onNavigate} />,
    );
    const btn1 = screen.getByTestId(
      "restricted-nav-button",
    ) as HTMLButtonElement;
    expect(btn1.disabled).toBe(true);
    expect(btn1.getAttribute("data-nav-disabled-reason")).toBe("uncommitted");
    fireEvent.click(btn1);
    expect(onNavigate).not.toHaveBeenCalled();
    uncommitted.unmount();

    const streaming = render(
      <RestrictedNavButton
        intent={intent}
        committed
        streaming
        onNavigate={onNavigate}
      />,
    );
    const btn2 = screen.getByTestId(
      "restricted-nav-button",
    ) as HTMLButtonElement;
    expect(btn2.disabled).toBe(true);
    expect(btn2.getAttribute("data-nav-disabled-reason")).toBe("streaming");
    fireEvent.click(btn2);
    expect(onNavigate).not.toHaveBeenCalled();
    streaming.unmount();

    render(
      <RestrictedNavButton
        intent={intent}
        committed
        readOnly
        onNavigate={onNavigate}
      />,
    );
    const btn3 = screen.getByTestId(
      "restricted-nav-button",
    ) as HTMLButtonElement;
    expect(btn3.disabled).toBe(true);
    expect(btn3.getAttribute("data-nav-disabled-reason")).toBe("read_only");
    fireEvent.click(btn3);
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it("非法目标或注入负载渲染为不可交互纯文本且不泄漏原始参数", () => {
    const onNavigate = vi.fn();
    render(
      <RestrictedNavButton
        intent={{
          target: "javascript:alert(1)",
          url: "https://evil.example/leak",
        }}
        committed
        onNavigate={onNavigate}
      />,
    );

    expect(screen.queryByRole("button")).toBeNull();
    expect(screen.queryByRole("link")).toBeNull();
    const note = screen.getByTestId("restricted-nav-unavailable");
    expect(note.textContent).toBe("（该导航目标不可用）");
    expect(note.textContent).not.toContain("javascript:");
    expect(note.textContent).not.toContain("evil.example");
    expect(onNavigate).not.toHaveBeenCalled();
  });

  it("点击不写入 localStorage / sessionStorage，不发起 fetch", () => {
    const setLocal = vi.spyOn(Storage.prototype, "setItem");
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    const onNavigate = vi.fn();

    render(
      <RestrictedNavButton
        intent={{ target: "addSchedule" }}
        committed
        onNavigate={onNavigate}
      />,
    );
    fireEvent.click(screen.getByTestId("restricted-nav-button"));

    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(setLocal).not.toHaveBeenCalled();
    expect(fetchSpy).not.toHaveBeenCalled();

    setLocal.mockRestore();
    fetchSpy.mockRestore();
  });
});
