import { fireEvent, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  clickButton,
  clickOption,
  optionChecked,
  renderLab,
  stepAll,
  storageKeys,
  storagePayload,
  streamProgress,
  userMessages,
} from "./helpers";

const seedCommittedSession = () => {
  stepAll();
  clickOption(/攻壳机动队（1995）/);
  fireEvent.click(screen.getByRole("button", { name: "把作品与日期汇入草稿" }));
  fireEvent.click(screen.getByRole("button", { name: "发送（本地模拟）" }));
};

describe("sessionStorage · 会话隔离、恢复与重置", () => {
  it("两个 mock session 互不继承；切回后恢复已声明选择与快照", () => {
    const { unmount } = renderLab();
    seedCommittedSession();
    expect(userMessages()).toHaveLength(1);
    expect(storagePayload("mock-a")).toBeTruthy();

    clickButton("模拟会话 B");
    expect(streamProgress()).toEqual({ done: 0, total: 7 });
    expect(userMessages()).toHaveLength(0);
    stepAll();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(false);
    expect(screen.getByText("已提交快照（0）")).toBeTruthy();
    const bPayload = storagePayload("mock-b") as { committed: Record<string, unknown> };
    expect(Object.keys(bPayload.committed)).toHaveLength(0);

    clickButton("模拟会话 A");
    expect(streamProgress()).toEqual({ done: 0, total: 7 });
    stepAll();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(screen.getByText("已提交快照（1）")).toBeTruthy();
    // 已知限制：用户消息正文不随持久化恢复（只恢复已声明选择与快照）
    expect(userMessages()).toHaveLength(0);

    // 刷新（重新挂载）后仍能恢复
    unmount();
    renderLab({ initialSessionId: "mock-a" });
    stepAll();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);
    expect(screen.getByText("已提交快照（1）")).toBeTruthy();
  });

  it("清空本地存储：命名空间内 session 键清空、交互状态复位、主题回到浅色", () => {
    renderLab();
    seedCommittedSession();
    clickButton("深色");
    expect(document.documentElement.dataset.theme).toBe("dark");
    expect(storageKeys().length).toBeGreaterThan(0);

    clickButton("清空本地存储");
    expect(storageKeys().filter((key) => key.includes("session:"))).toHaveLength(0);
    expect(document.documentElement.dataset.theme).toBe("light");
    expect(userMessages()).toHaveLength(0);
    expect(screen.getByTestId("transcript-empty")).toBeTruthy();
    expect(screen.getByTestId("composer-empty")).toBeTruthy();
    expect(streamProgress().done).toBe(0);
  });

  it("重置本次会话清空消息与草稿，并清除该会话存储（刷新不复活）", () => {
    const { unmount } = renderLab();
    seedCommittedSession();
    expect(storagePayload("mock-a")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "重置本次会话" }));
    expect(userMessages()).toHaveLength(0);
    expect(screen.getByTestId("transcript-empty")).toBeTruthy();
    expect(streamProgress().done).toBe(0);
    expect(storagePayload("mock-a")).toBeNull();

    unmount();
    renderLab({ initialSessionId: "mock-a" });
    stepAll();
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(false);
    expect(screen.getByText("已提交快照（0）")).toBeTruthy();
  });

  it("命名空间固定为 nkn:lab-genui:v1:，不污染其他键", () => {
    window.sessionStorage.setItem("unrelated-key", "keep-me");
    renderLab();
    seedCommittedSession();
    const keys = storageKeys();
    expect(keys).toContain("unrelated-key");
    const labKeys = keys.filter((key) => key.startsWith("nkn:lab-genui:v1:"));
    expect(labKeys).toContain("nkn:lab-genui:v1:session:mock-a::comparison");
    expect(labKeys).toContain("nkn:lab-genui:v1:theme");
    expect(window.sessionStorage.getItem("unrelated-key")).toBe("keep-me");
  });
});
