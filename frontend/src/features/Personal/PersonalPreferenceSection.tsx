"use client";

import { useState } from "react";
import { Button, Dropdown, Input, Modal, Spin, theme } from "antd";
import { ChevronDown, MoreHorizontal } from "lucide-react";

import type { PersonalSettingsController } from "./usePersonalSettingsController";
import styles from "./PersonalSettingsPage.module.css";

export function PersonalPreferenceSection({
  controller,
}: {
  controller: PersonalSettingsController;
}) {
  const { token } = theme.useToken();
  const [expanded, setExpanded] = useState(true);
  const {
    memoriesLoading,
    memoriesError,
    loadMemories,
    preferences,
    memoryAction,
    openMemoryMenuId,
    setOpenMemoryMenuId,
    preferenceDialogOpen,
    setPreferenceDialogOpen,
    editingPreferenceId,
    setEditingPreferenceId,
    preferenceDraft,
    setPreferenceDraft,
    handleForgetMemory,
    handleCreatePreference,
    handleSavePreference,
  } = controller;

  const hasItems = preferences.length > 0;
  const overviewText = memoriesLoading
    ? "正在读取…"
    : memoriesError
      ? null
      : hasItems
        ? `共 ${preferences.length} 条 · 在新对话中优先参考`
        : "暂无偏好";

  return (
    <section
      aria-label="基本偏好管理"
      data-testid="personal-overview-preferences"
      className="px-5 py-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-2">
            <h3
              className="m-0 text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              基本偏好
            </h3>
            {overviewText ? (
              <span
                className="text-[13px]"
                style={{ color: "var(--text-secondary)" }}
              >
                {overviewText}
              </span>
            ) : null}
          </div>
          {hasItems ? null : (
            <p
              className="m-0 mt-0.5 text-[12.5px]"
              style={{ color: "var(--text-tertiary)" }}
            >
              在新的对话中优先参考这些信息。
            </p>
          )}
        </div>
        <div className="flex shrink-0 items-center gap-2">
          {hasItems ? (
            <Button
              size="small"
              type="text"
              aria-expanded={expanded}
              onClick={() => setExpanded((value) => !value)}
              icon={
                <ChevronDown
                  size={14}
                  aria-hidden="true"
                  style={{
                    transform: expanded ? "rotate(180deg)" : undefined,
                    transition: "transform 120ms ease",
                  }}
                />
              }
            >
              {expanded ? "收起" : "管理"}
            </Button>
          ) : null}
          <Button
            size="small"
            type="primary"
            disabled={memoryAction !== null}
            onClick={() => {
              setEditingPreferenceId(null);
              setPreferenceDraft({ topic: "", preference: "" });
              setPreferenceDialogOpen(true);
            }}
          >
            + 添加偏好
          </Button>
        </div>
      </div>

      {memoriesLoading ? (
        <div className="mt-3 flex items-center gap-2">
          <Spin size="small" />
        </div>
      ) : memoriesError ? (
        <div className="mt-3 flex flex-wrap items-center gap-3">
          <span className="text-[13px]" style={{ color: token.colorError }}>
            记忆加载失败：{memoriesError}
          </span>
          <Button size="small" onClick={() => void loadMemories()}>
            重试
          </Button>
        </div>
      ) : hasItems && expanded ? (
        <ul className="m-0 mt-3 flex list-none flex-wrap items-start gap-2 p-0">
          {preferences.map((memory) => {
            const topic = memory.payload.topic ?? "偏好";
            const preference = memory.payload.preference ?? "";
            return (
              <li
                key={memory.memory_id}
                className={`${styles.memoryItemCard} group relative w-fit max-w-full flex-none rounded-[9px] border px-3 py-2 transition-colors hover:bg-[var(--surface-hover)] focus-within:bg-[var(--surface-hover)]`}
                data-menu-open={openMemoryMenuId === memory.memory_id}
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <div className="flex min-w-0 flex-wrap items-baseline gap-x-2 gap-y-1 pr-7 text-[13px] leading-5">
                  <span className="text-[var(--text-secondary)]">{topic}</span>
                  <span className="whitespace-pre-wrap break-words text-[var(--text-primary)]">
                    {preference}
                  </span>
                  {memory.assertion_origin === "model_inference" ? (
                    <span className="basis-full text-xs text-[var(--text-secondary)]">
                      来源：模型推断
                    </span>
                  ) : null}
                </div>
                <Dropdown
                  trigger={["click"]}
                  onOpenChange={(open) =>
                    setOpenMemoryMenuId((current) =>
                      open
                        ? memory.memory_id
                        : current === memory.memory_id
                          ? null
                          : current,
                    )
                  }
                  menu={{
                    items: [
                      { key: "edit", label: "编辑" },
                      { type: "divider" },
                      { key: "forget", label: "删除", danger: true },
                    ],
                    onClick: ({ key }) => {
                      if (key === "edit") {
                        setEditingPreferenceId(memory.memory_id);
                        setPreferenceDraft({ topic, preference });
                        setPreferenceDialogOpen(true);
                      } else {
                        Modal.confirm({
                          title: "删除这条偏好？",
                          content:
                            "删除后，这条偏好将不再用于后续对话；原始对话和来源记录不会因此删除。",
                          okText: "删除偏好",
                          okButtonProps: { danger: true },
                          cancelText: "取消",
                          onOk: () => handleForgetMemory(memory),
                        });
                      }
                    },
                  }}
                >
                  <Button
                    size="small"
                    type="text"
                    aria-label={`更多偏好操作：${topic}`}
                    icon={<MoreHorizontal size={16} />}
                    className={styles.memoryItemAction}
                  />
                </Dropdown>
              </li>
            );
          })}
        </ul>
      ) : null}

      <Modal
        title={editingPreferenceId ? "编辑偏好" : "添加偏好"}
        open={preferenceDialogOpen}
        width={440}
        onCancel={() => memoryAction === null && setPreferenceDialogOpen(false)}
        onOk={() =>
          void (editingPreferenceId
            ? handleSavePreference(
                preferences.find(
                  (item) => item.memory_id === editingPreferenceId,
                )!,
              )
            : handleCreatePreference())
        }
        okText="保存"
        cancelText="取消"
        confirmLoading={memoryAction !== null}
        okButtonProps={{
          disabled:
            !preferenceDraft.topic.trim() || !preferenceDraft.preference.trim(),
        }}
        destroyOnHidden
      >
        <div className="flex flex-col gap-3">
          <Input
            aria-label="偏好主题"
            placeholder="主题（例如：回答风格）"
            value={preferenceDraft.topic}
            maxLength={120}
            onChange={(event) =>
              setPreferenceDraft((current) => ({
                ...current,
                topic: event.target.value,
              }))
            }
          />
          <Input.TextArea
            aria-label="偏好内容"
            placeholder="偏好内容"
            value={preferenceDraft.preference}
            maxLength={500}
            rows={3}
            onChange={(event) =>
              setPreferenceDraft((current) => ({
                ...current,
                preference: event.target.value,
              }))
            }
          />
        </div>
      </Modal>
    </section>
  );
}
