import { render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import {
  resetGenuiPreferences,
  setGenuiPreferences,
} from "@/components/rich/preferences";
import GenuiAnswerParts from "./GenuiParts";
import { clearGenuiAnswerSelections } from "./cardState";
import { GENUI_LINE_PREFIX } from "./schema";

const SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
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
      {
        type: "Button",
        label: "加入输入框",
        action: "addSelectionToComposer",
        sources: ["genre"],
      },
    ],
  },
};

const BLOCK_LINE = `${GENUI_LINE_PREFIX}${JSON.stringify(SPEC)}`;

function renderParts(
  content: string,
  options: Partial<{
    enabled: boolean;
    streaming: boolean;
    interactive: boolean;
    available: boolean;
  }> = {},
) {
  clearGenuiAnswerSelections("msg-1");
  return render(
    <GenuiAnswerParts
      messageId="msg-1"
      revisionId="rev-1"
      content={content}
      enabled={options.enabled ?? true}
      streaming={options.streaming ?? false}
      interactive={options.interactive ?? true}
      available={options.available ?? true}
    />,
  );
}

beforeEach(() => {
  resetGenuiPreferences();
});

describe("GenuiAnswerParts", () => {
  it("renders paragraphs and the card in source order", () => {
    const { container } = renderParts(
      `今天想聊点什么？\n${BLOCK_LINE}\n选好告诉我。`,
    );

    const markup = container.innerHTML;
    expect(screen.getAllByTestId("genui-block")).toHaveLength(1);
    const before = markup.indexOf("今天想聊点什么？");
    const card = markup.indexOf('data-testid="genui-block"');
    const after = markup.indexOf("选好告诉我。");
    expect(before).toBeGreaterThan(-1);
    expect(card).toBeGreaterThan(before);
    expect(after).toBeGreaterThan(card);
  });

  it("keeps the raw marker as plain text when the message is not UI-capable", () => {
    const { container } = renderParts(`正文\n${BLOCK_LINE}`, { enabled: false });
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
    expect(container.textContent).toContain(":::otaku-ui-v1");
  });

  it("degrades an invalid block to a fixed prompt without dropping surrounding text", () => {
    const { container } = renderParts(
      `前言\n${GENUI_LINE_PREFIX}{"specVersion":1,}\n后记`,
    );
    expect(screen.getAllByTestId("genui-fallback")).toHaveLength(1);
    expect(screen.getByTestId("genui-fallback").textContent).toContain(
      "交互卡片内容无法显示",
    );
    expect(container.textContent).toContain("前言");
    expect(container.textContent).toContain("后记");
    expect(container.textContent).not.toContain("invalid_json");
  });

  it("shows a placeholder for an unterminated streaming block line", () => {
    renderParts(`前言\n${GENUI_LINE_PREFIX}{"specVersion":1,"root":`, {
      streaming: true,
    });
    expect(screen.getAllByTestId("genui-pending")).toHaveLength(1);
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
  });

  it("renders an existing card read-only when the run can no longer be submitted", () => {
    renderParts(BLOCK_LINE, { interactive: false });
    const options = screen.getAllByTestId("genui-choice-option");
    expect(options).toHaveLength(2);
    for (const option of options) {
      expect((option as HTMLButtonElement).disabled).toBe(true);
    }
    expect(
      (screen.getByTestId("genui-add-to-draft") as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it("available=false 时把 v1 卡片降级为可读摘要，不渲染卡片/JSON/协议行", () => {
    const { container } = renderParts(`前言\n${BLOCK_LINE}\n后记`, {
      available: false,
    });
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
    const projections = screen.getAllByTestId("genui-text-projection");
    expect(projections).toHaveLength(1);
    const summary = projections[0].textContent ?? "";
    for (const label of ["先选一个题材", "题材", "悬疑", "科幻", "加入输入框"]) {
      expect(summary).toContain(label);
    }
    expect(container.textContent).toContain("前言");
    expect(container.textContent).toContain("后记");
    expect(container.textContent).not.toContain(":::otaku-ui");
    expect(container.textContent).not.toContain("specVersion");
    expect(container.textContent).not.toContain('"options"');
    expect(container.textContent).not.toContain('"value"');
  });

  it("关闭本地总开关或选择纯文本模式后 v1 卡片也走可读摘要", () => {
    setGenuiPreferences({ enabled: false });
    const masterOff = renderParts(BLOCK_LINE);
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
    expect(screen.getByTestId("genui-text-projection").textContent).toContain("悬疑");
    expect(masterOff.container.textContent).not.toContain("specVersion");
    masterOff.unmount();

    resetGenuiPreferences();
    setGenuiPreferences({ displayMode: "text" });
    const plainMode = renderParts(BLOCK_LINE);
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
    expect(screen.getByTestId("genui-text-projection").textContent).toContain("加入输入框");
    expect(plainMode.container.textContent).not.toContain(":::otaku-ui-v1");
  });

  it("降级时流式未闭合行仍保留 pending 占位而非原文", () => {
    renderParts(`前言\n${GENUI_LINE_PREFIX}{"specVersion":1,"root":`, {
      streaming: true,
      available: false,
    });
    expect(screen.getAllByTestId("genui-pending")).toHaveLength(1);
    expect(screen.queryAllByTestId("genui-block")).toHaveLength(0);
  });
});
