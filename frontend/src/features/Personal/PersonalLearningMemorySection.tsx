"use client";

import { useState } from "react";
import { Button, Modal, Spin, Tag, Tooltip } from "antd";
import { ChevronDown, CircleHelp } from "lucide-react";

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
  const [expanded, setExpanded] = useState(true);
  const {
    memoriesLoading,
    learningMemories,
    learningMemoryAction,
    handleRemoveLearningMemory,
    setActiveTab,
  } = controller;

  const hasItems = learningMemories.length > 0;
  const overviewText = memoriesLoading
    ? "正在读取…"
    : hasItems
      ? `共 ${learningMemories.length} 条 · 后台学习写入的记忆`
      : "暂无自动记忆";

  const switchTab = (tab: "learning" | "activity") => {
    setActiveTab(tab);
    const url = new URL(window.location.href);
    url.searchParams.set("tab", tab);
    window.history.replaceState(window.history.state, "", url);
  };

  return (
    <section
      aria-label="自动记忆管理"
      data-testid="personal-overview-auto-memory"
      className="px-5 py-4"
    >
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-2">
            <h3
              className="m-0 text-sm font-semibold"
              style={{ color: "var(--text-primary)" }}
            >
              自动记忆
            </h3>
            <span
              className="text-xs"
              style={{ color: "var(--text-secondary)" }}
            >
              后台学习写入的记忆
            </span>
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
            <span
              className="text-[13px]"
              style={{ color: "var(--text-secondary)" }}
            >
              {overviewText}
            </span>
          </div>
          {hasItems ? null : (
            <p
              className="m-0 mt-0.5 text-[12.5px]"
              style={{ color: "var(--text-tertiary)" }}
            >
              由后台分析任务推断产生，不会替代你在对话中明确陈述的偏好。
            </p>
          )}
        </div>
        <div className="flex shrink-0 flex-wrap items-center gap-1.5">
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
            type="text"
            onClick={() => switchTab("learning")}
          >
            学习设置
          </Button>
          <Button
            size="small"
            type="text"
            onClick={() => switchTab("activity")}
          >
            活动记录
          </Button>
        </div>
      </div>

      {memoriesLoading ? (
        <div className="mt-3 flex items-center gap-2">
          <Spin size="small" />
        </div>
      ) : hasItems && expanded ? (
        <ul className="m-0 mt-3 grid list-none grid-cols-1 gap-2 p-0">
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
      ) : null}
    </section>
  );
}
