"use client";

import { useState } from "react";
import { Popover } from "antd";
import {
  Check,
  ChevronDown,
  ShieldAlert,
  ShieldCheck,
  ShieldOff,
} from "lucide-react";
import type { PermissionMode } from "@/services/agent/client";
import styles from "./PermissionSelector.module.css";

const LABELS: Record<PermissionMode, string> = {
  manual: "手动审批",
  auto: "自动审批",
  full_access: "完全允许",
};

const HINTS: Record<PermissionMode, string> = {
  manual: "需要授权的操作由你确认",
  auto: "由 AI 判断操作风险，必要时请求你的确认",
  full_access:
    "仅对下一条消息生效，自动执行常规操作（高风险删除与第三方 MCP 仍需确认）",
};

const ICONS = {
  manual: ShieldCheck,
  auto: ShieldAlert,
  full_access: ShieldOff,
} as const;

const MODES = Object.keys(LABELS) as PermissionMode[];

interface PermissionSelectorProps {
  /** 下一次发送时生效的权限模式；Run 进行中修改只影响下一轮。 */
  value: PermissionMode;
  onChange: (mode: PermissionMode) => void;
}

/**
 * Permission mode picker rendered inside the composer toolbar.
 *
 * The backend keeps the admitted snapshot of the running Run and the selection
 * for the next Run as two states; the composer only ever shows the selection for
 * the next Run so "新 Run / 当前 Run" 的工程语义不会泄漏到聊天界面。Run 进行中
 * 仍然可以修改，但只影响下一次发送。
 */
export const PermissionSelector = ({
  value,
  onChange,
}: PermissionSelectorProps) => {
  const [open, setOpen] = useState(false);
  const TriggerIcon = ICONS[value];

  return (
    <Popover
      trigger="click"
      placement="top"
      arrow={false}
      autoAdjustOverflow
      open={open}
      onOpenChange={setOpen}
      content={
        <div className={styles.menu}>
          <div className={styles.heading}>权限模式</div>
          <div role="menu" aria-label="权限模式">
            {MODES.map((mode) => {
              const Icon = ICONS[mode];
              const selected = mode === value;
              return (
                <button
                  key={mode}
                  type="button"
                  role="menuitemradio"
                  aria-checked={selected}
                  className={`${styles.option} ${
                    selected ? styles.selected : ""
                  }`}
                  onClick={() => {
                    setOpen(false);
                    onChange(mode);
                  }}
                >
                  <Icon
                    size={16}
                    aria-hidden="true"
                    className={styles.optionIcon}
                  />
                  <span className={styles.optionText}>
                    <span className={styles.optionLabel}>{LABELS[mode]}</span>
                    <span className={styles.optionHint}>{HINTS[mode]}</span>
                  </span>
                  {/* 未选中时保留勾选位置，三行文字的宽度保持一致。 */}
                  <Check
                    size={15}
                    aria-hidden="true"
                    className={`${styles.optionCheck} ${
                      selected ? "" : styles.optionCheckHidden
                    }`}
                  />
                </button>
              );
            })}
          </div>
          <div className={styles.footer}>
            权限模式在下一次发送消息时生效；完全允许仅生效一轮后自动恢复。
          </div>
        </div>
      }
    >
      <button
        type="button"
        className={styles.trigger}
        aria-label="权限模式"
        aria-haspopup="menu"
        aria-expanded={open}
        title={`权限模式：${LABELS[value]}（下一次发送时生效）`}
      >
        <TriggerIcon size={16} aria-hidden="true" className={styles.icon} />
        <span className={styles.label}>{LABELS[value]}</span>
        <ChevronDown size={14} aria-hidden="true" className={styles.chevron} />
      </button>
    </Popover>
  );
};
