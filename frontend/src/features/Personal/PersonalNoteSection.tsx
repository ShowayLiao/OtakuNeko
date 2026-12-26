"use client";

import { useState } from "react";
import { Button, Dropdown, Input, Modal, Select, Spin, Tag, theme } from "antd";
import { ChevronDown, Clock3, MoreHorizontal } from "lucide-react";

import type { PersonalSettingsController } from "./usePersonalSettingsController";
import {
  expiryInputToUtc,
  expiryToInput,
  formatTimestamp,
} from "./personalSettingsSupport";
import styles from "./PersonalSettingsPage.module.css";

export function PersonalNoteSection({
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
    temporaryNotes,
    memoryAction,
    openMemoryMenuId,
    setOpenMemoryMenuId,
    noteText,
    setNoteText,
    noteExpiry,
    setNoteExpiry,
    noteExpiryPreset,
    setNoteExpiryPreset,
    noteDialogOpen,
    setNoteDialogOpen,
    reschedulingNote,
    setReschedulingNote,
    noteExpiryDrafts,
    setNoteExpiryDrafts,
    handleForgetMemory,
    handleCreateNote,
    handleRescheduleNote,
  } = controller;

  const hasItems = temporaryNotes.length > 0;
  const overviewText = memoriesLoading
    ? "正在读取…"
    : memoriesError
      ? null
      : hasItems
        ? `共 ${temporaryNotes.length} 条 · 到期后自动停止使用`
        : "暂无便签";

  return (
    <section
      aria-label="临时便签管理"
      data-testid="personal-overview-notes"
      className="px-5 py-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-baseline gap-2">
            <h3
              className="m-0 text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              临时便签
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
              在指定时间内记住的临时事项，到期后自动停止使用。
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
            onClick={() => setNoteDialogOpen(true)}
          >
            + 新建便签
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
          {temporaryNotes.map((memory) => {
            const statement = memory.payload.statement ?? "";
            return (
              <li
                key={memory.memory_id}
                className={`${styles.memoryItemCard} group relative w-fit max-w-full flex-none rounded-[9px] border px-3 py-2 transition-colors hover:bg-[var(--surface-hover)] focus-within:bg-[var(--surface-hover)]`}
                data-menu-open={openMemoryMenuId === memory.memory_id}
                style={{ borderColor: "var(--border-subtle)" }}
              >
                <div className="min-w-0 pr-7">
                  <div className="whitespace-pre-wrap break-words text-[13px] leading-5 text-[var(--text-primary)]">
                    {statement}
                  </div>
                  <div
                    className="mt-1 flex flex-wrap items-center gap-1.5 text-xs"
                    style={{ color: "var(--text-secondary)" }}
                  >
                    <span>
                      <Clock3
                        size={13}
                        className="mr-1 inline-block align-[-2px]"
                        aria-hidden="true"
                      />
                      到期{" "}
                      {memory.valid_until
                        ? formatTimestamp(memory.valid_until)
                        : "—"}
                    </span>
                    {memory.status === "expired" ? (
                      <Tag color="warning" className="m-0">
                        已过期，不会注入
                      </Tag>
                    ) : null}
                  </div>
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
                      { key: "reschedule", label: "修改期限" },
                      { type: "divider" },
                      { key: "forget", label: "撤销便签", danger: true },
                    ],
                    onClick: ({ key }) => {
                      if (key === "reschedule") {
                        setNoteExpiryDrafts((current) => ({
                          ...current,
                          [memory.memory_id]: expiryToInput(memory.valid_until),
                        }));
                        setReschedulingNote(memory);
                      } else {
                        Modal.confirm({
                          title: "撤销这条便签？",
                          content:
                            "它将不再用于后续对话。原始对话和来源记录不会因此删除。",
                          okText: "撤销便签",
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
                    aria-label={`更多便签操作：${statement}`}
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
        title="新建便签"
        open={noteDialogOpen}
        width={440}
        onCancel={() => memoryAction === null && setNoteDialogOpen(false)}
        onOk={() => void handleCreateNote()}
        okText="保存"
        cancelText="取消"
        confirmLoading={memoryAction === "create-note"}
        okButtonProps={{
          disabled: !noteText.trim() || !expiryInputToUtc(noteExpiry),
        }}
        destroyOnHidden
      >
        <div className="space-y-3">
          <Input.TextArea
            aria-label="便签内容"
            placeholder="记录希望暂时记住的事项"
            value={noteText}
            maxLength={2000}
            rows={3}
            onChange={(event) => setNoteText(event.target.value)}
          />
          <Select
            aria-label="便签有效期限"
            className="w-full"
            value={noteExpiryPreset}
            options={[
              { value: "24h", label: "24 小时" },
              { value: "3d", label: "3 天" },
              { value: "7d", label: "7 天" },
              { value: "custom", label: "自定义时间" },
            ]}
            onChange={(value) => {
              setNoteExpiryPreset(value);
              if (value !== "custom") {
                const hours = value === "24h" ? 24 : value === "3d" ? 72 : 168;
                const future = new Date(Date.now() + hours * 60 * 60 * 1000);
                setNoteExpiry(
                  new Date(
                    future.getTime() - future.getTimezoneOffset() * 60_000,
                  )
                    .toISOString()
                    .slice(0, 16),
                );
              }
            }}
          />
          <Input
            type="datetime-local"
            aria-label="便签到期时间"
            value={noteExpiry}
            onChange={(event) => {
              setNoteExpiryPreset("custom");
              setNoteExpiry(event.target.value);
            }}
          />
        </div>
      </Modal>
      <Modal
        title="修改便签到期时间"
        open={reschedulingNote !== null}
        width={400}
        onCancel={() => memoryAction === null && setReschedulingNote(null)}
        onOk={() =>
          reschedulingNote && void handleRescheduleNote(reschedulingNote)
        }
        okText="保存"
        cancelText="取消"
        confirmLoading={
          reschedulingNote !== null &&
          memoryAction === reschedulingNote.memory_id
        }
        okButtonProps={{
          disabled: !expiryInputToUtc(
            reschedulingNote
              ? (noteExpiryDrafts[reschedulingNote.memory_id] ?? "")
              : "",
          ),
        }}
        destroyOnHidden
      >
        <Input
          type="datetime-local"
          aria-label="便签到期时间"
          value={
            reschedulingNote
              ? (noteExpiryDrafts[reschedulingNote.memory_id] ?? "")
              : ""
          }
          onChange={(event) =>
            reschedulingNote &&
            setNoteExpiryDrafts((current) => ({
              ...current,
              [reschedulingNote.memory_id]: event.target.value,
            }))
          }
        />
      </Modal>
    </section>
  );
}
