"use client";

import { Button, Dropdown, Input, Modal, Select, Spin, Tag, theme } from "antd";
import { Clock3, MoreHorizontal } from "lucide-react";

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

  return (
    <section
      aria-label="临时便签管理"
      className="rounded-xl border p-4"
      style={{ borderColor: "var(--border-subtle)" }}
    >
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h3
            className="mb-1 mt-0 text-sm font-semibold"
            style={{ color: "var(--text-primary)" }}
          >
            临时便签
          </h3>
          <p
            className="m-0 text-[13px]"
            style={{ color: "var(--text-secondary)" }}
          >
            在指定时间内记住的临时事项，到期后自动停止使用。
          </p>
        </div>
        <Button
          type="primary"
          disabled={memoryAction !== null}
          onClick={() => setNoteDialogOpen(true)}
        >
          + 新建便签
        </Button>
      </div>
      <div
        className="my-4 border-t"
        style={{ borderColor: "var(--border-subtle)" }}
      />
      {memoriesLoading ? (
        <div className="flex justify-center py-3">
          <Spin size="small" />
        </div>
      ) : memoriesError ? (
        <div className="flex flex-wrap items-center gap-3">
          <span className="text-[13px]" style={{ color: token.colorError }}>
            记忆加载失败：{memoriesError}
          </span>
          <Button size="small" onClick={() => void loadMemories()}>
            重试
          </Button>
        </div>
      ) : temporaryNotes.length === 0 ? (
        <p
          className="m-0 text-[13px]"
          style={{ color: "var(--text-secondary)" }}
        >
          暂无便签
        </p>
      ) : (
        <ul className="m-0 flex list-none flex-wrap items-start gap-2 p-0">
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
      )}
      <Modal
        title="新建便签"
        open={noteDialogOpen}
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
            rows={4}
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
