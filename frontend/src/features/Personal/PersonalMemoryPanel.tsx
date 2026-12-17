"use client";

import { theme } from "antd";

import type { PersonalSettingsController } from "./usePersonalSettingsController";
import { PersonalLearningMemorySection } from "./PersonalLearningMemorySection";
import { PersonalNoteSection } from "./PersonalNoteSection";
import { PersonalPreferenceSection } from "./PersonalPreferenceSection";

export function PersonalMemoryPanel({
  controller,
}: {
  controller: PersonalSettingsController;
}) {
  const { token } = theme.useToken();
  const { memoryFeedback } = controller;

  return (
    <div
      role="tabpanel"
      id="personalization-panel-memory"
      aria-labelledby="personalization-tab-memory"
      className="space-y-5"
    >
      {memoryFeedback ? (
        <p
          role="status"
          className="m-0 mb-3 text-[13px]"
          style={{
            color:
              memoryFeedback.kind === "error"
                ? token.colorError
                : memoryFeedback.kind === "warning"
                  ? token.colorWarning
                  : token.colorSuccess,
          }}
        >
          {memoryFeedback.text}
        </p>
      ) : null}
      <div className="space-y-5">
        <PersonalPreferenceSection controller={controller} />
        <PersonalNoteSection controller={controller} />
        <PersonalLearningMemorySection controller={controller} />
      </div>
    </div>
  );
}
