"use client";

import type { TooltipPlacement } from "antd/es/tooltip";
import { useFeatureStore } from "@/stores/useFeatureStore";
import {
  getHelpContent,
  HELP_FIELD_LABELS,
  type HelpContentEntry,
  type HelpContentFields,
  type HelpDeploymentMode,
  type HelpTopicId,
} from "../helpContent";
import { SettingsHelpButton } from "./SettingsPrimitives";

const DEFAULT_POPOVER_FIELDS: ReadonlyArray<Exclude<keyof HelpContentFields, "title">> = [
  "purpose",
  "required",
  "whereToGet",
  "howToFill",
  "successCriteria",
  "costAndQuota",
  "failureGuidance",
  "howToRevoke",
];

export interface HelpEntryDetailsProps {
  entry: HelpContentEntry;
  fields?: ReadonlyArray<Exclude<keyof HelpContentFields, "title">>;
  compact?: boolean;
}

/**
 * 结构化帮助条目渲染组件：供设置问号弹窗、对话内卡片与后续 `setup_help` 复用。
 */
export function HelpEntryDetails({
  entry,
  fields = DEFAULT_POPOVER_FIELDS,
  compact = false,
}: HelpEntryDetailsProps) {
  return (
    <dl
      data-testid={`help-entry-${entry.topicId}`}
      className={compact ? "m-0 flex flex-col gap-1.5" : "m-0 flex flex-col gap-2"}
    >
      {fields.map((field) => (
        <div key={field} className="m-0">
          <dt
            className="text-[11.5px] font-medium"
            style={{ color: "var(--ds-text-primary)" }}
          >
            {HELP_FIELD_LABELS[field]}
          </dt>
          <dd
            className="m-0 mt-0.5 text-[12px] leading-5"
            style={{ color: "var(--ds-text-secondary)" }}
          >
            {entry[field]}
          </dd>
        </div>
      ))}
    </dl>
  );
}

export interface SettingsTopicHelpButtonProps {
  topicId: HelpTopicId;
  deploymentMode?: HelpDeploymentMode;
  fields?: ReadonlyArray<Exclude<keyof HelpContentFields, "title">>;
  ariaLabel?: string;
  placement?: TooltipPlacement;
  className?: string;
  testId?: string;
}

/**
 * 绑定共享帮助源（`helpContent.ts`）的问号帮助按钮。
 */
export function SettingsTopicHelpButton({
  topicId,
  deploymentMode,
  fields,
  ariaLabel,
  placement = "top",
  className,
  testId,
}: SettingsTopicHelpButtonProps) {
  const storeDeploymentMode = useFeatureStore(
    (s) => s.snapshot?.capabilities?.deployment_mode,
  );
  const resolvedMode = deploymentMode ?? storeDeploymentMode;
  const entry = getHelpContent(topicId, resolvedMode);

  return (
    <SettingsHelpButton
      topicId={topicId}
      title={entry.title}
      content={
        <div className="max-h-[320px] overflow-y-auto pr-1">
          <HelpEntryDetails entry={entry} fields={fields} compact />
        </div>
      }
      ariaLabel={ariaLabel ?? `查看「${entry.title}」帮助说明`}
      placement={placement}
      className={className}
      testId={testId}
    />
  );
}
