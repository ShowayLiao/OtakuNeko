"use client";

import { useState } from "react";
import Link from "next/link";
import { Button, Radio } from "antd";
import { Info, RotateCcw, Sparkles } from "lucide-react";
import {
  resetGenuiPreferences,
  setGenuiPreferences,
  useGenuiPreferences,
  type GenuiDensity,
  type GenuiDefaultLayout,
  type GenuiDisplayMode,
  type GenuiImages,
  type GenuiPreferences,
} from "@/components/rich/preferences";
import {
  SettingsPanel,
  SettingsRow,
  SettingsSection,
  SettingsSwitch,
} from "./components/SettingsPrimitives";
import styles from "./GenuiSettings.module.css";

const DISPLAY_MODE_OPTIONS: ReadonlyArray<{ label: string; value: GenuiDisplayMode }> = [
  { label: "自动（模型决定）", value: "auto" },
  { label: "纯文本", value: "text" },
];

const DENSITY_OPTIONS: ReadonlyArray<{ label: string; value: GenuiDensity }> = [
  { label: "紧凑", value: "compact" },
  { label: "标准", value: "standard" },
  { label: "宽松", value: "cozy" },
];

const IMAGES_OPTIONS: ReadonlyArray<{ label: string; value: GenuiImages }> = [
  { label: "显示", value: "on" },
  { label: "不显示", value: "off" },
];

const LAYOUT_OPTIONS: ReadonlyArray<{ label: string; value: GenuiDefaultLayout }> = [
  { label: "网格", value: "grid" },
  { label: "轮播", value: "carousel" },
  { label: "列表", value: "list" },
];

const DISPLAY_MODE_LABELS: Record<GenuiDisplayMode, string> = {
  auto: "自动",
  text: "纯文本",
};

const DENSITY_LABELS: Record<GenuiDensity, string> = {
  compact: "紧凑",
  standard: "标准",
  cozy: "宽松",
};

const IMAGES_LABELS: Record<GenuiImages, string> = {
  on: "显示",
  off: "不显示",
};

const LAYOUT_LABELS: Record<GenuiDefaultLayout, string> = {
  grid: "网格",
  carousel: "轮播",
  list: "列表",
};

interface ChoiceRowProps {
  title: string;
  description: string;
  value: string;
  options: ReadonlyArray<{ label: string; value: string }>;
  disabled: boolean;
  testId: string;
  onChange: (value: string) => void;
}

/** 单选设置行：分段选择器在窄屏落到说明下方，避免挤压文案。 */
function ChoiceRow({
  title,
  description,
  value,
  options,
  disabled,
  testId,
  onChange,
}: ChoiceRowProps) {
  return (
    <div className={styles.choiceRow}>
      <div className={styles.choiceCopy}>
        <div className={styles.choiceTitle}>{title}</div>
        <p className={styles.choiceDescription}>{description}</p>
      </div>
      <div className={styles.choiceControl}>
        <div className={styles.segmented}>
          <Radio.Group
            aria-label={title}
            data-testid={testId}
            value={value}
            disabled={disabled}
            onChange={(event) => onChange(event.target.value as string)}
          >
            {options.map((option) => (
              <Radio.Button key={option.value} value={option.value}>
                {option.label}
              </Radio.Button>
            ))}
          </Radio.Group>
        </div>
      </div>
    </div>
  );
}

/**
 * GenUI 显示设置（仅前端偏好）。
 *
 * 这里只修改本设备的富内容展示方式，不配置模型能力、Prompt 或 Provider 密钥；
 * 服务端 GenUI 能力始终可用，外部数据源在「插件与 MCP」中管理。
 */
