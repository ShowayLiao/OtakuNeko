import { render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("@/components/Modal/LoginModal", () => ({
  default: () => null,
}));

vi.mock("@/features/ChatNavigation", () => ({
  useChatNavigation: () => ({ isHistoryOpen: false, closeHistory: vi.fn() }),
}));

vi.mock("@/components/brand", () => ({
  NekoMascot: () => null,
  NekoWordmark: () => null,
}));

vi.mock("antd", async () => {
  const React = await import("react");
  return {
    Button: ({ children, onClick }: { children?: ReactNode; onClick?: () => void }) =>
      React.createElement("button", { type: "button", onClick }, children),
    Drawer: ({ children, open }: { children?: ReactNode; open?: boolean }) =>
      open ? React.createElement("div", { role: "dialog" }, children) : null,
    Input: {
      TextArea: (props: Record<string, unknown>) =>
        React.createElement("textarea", {
          "aria-label": props["aria-label"],
          value: String(props.value ?? ""),
          onChange: props.onChange,
        }),
    },
  };
});

import GuestChat from "./GuestChat";
import { useAuthStore } from "@/stores/useAuthStore";

describe("GuestChat layout by deployment mode", () => {
  beforeEach(() => {
    useAuthStore.setState({
      status: "unauthenticated",
      user: null,
      identityMode: "local_single_user",
      bootstrap: null,
      identityEpoch: 0,
      error: null,
    });
  });

  it("hides the session sidebar in server_multi_user guest mode and keeps welcome stage and composer", () => {
    useAuthStore.setState({ identityMode: "server_multi_user" });
    const { container } = render(<GuestChat expired={false} text="" onChange={() => undefined} />);

    expect(container.querySelector("aside")).toBeNull();
    expect(screen.queryByText("登录后查看历史会话")).toBeNull();
    expect(screen.getByText("登录 NekoMeow 开始聊天")).toBeTruthy();
    expect(screen.getByTestId("chat-composer")).toBeTruthy();
  });

  it("keeps the session sidebar in local_single_user mode", () => {
    useAuthStore.setState({ identityMode: "local_single_user" });
    const { container } = render(<GuestChat expired={false} text="" onChange={() => undefined} />);

    expect(container.querySelector("aside")).not.toBeNull();
    expect(screen.getByText("登录后查看历史会话")).toBeTruthy();
    expect(screen.getByText("用本机账户开始聊天")).toBeTruthy();
  });
});
