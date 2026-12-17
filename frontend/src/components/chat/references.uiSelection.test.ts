import { describe, expect, it } from "vitest";

import type { AgentUiSelectionReferenceTarget } from "@/services/agent/client";
import type { ComposerReference } from "./references";
import {
  composerReferenceView,
  referenceDisplayOf,
  referenceTargetKey,
  referenceTitleOf,
  referenceTypeLabel,
  toAgentReferences,
} from "./references";

function uiSelectionReference(
  values: string[] = ["scifi"],
  subtitle = "科幻",
): ComposerReference {
  return {
    id: "ref-ui-selection",
    type: "ui_selection",
    target: {
      message_id: "entry-assistant",
      revision_id: "rev-assistant",
      block_index: 2,
      control_id: "genre",
      values,
    },
    title: "题材",
    subtitle,
  };
}

describe("references — ui_selection branch", () => {
  it("labels the interactive-card reference type", () => {
    expect(referenceTypeLabel("ui_selection")).toBe("交互卡片");
  });

  it("falls back to the selected values as the title for history views", () => {
    expect(
      referenceTitleOf("ui_selection", {
        message_id: "entry-assistant",
        revision_id: "rev-assistant",
        block_index: 2,
        control_id: "genre",
        values: ["scifi", "mystery"],
      }),
    ).toBe("scifi、mystery");
  });

  it("keeps the composer target so the chip can be re-opened and sent", () => {
    const view = composerReferenceView(uiSelectionReference());
    expect(view).toMatchObject({
      id: "ref-ui-selection",
      type: "ui_selection",
      available: true,
      title: "题材",
      subtitle: "科幻",
      target: {
        message_id: "entry-assistant",
        block_index: 2,
        control_id: "genre",
        values: ["scifi"],
      },
    });

    const display = referenceDisplayOf(uiSelectionReference());
    expect(display).toMatchObject({
      reference_id: "ref-ui-selection",
      type: "ui_selection",
      title: "题材",
      subtitle: "科幻",
    });
  });

  it("serializes the selection target to the agent reference wire shape", () => {
    const [sent] = toAgentReferences([uiSelectionReference()]);
    expect(sent).toMatchObject({
      id: "ref-ui-selection",
      type: "ui_selection",
      target: {
        message_id: "entry-assistant",
        revision_id: "rev-assistant",
        block_index: 2,
        control_id: "genre",
        values: ["scifi"],
      },
    });
  });

  it("distinguishes selections of the same control on different messages", () => {
    const first = referenceTargetKey(uiSelectionReference());
    const second = referenceTargetKey({
      ...uiSelectionReference(),
      target: {
        ...(uiSelectionReference().target as AgentUiSelectionReferenceTarget),
        message_id: "other",
      },
    });
    expect(first).not.toBe(second);
  });
});