export function GenuiSettings() {
  const prefs = useGenuiPreferences();
  const [notice, setNotice] = useState<string | null>(null);

  const update = (patch: Partial<GenuiPreferences>) => {
    setGenuiPreferences(patch);
    setNotice(null);
  };

  const restoreDefaults = () => {
    resetGenuiPreferences();
    setNotice("已恢复默认显示设置。");
  };

  const choicesDisabled = !prefs.enabled;

  const summaryItems = [
    { label: "总开关", value: prefs.enabled ? "已启用" : "已关闭" },
    { label: "展示模式", value: DISPLAY_MODE_LABELS[prefs.displayMode] },
    { label: "卡片密度", value: DENSITY_LABELS[prefs.density] },
    { label: "图片", value: IMAGES_LABELS[prefs.images] },
    { label: "卡片动画", value: prefs.animations ? "已启用" : "已关闭" },
    { label: "默认布局", value: LAYOUT_LABELS[prefs.defaultLayout] },
  ];

  return (
    <div data-testid="genui-settings">
      <SettingsSection
        title="显示总开关"
        description="仅影响本设备的富内容展示；不会修改服务端 GenUI 能力、模型配置或数据源配置。"
      >
        <SettingsPanel>
          <div className={styles.masterRow}>
            <span className={styles.masterIcon} aria-hidden="true">
              <Sparkles size={18} />
            </span>
            <div className={styles.masterCopy}>
              <div className={styles.masterTitle}>启用 GenUI 富内容</div>
              <p className={styles.masterDescription}>
                关闭后消息按纯文本显示，服务端能力不变。
              </p>
            </div>
            <SettingsSwitch
              aria-label="启用 GenUI 富内容"
              data-testid="genui-enabled"
              checked={prefs.enabled}
              onChange={(checked) => update({ enabled: checked })}
            />
          </div>
          {!prefs.enabled && (
            <p
              role="status"
              data-testid="genui-disabled-hint"
              className={styles.disabledHint}
            >
              <Info size={14} aria-hidden="true" className={styles.hintIcon} />
              <span>GenUI 已关闭：所有消息按纯文本显示，服务端 GenUI 能力不受影响。</span>
            </p>
          )}
        </SettingsPanel>
      </SettingsSection>

      <SettingsSection
        title="展示方式"
        description="修改后立即保存在本设备并生效，无需保存按钮。"
      >
        <SettingsPanel>
          <ChoiceRow
            title="展示模式"
            description="自动时由模型与消息内容决定是否使用富内容；纯文本始终按普通文本显示。"
            value={prefs.displayMode}
            options={DISPLAY_MODE_OPTIONS}
            disabled={choicesDisabled}
            testId="genui-display-mode"
            onChange={(value) => update({ displayMode: value as GenuiDisplayMode })}
          />
          <ChoiceRow
            title="卡片密度"
            description="控制卡片内边距与信息密度。"
            value={prefs.density}
            options={DENSITY_OPTIONS}
            disabled={choicesDisabled}
            testId="genui-density"
            onChange={(value) => update({ density: value as GenuiDensity })}
          />
          <ChoiceRow
            title="图片"
            description="控制富内容中的封面与配图；关闭后只显示文字摘要。"
            value={prefs.images}
            options={IMAGES_OPTIONS}
            disabled={choicesDisabled}
            testId="genui-images"
            onChange={(value) => update({ images: value as GenuiImages })}
          />
          <ChoiceRow
            title="默认布局"
            description="用于模型未指定布局时的卡片排列方式。"
            value={prefs.defaultLayout}
            options={LAYOUT_OPTIONS}
            disabled={choicesDisabled}
            testId="genui-default-layout"
            onChange={(value) => update({ defaultLayout: value as GenuiDefaultLayout })}
          />
          <SettingsRow
            className={styles.switchRow}
            title="卡片动画"
            description="设备开启「减少动态效果」时优先遵循系统设置。"
            control={
              <SettingsSwitch
                aria-label="启用卡片动画"
                data-testid="genui-animations"
                checked={prefs.animations}
                disabled={choicesDisabled}
                onChange={(checked) => update({ animations: checked })}
              />
            }
          />
        </SettingsPanel>
      </SettingsSection>

      <SettingsSection
        title="当前生效值"
        description="以下偏好保存在本设备浏览器中（nkn:genui:prefs:v1）。"
      >
        <SettingsPanel>
          <dl data-testid="genui-current-values" className={styles.summaryGrid}>
            {summaryItems.map((item) => (
              <div key={item.label} className={styles.summaryItem}>
                <dt className={styles.summaryLabel}>{item.label}</dt>
                <dd className={styles.summaryValue}>{item.value}</dd>
              </div>
            ))}
          </dl>
          <div className={styles.resetRow}>
            <div className={styles.resetCopy}>
              <p className={styles.resetTitle}>恢复默认显示设置</p>
              <p className={styles.resetDescription}>
                将总开关、展示模式、卡片密度、图片、动画与默认布局恢复为默认值；只影响本设备，不会删除聊天记录或服务端数据。
              </p>
              {notice && (
                <p role="status" data-testid="genui-notice" className={styles.notice}>
                  {notice}
                </p>
              )}
            </div>
            <Button
              data-testid="genui-reset"
              icon={<RotateCcw size={14} aria-hidden="true" />}
              onClick={restoreDefaults}
            >
              恢复默认
            </Button>
          </div>
        </SettingsPanel>
      </SettingsSection>

      <p className={styles.footnote}>
        此处不会修改服务端 GenUI 能力或 Provider 配置；外部数据源请前往{" "}
        <Link href="/console/integrations" className={styles.footnoteLink}>
          「插件与 MCP」管理外部数据源
        </Link>
        。
      </p>
    </div>
  );
}
