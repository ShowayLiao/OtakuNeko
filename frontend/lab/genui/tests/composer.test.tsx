import { fireEvent, screen, within } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import {
  clickButton,
  clickOption,
  optionChecked,
  renderLab,
  stepAll,
  storagePayload,
  userMessages,
} from "./helpers";

const stageDraft = () =>
  fireEvent.click(screen.getByRole("button", { name: "把作品与日期汇入草稿" }));

const commitDraft = () =>
  fireEvent.click(screen.getByRole("button", { name: "发送（本地模拟）" }));

describe("草稿 → 确认发送（本地模拟）", () => {
  it("预置动作把选中项+日期汇入 Composer：可移除单项、补文字，确认后才产生消息", () => {
    renderLab();
    stepAll();
    clickOption(/攻壳机动队（1995）/);
    clickOption(/星际牛仔/);
    expect(userMessages()).toHaveLength(0);

    stageDraft();
    const chips = screen.getByTestId("draft-chips");
    expect(within(chips).getByText("候选作品：攻壳机动队（1995）")).toBeTruthy();
    expect(within(chips).getByText("候选作品：星际牛仔")).toBeTruthy();
    expect(within(chips).getByText("观看日期：2026-12-20")).toBeTruthy();
    expect(within(chips).getAllByRole("button")).toHaveLength(3);
    // 草稿不改变卡片选择
    expect(optionChecked(/攻壳机动队（1995）/)).toBe(true);

    // 移除日期单项
    fireEvent.click(screen.getByRole("button", { name: "移除 观看日期：2026-12-20" }));
    expect(within(screen.getByTestId("draft-chips")).getAllByRole("button")).toHaveLength(2);
    expect(
      within(screen.getByTestId("composer")).queryByText("观看日期：2026-12-20"),
    ).toBeNull();

    // 补文字：只在内存草稿中
    const note = screen.getByLabelText("补充文字（仅保存在内存）") as HTMLTextAreaElement;
    fireEvent.change(note, { target: { value: "优先看剧场版" } });
    expect(note.value).toBe("优先看剧场版");

    commitDraft();
    const messages = userMessages();
    expect(messages).toHaveLength(1);
    expect(messages[0].textContent).toContain("优先看剧场版");
    expect(messages[0].textContent).toContain("候选作品：攻壳机动队（1995）");
    expect(messages[0].textContent).toContain("已提交快照");
    expect(messages[0].textContent).not.toContain("观看日期");
    expect(screen.getByTestId("composer-empty")).toBeTruthy();

    // 审计面板：已提交快照（不可变引用）
    const snapshots = screen.getByTestId("committed-snapshots");
    expect(snapshots.textContent).toContain("候选作品：星际牛仔");
    expect(screen.getByText("已提交快照（1）")).toBeTruthy();

    // sessionStorage：只保存已声明选择与快照，自由文本不落盘
    const payload = storagePayload("mock-a") as {
      committed: Record<string, { items: Array<{ label: string }>; note: string }>;
      selections: Record<string, Record<string, Record<string, string[]>>>;
    };
    expect(payload).toBeTruthy();
    const snapshotsPayload = Object.values(payload.committed);
    expect(snapshotsPayload).toHaveLength(1);
    expect(snapshotsPayload[0].note).toBe("");
    expect(JSON.stringify(payload)).not.toContain("优先看剧场版");
    expect(JSON.stringify(payload.selections)).toContain("ghost-1995");
  });

  it("相同来源再改选只更新未提交草稿；已提交消息与快照不可变", () => {
    renderLab();
    stepAll();
    clickOption(/攻壳机动队（1995）/);
    stageDraft();
    commitDraft();
    expect(userMessages()).toHaveLength(1);
    const firstMessageText = userMessages()[0].textContent;

    // 相同来源重新汇入：草稿反映新选择，旧消息不变
    clickOption(/新世纪福音战士 TV/);
    stageDraft();
    const chips = screen.getByTestId("draft-chips");
    expect(within(chips).getByText("候选作品：新世纪福音战士 TV")).toBeTruthy();
    expect(within(chips).getByText("候选作品：攻壳机动队（1995）")).toBeTruthy();

    commitDraft();
    const messages = userMessages();
    expect(messages).toHaveLength(2);
    expect(messages[0].textContent).toBe(firstMessageText);
    expect(messages[0].textContent).not.toContain("新世纪福音战士");
    expect(messages[1].textContent).toContain("新世纪福音战士");
    expect(screen.getByText("已提交快照（2）")).toBeTruthy();
  });

  it("草稿项清空后发送按钮禁用；清空草稿退回空态", () => {
    renderLab();
    stepAll();
    clickOption(/攻壳机动队（1995）/);
    stageDraft();

    fireEvent.click(screen.getByRole("button", { name: "移除 观看日期：2026-12-20" }));
    fireEvent.click(
      screen.getByRole("button", { name: "移除 候选作品：攻壳机动队（1995）" }),
    );
    const send = screen.getByRole("button", { name: "发送（本地模拟）" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    expect(userMessages()).toHaveLength(0);

    clickButton("清空草稿");
    expect(screen.getByTestId("composer-empty")).toBeTruthy();
  });

  it("未选择作品时只汇入已声明默认日期，而不是凭空生成条目", () => {
    renderLab();
    stepAll();
    stageDraft();
    const chips = screen.getByTestId("draft-chips");
    expect(within(chips).getAllByRole("button")).toHaveLength(1);
    expect(within(chips).getByText("观看日期：2026-12-20")).toBeTruthy();
    expect(within(chips).queryByText(/候选作品/)).toBeNull();
    expect(userMessages()).toHaveLength(0);
  });
});
