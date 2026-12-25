import styles from "./SelectorLabel.module.css";
import React from "react";
import { Select, Avatar } from "@lobehub/ui";
import { useRoleStore } from "@/store/useRoleStore";
import presetRoles from "@/store/presetRoles";

interface RoleSelectorProps {
  compact?: boolean;
  value: string; // 当前选中的角色ID
  onChange: (roleId: string) => void; // 回调：返回角色ID
}

export const RoleSelector = ({ value, onChange }: RoleSelectorProps) => {
  // 从 Store 获取所有自定义角色
  const customRoles = useRoleStore((s) => s.customRoles);

  // 合并预设角色和自定义角色
  const allRoles = [...presetRoles, ...customRoles];

  const selected = allRoles.find((role) => role.id === value);

  // 计算可用角色列表
  const availableOptions = allRoles.map((role) => ({
    label: (
      <div className={styles.label}>
        <Avatar avatar={role.avatar} size={16} gap={0} shape="square" />
        <span className={styles.name}>{role.name}</span>
        {role.isPreset && <span className={styles.metadata}>预设</span>}
      </div>
    ),
    value: role.id,
  }));

  return (
    <Select
      value={value}
      options={availableOptions}
      labelRender={() => (
        <div className={styles.selectedLabel} title={selected?.name ?? value}>
          <Avatar
            avatar={selected?.avatar ?? "?"}
            size={16}
            gap={0}
            shape="square"
          />
          <span className={styles.selectedName}>{selected?.name ?? value}</span>
        </div>
      )}
      onChange={onChange}
      // 样式微调，让它看起来像个胶囊
      variant="borderless"
      aria-label="聊天角色"
      aria-description={`当前角色：${allRoles.find((role) => role.id === value)?.name ?? "未选择"}`}
      title={allRoles.find((role) => role.id === value)?.name}
      style={{
        width: "100%",
        minWidth: 0,
        height: 44,
        minHeight: 44,
      }}
      className={`${styles.select} ${styles.roleSelect} hover:bg-[var(--surface-hover)]`}
      styles={{
        content: { whiteSpace: "nowrap", overflow: "hidden" },
        popup: { root: { width: "min(280px, calc(100vw - 32px))" } },
      }}
      popupMatchSelectWidth={false}
      virtual={false}
    />
  );
};
