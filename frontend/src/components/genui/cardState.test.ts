import { beforeEach, describe, expect, it } from "vitest";

import type {
  AgentReferenceItem,
  AgentUiSelectionReferenceTarget,
} from "@/services/agent/client";
import {
  buildUiSelectionReferences,
  clearGenuiAnswerSelections,
  clearGenuiSelectionsForReferences,
  genuiBlockKey,
  genuiControlLabel,
  genuiControlValuesLabel,
  getGenuiSelections,
  setGenuiControlValues,
  uiSelectionTargetKey,
} from "./cardState";
import { GENUI_LINE_PREFIX } from "./schema";
import { validateGenuiLine } from "./validate";

const SPEC = {
  specVersion: 1,
  root: {
    type: "Stack",
    children: [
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

beforeEach(() => {
  clearGenuiAnswerSelections("msg-1");
});

describe("genui selection store", () => {
  it("keeps selections scoped to message + block and normalizes values", () => {
    const key = genuiBlockKey("msg-1", 0);
    setGenuiControlValues(key, "genre", ["scifi", "scifi", ""]);
    expect(getGenuiSelections(key)).toEqual({ genre: ["scifi"] });
    expect(getGenuiSelections(genuiBlockKey("msg-1", 1))).toEqual({});

    setGenuiControlValues(key, "genre", []);
    expect(getGenuiSelections(key)).toEqual({});
  });

  it("clears only the blocks referenced by submitted selections", () => {
    const first = genuiBlockKey("msg-1", 0);
    const second = genuiBlockKey("msg-1", 1);
    setGenuiControlValues(first, "genre", ["scifi"]);
    setGenuiControlValues(second, "genre", ["mystery"]);

    const reference: AgentReferenceItem = {
      id: "ref-1",
      type: "ui_selection",
      target: {
        message_id: "msg-1",
        revision_id: "rev-1",
        block_index: 0,
        control_id: "genre",
        values: ["scifi"],
      },
    };
    clearGenuiSelectionsForReferences([reference]);
    expect(getGenuiSelections(first)).toEqual({});
    expect(getGenuiSelections(second)).toEqual({ genre: ["mystery"] });
  });
});

describe("buildUiSelectionReferences", () => {
  it("builds one reference per selected control with human-readable labels", () => {
    const block = fixtureBlock();
    const references = buildUiSelectionReferences({
      messageId: "msg-1",
      revisionId: "rev-1",
      blockIndex: 2,
      block,
      controlIds: ["genre", "date", "missing"],
      selections: { genre: ["scifi"], date: ["2026-05-20"] },
    });

    expect(references).toHaveLength(2);
    expect(references[0]).toMatchObject({
      type: "ui_selection",
      title: "题材",
      subtitle: "科幻",
      target: {
        message_id: "msg-1",
        revision_id: "rev-1",
        block_index: 2,
        control_id: "genre",
        values: ["scifi"],
      },
    });
    expect(references[1]).toMatchObject({
      type: "ui_selection",
      title: "日期",
      subtitle: "2026-05-20",
      target: { control_id: "date", values: ["2026-05-20"] },
    });
    // Stable identity lets a regenerated card replace its own stale reference.
    expect(
      uiSelectionTargetKey(
        references[0].target as AgentUiSelectionReferenceTarget,
      ),
    ).toBe("msg-1:2:genre");
  });

  it("emits an empty reference for a cleared control so the composer can revoke it", () => {
    const block = fixtureBlock();
    const references = buildUiSelectionReferences({
      messageId: "msg-1",
      revisionId: "rev-1",
      blockIndex: 0,
      block,
      controlIds: ["genre"],
      selections: { date: ["2026-05-20"] },
    });
    expect(references).toHaveLength(1);
    expect(references[0]).toMatchObject({
      type: "ui_selection",
      target: { control_id: "genre", values: [] },
    });
    expect(genuiControlValuesLabel(block.controls.get("genre")!, ["mystery", "scifi"])).toBe(
      "悬疑、科幻",
    );
    expect(genuiControlLabel(block.controls.get("date")!)).toBe("日期");
  });

  it("shares one block scope between the streaming draft id and the committed entry id", () => {
    expect(genuiBlockKey("assistant-runB", 0)).toBe(
      genuiBlockKey("runB:assistant", 0),
    );
    setGenuiControlValues(genuiBlockKey("assistant-runB", 0), "genre", ["scifi"]);
    expect(getGenuiSelections(genuiBlockKey("runB:assistant", 0))).toEqual({
      genre: ["scifi"],
    });
  });
});
