"use client";

import { Button, Modal, Spin, Tag, Tooltip } from "antd";
import { CircleHelp } from "lucide-react";

import type { PersonalSettingsController } from "./usePersonalSettingsController";
import {
  formatMemoryType,
  formatTimestamp,
  learningMemoryText,
} from "./personalSettingsSupport";

export function PersonalLearningMemorySection({
  controller,
}: {
  controller: PersonalSettingsController;
}) {
  const {
    memoriesLoading,
    learningMemories,
    learningMemoryAction,
    handleRemoveLearningMemory,
  } = controller;

  return (
    <section
      aria-label="后台学习写入的记忆"
      className="rounded-xl border p-4"
      style={{ borderColor: "var(--border-subtle)" }}
    >
      <div>
        <div className="mb-1 flex items-center gap-1.5">
          <h3
            className="m-0 text-sm font-semibold"
            style={{ color: "var(--text-primary)" }}
          >
            后台学习写入的记忆
          </h3>
          <Tooltip title="这些记录来自后台分析、由模型推断，不能直接编辑。如果觉得不准确，可以把它移出记忆库；想让助手记住正确的内容，请在对话中直接说“记住……”，它会作为你的明确陈述保存。">
            <span
              tabIndex={0}
              role="img"
              aria-label="后台学习记忆说明"
              className="inline-flex cursor-help items-center"
              style={{ color: "var(--text-secondary)" }}
            >
              <CircleHelp size={14} aria-hidden="true" />
            </span>
          </Tooltip>
        </div>
        <p
          className="m-0 text-[13px]"
          style={{ color: "var(--text-secondary)" }}
        >
          来自后台分析任务、由模型推断的记录；它们不会替代你在对话中明确陈述的
          偏好。
        </p>
      </div>
      <div
        className="my-4 border-t"
        style={{ borderColor: "var(--border-subtle)" }}
      />
      {memoriesLoading ? (
        <div className="flex justify-center py-3">
          <Spin size="small" />
        </div>
      ) : learningMemories.length === 0 ? (
        <p
          className="m-0 text-[13px]"
          style={{ color: "var(--text-secondary)" }}
        >
          暂无后台学习写入的记忆。学习任务成功只代表分析运行完成；只有模型给出
          可校验的记忆提案时才会写入这里。
        </p>
      ) : (
        <ul className="m-0 grid list-none grid-cols-1 gap-2 p-0">
          {learningMemories.map((memory) => (
            <li
              key={memory.memory_id}
              className="rounded-[9px] border px-3 py-2"
              style={{ borderColor: "var(--border-subtle)" }}
            >
              <div className="flex flex-wrap items-start gap-x-3 gap-y-1">
                <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2 gap-y-1 text-[13px] leading-5">
                  <Tag className="m-0">{formatMemoryType(memory.type_id)}</Tag>
                  <span className="whitespace-pre-wrap break-words text-[var(--text-primary)]">
                    {learningMemoryText(memory)}
                  </span>
                  <span className="basis-full text-xs text-[var(--text-secondary)]">
                    来源：模型推断
                    {memory.updated_at
                      ? ` · 更新于 ${formatTimestamp(memory.updated_at)}`
                      : ""}
                  </span>
                </div>
                <Button
                  size="small"
                  type="text"
                  loading={learningMemoryAction === memory.memory_id}
                  disabled={learningMemoryAction !== null}
                  onClick={() =>
                    Modal.confirm({
                      title: "移出这条记忆？",
                      content:
                        "移出后，这条记录不再出现在记忆列表，也不会进入后续对话。原始聊天记录和来源数据不会因此删除。",
                      okText: "移出记忆库",
                      cancelText: "取消",
                      onOk: () => handleRemoveLearningMemory(memory),
                    })
                  }
                >
                  移出记忆库
                </Button>
              </div>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
