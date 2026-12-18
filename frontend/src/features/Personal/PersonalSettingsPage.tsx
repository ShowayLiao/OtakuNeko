"use client";

import { PersonalActivityPanel } from "./PersonalActivityPanel";
import { PersonalLearningPanel } from "./PersonalLearningPanel";
import { PersonalMemoryPanel } from "./PersonalMemoryPanel";
import {
  usePersonalSettingsController,
  type PersonalSettingsTab,
} from "./usePersonalSettingsController";

const TABS: ReadonlyArray<readonly [PersonalSettingsTab, string]> = [
  ["memory", "记忆管理"],
  ["learning", "学习设置"],
  ["activity", "活动记录"],
];

export function PersonalSettingsPage() {
  const controller = usePersonalSettingsController();
  const { activeTab, setActiveTab } = controller;

  return (
    <div className="space-y-5">
      <div
        role="tablist"
        aria-label="记忆与个性化"
        className="flex max-w-full gap-6 overflow-x-auto border-b"
        style={{ borderColor: "var(--border-subtle)" }}
      >
        {TABS.map(([key, label]) => (
          <button
            key={key}
            id={`personalization-tab-${key}`}
            type="button"
            role="tab"
            aria-selected={activeTab === key}
            aria-controls={`personalization-panel-${key}`}
            tabIndex={activeTab === key ? 0 : -1}
            onClick={() => {
              setActiveTab(key);
              const url = new URL(window.location.href);
              url.searchParams.set("tab", key);
              window.history.replaceState(window.history.state, "", url);
            }}
            onKeyDown={(event) => {
              const keys = TABS.map(([tabKey]) => tabKey);
              const index = keys.indexOf(key);
              const next =
                event.key === "ArrowRight"
                  ? keys[(index + 1) % keys.length]
                  : event.key === "ArrowLeft"
                    ? keys[(index + keys.length - 1) % keys.length]
                    : event.key === "Home"
                      ? keys[0]
                      : event.key === "End"
                        ? keys[keys.length - 1]
                        : null;
              if (next) {
                event.preventDefault();
                setActiveTab(next);
                const url = new URL(window.location.href);
                url.searchParams.set("tab", next);
                window.history.replaceState(window.history.state, "", url);
                requestAnimationFrame(() =>
                  document
                    .getElementById(`personalization-tab-${next}`)
                    ?.focus(),
                );
              }
            }}
            className="shrink-0 border-b-2 px-1 pb-3 text-sm font-medium transition-colors focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2"
            style={{
              borderColor:
                activeTab === key ? "var(--color-primary)" : "transparent",
              color:
                activeTab === key
                  ? "var(--text-primary)"
                  : "var(--text-secondary)",
            }}
          >
            {label}
          </button>
        ))}
      </div>
      {activeTab === "memory" ? (
        <PersonalMemoryPanel controller={controller} />
      ) : null}
      {activeTab === "learning" ? (
        <PersonalLearningPanel controller={controller} />
      ) : null}
      {activeTab === "activity" ? (
        <PersonalActivityPanel controller={controller} />
      ) : null}
    </div>
  );
}
