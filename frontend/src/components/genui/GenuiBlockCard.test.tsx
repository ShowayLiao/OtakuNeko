import { fireEvent, render, screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import {
  consumeQueuedComposerReferences,
  queueComposerReference,
} from "../chat/composerReferenceQueue";
import GenuiBlockCard from "./GenuiBlockCard";
import { getGenuiSelections, clearGenuiAnswerSelections, genuiBlockKey } from "./cardState";
import { GENUI_LINE_PREFIX } from "./schema";
import { validateGenuiLine } from "./validate";

const SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    gap: 8,
    children: [
      { type: "Text", text: "先选一个题材" },
      {
        type: "ChoiceGroup",
        id: "genre",
        label: "题材",
        multiple: false,
        options: [
          { value: "mystery", label: "悬疑" },
          { value: "scifi", label: "科幻" },
        ],
      },
      { type: "DatePicker", id: "date", label: "日期" },
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["genre", "date"],
      },
    ],
  },
};

function fixtureBlock() {
  const result = validateGenuiLine(
    `${GENUI_LINE_PREFIX}${JSON.stringify(SPEC)}`,
  );
  if (!result.ok) throw new Error(`fixture invalid: ${result.error}`);
  return result.block;
}

function renderCard(
  options: Partial<{ interactive: boolean; revisionId: string | null }> = {},
) {
  return render(
    <GenuiBlockCard
      messageId="msg-1"
      revisionId={options.revisionId === undefined ? "rev-1" : options.revisionId}
      blockIndex={0}
      block={fixtureBlock()}
      interactive={options.interactive ?? true}
    />,
  );
}

beforeEach(() => {
  clearGenuiAnswerSelections("msg-1");
  consumeQueuedComposerReferences();
});

describe("GenuiBlockCard", () => {
  it("selects an option and adds the ui_selection references to the composer", () => {
    renderCard();

    fireEvent.click(screen.getByRole("button", { name: "科幻" }));
    const [option] = screen.getAllByTestId("genui-choice-option").filter(
      (node) => node.getAttribute("data-value") === "scifi",
    );
    expect(option.getAttribute("data-selected")).toBe("true");

    fireEvent.click(screen.getByTestId("genui-add-to-draft"));

    const references = consumeQueuedComposerReferences();
    // 「加入输入框」按所有来源一次入队：已选控件产生正式引用，未选/已清空控件
    // 产生空值引用作为撤销信号，避免旧的草稿 chip 残留。
    expect(references).toHaveLength(2);
    expect(references[0]).toMatchObject({
      type: "ui_selection",
      title: "题材",
      subtitle: "科幻",
      target: {
        message_id: "msg-1",
        revision_id: "rev-1",
        block_index: 0,
        control_id: "genre",
        values: ["scifi"],
      },
    });
    expect(references[1]).toMatchObject({
      type: "ui_selection",
      target: { control_id: "date", values: [] },
    });
  });

  it("disables submission without a committed revision id", () => {
    renderCard({ revisionId: null });
    fireEvent.click(screen.getByRole("button", { name: "科幻" }));
    expect(
      (screen.getByTestId("genui-add-to-draft") as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("keeps controls visible but inert for terminal runs", () => {
    renderCard({ interactive: false });
    const options = screen.getAllByTestId("genui-choice-option");
    for (const option of options) {
      expect((option as HTMLButtonElement).disabled).toBe(true);
    }
  });

  it("never mutates selections from the zoom preview dialog when non-interactive", () => {
    renderCard({ interactive: false });
    const blockKey = genuiBlockKey("msg-1", 0);
    fireEvent.click(screen.getByTestId("genui-zoom-open"));

    const dialog = screen.getByTestId("genui-zoom-dialog");
    const scifiBtn = within(dialog).getByRole("button", { name: "科幻" });
    expect((scifiBtn as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(scifiBtn);

    const dateInput = within(dialog).getByLabelText("日期") as HTMLInputElement;
    expect(dateInput.disabled).toBe(true);
    fireEvent.change(dateInput, { target: { value: "2027-01-12" } });

    expect(getGenuiSelections(blockKey)).toEqual({});
  });

  it("opens the zoom preview and closes it with Escape", () => {
    renderCard();
    expect(screen.queryByTestId("genui-zoom-dialog")).toBeNull();
    fireEvent.click(screen.getByTestId("genui-zoom-open"));
    expect(screen.getByTestId("genui-zoom-dialog")).toBeTruthy();
    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("genui-zoom-dialog")).toBeNull();
  });

  it("moves focus into the zoom dialog, traps Tab/Shift+Tab and returns focus on Escape", () => {
    renderCard();
    const trigger = screen.getByTestId("genui-zoom-open");
    trigger.focus();
    fireEvent.click(trigger);

    const dialog = screen.getByTestId("genui-zoom-dialog");
    const close = within(dialog).getByTestId("genui-zoom-close");
    const last = within(dialog).getByRole("button", { name: "加入输入框" });
    expect(document.activeElement).toBe(close);

    // close is the first focusable: Shift+Tab wraps to the last one.
    fireEvent.keyDown(document, { key: "Tab", shiftKey: true });
    expect(document.activeElement).toBe(last);
    // Tab on the last focusable wraps back to the first.
    fireEvent.keyDown(document, { key: "Tab" });
    expect(document.activeElement).toBe(close);

    fireEvent.keyDown(document, { key: "Escape" });
    expect(screen.queryByTestId("genui-zoom-dialog")).toBeNull();
    expect(document.activeElement).toBe(trigger);
  });

  it("keeps the submit button enabled with no selection so empty refs can revoke chips", () => {
    renderCard();
    const add = screen.getByTestId("genui-add-to-draft") as HTMLButtonElement;
    expect(add.disabled).toBe(false);
    expect(add.title).not.toContain("先选择");

    // Selecting then clearing again still allows an explicit revocation click.
    const date = screen.getByTestId("genui-date-input") as HTMLInputElement;
    fireEvent.change(date, { target: { value: "2027-01-12" } });
    expect(date.value).toBe("2027-01-12");
    fireEvent.change(date, { target: { value: "" } });
    expect(date.value).toBe("");
    expect(add.disabled).toBe(false);
    fireEvent.click(add);
    const references = consumeQueuedComposerReferences();
    expect(references).toHaveLength(2);
    for (const reference of references) {
      expect(reference.target).toMatchObject({ values: [] });
    }
  });

  it("keeps the composer queue untouched when only reading the card", () => {
    renderCard();
    fireEvent.click(screen.getByRole("button", { name: "悬疑" }));
    expect(consumeQueuedComposerReferences()).toHaveLength(0);
    queueComposerReference({
      id: "external",
      type: "quote",
      target: {
        message_id: "m",
        revision_id: "r",
        selected_text: "x",
        range: { start: 0, end: 1 },
      },
    });
    expect(consumeQueuedComposerReferences()).toHaveLength(1);
  });
});
