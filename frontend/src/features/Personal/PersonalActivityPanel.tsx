"use client";

import { Button, Spin, Tag, theme } from "antd";
import { ChevronRight } from "lucide-react";

import {
  CompactEmptyState,
  SettingsKeyValue,
  SettingsRow,
  SettingsSection,
} from "@/features/Settings/components/SettingsPrimitives";
import { TaskTechnicalDetails } from "./TaskTechnicalDetails";
import { formatTaskKind, formatTimestamp, STATUS_META } from "./personalSettingsSupport";
import type { PersonalSettingsController } from "./usePersonalSettingsController";

export function PersonalActivityPanel({
  controller,
}: {
  controller: PersonalSettingsController;
}) {
  const { token } = theme.useToken();
  const {
    effectiveBudget,
    backgroundRuntime,
    backgroundRuntimeText,
    tasks,
    tasksLoading,
    tasksRefreshing,
    tasksError,
    taskTotal,
    nextCursor,
    loadingMore,
    loadMoreError,
    expandedTaskId,
    detailById,
    detailLoadingId,
    detailErrors,
    loadTasks,
    loadMore,
    loadTaskDetail,
    toggleTask,
  } = controller;

  return (
    <div
      role="tabpanel"
      id="personalization-panel-activity"
      aria-labelledby="personalization-tab-activity"
      className="space-y-5"
    >
      <SettingsSection
        title="后台运行概览"
        description="今日运行次数表示任务派发量，不代表成功完成次数。"
      >
        <div className="space-y-3">
          <SettingsRow
            title="今日派发次数"
            description={
              effectiveBudget
                ? `${effectiveBudget.dispatched_runs_today} / ${effectiveBudget.max_runs_per_day} 次`
                : "额度信息暂不可用"
            }
            control={null}
          />
          <SettingsRow
            title="后台模型"
            description={
              backgroundRuntime?.model_authorized
                ? "已授权"
                : backgroundRuntime
                  ? "未配置或未授权"
                  : "状态暂不可用"
            }
            control={null}
          />
          <SettingsRow
            title="后台执行状态"
            description={
              backgroundRuntime
                ? backgroundRuntime.available
                  ? backgroundRuntime.model_authorized
                    ? "已就绪"
                    : "等待模型授权"
                  : backgroundRuntimeText
                : "状态暂不可用"
            }
            control={null}
          />
          <SettingsRow
            title="当前预算"
            description={
              effectiveBudget
                ? effectiveBudget.remaining_runs_today > 0
                  ? "允许派发任务"
                  : "今日额度已用完"
                : "额度信息暂不可用"
            }
            control={null}
          />
          <SettingsRow
            title="已加载记录中的运行任务"
            description={
              tasks.some((task) => task.status === "running")
                ? "有任务正在运行"
                : tasksLoading
                  ? "正在读取任务状态"
                  : "当前已加载的记录中没有正在运行的任务"
            }
            control={null}
          />
        </div>
      </SettingsSection>
      <SettingsSection
        title="学习活动"
        description="后台学习产生的任务记录；技术信息默认折叠。"
        extra={
          <div className="flex items-center gap-2">
            {!tasksLoading && !tasksError ? (
              <span
                className="text-xs"
                style={{ color: "var(--text-secondary)" }}
              >
                {taskTotal !== null
                  ? `已加载 ${tasks.length} / 共 ${taskTotal} 条`
                  : `已加载 ${tasks.length} 条`}
              </span>
            ) : null}
            <Button
              size="small"
              aria-label="刷新分析任务"
              loading={tasksLoading || tasksRefreshing}
              onClick={() => void loadTasks(false)}
            >
              刷新
            </Button>
          </div>
        }
      >
        {tasksLoading ? (
          <div className="flex justify-center py-8">
            <Spin size="small" />
          </div>
        ) : tasksError && tasks.length === 0 ? (
          <div className="py-4">
            <div className="flex flex-wrap items-center gap-3">
              <span
                className="text-[13px] font-medium"
                style={{ color: token.colorError }}
              >
                分析任务加载失败
              </span>
              <Button size="small" onClick={() => void loadTasks()}>
                重试
              </Button>
            </div>
            <p
              className="m-0 mt-1 text-[13px]"
              style={{ color: "var(--text-secondary)" }}
            >
              {tasksError}
            </p>
          </div>
        ) : tasks.length === 0 ? (
          <CompactEmptyState>
            暂无学习记录。后台学习产生的任务记录将在这里显示。
          </CompactEmptyState>
        ) : (
          <>
            {tasksError ? (
              <p
                role="status"
                className="mb-2 text-[13px]"
                style={{ color: token.colorWarning }}
              >
                刷新失败，仍显示上次加载的记录：{tasksError}
              </p>
            ) : null}
            <ul className="m-0 list-none p-0">
              {tasks.map((task) => {
                const expanded = expandedTaskId === task.task_id;
                const detail = detailById[task.task_id];
                const detailError = detailErrors[task.task_id];
                return (
                  <li
                    key={task.task_id}
                    className="border-b last:border-b-0"
                    style={{ borderColor: "var(--border-subtle)" }}
                  >
                    <div
                      className="flex cursor-pointer items-start justify-between gap-4 py-3"
                      onClick={() => toggleTask(task)}
                    >
                      <div className="min-w-0 flex-1">
                        <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                          <span
                            className="text-sm"
                            style={{ color: "var(--text-primary)" }}
                          >
                            {formatTaskKind(task.task_kind)}
                          </span>
                          <Tag
                            color={STATUS_META[task.status].color}
                            className="m-0"
                          >
                            {STATUS_META[task.status].label}
                          </Tag>
                          {task.status === "succeeded" ? (
                            <Tag
                              color={
                                task.memory_written ? "success" : "default"
                              }
                              className="m-0"
                            >
                              {task.memory_written
                                ? "已写入记忆"
                                : "未写入记忆"}
                            </Tag>
                          ) : null}
                        </div>
                        <div
                          className="mt-1 flex flex-wrap gap-x-3 gap-y-1 text-xs"
                          style={{ color: "var(--text-secondary)" }}
                        >
                          <span>{formatTimestamp(task.created_at)}</span>
                        </div>
                      </div>
                      <Button
                        type="text"
                        size="small"
                        className="shrink-0"
                        aria-expanded={expanded}
                        aria-label={`${expanded ? "收起" : "展开"}任务 ${task.task_id}`}
                        icon={
                          <ChevronRight
                            size={16}
                            aria-hidden="true"
                            className={`transition-transform ${
                              expanded ? "rotate-90" : ""
                            }`}
                          />
                        }
                        onClick={(event) => {
                          event.stopPropagation();
                          toggleTask(task);
                        }}
                      />
                    </div>
                    {expanded ? (
                      <div className="pb-4">
                        {detail ? (
                          <div className="space-y-3">
                            <SettingsKeyValue
                              items={[
                                {
                                  label: "创建时间",
                                  value: formatTimestamp(detail.created_at),
                                },
                              ]}
                            />
                            <TaskTechnicalDetails task={detail} />
                          </div>
                        ) : detailLoadingId === task.task_id ? (
                          <div className="flex justify-center py-4">
                            <Spin size="small" />
                          </div>
                        ) : detailError ? (
                          <div>
                            <div className="flex flex-wrap items-center gap-3">
                              <span
                                className="text-[13px]"
                                style={{ color: token.colorError }}
                              >
                                任务详情加载失败
                              </span>
                              <Button
                                size="small"
                                onClick={() =>
                                  void loadTaskDetail(task.task_id)
                                }
                              >
                                重试
                              </Button>
                            </div>
                            <p
                              className="m-0 mt-1 text-[13px]"
                              style={{ color: "var(--text-secondary)" }}
                            >
                              {detailError}
                            </p>
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </li>
                );
              })}
            </ul>
            <div className="mt-3 flex flex-wrap items-center gap-3">
              {loadMoreError ? (
                <span
                  className="text-xs"
                  style={{ color: token.colorError }}
                >
                  {loadMoreError}
                </span>
              ) : null}
              {nextCursor ? (
                <Button
                  size="small"
                  loading={loadingMore}
                  onClick={() => void loadMore()}
                >
                  加载更多
                </Button>
              ) : (
                <span
                  className="text-xs"
                  style={{ color: "var(--text-secondary)" }}
                >
                  已加载全部任务
                </span>
              )}
            </div>
          </>
        )}
      </SettingsSection>
    </div>
  );
}
